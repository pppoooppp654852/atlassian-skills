import json
import logging
import time
from collections.abc import Callable
from difflib import unified_diff
from pathlib import Path
from typing import Any, TypeVar

from .client import ConfluenceClient
from .converter_adf import adf_to_markdown, markdown_to_adf
from .exceptions import ConfluenceAPIError, NotFoundError
from .storage import PageStorage

logger = logging.getLogger(__name__)


ProgressCallback = Callable[[str], None]

_RetryResultT = TypeVar("_RetryResultT")

_RETRY_DELAYS = (1, 2, 4)


def _noop_progress(_msg: str) -> None:
    pass


class ContentReductionError(Exception):
    pass


class ConfluenceCommands:
    def __init__(
        self,
        client: ConfluenceClient,
        storage: PageStorage | None = None,
        *,
        progress: ProgressCallback | None = None,
    ):
        self.client = client
        self.storage = storage or PageStorage()
        self._progress: ProgressCallback = progress or _noop_progress

    def save_page(self, page: dict[str, Any], **kwargs: Any) -> Path:
        from . import svg_files

        files: dict[str, tuple[str, bytes]] = {}
        value = (page.get("body") or {}).get("atlas_doc_format", {}).get("value")
        if value and page.get("id"):
            try:
                adf = json.loads(value) if isinstance(value, str) else value
                files = svg_files.fetch(self.client, str(page["id"]), adf)
            except (ConfluenceAPIError, ValueError) as e:
                logger.warning(f"Could not download the page's SVG images: {e}")
        return self.storage.save_page(page, svg_files=files, **kwargs)

    def retrieve_page(
        self,
        page_id: str,
        force: bool = False,
        source_markdown_file: Path | None = None,
    ) -> dict[str, Any]:
        metadata = self.storage.load_metadata(page_id) if not force and self.storage.is_cached(page_id) else None
        if metadata is not None:
            logger.info(f"Page '{metadata['title']}' already cached")
            folder = self.storage._entity_folder(page_id)
            return {
                "page_id": page_id,
                "title": metadata["title"],
                "path": str(folder),
                "markdown_file": self._markdown_file_in(folder, metadata["title"]),
                "was_cached": True,
            }

        logger.info(f"Fetching page {page_id} from Confluence...")
        page_storage = self.client.get_page(page_id, body_format="atlas_doc_format")

        if force and self.storage.is_cached(page_id):
            self.storage.clear_page_cache(page_id)
            logger.info(f"Force refresh: cleared cache for page {page_id}")

        saved_path = self.save_page(
            page_storage, source_markdown_file=source_markdown_file
        )

        return {
            "page_id": page_id,
            "title": page_storage["title"],
            "status": page_storage.get("status", "current"),
            "version": (page_storage.get("version") or {}).get("number"),
            "path": str(saved_path),
            "markdown_file": self._markdown_file_in(saved_path, page_storage["title"]),
            "svg_files": sorted(
                {str(saved_path / r["path"]) for r in self.storage.svg_records(page_id).values()}
            ),
            "was_cached": False,
        }

    def _markdown_file_in(self, folder: Path | None, title: str) -> str | None:
        if folder is None:
            return None
        filename_base = self.storage._normalize_filename(title)
        md_path = folder / f"{filename_base}.md"
        if not md_path.exists():
            candidates = sorted(folder.glob("*.md"))
            if candidates:
                return str(candidates[0])
            return None
        return str(md_path)

    def retrieve_page_recursive(
        self, page_id: str, force: bool = False
    ) -> dict[str, Any]:
        self._progress("Discovering page hierarchy...")

        root_storage = self.client.get_page(page_id, body_format="atlas_doc_format")
        descendants = self.client.get_page_descendants(page_id)
        total_pages = 1 + len(descendants)

        if descendants:
            self._progress(f"Found {total_pages} pages in hierarchy")
        else:
            self._progress("Found 1 page (no children)")

        from collections import defaultdict

        children_map: dict[str, list[dict[str, str]]] = defaultdict(list)
        for desc in descendants:
            parent_id = desc.get("parentId")
            if parent_id:
                children_map[parent_id].append(
                    {"id": desc["id"], "title": desc.get("title", "Untitled")}
                )

        retrieved = 0
        skipped = 0
        root_path = None

        self._progress(f'\n[1/{total_pages}] Retrieving "{root_storage["title"]}"...')
        try:
            children_info = children_map.get(page_id, [])
            saved_path = self.save_page(
                root_storage, hierarchical=True, children_info=children_info
            )
            root_path = str(saved_path)
            retrieved += 1
        except ConfluenceAPIError as e:
            self._progress(
                f'[1/{total_pages}] Skipping "{root_storage["title"]}" ({e})'
            )
            skipped += 1

        for i, desc in enumerate(descendants, start=2):
            desc_id = desc.get("id")
            desc_title = desc.get("title", "Untitled")
            parent_id = desc.get("parentId")

            self._progress(f'[{i}/{total_pages}] Retrieving "{desc_title}"...')

            if not force and self.storage.is_cached(desc_id):
                self.storage.consolidate_if_needed(desc_id, parent_id, desc_title)
                retrieved += 1
                continue

            try:
                page_storage = self.client.get_page(
                    desc_id, body_format="atlas_doc_format"
                )

                if not page_storage.get("parentId"):
                    page_storage["parentId"] = parent_id

                children_info = children_map.get(desc_id, [])
                self.save_page(
                    page_storage, hierarchical=True, children_info=children_info
                )
                retrieved += 1
            except ConfluenceAPIError as e:
                reason = {403: "permission denied", 404: "not found"}.get(e.status_code, str(e))
                self._progress(f'[{i}/{total_pages}] Skipping "{desc_title}" ({reason})')
                skipped += 1

        return {
            "total": total_pages,
            "retrieved": retrieved,
            "skipped": skipped,
            "path": root_path or str(self.storage.storage_dir),
        }

    def sync_page(self, page_id: str) -> dict[str, Any]:
        local_version = None
        metadata = self.storage.load_metadata(page_id) if self.storage.is_cached(page_id) else None
        if metadata is not None:
            local_version = metadata.get("version", {}).get("number", 0)

        logger.info(f"Syncing page {page_id}...")
        page = self.client.get_page(page_id, body_format="atlas_doc_format")
        remote_version = page["version"]["number"]

        self.save_page(page)

        was_updated = local_version is None or remote_version > local_version

        return {
            "page_id": page_id,
            "title": page["title"],
            "version": remote_version,
            "was_updated": was_updated,
        }

    def show_page_info(self, page_id: str) -> dict[str, Any] | None:
        metadata = self.storage.load_metadata(page_id) if self.storage.is_cached(page_id) else None
        if metadata is None:
            return None

        content = self.storage.load_content(page_id)

        return {
            **metadata,
            "content_length": len(content) if content else 0,
            "folder_path": str(self.storage._entity_folder(page_id)),
        }

    def delete_page(self, page_id: str, local_only: bool = False) -> dict[str, Any]:
        result = {
            "page_id": page_id,
            "deleted_from_confluence": False,
            "deleted_from_local": False,
        }

        if not local_only:
            try:
                self.client.delete_page(page_id)
                result["deleted_from_confluence"] = True
                logger.info(f"Deleted page {page_id} from Confluence")
            except Exception as e:
                logger.error(f"Failed to delete from Confluence: {e}")
                raise

        if self.storage.delete_entity(page_id):
            result["deleted_from_local"] = True
            logger.info(f"Deleted page {page_id} from local storage")

        return result

    def check_content_reduction(
        self,
        page_id: str,
        new_content: str,
        body_format: str = "atlas_doc_format",
    ) -> None:
        _check_content_reduction(self.client, page_id, new_content, body_format)

    def retry_api_call(
        self,
        api_fn: Callable[[], _RetryResultT],
        max_attempts: int = 3,
    ) -> _RetryResultT:
        return self._retry_on_api_error(api_fn, max_attempts=max_attempts)

    @staticmethod
    def _retry_on_api_error(
        api_fn: Callable[[], _RetryResultT],
        max_attempts: int = 3,
    ) -> _RetryResultT:
        for attempt in range(max_attempts):
            try:
                return api_fn()
            except ConfluenceAPIError as e:
                is_transient = e.status_code is None or e.status_code >= 500
                if is_transient and attempt < max_attempts - 1:
                    delay = _RETRY_DELAYS[min(attempt, len(_RETRY_DELAYS) - 1)]
                    logger.warning(
                        "API call failed (attempt %d/%d), retrying in %ds: %s",
                        attempt + 1,
                        max_attempts,
                        delay,
                        e,
                    )
                    time.sleep(delay)
                    continue
                raise
        raise AssertionError("retry loop exited without return or raise")

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        space: str | None = None,
        cursor: str | None = None,
        output_format: str = "table",
        retrieve_count: int | None = None,
    ) -> str:
        response = self.client.search_pages(
            query, limit=limit, cursor=cursor, space=space
        )

        if output_format == "json":
            output = _format_search_json(response)
        else:
            output = _format_search_table(response)

        if retrieve_count and response["results"]:
            output += self._auto_retrieve(response["results"][:retrieve_count])

        return output

    def _auto_retrieve(self, results: list[dict]) -> str:
        lines = [f"\n\nRetrieving top {len(results)} pages..."]

        for result in results:
            page_id = result["page_id"]
            title = result["title"]
            try:
                self.retrieve_page(page_id)
                lines.append(f"✓ Retrieved: {title}")
            except Exception as e:
                lines.append(f"✗ Failed: {title} - {e}")

        return "\n".join(lines)


    def move_page(self, page_id: str, new_parent_id: str) -> dict[str, Any]:
        logger.info(f"Moving page {page_id} to parent {new_parent_id}...")
        result = self.client.update_page_auto(
            page_id=page_id,
            parent_id=new_parent_id,
        )

        self.storage.consolidate_if_needed(
            page_id, new_parent_id, result.get("title", "")
        )

        return {
            "page_id": page_id,
            "title": result.get("title", ""),
            "new_parent_id": new_parent_id,
        }

    def rename_page(self, page_id: str, new_title: str) -> dict[str, Any]:
        current = self.client.get_page(page_id, include_body=False)
        old_title = current.get("title", "")

        logger.info(f"Renaming page {page_id}: '{old_title}' -> '{new_title}'")
        result = self.client.update_page_auto(
            page_id=page_id,
            title=new_title,
            version_message=f"Rename: {old_title} -> {new_title}",
        )

        if self.storage.is_cached(page_id):
            self.save_page(result)

        return {
            "page_id": page_id,
            "old_title": old_title,
            "new_title": new_title,
            "version": result.get("version", {}).get("number"),
        }

    def diff_page(self, page_id: str) -> str:
        local_adf = self.storage.load_adf(page_id)
        if local_adf is not None:
            local_md = adf_to_markdown(local_adf)
        else:
            local_md = self.storage.load_content(page_id, format="markdown")
            if local_md is None:
                return "(no local copy found)"

        remote = self.client.get_page(page_id, body_format="atlas_doc_format")
        adf_body = remote.get("body", {}).get("atlas_doc_format", {})
        adf_value = adf_body.get("value", "")

        if adf_value:
            try:
                adf_dict = (
                    json.loads(adf_value) if isinstance(adf_value, str) else adf_value
                )
                remote_md = adf_to_markdown(adf_dict)
            except (json.JSONDecodeError, ValueError) as e:
                return f"(remote ADF unparseable: {e})"
        else:
            remote_md = ""

        if local_md.strip() == remote_md.strip():
            return ""

        diff_lines = unified_diff(
            local_md.splitlines(keepends=True),
            remote_md.splitlines(keepends=True),
            fromfile=f"local:{page_id}",
            tofile=f"remote:{page_id}",
        )
        return "".join(diff_lines)

    def upload_folder(
        self,
        parent_id: str,
        folder_path: str,
        prefix: str = "",
        create_parent: bool = False,
        force: bool = False,
    ) -> dict[str, Any]:
        folder = Path(folder_path)
        if not folder.is_dir():
            raise FileNotFoundError(f"Not a directory: {folder_path}")

        files = sorted(
            [f for f in folder.iterdir() if f.suffix.lower() in (".md", ".html")],
            key=lambda f: f.name,
        )

        if not files:
            return {
                "created": 0,
                "updated": 0,
                "skipped": 0,
                "failed": 0,
                "details": [],
            }

        if create_parent:
            folder_title = _format_folder_name(folder.name)
            if prefix:
                folder_title = f"{prefix} - {folder_title}"

            children = self.client.get_page_descendants(parent_id)
            existing = next(
                (
                    c
                    for c in children
                    if c.get("title", "").lower() == folder_title.lower()
                ),
                None,
            )
            if existing:
                parent_id = existing["id"]
            else:
                parent_page = self.client.get_page(parent_id, include_body=False)
                space_key = parent_page.get("spaceId", "")
                index_adf = {
                    "type": "doc",
                    "version": 1,
                    "content": [
                        {
                            "type": "heading",
                            "attrs": {"level": 1},
                            "content": [{"type": "text", "text": folder_title}],
                        },
                        {
                            "type": "extension",
                            "attrs": {
                                "extensionKey": "children-display",
                                "extensionType": "com.atlassian.confluence.macro.core",
                            },
                        },
                    ],
                }
                created = self.client.create_page(
                    space_key=space_key,
                    title=folder_title,
                    body_value=json.dumps(index_adf, ensure_ascii=False),
                    body_representation="atlas_doc_format",
                    parent_id=parent_id,
                )
                parent_id = created["id"]

        parent_page = self.client.get_page(parent_id, include_body=False)
        space_key = parent_page.get("spaceId", "")

        results: list[dict[str, Any]] = []
        for file_path in files:
            title = _format_file_title(file_path.stem)
            if prefix:
                title = f"{prefix} - {title}"

            try:
                content = file_path.read_text(encoding="utf-8")
                if file_path.suffix.lower() == ".md":
                    adf_doc = markdown_to_adf(content)
                    body_value = json.dumps(adf_doc, ensure_ascii=False)
                else:
                    body_value = content

                body_repr = (
                    "atlas_doc_format"
                    if file_path.suffix.lower() == ".md"
                    else "storage"
                )

                created_page = self.client.create_page(
                    space_key=space_key,
                    title=title,
                    body_value=body_value,
                    body_representation=body_repr,
                    parent_id=parent_id,
                )
                results.append(
                    {
                        "file": file_path.name,
                        "title": title,
                        "page_id": created_page["id"],
                        "status": "created",
                    }
                )
            except ConfluenceAPIError as e:
                if e.status_code == 409 and not force:
                    results.append(
                        {
                            "file": file_path.name,
                            "title": title,
                            "status": "skipped",
                            "reason": "conflict",
                        }
                    )
                else:
                    results.append(
                        {
                            "file": file_path.name,
                            "title": title,
                            "status": "failed",
                            "error": str(e),
                        }
                    )
            except Exception as e:
                results.append(
                    {
                        "file": file_path.name,
                        "title": title,
                        "status": "failed",
                        "error": str(e),
                    }
                )

        return {
            "created": sum(1 for r in results if r["status"] == "created"),
            "updated": sum(1 for r in results if r["status"] == "updated"),
            "skipped": sum(1 for r in results if r["status"] == "skipped"),
            "failed": sum(1 for r in results if r["status"] == "failed"),
            "details": results,
        }


