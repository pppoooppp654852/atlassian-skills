import logging
from pathlib import Path
from typing import Any

from ..shared.base_storage import BasePlatformStorage, advance_cache
from .adf_converter import adf_to_markdown

logger = logging.getLogger(__name__)


class IssueStorage(BasePlatformStorage):
    entity_label = "issue"
    entity_id_metadata_key = "key"
    title_metadata_key = "summary"

    def __init__(self, storage_dir: str = "./storage/jira/issues"):
        super().__init__(storage_dir)

    def list_issues(self) -> list[dict[str, Any]]:
        return sorted(self._all_metadata(), key=lambda m: m.get("key", ""))

    def _build_index_entry(
        self, *, folder_path: str, metadata: dict[str, Any]
    ) -> dict[str, Any]:
        entry = super()._build_index_entry(folder_path=folder_path, metadata=metadata)
        entry["parentKey"] = metadata.get("parentKey")
        return entry

    def _sanitize_folder_name(self, issue_key: str) -> str:
        return self._strip_invalid_fs_chars(issue_key)

    def _get_or_create_folder(
        self, issue_key: str, parent_key: str | None = None, hierarchical: bool = False
    ) -> Path:
        folder_name = self._sanitize_folder_name(issue_key)

        existing_folder = self._entity_folder(issue_key)
        if existing_folder:
            if hierarchical and parent_key and parent_key in self._index:
                moved_folder = self._consolidate_location(
                    issue_key, parent_key, folder_name
                )
                if moved_folder:
                    self._save_index(self._index)
                    return moved_folder
            return existing_folder

        if hierarchical and parent_key and parent_key in self._index:
            parent_path = self._index[parent_key]["path"]
            relative_path = f"{parent_path}/{folder_name}"
            folder = self.storage_dir / relative_path
        else:
            relative_path = folder_name
            folder = self.storage_dir / folder_name

        folder.mkdir(parents=True, exist_ok=True)

        self._index[issue_key] = {
            "path": relative_path,
            "title": issue_key,
            "parentId": None,
            "parentKey": parent_key,
            "children": [],
            "cache": advance_cache(None, "write_started"),
        }

        if parent_key and parent_key in self._index:
            parent_entry = self._index[parent_key]
            if issue_key not in parent_entry.get("children", []):
                parent_entry.setdefault("children", []).append(issue_key)

        self._save_index(self._index)
        return folder

    def save_issue(
        self,
        issue_data: dict[str, Any],
        hierarchical: bool = False,
        children_info: list[dict[str, str]] | None = None,
    ) -> Path:
        issue_key = issue_data.get("key")

        if not issue_key:
            raise ValueError("Issue data missing 'key' field")

        fields = issue_data.get("fields", {})

        parent = fields.get("parent")
        parent_key = parent.get("key") if parent else None
        parent_id = parent.get("id") if parent else None

        folder = self._get_or_create_folder(issue_key, parent_key, hierarchical)
        self._advance_cache(issue_key, "write_started")

        assignee = fields.get("assignee")
        reporter = fields.get("reporter")
        priority = fields.get("priority")
        status = fields.get("status")
        issuetype = fields.get("issuetype")
        project = fields.get("project")

        metadata = {
            "key": issue_key,
            "id": issue_data.get("id", ""),
            "summary": fields.get("summary", ""),
            "status": status.get("name", "") if status else "",
            "issue_type": issuetype.get("name", "") if issuetype else "",
            "project": project.get("key", "") if project else "",
            "assignee": assignee.get("displayName", "Unassigned")
            if assignee
            else "Unassigned",
            "reporter": reporter.get("displayName", "Unknown")
            if reporter
            else "Unknown",
            "priority": priority.get("name", "None") if priority else "None",
            "created": fields.get("created", ""),
            "updated": fields.get("updated", ""),
            "has_description": bool(fields.get("description")),
            "parentId": parent_id,
            "parentKey": parent_key,
            "children": children_info or [],
            "has_subtasks": bool(fields.get("subtasks", [])),
            "subtask_count": len(fields.get("subtasks", [])),
        }

        if issue_key in self._index:
            self._index[issue_key]["title"] = fields.get("summary", issue_key)
            self._index[issue_key]["parentId"] = parent_id
            self._index[issue_key]["parentKey"] = parent_key
            if "id" not in self._index[issue_key]:
                self._index[issue_key]["id"] = issue_data.get("id", "")
            self._save_index(self._index)

        self._write_json(folder / "metadata.json", metadata)

        self._write_json(folder / "full_data.json", issue_data)

        description = fields.get("description")
        if description:
            desc_md = adf_to_markdown(description)
            if desc_md:
                self._write_text(folder / "description.md", desc_md)

        subtasks = fields.get("subtasks", [])
        if subtasks:
            subtask_info = [
                {
                    "key": st["key"],
                    "summary": st.get("fields", {}).get("summary", ""),
                    "status": st.get("fields", {}).get("status", {}).get("name", ""),
                }
                for st in subtasks
            ]
            self._write_json(folder / "subtasks.json", subtask_info)

        self._advance_cache(issue_key, "write_finished")
        logger.info(f"Saved issue '{issue_key}' to {folder}")
        return folder

    def load_description(self, issue_key: str) -> str | None:
        folder = self._entity_folder(issue_key)
        if not folder:
            return None

        desc_file = folder / "description.md"
        if not desc_file.exists():
            return None

        return self._read_text(desc_file)

    def update_parent_children(self, parent_key: str, child_key: str) -> None:
        if parent_key not in self._index:
            return

        parent_entry = self._index[parent_key]
        if child_key not in parent_entry.get("children", []):
            parent_entry.setdefault("children", []).append(child_key)
            self._save_index(self._index)

    def move_issue_to_parent(self, issue_key: str, new_parent_key: str | None) -> bool:
        if issue_key not in self._index:
            return False

        entry = self._index[issue_key]
        old_parent_key = entry.get("parentKey")

        if old_parent_key and old_parent_key in self._index:
            old_parent_entry = self._index[old_parent_key]
            if issue_key in old_parent_entry.get("children", []):
                old_parent_entry["children"].remove(issue_key)

        folder_name = self._sanitize_folder_name(issue_key)
        self._consolidate_location(issue_key, new_parent_key, folder_name)

        entry["parentKey"] = new_parent_key
        entry["parentId"] = None
        if new_parent_key and new_parent_key in self._index:
            new_parent_entry = self._index[new_parent_key]
            if issue_key not in new_parent_entry.get("children", []):
                new_parent_entry.setdefault("children", []).append(issue_key)

        self._save_index(self._index)
        return True

