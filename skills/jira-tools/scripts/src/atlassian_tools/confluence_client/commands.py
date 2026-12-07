"""
High-level commands for Confluence operations

Simple wrappers that combine client + storage.
Returns data, doesn't print (caller decides what to show).
"""

import json
import logging
import time
from collections.abc import Callable
from difflib import unified_diff
from pathlib import Path
from typing import Any, TypeVar

from .client import ConfluenceClient
from .converter_adf import adf_to_markdown, markdown_to_adf
from .exceptions import ConfluenceAPIError, NotFoundError, PermissionError
from .storage import PageStorage

logger = logging.getLogger(__name__)


# A progress sink receives one human-readable line at a time. The CLI wires
# it to `print` so the user sees progress; tests and JSON callers pass a
# no-op so stdout stays clean.
ProgressCallback = Callable[[str], None]

# Generic over the api_fn return type so callers of retry_api_call see the
# concrete return type (e.g. dict for create_page) instead of Any.
_RetryResultT = TypeVar("_RetryResultT")

# Exponential backoff between retry attempts (seconds). Indexed by attempt
# number; a caller passing max_attempts > len(_RETRY_DELAYS)+1 gets the
# last entry reused (capped in _retry_on_api_error).
_RETRY_DELAYS = (1, 2, 4)


def _noop_progress(_msg: str) -> None:
    """Default progress sink that discards messages."""


class ContentReductionError(Exception):
    """Raised when content would be significantly reduced without --force."""

    pass