def _format_folder_name(name: str) -> str:
    import re

    match = re.match(r"^(\d+)[-_](.+)$", name)
    if match:
        prefix = match.group(1)
        rest = match.group(2)
        words = re.split(r"[-_]", rest)
        title = " ".join(w.capitalize() for w in words)
        return f"{prefix} - {title}"
    words = re.split(r"[-_]", name)
    return " ".join(w.capitalize() for w in words)


def _format_file_title(stem: str) -> str:
    import re

    match = re.match(r"^(\d+)[-_](.+)$", stem)
    if match:
        prefix = match.group(1)
        rest = match.group(2)
        words = re.split(r"[-_]", rest)
        title = " ".join(w.capitalize() for w in words)
        return f"{prefix} - {title}"
    words = re.split(r"[-_]", stem)
    return " ".join(w.capitalize() for w in words)


def _check_content_reduction(
    client: ConfluenceClient,
    page_id: str,
    new_content: str,
    body_format: str = "atlas_doc_format",
) -> None:
    try:
        current = client.get_page(page_id, include_body=True, body_format=body_format)
    except NotFoundError:
        return

    old_body = current.get("body", {})
    old_content = ""
    if body_format == "atlas_doc_format" and "atlas_doc_format" in old_body:
        old_content = old_body["atlas_doc_format"].get("value", "")
    elif "storage" in old_body:
        old_content = old_body["storage"].get("value", "")
    elif "atlas_doc_format" in old_body:
        old_content = old_body["atlas_doc_format"].get("value", "")

    old_len = len(old_content)
    new_len = len(new_content)

    if old_len == 0:
        return

    reduction_pct = (old_len - new_len) / old_len * 100

    if reduction_pct > 50:
        raise ContentReductionError(
            f"Content would be reduced by {reduction_pct:.0f}% "
            f"({old_len:,} -> {new_len:,} chars). Use --force to override."
        )
    elif reduction_pct > 20:
        logger.warning(
            f"Content will be reduced by {reduction_pct:.0f}% "
            f"({old_len:,} -> {new_len:,} chars)"
        )


