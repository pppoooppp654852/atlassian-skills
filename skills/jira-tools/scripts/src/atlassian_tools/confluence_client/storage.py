"""
Local storage manager for Confluence pages

Simple file-based storage. Each page in its own folder.
"""

import json
import logging
import re
import shutil
from pathlib import Path
from typing import Any

from ..shared.base_storage import BasePlatformStorage
from . import svg_files as svg
from .converter_adf import adf_to_markdown

logger = logging.getLogger(__name__)


class PageStorage(BasePlatformStorage):
    """Manages local file storage of Confluence pages"""

    entity_label = "page"
    entity_id_metadata_key = "id"
    title_metadata_key = "title"

    def __init__(self, storage_dir: str = "./storage/confluence/pages"):
        """
        Initialize storage

        Args:
            storage_dir: Root storage directory (default: ./storage/confluence/pages)
        """
        super().__init__(storage_dir)

    def _sanitize_folder_name(self, title: str) -> str:
        """
        Make title safe for folder name

        Args:
            title: Page title

        Returns:
            Safe folder name
        """
        # Remove invalid characters
        clean = self._strip_invalid_fs_chars(title)
        # Remove leading/trailing spaces and dots
        clean = clean.strip(". _")
        # Limit length
        if len(clean) > 200:
            clean = clean[:200]
        # Ensure not empty
        return clean or "untitled"

    def _normalize_filename(self, title: str) -> str:
        """
        Normalize title for filename (lowercase, spaces to dashes)

        Args:
            title: Page title

        Returns:
            Normalized filename base (e.g., "my-wiki-page")
        """
        # Convert to lowercase
        normalized = title.lower()
        # Replace spaces and underscores with dashes
        normalized = re.sub(r"[\s_]+", "-", normalized)
        # Remove invalid filename characters
        normalized = re.sub(r'[<>:"/\\|?*\[\]]', "", normalized)
        # Remove special characters except dashes
        normalized = re.sub(r"[^\w\-]", "", normalized)
        # Remove leading/trailing dashes
        normalized = normalized.strip("-")
        # Collapse multiple dashes
        normalized = re.sub(r"-+", "-", normalized)
        # Limit length
        if len(normalized) > 200:
            normalized = normalized[:200].rstrip("-")
        # Ensure not empty
        return normalized or "untitled"

    def _get_page_folder(self, page_id: str) -> Path | None:
        """
        Get folder path for page (O(1) lookup via index)

        Args:
            page_id: Page ID

        Returns:
            Path to folder or None if not found
        """
        entry = self._index.get(page_id)
        if not entry:
            return None

        # Handle both old (string) and new (dict) formats
        folder_path_str = entry["path"] if isinstance(entry, dict) else entry
        folder_path = self.storage_dir / folder_path_str
        return folder_path if folder_path.exists() else None

    def _rename_page_folder(self, page_id: str, new_folder_name: str) -> Path | None:
        """
        Rename page folder when title changes.

        Args:
            page_id: Page ID
            new_folder_name: New sanitized folder name

        Returns:
            New folder path if renamed, None if page doesn't exist
        """
        if page_id not in self._index:
            return None

        entry = self._index[page_id]
        current_path = entry["path"] if isinstance(entry, dict) else entry
        current_folder = self.storage_dir / current_path

        if not current_folder.exists():
            return None

        # Calculate new path (preserve parent directory structure)
        parent_dir = current_folder.parent
        if parent_dir == self.storage_dir:
            new_path = new_folder_name
        else:
            # Preserve relative parent path
            relative_parent = parent_dir.relative_to(self.storage_dir)
            new_path = f"{relative_parent}/{new_folder_name}"

        new_folder = self.storage_dir / new_path

        # Skip if already correct
        if current_folder == new_folder:
            return None

        # Rename the folder
        logger.info(f"Renaming page folder: '{current_path}' -> '{new_path}'")
        shutil.move(str(current_folder), str(new_folder))

        # Update index
        old_path_prefix = current_path
        self._index[page_id]["path"] = new_path

        # Update descendant paths
        self._update_descendant_paths(page_id, old_path_prefix, new_path)

        self._save_index(self._index)
        return new_folder

    def _consolidate_page_location(
        self, page_id: str, parent_id: str | None, folder_name: str
    ) -> Path | None:
        """
        Move existing page folder to correct hierarchical location if needed.

        Args:
            page_id: Page ID
            parent_id: Expected parent page ID
            folder_name: Folder name for this page

        Returns:
            New folder path if moved, None if no move needed or page doesn't exist
        """
        if page_id not in self._index:
            return None

        entry = self._index[page_id]
        current_path = entry["path"] if isinstance(entry, dict) else entry

        # Calculate expected path
        if parent_id and parent_id in self._index:
            parent_path = self._index[parent_id]["path"]
            expected_path = f"{parent_path}/{folder_name}"
        else:
            expected_path = folder_name

        # Check if move is needed
        if current_path == expected_path:
            return None

        current_folder = self.storage_dir / current_path
        expected_folder = self.storage_dir / expected_path

        if not current_folder.exists():
            return None

        # Move the folder
        logger.info(
            f"Consolidating page {page_id}: '{current_path}' -> '{expected_path}'"
        )
        expected_folder.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(current_folder), str(expected_folder))

        # Update index for this page
        old_path_prefix = current_path
        self._index[page_id]["path"] = expected_path

        # Recursively update all descendant paths
        self._update_descendant_paths(page_id, old_path_prefix, expected_path)

        return expected_folder

    def _update_descendant_paths(self, page_id: str, old_prefix: str, new_prefix: str):
        """
        Recursively update paths for all descendants after a parent move.

        Args:
            page_id: Page ID whose children to update
            old_prefix: Old path prefix to replace
            new_prefix: New path prefix
        """
        entry = self._index.get(page_id)
        if not entry or not isinstance(entry, dict):
            return

        children = entry.get("children", [])
        for child_id in children:
            if child_id not in self._index:
                continue

            child_entry = self._index[child_id]
            if not isinstance(child_entry, dict):
                continue

            child_path = child_entry["path"]
            if child_path.startswith(old_prefix + "/"):
                new_child_path = new_prefix + child_path[len(old_prefix) :]
                self._index[child_id]["path"] = new_child_path
                logger.debug(
                    f"Updated descendant {child_id}: '{child_path}' -> '{new_child_path}'"
                )

            # Recurse into grandchildren
            self._update_descendant_paths(child_id, old_prefix, new_prefix)

    def consolidate_if_needed(
        self, page_id: str, parent_id: str | None, title: str
    ) -> bool:
        """
        Check and consolidate page location if needed (public API for commands).

        Also ensures the page is in parent's children array even if no move needed.

        Args:
            page_id: Page ID
            parent_id: Expected parent page ID
            title: Page title (for folder name)

        Returns:
            True if page was moved, False otherwise
        """
        if not parent_id or parent_id not in self._index:
            return False

        folder_name = self._sanitize_folder_name(title)
        moved = self._consolidate_page_location(page_id, parent_id, folder_name)

        # Always ensure parent's children array is updated
        parent_entry = self._index.get(parent_id)
        if (
            parent_entry
            and isinstance(parent_entry, dict)
            and page_id not in parent_entry.get("children", [])
        ):
            parent_entry.setdefault("children", []).append(page_id)
            self._save_index(self._index)

        if moved:
            self._save_index(self._index)
            return True

        return False

    def _get_or_create_folder(
        self,
        page_id: str,
        title: str,
        parent_id: str | None = None,
        hierarchical: bool = False,
    ) -> Path:
        """
        Get existing folder or create new one.

        Args:
            page_id: Page ID
            title: Page title
            parent_id: Parent page ID (for hierarchical storage)
            hierarchical: If True, nest under parent folder

        Returns:
            Path to folder
        """
        folder_name = self._sanitize_folder_name(title)

        # Check if exists and possibly needs consolidation or rename
        existing_folder = self._get_page_folder(page_id)
        if existing_folder:
            # Check if title changed (folder name mismatch)
            if existing_folder.name != folder_name:
                renamed_folder = self._rename_page_folder(page_id, folder_name)
                if renamed_folder:
                    existing_folder = renamed_folder

            # If hierarchical mode, check if we need to move to correct location
            if hierarchical and parent_id and parent_id in self._index:
                moved_folder = self._consolidate_page_location(
                    page_id, parent_id, folder_name
                )
                if moved_folder:
                    self._save_index(self._index)
                    return moved_folder
            return existing_folder

        # Determine base path (root or under parent)
        if hierarchical and parent_id and parent_id in self._index:
            parent_path = self._index[parent_id]["path"]
            relative_path = f"{parent_path}/{folder_name}"
            folder = self.storage_dir / relative_path
        else:
            relative_path = folder_name
            folder = self.storage_dir / folder_name

        folder.mkdir(parents=True, exist_ok=True)

        # Update index with hierarchical entry
        self._index[page_id] = {
            "path": relative_path,
            "title": title,
            "parentId": parent_id,
            "children": [],
        }

        # Update parent's children array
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
        """
        Save page in multiple formats

        Args:
            page_data: Page dict from API
            hierarchical: If True, store in nested folder under parent
            children_info: List of child page info [{id, title}, ...] for metadata
            source_markdown_file: Original markdown file path. If provided, creates
                                  a symlink instead of converting HTML to markdown.
            svg_files: ``{file_id: (title, bytes)}`` of the SVG images the page
                       shows; written under ``attachments/`` and referenced
                       from the Markdown (see ``svg_files.py``).

        Returns:
            Path to saved folder

        Saves:
            - metadata.json: Page metadata
            - {normalized-title}.adf.json: ADF (primary source of truth)
            - {normalized-title}.md: Markdown (symlink to source or converted from ADF)
            - {normalized-title}.html: HTML (only when API response carries
              ``body.storage``; pruned on ADF-only sync to avoid staleness)
        """
        page_id = page_data.get("id")
        title = page_data.get("title", "Untitled")
        parent_id = page_data.get("parentId")

        if not page_id:
            raise ValueError("Page data missing 'id' field")

        previous = self.load_page(page_id) or {}

        # Get or create folder
        folder = self._get_or_create_folder(page_id, title, parent_id, hierarchical)

        # Get normalized filename base
        filename_base = self._normalize_filename(title)

        # Extract body content (ADF preferred, HTML fallback)
        body = page_data.get("body", {})
        html_content = body.get("storage", {}).get("value", "")
        adf_content = body.get("atlas_doc_format", {}).get("value", "")

        # Extract wiki URL from _links
        links = page_data.get("_links", {})
        base_url = links.get("base", "")
        webui = links.get("webui", "")
        wiki_url = f"{base_url}{webui}" if base_url and webui else None

        # Get parent title from index if available
        parent_title = None
        if parent_id and parent_id in self._index:
            parent_entry = self._index[parent_id]
            parent_title = (
                parent_entry.get("title") if isinstance(parent_entry, dict) else None
            )

        # Save metadata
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
        # A body-less save (e.g. a rename) keeps the SVG files it can't see.
        metadata["svg_files"] = (
            self._save_svg_files(folder, svg_files or {}, previous.get("svg_files") or {})
            if adf_content
            else previous.get("svg_files") or {}
        )

        self._write_json(folder / "metadata.json", metadata)

        # Save ADF (preferred format)
        if adf_content:
            self._write_text(folder / f"{filename_base}.adf.json", adf_content)
            metadata["formats"].append("adf")
            metadata["format"] = "adf"

        # Save HTML (fallback / backward compat)
        # When ADF-only sync returns no storage body, prune any stale .html so
        # callers that still request format="html" don't read outdated content.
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

        # Handle markdown generation
        md_file = folder / f"{filename_base}.md"
        if source_markdown_file and source_markdown_file.exists():
            # Create symlink to original source file
            source_abs = source_markdown_file.resolve()
            if md_file.exists() or md_file.is_symlink():
                md_file.unlink()
            md_file.symlink_to(source_abs)
            metadata["formats"].append("markdown")
            metadata["source_markdown"] = str(source_abs)
            logger.info(f"Created symlink to source: {source_abs}")
        elif adf_content:
            # Convert ADF to Markdown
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

        # Update metadata with formats
        self._write_json(folder / "metadata.json", metadata)

        logger.info(f"Saved page '{title}' to {folder}")
        return folder

    def _save_svg_files(
        self,
        folder: Path,
        files: dict[str, tuple[str, bytes]],
        previous: dict[str, dict[str, str]],
    ) -> dict[str, dict[str, str]]:
        """Write each SVG to ``attachments/<title>``; drop ones no longer shown."""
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
        """``{file_id: {"path", "sha256"}}`` of the SVG files retrieve wrote."""
        return (self.load_page(page_id) or {}).get("svg_files") or {}

    def markdown_for(self, page_id: str, adf: dict[str, Any]) -> str:
        """*adf* as Markdown, its SVG images pointing at this page's files."""
        return svg.localize(adf_to_markdown(adf), self._svg_refs(self.load_page(page_id)))

    def record_svg_upload(self, page_id: str, old_id: str, new_id: str, data: bytes) -> None:
        """After an SVG went up as a new version: both ids name the same file,
        whose bytes are now the published ones."""
        folder = self._get_page_folder(page_id)
        metadata = self.load_page(page_id)
        if not folder or not metadata or old_id not in (metadata.get("svg_files") or {}):
            return
        records = metadata["svg_files"]
        rec = {"path": records[old_id]["path"], "sha256": svg.sha256(data)}
        records[old_id] = rec
        if new_id:
            records[new_id] = dict(rec)
        self._write_json(folder / "metadata.json", metadata)

    def load_page(self, page_id: str) -> dict[str, Any] | None:
        """
        Load page metadata

        Args:
            page_id: Page ID

        Returns:
            Metadata dict or None if not found
        """
        folder = self._get_page_folder(page_id)
        if not folder:
            return None

        metadata_file = folder / "metadata.json"
        if not metadata_file.exists():
            return None

        return self._read_json(metadata_file)

    def load_content(self, page_id: str, format: str = "markdown") -> str | None:
        """
        Load page content

        ADF is the source of truth; markdown is always regenerated from ADF on
        sync/retrieve. HTML is legacy and only written when the API response
        carries a ``body.storage`` payload, so callers that need a fresh view
        should prefer markdown (or ADF via ``load_adf``) over HTML.

        Args:
            page_id: Page ID
            format: Content format ('markdown' (default), 'adf', or 'html')

        Returns:
            Content string or None if not found
        """
        folder = self._get_page_folder(page_id)
        if not folder:
            return None

        # Get title from metadata to build normalized filename
        metadata = self.load_page(page_id)
        if not metadata:
            return None

        title = metadata.get("title", "untitled")
        filename_base = self._normalize_filename(title)

        # Map format to extension
        extension_map = {
            "html": ".html",
            "markdown": ".md",
            "adf": ".adf.json",
        }

        extension = extension_map.get(format)
        if not extension:
            raise ValueError(f"Invalid format: {format}")

        # Try normalized filename first
        content_file = folder / f"{filename_base}{extension}"
        if content_file.exists():
            return self._read_text(content_file)

        # Fallback to old "content.*" naming for backward compatibility
        old_filenames = {
            "html": "content.html",
            "markdown": "content.md",
            "adf": "content.adf.json",
        }
        old_filename = old_filenames.get(format)
        if old_filename:
            old_file = folder / old_filename
            if old_file.exists():
                return self._read_text(old_file)

        return None

    def load_adf(self, page_id: str) -> dict[str, Any] | None:
        """Load page ADF content as parsed dict.

        Args:
            page_id: Page ID

        Returns:
            Parsed ADF dict or None if not found/invalid
        """
        raw = self.load_content(page_id, format="adf")
        if raw is None:
            return None
        try:
            return json.loads(raw) if isinstance(raw, str) else raw
        except (json.JSONDecodeError, ValueError):
            logger.warning(f"Failed to parse ADF for page {page_id}")
            return None

    def page_exists(self, page_id: str) -> bool:
        """Check if page exists"""
        return self._get_page_folder(page_id) is not None

    def list_pages(self) -> list[dict[str, Any]]:
        """
        List all stored pages

        Returns:
            List of page metadata dicts
        """
        pages = []

        for page_id in self._index:
            metadata = self.load_page(page_id)
            if metadata:
                pages.append(metadata)

        return sorted(pages, key=lambda p: p.get("title", ""))

    def delete_page(self, page_id: str) -> bool:
        """
        Delete page from storage

        Args:
            page_id: Page ID

        Returns:
            True if deleted, False if not found
        """
        folder = self._get_page_folder(page_id)
        if not folder:
            return False

        # Delete all files (but not subdirectories - they have their own pages)
        for file in folder.iterdir():
            if file.is_file():
                file.unlink()

        # Only delete folder if empty (no child page subdirs)
        import contextlib

        with contextlib.suppress(OSError):
            folder.rmdir()

        # Update index
        if page_id in self._index:
            entry = self._index[page_id]
            # Remove from parent's children array
            if isinstance(entry, dict):
                parent_id = entry.get("parentId")
                if parent_id and parent_id in self._index:
                    parent_entry = self._index[parent_id]
                    if isinstance(parent_entry, dict) and page_id in parent_entry.get(
                        "children", []
                    ):
                        parent_entry["children"].remove(page_id)
            del self._index[page_id]
            self._save_index(self._index)

        logger.info(f"Deleted page {page_id}")
        return True

    def clear_page_cache(self, page_id: str) -> bool:
        """Remove cached content files for a page, keeping index entry.

        Forces a fresh fetch on next retrieve without losing the page's
        position in the index.

        Returns:
            True if cache was cleared, False if page not found.
        """
        page_dir = self._get_page_folder(page_id)
        if not page_dir or not page_dir.exists():
            return False

        for ext in ("*.adf.json", "*.html", "*.md"):
            for f in page_dir.glob(ext):
                f.unlink()

        for rec in ((self.load_page(page_id) or {}).get("svg_files") or {}).values():
            svg_file = page_dir / rec.get("path", "")
            if rec.get("path") and svg_file.is_file():
                svg_file.unlink()

        meta_file = page_dir / "metadata.json"
        if meta_file.exists():
            meta_file.unlink()

        logger.debug(f"Cleared cache for page {page_id} at {page_dir}")
        return True

    def get_stats(self) -> dict[str, Any]:
        """
        Get storage statistics

        Returns:
            Dict with storage info
        """
        pages = self.list_pages()
        total_size = sum(
            f.stat().st_size
            for folder in self.storage_dir.iterdir()
            if folder.is_dir()
            for f in folder.rglob("*")
            if f.is_file()
        )

        return {
            "storage_dir": str(self.storage_dir.absolute()),
            "total_pages": len(pages),
            "total_size_bytes": total_size,
            "total_size_mb": round(total_size / (1024 * 1024), 2),
        }

    # Simple I/O helpers are inherited from BasePlatformStorage.
