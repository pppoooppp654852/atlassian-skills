"""Shared base class for Confluence/Jira local storage.

Both `PageStorage` (Confluence) and `IssueStorage` (Jira) previously
owned parallel implementations of the same index/file/folder bookkeeping
(~700 duplicated lines combined). This base factors the identical or
near-identical pieces into one place and exposes hook methods for the
few entity-specific bits (which metadata field carries the id, title,
parent reference, etc.).

Design notes:

- The on-disk index format is unchanged. Subclasses pre-existing data
  continues to load without migration.
- Hooks are small, pure functions that take the raw metadata dict and
  return scalars. This keeps the inheritance surface narrow and testable.
- Subclasses still own domain-specific persistence (`save_page` /
  `save_issue`, `load_content`, consolidation logic) because the on-disk
  layout of body/attachments differs between the two platforms.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class BasePlatformStorage:
    """File-backed storage with a JSON index.

    Subclasses must override the hook methods below. They may also add
    additional fields to the index entry dict returned by
    `_build_index_entry` -- the base class never touches keys it does
    not know about.
    """

    # ---- Hooks subclasses must implement ---------------------------------

    entity_label: str = "entity"  # used only in logging
    entity_id_metadata_key: str = "id"  # "id" for pages, "key" for issues
    title_metadata_key: str = "title"  # "title" for pages, "summary" for issues

    def _build_index_entry(
        self, *, folder_path: str, metadata: dict[str, Any]
    ) -> dict[str, Any]:
        """Build one index entry dict from a metadata file.

        Subclasses override to add platform-specific fields (e.g.
        `parentKey` for Jira) while reusing the common `path`, `title`,
        `parentId`, `children` keys.
        """
        return {
            "path": folder_path,
            "title": metadata.get(self.title_metadata_key, folder_path),
            "parentId": metadata.get("parentId"),
            "children": [],
        }

    def _get_parent_reference(self, entry: dict[str, Any]) -> str | None:
        """Return the parent id/key used to wire up `children` arrays.

        Confluence uses `parentId`; Jira uses `parentKey`. Default picks
        whichever is populated so simple subclasses need not override.
        """
        return entry.get("parentKey") or entry.get("parentId")

    # ---- Construction ---------------------------------------------------

    def __init__(self, storage_dir: str) -> None:
        self.storage_dir = Path(storage_dir).resolve()
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.index_file = self.storage_dir / ".index.json"
        self._index: dict[str, Any] = self._load_index()

    # ---- Index persistence ---------------------------------------------

    def _load_index(self) -> dict[str, Any]:
        """Load id/key -> entry mapping, migrating legacy flat format."""
        if not self.index_file.exists():
            return {}

        try:
            with open(self.index_file, encoding="utf-8") as f:
                data = json.load(f)
                # Legacy flat format: {id: "folder_name"} instead of
                # {id: {path, title, ...}}.
                if data and isinstance(next(iter(data.values()), None), str):
                    return self._migrate_flat_index(data)
                return data
        except (json.JSONDecodeError, OSError):
            logger.warning("Index file corrupted, rebuilding...")
            return self._rebuild_index()

    def _save_index(self, index: dict[str, Any]) -> None:
        """Persist the index to disk."""
        with open(self.index_file, "w", encoding="utf-8") as f:
            json.dump(index, f, indent=2, ensure_ascii=False)

    def _migrate_flat_index(self, flat_index: dict[str, str]) -> dict[str, Any]:
        """Upgrade a {id: folder_name} mapping to the hierarchical format.

        Matches the pre-refactor behaviour precisely: the only value read
        from on-disk metadata during migration is the display title.
        Parent references are *always* left null so that a subsequent
        `_rebuild_index` (or the normal save_* path) is the single source
        of truth for parentage. Reading parent fields here would diverge
        from the legacy Confluence and Jira migrations and change the
        first-run on-disk index contents.
        """
        new_index: dict[str, Any] = {}
        for entity_id, folder_name in flat_index.items():
            metadata_file = self.storage_dir / folder_name / "metadata.json"
            title = folder_name
            if metadata_file.exists():
                try:
                    with open(metadata_file, encoding="utf-8") as f:
                        meta = json.load(f)
                        title = meta.get(self.title_metadata_key, folder_name)
                except (json.JSONDecodeError, OSError):
                    pass  # Ignore corrupt metadata during migration.
            # Build the entry with ONLY the title populated from metadata;
            # parent refs come from the empty-dict pathway so hooks emit
            # nulls even when subclasses add extra fields.
            new_index[entity_id] = self._build_index_entry(
                folder_path=folder_name,
                metadata={self.title_metadata_key: title},
            )
        self._save_index(new_index)
        logger.info(
            "Migrated %d %s entries to hierarchical index format",
            len(new_index),
            self.entity_label,
        )
        return new_index

    def _rebuild_index(self) -> dict[str, Any]:
        """Rebuild the index by scanning every folder recursively."""
        index: dict[str, Any] = {}

        def scan_folder(folder: Path, relative_path: str = "") -> None:
            for item in folder.iterdir():
                if not item.is_dir() or item.name.startswith("."):
                    continue

                item_relative = (
                    f"{relative_path}/{item.name}" if relative_path else item.name
                )
                metadata_file = item / "metadata.json"
                if metadata_file.exists():
                    try:
                        with open(metadata_file, encoding="utf-8") as f:
                            data = json.load(f)
                    except (json.JSONDecodeError, OSError):
                        data = None

                    if data is not None:
                        entity_id = data.get(self.entity_id_metadata_key)
                        if entity_id:
                            index[entity_id] = self._build_index_entry(
                                folder_path=item_relative, metadata=data
                            )
                scan_folder(item, item_relative)

        scan_folder(self.storage_dir)

        # Wire up `children` arrays from the parent refs populated by
        # `_build_index_entry`.
        for entity_id, entry in index.items():
            parent_ref = self._get_parent_reference(entry)
            if (
                parent_ref
                and parent_ref in index
                and entity_id not in index[parent_ref]["children"]
            ):
                index[parent_ref]["children"].append(entity_id)

        self._save_index(index)
        return index

    # ---- Folder-name helpers -------------------------------------------

    _INVALID_FS_CHARS = re.compile(r'[<>:"/\\|?*]')

    @classmethod
    def _strip_invalid_fs_chars(cls, name: str) -> str:
        """Replace path-unsafe characters with underscores."""
        return cls._INVALID_FS_CHARS.sub("_", name)

    # ---- Simple I/O helpers --------------------------------------------

    @staticmethod
    def _read_json(path: Path) -> dict[str, Any]:
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    @staticmethod
    def _write_json(path: Path, data: dict[str, Any]) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

    @staticmethod
    def _read_text(path: Path) -> str:
        with open(path, encoding="utf-8") as f:
            return f.read()

    @staticmethod
    def _write_text(path: Path, content: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
