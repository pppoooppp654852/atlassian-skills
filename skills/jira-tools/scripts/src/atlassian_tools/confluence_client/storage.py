import json
import logging
import re
import shutil
from pathlib import Path, PurePosixPath
from typing import Any

from ..shared.base_storage import BasePlatformStorage, advance_cache
from . import svg_files as svg
from .converter_adf import adf_to_markdown

logger = logging.getLogger(__name__)


class PageStorage(BasePlatformStorage):
    entity_label = "page"
    entity_id_metadata_key = "id"
    title_metadata_key = "title"

    def __init__(self, storage_dir: str = "./storage/confluence/pages"):
        super().__init__(storage_dir)

    def list_pages(self) -> list[dict[str, Any]]:
        return sorted(self._all_metadata(), key=lambda m: m.get("title", ""))

    def _sanitize_folder_name(self, title: str) -> str:
        clean = self._strip_invalid_fs_chars(title)
        clean = clean.strip(". _")
        if len(clean) > 200:
            clean = clean[:200]
        return clean or "untitled"

    def _normalize_filename(self, title: str) -> str:
        normalized = title.lower()
        normalized = re.sub(r"[\s_]+", "-", normalized)
        normalized = re.sub(r'[<>:"/\\|?*\[\]]', "", normalized)
        normalized = re.sub(r"[^\w\-]", "", normalized)
        normalized = normalized.strip("-")
        normalized = re.sub(r"-+", "-", normalized)
        if len(normalized) > 200:
            normalized = normalized[:200].rstrip("-")
        return normalized or "untitled"

    def _rename_page_folder(self, page_id: str, new_folder_name: str) -> Path:
        current_path = self._index[page_id]["path"]
        new_path = str(PurePosixPath(current_path).with_name(new_folder_name))
        logger.info(f"Renaming page folder: '{current_path}' -> '{new_path}'")
        shutil.move(str(self.storage_dir / current_path), str(self.storage_dir / new_path))
        self._index[page_id]["path"] = new_path
        self._update_descendant_paths(page_id, current_path, new_path)
        self._save_index(self._index)
        return self.storage_dir / new_path

    def consolidate_if_needed(self, page_id: str, parent_id: str | None, title: str) -> None:
        if not parent_id or parent_id not in self._index:
            return
        self._consolidate_location(page_id, parent_id, self._sanitize_folder_name(title))
        children = self._index[parent_id].setdefault("children", [])
        if page_id not in children:
            children.append(page_id)
        self._save_index(self._index)

    def _get_or_create_folder(
        self,
        page_id: str,
        title: str,
        parent_id: str | None = None,
        hierarchical: bool = False,
    ) -> Path:
        folder_name = self._sanitize_folder_name(title)

        existing_folder = self._entity_folder(page_id)
        if existing_folder:
            if existing_folder.name != folder_name:
                existing_folder = self._rename_page_folder(page_id, folder_name)

            if hierarchical and parent_id and parent_id in self._index:
                moved_folder = self._consolidate_location(
                    page_id, parent_id, folder_name
                )
                if moved_folder:
                    self._save_index(self._index)
                    return moved_folder
            return existing_folder

        if hierarchical and parent_id and parent_id in self._index:
            parent_path = self._index[parent_id]["path"]
            relative_path = f"{parent_path}/{folder_name}"
            folder = self.storage_dir / relative_path
        else:
            relative_path = folder_name
            folder = self.storage_dir / folder_name

        folder.mkdir(parents=True, exist_ok=True)

        self._index[page_id] = {
            "path": relative_path,
            "title": title,
            "parentId": parent_id,
            "children": [],
            "cache": advance_cache(None, "write_started"),
        }

        if parent_id and parent_id in self._index:
            parent_entry = self._index[parent_id]
            if page_id not in parent_entry["children"]:
                parent_entry["children"].append(page_id)

        self._save_index(self._index)
        return folder

    def save_page(
        self,
        page_data: dict[str, Any],
        hierarchical: bool = False,
        children_info: list[dict[str, str]] | None = None,
        source_markdown_file: Path | None = None,
        svg_files: dict[str, tuple[str, bytes]] | None = None,
    ) -> Path:
        page_id = page_data.get("id")
        title = page_data.get("title", "Untitled")
        parent_id = page_data.get("parentId")

        if not page_id:
            raise ValueError("Page data missing 'id' field")

        previous = self.load_metadata(page_id) or {}

        folder = self._get_or_create_folder(page_id, title, parent_id, hierarchical)
        self._advance_cache(page_id, "write_started")

        filename_base = self._normalize_filename(title)

        body = page_data.get("body", {})
        html_content = body.get("storage", {}).get("value", "")
        adf_content = body.get("atlas_doc_format", {}).get("value", "")

        links = page_data.get("_links", {})
        base_url = links.get("base", "")
        webui = links.get("webui", "")
        wiki_url = f"{base_url}{webui}" if base_url and webui else None

        parent_title = None
        if parent_id and parent_id in self._index:
            parent_title = self._index[parent_id].get("title")

        metadata = {
            "id": page_id,
            "title": title,
            "status": page_data.get("status", ""),
            "version": page_data.get("version", {}),
            "spaceId": page_data.get("spaceId", ""),
            "parentId": parent_id,
            "parentTitle": parent_title,
            "children": children_info or [],
            "wiki_url": wiki_url,
            "formats": [],
        }
        metadata["svg_files"] = (
            self._save_svg_files(folder, svg_files or {}, previous.get("svg_files") or {})
            if adf_content
            else previous.get("svg_files") or {}
        )

        self._write_json(folder / "metadata.json", metadata)

        if adf_content:
            self._write_text(folder / f"{filename_base}.adf.json", adf_content)
            metadata["formats"].append("adf")
            metadata["format"] = "adf"

        html_file = folder / f"{filename_base}.html"
        if html_content:
            self._write_text(html_file, html_content)
            metadata["formats"].append("html")
        elif adf_content and html_file.exists():
            try:
                html_file.unlink()
                logger.info(f"Pruned stale HTML (ADF-only sync): {html_file}")
            except OSError as e:
                logger.warning(f"Could not prune stale HTML {html_file}: {e}")

        md_file = folder / f"{filename_base}.md"
        if source_markdown_file and source_markdown_file.exists():
            source_abs = source_markdown_file.resolve()
            if md_file.exists() or md_file.is_symlink():
                md_file.unlink()
            md_file.symlink_to(source_abs)
            metadata["formats"].append("markdown")
            metadata["source_markdown"] = str(source_abs)
            logger.info(f"Created symlink to source: {source_abs}")
        elif adf_content:
            if md_file.is_symlink():
                try:
                    md_file.unlink()
                    logger.info(f"Replaced stale symlink with real file: {md_file}")
                except OSError as e:
                    logger.warning(f"Could not remove stale symlink {md_file}: {e}")
            try:
                adf_dict = (
                    json.loads(adf_content)
                    if isinstance(adf_content, str)
                    else adf_content
                )
                md_content = svg.localize(
                    adf_to_markdown(adf_dict), self._svg_refs(metadata)
                )
                self._write_text(md_file, md_content)
                metadata["formats"].append("markdown")
            except Exception as e:
                logger.error(f"ADF to Markdown conversion failed: {e}")

        self._write_json(folder / "metadata.json", metadata)
        self._advance_cache(page_id, "write_finished")

        logger.info(f"Saved page '{title}' to {folder}")
        return folder

    def _save_svg_files(
        self,
        folder: Path,
        files: dict[str, tuple[str, bytes]],
        previous: dict[str, dict[str, str]],
    ) -> dict[str, dict[str, str]]:
        records: dict[str, dict[str, str]] = {}
        for file_id, (title, data) in files.items():
            name = Path(self._strip_invalid_fs_chars(title)).name or f"{file_id}.svg"
            rel = f"{svg.SVG_DIR}/{name}"
            path = folder / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            records[file_id] = {"path": rel, "sha256": svg.sha256(data)}
        kept = {r["path"] for r in records.values()}
        for rec in previous.values():
            stale = folder / rec.get("path", "")
            if rec.get("path") and rec["path"] not in kept and stale.is_file():
                stale.unlink()
        return records

    @staticmethod
    def _svg_refs(metadata: dict[str, Any] | None) -> dict[str, str]:
        return {fid: r["path"] for fid, r in ((metadata or {}).get("svg_files") or {}).items()}

    def svg_records(self, page_id: str) -> dict[str, dict[str, str]]:
        return (self.load_metadata(page_id) or {}).get("svg_files") or {}

    def markdown_for(self, page_id: str, adf: dict[str, Any]) -> str:
        return svg.localize(adf_to_markdown(adf), self._svg_refs(self.load_metadata(page_id)))

    def record_svg_upload(self, page_id: str, old_id: str, new_id: str, data: bytes) -> None:
        folder = self._entity_folder(page_id)
        metadata = self.load_metadata(page_id)
        if not folder or not metadata or old_id not in (metadata.get("svg_files") or {}):
            return
        records = metadata["svg_files"]
        rec = {"path": records[old_id]["path"], "sha256": svg.sha256(data)}
        records[old_id] = rec
        if new_id:
            records[new_id] = dict(rec)
        self._write_json(folder / "metadata.json", metadata)

    def load_content(self, page_id: str, format: str = "markdown") -> str | None:
        folder = self._entity_folder(page_id)
        if not folder:
            return None

        metadata = self.load_metadata(page_id)
        if not metadata:
            return None

        title = metadata.get("title", "untitled")
        filename_base = self._normalize_filename(title)

        extension_map = {
            "html": ".html",
            "markdown": ".md",
            "adf": ".adf.json",
        }

        extension = extension_map.get(format)
        if not extension:
            raise ValueError(f"Invalid format: {format}")

        content_file = folder / f"{filename_base}{extension}"
        if content_file.exists():
            return self._read_text(content_file)

        return None

    def load_adf(self, page_id: str) -> dict[str, Any] | None:
        raw = self.load_content(page_id, format="adf")
        if raw is None:
            return None
        try:
            return json.loads(raw) if isinstance(raw, str) else raw
        except (json.JSONDecodeError, ValueError):
            logger.warning(f"Failed to parse ADF for page {page_id}")
            return None

    def clear_page_cache(self, page_id: str) -> bool:
        page_dir = self._entity_folder(page_id)
        if not page_dir or not page_dir.exists():
            return False

        self._advance_cache(page_id, "write_started")
        for ext in ("*.adf.json", "*.html", "*.md"):
            for f in page_dir.glob(ext):
                f.unlink()

        for rec in ((self.load_metadata(page_id) or {}).get("svg_files") or {}).values():
            svg_file = page_dir / rec.get("path", "")
            if rec.get("path") and svg_file.is_file():
                svg_file.unlink()

        meta_file = page_dir / "metadata.json"
        if meta_file.exists():
            meta_file.unlink()

        logger.debug(f"Cleared cache for page {page_id} at {page_dir}")
        return True