class ConfluenceCommands:
    """High-level commands combining API and storage"""

    def __init__(
        self,
        client: ConfluenceClient,
        storage: PageStorage | None = None,
        *,
        progress: ProgressCallback | None = None,
    ):
        """
        Initialize commands

        Args:
            client: ConfluenceClient instance
            storage: PageStorage instance (default: ./storage/confluence/pages)
            progress: Optional callback invoked with one-line progress messages.
                Defaults to a no-op; the CLI passes `print` to surface output.
        """
        self.client = client
        self.storage = storage or PageStorage()
        self._progress: ProgressCallback = progress or _noop_progress

    def save_page(self, page: dict[str, Any], **kwargs: Any) -> Path:
        """Save *page* locally with the SVG images it shows (see svg_files)."""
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
        """
        Retrieve page and save locally

        Args:
            page_id: Page ID
            force: Force re-fetch even if exists
            source_markdown_file: Original markdown file path. If provided, creates
                                  a symlink instead of converting HTML to markdown.

        Returns:
            Dict with page_id, title, path, was_cached

        Raises:
            NotFoundError: Page not found
            ConfluenceAPIError: API error
        """
        # Force refresh: drop cached content files so the next load_content
        # returns the freshly-fetched body. Note that clear_page_cache leaves
        # the index entry in place (page_exists remains True); the short-
        # circuit below is therefore guarded by `not force`.
        if force and self.storage and self.storage.page_exists(page_id):
            self.storage.clear_page_cache(page_id)
            logger.info(f"Force refresh: cleared cache for page {page_id}")

        # Check cache
        if not force and self.storage.page_exists(page_id):
            metadata = self.storage.load_page(page_id)
            logger.info(f"Page '{metadata['title']}' already cached")
            folder = self.storage._get_page_folder(page_id)
            return {
                "page_id": page_id,
                "title": metadata["title"],
                "path": str(folder),
                "markdown_file": self._markdown_file_in(folder, metadata["title"]),
                "was_cached": True,
            }

        # Fetch from API (ADF format)
        logger.info(f"Fetching page {page_id} from Confluence...")
        page_storage = self.client.get_page(page_id, body_format="atlas_doc_format")

        # Save (with optional symlink to source markdown)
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
        """Return the absolute path to the markdown file within a page folder.

        Agents consuming the retrieve_result envelope want a single
        zero-hop path they can Read directly. The file naming follows
        `storage._normalize_filename(title)` so we can resolve it
        without scanning the directory.
        """
        if folder is None:
            return None
        filename_base = self.storage._normalize_filename(title)
        md_path = folder / f"{filename_base}.md"
        # Fall back to first .md in the folder if the expected name
        # differs (e.g. legacy `content.md` or title rename in flight).
        if not md_path.exists():
            candidates = sorted(folder.glob("*.md"))
            if candidates:
                return str(candidates[0])
            return None
        return str(md_path)

    def retrieve_page_recursive(
        self, page_id: str, force: bool = False
    ) -> dict[str, Any]:
        """
        Retrieve page and all descendants, storing in hierarchical structure.

        Args:
            page_id: Root page ID
            force: Force re-fetch even if exists

        Returns:
            Dict with total, retrieved, skipped, path
        """
        # Emit discovery message through the progress sink.
        self._progress("Discovering page hierarchy...")

        # Get root page (HTML storage format only - no ADF)
        try:
            root_storage = self.client.get_page(page_id, body_format="atlas_doc_format")
        except NotFoundError:
            raise

        descendants = self.client.get_page_descendants(page_id)
        total_pages = 1 + len(descendants)

        if descendants:
            self._progress(f"Found {total_pages} pages in hierarchy")
        else:
            self._progress("Found 1 page (no children)")

        # Build parent-children map for metadata
        from collections import defaultdict

        children_map: dict[str, list[dict[str, str]]] = defaultdict(list)
        for desc in descendants:
            parent_id = desc.get("parentId")
            if parent_id:
                children_map[parent_id].append(
                    {"id": desc["id"], "title": desc.get("title", "Untitled")}
                )

        # Retrieve and save pages
        retrieved = 0
        skipped = 0
        root_path = None

        # Process root page first (already fetched above)
        self._progress(f'\n[1/{total_pages}] Retrieving "{root_storage["title"]}"...')
        try:
            children_info = children_map.get(page_id, [])
            saved_path = self.save_page(
                root_storage, hierarchical=True, children_info=children_info
            )
            root_path = str(saved_path)
            retrieved += 1
        except (ConfluenceAPIError, PermissionError) as e:
            self._progress(
                f'[1/{total_pages}] Skipping "{root_storage["title"]}" ({e})'
            )
            skipped += 1

        # Process descendants
        for i, desc in enumerate(descendants, start=2):
            desc_id = desc.get("id")
            desc_title = desc.get("title", "Untitled")
            parent_id = desc.get("parentId")

            self._progress(f'[{i}/{total_pages}] Retrieving "{desc_title}"...')

            # Check cache - but still call save_page for consolidation
            if not force and self.storage.page_exists(desc_id):
                logger.info(
                    f"Page '{desc_title}' already cached, checking consolidation..."
                )
                # Load existing page data and re-save with hierarchical=True to trigger consolidation
                existing_metadata = self.storage.load_page(desc_id)
                if existing_metadata:
                    # Ensure parentId is set for consolidation
                    if not existing_metadata.get("parentId"):
                        existing_metadata["parentId"] = parent_id
                    self.storage.consolidate_if_needed(desc_id, parent_id, desc_title)
                retrieved += 1
                continue

            try:
                page_storage = self.client.get_page(
                    desc_id, body_format="atlas_doc_format"
                )

                # Ensure parentId is set
                if not page_storage.get("parentId"):
                    page_storage["parentId"] = parent_id

                children_info = children_map.get(desc_id, [])
                self.save_page(
                    page_storage, hierarchical=True, children_info=children_info
                )
                retrieved += 1
            except PermissionError:
                self._progress(
                    f'[{i}/{total_pages}] Skipping "{desc_title}" (permission denied)'
                )
                skipped += 1
            except ConfluenceAPIError as e:
                if e.status_code == 403:
                    self._progress(
                        f'[{i}/{total_pages}] Skipping "{desc_title}" (permission denied)'
                    )
                    skipped += 1
                elif e.status_code == 404:
                    self._progress(
                        f'[{i}/{total_pages}] Skipping "{desc_title}" (not found)'
                    )
                    skipped += 1
                else:
                    self._progress(f'[{i}/{total_pages}] Skipping "{desc_title}" ({e})')
                    skipped += 1

        return {
            "total": total_pages,
            "retrieved": retrieved,
            "skipped": skipped,
            "path": root_path or str(self.storage.storage_dir),
        }

    def edit_page(
        self,
        page_id: str,
        title: str | None = None,
        content: str | None = None,
        content_file: Path | None = None,
        version_message: str = "Updated via CLI",
        update_local: bool = True,
        force: bool = False,
        body_format: str = "storage",
    ) -> dict[str, Any]:
        """
        Edit page

        Args:
            page_id: Page ID
            title: New title (optional)
            content: New content (optional). Must match ``body_format``:
                ``"storage"`` expects HTML storage markup,
                ``"atlas_doc_format"`` expects an ADF JSON string.
            content_file: Path to file with content (optional)
            version_message: Change message
            update_local: Update local copy after edit
            force: Bypass content reduction safety check
            body_format: Representation of ``content`` and the format used
                for the reduction safety check fetch. Keep this in sync with
                the shape of ``content`` to avoid cross-format comparisons.

        Returns:
            Dict with page_id, title, version

        Raises:
            ValueError: Invalid parameters
            ContentReductionError: Content reduced >50% without force
            VersionConflictError: Page modified remotely
            NotFoundError: Page not found
        """
        # Validate
        if content and content_file:
            raise ValueError("Cannot specify both content and content_file")

        # Load from file
        if content_file:
            with open(content_file, encoding="utf-8") as f:
                content = f.read()

        # Content reduction safety check -- must fetch in the same format as
        # the new content to avoid comparing HTML byte-length against ADF JSON
        # byte-length (or vice versa), which would produce meaningless ratios.
        if content and not force:
            _check_content_reduction(
                self.client, page_id, content, body_format=body_format
            )

        # Update via API
        logger.info(f"Updating page {page_id}...")
        updated_page = self.client.update_page_auto(
            page_id=page_id,
            title=title,
            body_value=content,
            version_message=version_message,
            body_format=body_format,
        )

        new_version = updated_page["version"]["number"]
        logger.info(f"Updated to version {new_version}")

        # Update local cache
        if update_local:
            # Confluence v2 PUT often answers with `"body": {}`; backfill the
            # sent content so save_page can still write .adf.json / .md.
            if content and isinstance(updated_page, dict):
                body_dict = updated_page.setdefault("body", {})
                if isinstance(body_dict, dict):
                    body_entry = body_dict.setdefault(
                        body_format, {"representation": body_format, "value": content}
                    )
                    if isinstance(body_entry, dict):
                        body_entry["value"] = content
            self.save_page(updated_page)

        return {
            "page_id": page_id,
            "title": updated_page["title"],
            "version": new_version,
        }

    def sync_page(self, page_id: str) -> dict[str, Any]:
        """
        Sync local page with remote

        Args:
            page_id: Page ID

        Returns:
            Dict with page_id, title, version, was_updated

        Raises:
            NotFoundError: Page not found
        """
        # Check local version
        local_version = None
        if self.storage.page_exists(page_id):
            metadata = self.storage.load_page(page_id)
            local_version = metadata.get("version", {}).get("number", 0)

        # Fetch latest (ADF format for consistent storage)
        logger.info(f"Syncing page {page_id}...")
        page = self.client.get_page(page_id, body_format="atlas_doc_format")
        remote_version = page["version"]["number"]

        # Save
        self.save_page(page)

        was_updated = local_version is None or remote_version > local_version

        return {
            "page_id": page_id,
            "title": page["title"],
            "version": remote_version,
            "was_updated": was_updated,
        }

    def list_local_pages(self) -> list[dict[str, Any]]:
        """
        List locally stored pages

        Returns:
            List of page metadata dicts
        """
        return self.storage.list_pages()

    def show_page_info(self, page_id: str) -> dict[str, Any] | None:
        """
        Get page info

        Args:
            page_id: Page ID

        Returns:
            Page metadata dict or None if not found
        """
        if not self.storage.page_exists(page_id):
            return None

        metadata = self.storage.load_page(page_id)
        content = self.storage.load_content(page_id)

        return {
            **metadata,
            "content_length": len(content) if content else 0,
            "folder_path": str(self.storage._get_page_folder(page_id)),
        }

    def delete_page(self, page_id: str, local_only: bool = False) -> dict[str, Any]:
        """
        Delete page from Confluence and/or local storage

        Args:
            page_id: Page ID
            local_only: Only delete from local storage, not Confluence

        Returns:
            Dict with deletion status

        Raises:
            NotFoundError: Page not found
            ConfluenceAPIError: API error
        """
        result = {
            "page_id": page_id,
            "deleted_from_confluence": False,
            "deleted_from_local": False,
        }

        # Delete from Confluence
        if not local_only:
            try:
                self.client.delete_page(page_id)
                result["deleted_from_confluence"] = True
                logger.info(f"Deleted page {page_id} from Confluence")
            except Exception as e:
                logger.error(f"Failed to delete from Confluence: {e}")
                raise

        # Delete from local storage
        if self.storage.delete_page(page_id):
            result["deleted_from_local"] = True
            logger.info(f"Deleted page {page_id} from local storage")

        return result

    def delete_local_page(self, page_id: str) -> bool:
        """
        Delete page from local storage only

        Args:
            page_id: Page ID

        Returns:
            True if deleted, False if not found
        """
        if self.storage.delete_page(page_id):
            logger.info(f"Deleted page {page_id} from local storage")
            return True
        return False

    def get_storage_info(self) -> dict[str, Any]:
        """
        Get storage statistics

        Returns:
            Storage info dict
        """
        return self.storage.get_stats()

    def create_page_from_markdown(
        self,
        markdown_file: str,
        space_key: str,
        title: str | None = None,
        parent_id: str | None = None,
    ) -> dict[str, Any]:
        """
        Create a new Confluence page from a markdown file

        Args:
            markdown_file: Path to markdown file
            space_key: Space key (e.g., "DEV")
            title: Page title (defaults to filename without extension)
            parent_id: Optional parent page ID

        Returns:
            Dict with page_id, title, url, and local storage path

        Raises:
            FileNotFoundError: Markdown file not found
            ConfluenceAPIError: API error
        """
        file_path = Path(markdown_file)

        if not file_path.exists():
            raise FileNotFoundError(f"Markdown file not found: {markdown_file}")

        # Use filename as title if not provided
        if title is None:
            title = file_path.stem

        logger.info(f"Creating page '{title}' from {markdown_file}")

        # Read and convert markdown to ADF
        with open(file_path, encoding="utf-8") as f:
            markdown_content = f.read()

        adf_doc = markdown_to_adf(markdown_content)
        adf_value = json.dumps(adf_doc, ensure_ascii=False)

        # Create the page with exponential backoff retry on API errors.
        # Client-level _request_with_retry only covers 429 rate limits;
        # this outer retry also catches transient 5xx, so we keep both.
        created_page = self._retry_on_api_error(
            lambda: self.client.create_page(
                space_key=space_key,
                title=title,
                body_value=adf_value,
                body_representation="atlas_doc_format",
                parent_id=parent_id,
            )
        )

        page_id = created_page["id"]
        logger.info(f"✓ Created page {page_id}: {title}")

        # Retrieve and store locally (symlink to source markdown)
        logger.info(f"Retrieving page {page_id} to local storage...")
        retrieve_result = self.retrieve_page(
            page_id, force=True, source_markdown_file=file_path
        )

        return {
            "page_id": page_id,
            "title": created_page["title"],
            "url": f"https://{self.client.domain}/wiki/spaces/{space_key}/pages/{page_id}",
            "local_path": retrieve_result["path"],
            "markdown_source": str(file_path),
        }

    def check_content_reduction(
        self,
        page_id: str,
        new_content: str,
        body_format: str = "atlas_doc_format",
    ) -> None:
        """Public facade around the content-reduction safety check.

        Raises ContentReductionError if updating with `new_content` would
        drop more than 50% of the current body length. Silent (only logs
        a warning) on smaller reductions. Use before update_page when the
        caller has not wrapped its own update via `edit_page` -- which
        runs the same check internally.
        """
        _check_content_reduction(self.client, page_id, new_content, body_format)

    def retry_api_call(
        self,
        api_fn: Callable[[], _RetryResultT],
        max_attempts: int = 3,
    ) -> _RetryResultT:
        """Public alias for _retry_on_api_error.

        CLI code and other external callers should use this instead of
        the private form. The private `_retry_on_api_error` remains to
        avoid churn in existing internal call sites.
        """
        return self._retry_on_api_error(api_fn, max_attempts=max_attempts)

    @staticmethod
    def _retry_on_api_error(
        api_fn: Callable[[], _RetryResultT],
        max_attempts: int = 3,
    ) -> _RetryResultT:
        """Execute `api_fn` with exponential backoff on transient errors.

        Transient = network failures (`status_code is None`) or HTTP 5xx.
        Any other ConfluenceAPIError (including 4xx and 429) raises
        immediately.
        """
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
        # Unreachable: every loop iteration either returns or raises.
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
        """
        Search Confluence pages and format results.

        Args:
            query: Search text
            limit: Results per page (1-50)
            space: Space key filter (optional)
            cursor: Pagination cursor (optional)
            output_format: "table" or "json"
            retrieve_count: Auto-retrieve top N results (optional)

        Returns:
            Formatted output string
        """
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
        """Auto-retrieve top N search results"""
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

    # =================================================================
    # Page management operations
    # =================================================================

    def move_page(self, page_id: str, new_parent_id: str) -> dict[str, Any]:
        """Move page to a new parent.

        Args:
            page_id: Page to move
            new_parent_id: New parent page ID

        Returns:
            Dict with page_id, title, new_parent_id
        """
        logger.info(f"Moving page {page_id} to parent {new_parent_id}...")
        result = self.client.update_page_auto(
            page_id=page_id,
            parent_id=new_parent_id,
        )

        # Update local storage index
        self.storage.consolidate_if_needed(
            page_id, new_parent_id, result.get("title", "")
        )

        return {
            "page_id": page_id,
            "title": result.get("title", ""),
            "new_parent_id": new_parent_id,
        }

    def rename_page(self, page_id: str, new_title: str) -> dict[str, Any]:
        """Rename page (change title, preserve content).

        Args:
            page_id: Page to rename
            new_title: New page title

        Returns:
            Dict with page_id, old_title, new_title, version
        """
        current = self.client.get_page(page_id, include_body=False)
        old_title = current.get("title", "")

        logger.info(f"Renaming page {page_id}: '{old_title}' -> '{new_title}'")
        result = self.client.update_page_auto(
            page_id=page_id,
            title=new_title,
            version_message=f"Rename: {old_title} -> {new_title}",
        )

        if self.storage.page_exists(page_id):
            self.save_page(result)

        return {
            "page_id": page_id,
            "old_title": old_title,
            "new_title": new_title,
            "version": result.get("version", {}).get("number"),
        }

    def diff_page(self, page_id: str) -> str:
        """Compare local cached version with remote.

        Both sides are converted from ADF via adf_to_markdown() to ensure
        identical conversion pipelines. Falls back to stored markdown for
        pages without a local .adf.json (backward compat).

        Args:
            page_id: Page to diff

        Returns:
            Unified diff string (empty if identical or no local copy)
        """
        # Local side: prefer ADF -> markdown for consistent comparison
        local_adf = self.storage.load_adf(page_id)
        if local_adf is not None:
            local_md = adf_to_markdown(local_adf)
        else:
            # Fallback to stored markdown (pre-existing pages without .adf.json)
            local_md = self.storage.load_content(page_id, format="markdown")
            if local_md is None:
                return "(no local copy found)"

        # Remote side: fetch ADF and convert to markdown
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
                # Preserve the "identical conversion pipelines" invariant --
                # comparing markdown against raw ADF JSON would emit a
                # meaningless diff. Surface the parse error instead.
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
        """Upload all .md files from a folder as child pages.

        Args:
            parent_id: Parent page ID
            folder_path: Path to folder containing .md/.html files
            prefix: Title prefix for uniqueness (e.g. "PROJ-789")
            create_parent: Create parent page from folder name
            force: Skip conflict prompts, use local version

        Returns:
            Dict with created, updated, skipped, failed counts and details
        """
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

        # Create parent page from folder name if requested
        if create_parent:
            folder_title = _format_folder_name(folder.name)
            if prefix:
                folder_title = f"{prefix} - {folder_title}"

            # Check if parent already exists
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
                # Create index page with children macro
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

        # Resolve the target space ONCE before the loop. Every child page
        # shares the same parent and therefore the same space, so the
        # previous per-file `get_page(parent_id)` (N+1) is pure waste.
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

                # Create child page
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
    """Format folder name for wiki page title.

    "02-requirements" -> "02 - Requirements"
    "high-level-design" -> "High Level Design"
    """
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
    """Format filename stem to page title.

    "01_REQUIREMENT_DRAFT" -> "01 - Requirement Draft"
    "design-doc" -> "Design Doc"
    """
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
    """Check if update would significantly reduce content.

    Raises ContentReductionError if >50% reduction.
    Logs warning if >20% reduction.

    Args:
        client: Confluence API client
        page_id: Page to check
        new_content: New body content (ADF JSON or storage HTML)
        body_format: Format of new_content -- must match the fetch format
                     to ensure like-for-like comparison
    """
    try:
        current = client.get_page(page_id, include_body=True, body_format=body_format)
    except NotFoundError:
        return  # New page, no reduction check needed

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
    """Format search results as table"""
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
    """Format search results as JSON"""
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
