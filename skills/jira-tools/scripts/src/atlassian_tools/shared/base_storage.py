from __future__ import annotations

import contextlib
import json
import logging
import re
import shutil
from pathlib import Path
from typing import Any, Literal

logger = logging.getLogger(__name__)

CacheStatus = Literal["writing", "cached"]
CacheEvent = Literal["write_started", "write_finished", "found_on_disk"]

_CACHE_TRANSITIONS: dict[tuple[CacheStatus | None, CacheEvent], CacheStatus] = {
    (None, "write_started"): "writing",
    ("writing", "write_started"): "writing",
    ("cached", "write_started"): "writing",
    ("writing", "write_finished"): "cached",
    (None, "found_on_disk"): "cached",
}


def advance_cache(status: CacheStatus | None, event: CacheEvent) -> CacheStatus:
    try:
        return _CACHE_TRANSITIONS[(status, event)]
    except KeyError:
        raise RuntimeError(f"Cache entry cannot go from {status} on {event}") from None


class BasePlatformStorage:
    entity_label: str = "entity"
    entity_id_metadata_key: str = "id"
    title_metadata_key: str = "title"

    def _build_index_entry(
        self, *, folder_path: str, metadata: dict[str, Any]
    ) -> dict[str, Any]:
        return {
            "path": folder_path,
            "title": metadata.get(self.title_metadata_key, folder_path),
            "parentId": metadata.get("parentId"),
            "children": [],
        }

    def _get_parent_reference(self, entry: dict[str, Any]) -> str | None:
        return entry.get("parentKey") or entry.get("parentId")


    def __init__(self, storage_dir: str) -> None:
        self.storage_dir = Path(storage_dir).resolve()
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.index_file = self.storage_dir / ".index.json"
        self._index: dict[str, Any] = self._load_index()


    def _load_index(self) -> dict[str, Any]:
        if not self.index_file.exists():
            return {}

        try:
            with open(self.index_file, encoding="utf-8") as f:
                data = json.load(f)
                if data and isinstance(next(iter(data.values()), None), str):
                    return self._migrate_flat_index(data)
                return self._adopt_entries_without_cache_status(data)
        except (json.JSONDecodeError, OSError):
            logger.warning("Index file corrupted, rebuilding...")
            return self._rebuild_index()

    def _adopt_entries_without_cache_status(self, index: dict[str, Any]) -> dict[str, Any]:
        adopted = [
            entity_id
            for entity_id, entry in index.items()
            if "cache" not in entry
            and (self.storage_dir / entry["path"] / "metadata.json").is_file()
        ]
        for entity_id in adopted:
            index[entity_id]["cache"] = advance_cache(None, "found_on_disk")
        if adopted:
            self._save_index(index)
        return index

    def _advance_cache(self, entity_id: str, event: CacheEvent) -> None:
        entry = self._index[entity_id]
        entry["cache"] = advance_cache(entry.get("cache"), event)
        self._save_index(self._index)

    def is_cached(self, entity_id: str) -> bool:
        entry = self._index.get(entity_id)
        return entry is not None and entry.get("cache") == "cached"

    def _entity_folder(self, entity_id: str) -> Path | None:
        entry = self._index.get(entity_id)
        if not entry:
            return None
        folder = self.storage_dir / entry["path"]
        return folder if folder.exists() else None

    def _consolidate_location(
        self, entity_id: str, parent_id: str | None, folder_name: str
    ) -> Path | None:
        if entity_id not in self._index:
            return None
        current_path = self._index[entity_id]["path"]
        if parent_id and parent_id in self._index:
            expected_path = f"{self._index[parent_id]['path']}/{folder_name}"
        else:
            expected_path = folder_name
        if current_path == expected_path:
            return None
        current_folder = self.storage_dir / current_path
        expected_folder = self.storage_dir / expected_path
        if not current_folder.exists():
            return None
        logger.info(
            f"Consolidating {self.entity_label} {entity_id}: '{current_path}' -> '{expected_path}'"
        )
        expected_folder.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(current_folder), str(expected_folder))
        self._index[entity_id]["path"] = expected_path
        self._update_descendant_paths(entity_id, current_path, expected_path)
        return expected_folder

    def _update_descendant_paths(self, entity_id: str, old_prefix: str, new_prefix: str) -> None:
        for child_id in self._index.get(entity_id, {}).get("children", []):
            child = self._index.get(child_id)
            if child is None:
                continue
            if child["path"].startswith(old_prefix + "/"):
                child["path"] = new_prefix + child["path"][len(old_prefix):]
            self._update_descendant_paths(child_id, old_prefix, new_prefix)

    def load_metadata(self, entity_id: str) -> dict[str, Any] | None:
        folder = self._entity_folder(entity_id)
        if not folder:
            return None
        metadata_file = folder / "metadata.json"
        if not metadata_file.exists():
            return None
        return self._read_json(metadata_file)

    def delete_entity(self, entity_id: str) -> bool:
        folder = self._entity_folder(entity_id)
        if not folder:
            return False
        for file in folder.iterdir():
            if file.is_file():
                file.unlink()
        with contextlib.suppress(OSError):
            folder.rmdir()
        entry = self._index.pop(entity_id)
        parent = self._index.get(self._get_parent_reference(entry) or "")
        if parent and entity_id in parent.get("children", []):
            parent["children"].remove(entity_id)
        self._save_index(self._index)
        logger.info(f"Deleted {self.entity_label} {entity_id}")
        return True

    def _all_metadata(self) -> list[dict[str, Any]]:
        return [m for entity_id in self._index if (m := self.load_metadata(entity_id))]

    def get_stats(self) -> dict[str, Any]:
        total_size = sum(
            f.stat().st_size
            for folder in self.storage_dir.iterdir()
            if folder.is_dir()
            for f in folder.rglob("*")
            if f.is_file()
        )
        return {
            "storage_dir": str(self.storage_dir),
            f"total_{self.entity_label}s": len(self._all_metadata()),
            "total_size_bytes": total_size,
            "total_size_mb": round(total_size / (1024 * 1024), 2),
        }

    def _save_index(self, index: dict[str, Any]) -> None:
        with open(self.index_file, "w", encoding="utf-8") as f:
            json.dump(index, f, indent=2, ensure_ascii=False)

    def _migrate_flat_index(self, flat_index: dict[str, str]) -> dict[str, Any]:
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
                    pass
            new_index[entity_id] = self._build_index_entry(
                folder_path=folder_name,
                metadata={self.title_metadata_key: title},
            )
            if metadata_file.exists():
                new_index[entity_id]["cache"] = advance_cache(None, "found_on_disk")
        self._save_index(new_index)
        logger.info(
            "Migrated %d %s entries to hierarchical index format",
            len(new_index),
            self.entity_label,
        )
        return new_index

    def _rebuild_index(self) -> dict[str, Any]:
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
                            index[entity_id]["cache"] = advance_cache(None, "found_on_disk")
                scan_folder(item, item_relative)

        scan_folder(self.storage_dir)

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


    _INVALID_FS_CHARS = re.compile(r'[<>:"/\\|?*]')

    @classmethod
    def _strip_invalid_fs_chars(cls, name: str) -> str:
        return cls._INVALID_FS_CHARS.sub("_", name)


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