def _format_search_table(response: dict) -> str:
    query = response["query"]
    total = response["total_count"]
    returned = response["returned_count"]

    if total == 0:
        return f'No results found for "{query}".\nTry broadening your search terms.'

    lines = [f'Found {total} results for "{query}" (showing {returned}):\n']
    lines.append(f"{'ID':<10} {'TITLE':<40} {'SPACE':<8} URL")
    lines.append("-" * 100)

    for result in response["results"]:
        page_id = result["page_id"] or ""
        title = (result["title"] or "")[:40]
        space_key = result["space_key"] or ""
        url = result["url"] or ""
        lines.append(f"{page_id:<10} {title:<40} {space_key:<8} {url}")

    lines.append(f"\nTotal: {total} results | Showing: {returned}")
    if response["has_more"] and response["next_cursor"]:
        lines.append(
            f"More results available. Use --cursor {response['next_cursor']} to continue."
        )

    return "\n".join(lines)


def _format_search_json(response: dict) -> str:
    import json

    output = {
        "query": response["query"],
        "total": response["total_count"],
        "returned": response["returned_count"],
        "results": [
            {
                "id": r["page_id"],
                "title": r["title"],
                "space": {"key": r["space_key"], "name": r["space_name"]},
                "url": r["url"],
                "excerpt": r["excerpt"],
            }
            for r in response["results"]
        ],
        "has_more": response["has_more"],
        "next_cursor": response["next_cursor"],
    }
    return json.dumps(output, indent=2)
