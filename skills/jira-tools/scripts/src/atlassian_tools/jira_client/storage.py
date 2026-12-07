"""
Local storage manager for Jira issues

File-based storage with optional hierarchical folder structure.
Each issue in its own folder, with parent-child relationships tracked in index.
"""

import logging
import shutil
from pathlib import Path
from typing import Any

from ..shared.base_storage import BasePlatformStorage
from .adf_converter import adf_to_markdown

logger = logging.getLogger(__name__)


class IssueStorage(BasePlatformStorage):
    """Manages local file storage of Jira issues"""

    entity_label = "issue"
    entity_id_metadata_key = "key"
    title_metadata_key = "summary"

    def __init__(self, storage_dir: str = "./storage/jira/issues"):
        """
        Initialize storage

        Args:
            storage_dir: Root storage directory (default: ./storage/jira/issues)
        """
        super().__init__(storage_dir)

    def _build_index_entry(
        self, *, folder_path: str, metadata: dict[str, Any]
    ) -> dict[str, Any]:
        """Extend the base entry with Jira's `parentKey` field."""
        entry = super()._build_index_entry(folder_path=folder_path, metadata=metadata)
        entry["parentKey"] = metadata.get("parentKey")
        return entry

    def _get_parent_reference(self, entry: dict[str, Any]) -> str | None:
        """Jira wires the children tree from `parentKey` only.

        The shared base would fall back to `parentId` if `parentKey` is
        empty, which is a mild "latent bug fix" -- but it changes the
        behaviour of `_rebuild_index` for hand-edited Jira indexes that
        have `parentId` set without `parentKey`. Keep the pre-refactor
        semantics here.
        """
        return entry.get("parentKey")

    def _sanitize_folder_name(self, issue_key: str) -> str:
        """
        Make issue key safe for folder name

        Args:
            issue_key: Issue key (e.g., "PROJ-123")

        Returns:
            Safe folder name (just use the issue key as-is)
        """
        # Issue keys are already safe (PROJECT-NUMBER format);
        # the regex is defensive against pathological project keys.
        return self._strip_invalid_fs_chars(issue_key)

    def _get_issue_folder(self, issue_key: str) -> Path | None:
        """
        Get folder path for issue (O(1) lookup via index)

        Args:
            issue_key: Issue key (e.g., "PROJ-123")

        Returns:
            Path to folder or None if not found
        """
        entry = self._index.get(issue_key)
        if not entry:
            return None

        # Handle both old (string) and new (dict) formats
        folder_path_str = entry["path"] if isinstance(entry, dict) else entry
        folder_path = self.storage_dir / folder_path_str
        return folder_path if folder_path.exists() else None

    def _consolidate_issue_location(
        self, issue_key: str, parent_key: str | None, folder_name: str
    ) -> Path | None:
        """
        Move existing issue folder to correct hierarchical location if needed.

        Args:
            issue_key: Issue key
            parent_key: Expected parent issue key
            folder_name: Folder name for this issue

        Returns:
            New folder path if moved, None if no move needed or issue doesn't exist
        """
        if issue_key not in self._index:
            return None

        entry = self._index[issue_key]
        current_path = entry["path"] if isinstance(entry, dict) else entry

        # Calculate expected path
        if parent_key and parent_key in self._index:
            parent_path = self._index[parent_key]["path"]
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
            f"Consolidating issue {issue_key}: '{current_path}' -> '{expected_path}'"
        )
        expected_folder.parent.mkdir(parents=True, exist_ok=True)

        shutil.move(str(current_folder), str(expected_folder))

        # Update index for this issue
        old_path_prefix = current_path
        self._index[issue_key]["path"] = expected_path

        # Recursively update all descendant paths
        self._update_descendant_paths(issue_key, old_path_prefix, expected_path)

        return expected_folder

    def _update_descendant_paths(
        self, issue_key: str, old_prefix: str, new_prefix: str
    ):
        """
        Recursively update paths for all descendants after a parent move.

        Args:
            issue_key: Issue key whose children to update
            old_prefix: Old path prefix to replace
            new_prefix: New path prefix
        """
        entry = self._index.get(issue_key)
        if not entry or not isinstance(entry, dict):
            return

        children = entry.get("children", [])
        for child_key in children:
            if child_key not in self._index:
                continue

            child_entry = self._index[child_key]
            if not isinstance(child_entry, dict):
                continue

            child_path = child_entry["path"]
            if child_path.startswith(old_prefix + "/"):
                new_child_path = new_prefix + child_path[len(old_prefix) :]
                self._index[child_key]["path"] = new_child_path
                logger.debug(
                    f"Updated descendant {child_key}: '{child_path}' -> '{new_child_path}'"
                )

            # Recurse into grandchildren
            self._update_descendant_paths(child_key, old_prefix, new_prefix)

    def _get_or_create_folder(
        self, issue_key: str, parent_key: str | None = None, hierarchical: bool = False
    ) -> Path:
        """
        Get existing folder or create new one.

        Args:
            issue_key: Issue key
            parent_key: Parent issue key (for hierarchical storage)
            hierarchical: If True, nest under parent folder

        Returns:
            Path to folder
        """
        folder_name = self._sanitize_folder_name(issue_key)

        # Check if exists and possibly needs consolidation
        existing_folder = self._get_issue_folder(issue_key)
        if existing_folder:
            # If hierarchical mode, check if we need to move to correct location
            if hierarchical and parent_key and parent_key in self._index:
                moved_folder = self._consolidate_issue_location(
                    issue_key, parent_key, folder_name
                )
                if moved_folder:
                    self._save_index(self._index)
                    return moved_folder
            return existing_folder

        # Determine base path (root or under parent)
        if hierarchical and parent_key and parent_key in self._index:
            parent_path = self._index[parent_key]["path"]
            relative_path = f"{parent_path}/{folder_name}"
            folder = self.storage_dir / relative_path
        else:
            relative_path = folder_name
            folder = self.storage_dir / folder_name

        folder.mkdir(parents=True, exist_ok=True)

        # Update index with hierarchical entry
        parent_id = None
        if parent_key and parent_key in self._index:
            parent_entry = self._index[parent_key]
            parent_id = (
                parent_entry.get("id") if isinstance(parent_entry, dict) else None
            )

        self._index[issue_key] = {
            "path": relative_path,
            "title": issue_key,  # Will be updated when saving
            "parentId": parent_id,
            "parentKey": parent_key,
            "children": [],
        }

        # Update parent's children array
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
        """
        Save issue data

        Args:
            issue_data: Issue dict from API
            hierarchical: If True, store in nested folder under parent
            children_info: List of child issue info [{key, summary, status}, ...] for metadata

        Returns:
            Path to saved folder

        Saves:
            - metadata.json: Issue metadata with key fields
            - full_data.json: Complete API response
            - description.md: Issue description in Markdown (if available)
            - subtasks.json: Subtask info (if available)
        """
        issue_key = issue_data.get("key")

        if not issue_key:
            raise ValueError("Issue data missing 'key' field")

        # Extract key fields first to get parent info
        fields = issue_data.get("fields", {})

        # Get parent info
        parent = fields.get("parent")
        parent_key = parent.get("key") if parent else None
        parent_id = parent.get("id") if parent else None

        # Get or create folder
        folder = self._get_or_create_folder(issue_key, parent_key, hierarchical)

        # Build metadata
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

        # Update index entry with issue title and parent info
        if issue_key in self._index:
            self._index[issue_key]["title"] = fields.get("summary", issue_key)
            self._index[issue_key]["parentId"] = parent_id
            self._index[issue_key]["parentKey"] = parent_key
            if "id" not in self._index[issue_key]:
                self._index[issue_key]["id"] = issue_data.get("id", "")
            self._save_index(self._index)

        # Save metadata
        self._write_json(folder / "metadata.json", metadata)

        # Save full issue data
        self._write_json(folder / "full_data.json", issue_data)

        # Save description if available
        description = fields.get("description")
        if description:
            # Description is in ADF format, convert to Markdown
            # Pass attachments to resolve media URLs
            attachments = fields.get("attachment", [])
            desc_md = adf_to_markdown(description, attachments)
            if desc_md:
                self._write_text(folder / "description.md", desc_md)

        # Save subtasks info if available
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

        logger.info(f"Saved issue '{issue_key}' to {folder}")
        return folder

    def _extract_text_from_adf(self, adf_content: dict[str, Any]) -> str:
        """
        Extract plain text from ADF (Atlassian Document Format)

        Args:
            adf_content: ADF dictionary

        Returns:
            Plain text string
        """
        if not isinstance(adf_content, dict):
            return str(adf_content)

        text_parts = []

        def extract_recursive(node):
            if isinstance(node, dict):
                # Text node
                if node.get("type") == "text":
                    text_parts.append(node.get("text", ""))

                # Process children
                for child in node.get("content", []):
                    extract_recursive(child)

                # Add newline after paragraphs
                if node.get("type") == "paragraph":
                    text_parts.append("\n")

            elif isinstance(node, list):
                for item in node:
                    extract_recursive(item)

        extract_recursive(adf_content)
        return "".join(text_parts).strip()

    def load_issue(self, issue_key: str) -> dict[str, Any] | None:
        """
        Load issue metadata

        Args:
            issue_key: Issue key

        Returns:
            Metadata dict or None if not found
        """
        folder = self._get_issue_folder(issue_key)
        if not folder:
            return None

        metadata_file = folder / "metadata.json"
        if not metadata_file.exists():
            return None

        return self._read_json(metadata_file)

    def load_full_data(self, issue_key: str) -> dict[str, Any] | None:
        """
        Load complete issue data

        Args:
            issue_key: Issue key

        Returns:
            Full issue dict or None if not found
        """
        folder = self._get_issue_folder(issue_key)
        if not folder:
            return None

        full_data_file = folder / "full_data.json"
        if not full_data_file.exists():
            return None

        return self._read_json(full_data_file)

    def load_description(self, issue_key: str) -> str | None:
        """
        Load issue description

        Args:
            issue_key: Issue key

        Returns:
            Description text or None if not found
        """
        folder = self._get_issue_folder(issue_key)
        if not folder:
            return None

        # Try .md first (new format), fall back to .txt (legacy)
        desc_file = folder / "description.md"
        if not desc_file.exists():
            desc_file = folder / "description.txt"
            if not desc_file.exists():
                return None

        return self._read_text(desc_file)

    def issue_exists(self, issue_key: str) -> bool:
        """Check if issue exists in storage"""
        return self._get_issue_folder(issue_key) is not None

    def list_issues(self) -> list[dict[str, Any]]:
        """
        List all stored issues

        Returns:
            List of issue metadata dicts
        """
        issues = []

        for issue_key in self._index:
            metadata = self.load_issue(issue_key)
            if metadata:
                issues.append(metadata)

        return sorted(issues, key=lambda i: i.get("key", ""))

    def delete_issue(self, issue_key: str) -> bool:
        """
        Delete issue from storage

        Args:
            issue_key: Issue key

        Returns:
            True if deleted, False if not found
        """
        folder = self._get_issue_folder(issue_key)
        if not folder:
            return False

        # Delete all files (but not subdirectories - they have their own issues)
        for file in folder.iterdir():
            if file.is_file():
                file.unlink()

        # Only delete folder if empty (no child issue subdirs)
        import contextlib

        with contextlib.suppress(OSError):
            folder.rmdir()

        # Update index
        if issue_key in self._index:
            entry = self._index[issue_key]
            # Remove from parent's children array
            if isinstance(entry, dict):
                parent_key = entry.get("parentKey")
                if parent_key and parent_key in self._index:
                    parent_entry = self._index[parent_key]
                    if isinstance(parent_entry, dict) and issue_key in parent_entry.get(
                        "children", []
                    ):
                        parent_entry["children"].remove(issue_key)
            del self._index[issue_key]
            self._save_index(self._index)

        logger.info(f"Deleted issue {issue_key}")
        return True

    def update_parent_children(self, parent_key: str, child_key: str) -> None:
        """
        Add a child to parent's children array in index.

        Args:
            parent_key: Parent issue key
            child_key: Child issue key to add
        """
        if parent_key not in self._index:
            return

        parent_entry = self._index[parent_key]
        if not isinstance(parent_entry, dict):
            return

        if child_key not in parent_entry.get("children", []):
            parent_entry.setdefault("children", []).append(child_key)
            self._save_index(self._index)

    def move_issue_to_parent(self, issue_key: str, new_parent_key: str | None) -> bool:
        """
        Move issue to a new parent (or to root if new_parent_key is None).

        Args:
            issue_key: Issue key to move
            new_parent_key: New parent issue key, or None to move to root

        Returns:
            True if moved, False if issue not found
        """
        if issue_key not in self._index:
            return False

        entry = self._index[issue_key]
        if not isinstance(entry, dict):
            return False

        old_parent_key = entry.get("parentKey")

        # Remove from old parent's children
        if old_parent_key and old_parent_key in self._index:
            old_parent_entry = self._index[old_parent_key]
            if isinstance(old_parent_entry, dict) and issue_key in old_parent_entry.get(
                "children", []
            ):
                old_parent_entry["children"].remove(issue_key)

        # Move folder to new location
        folder_name = self._sanitize_folder_name(issue_key)
        self._consolidate_issue_location(issue_key, new_parent_key, folder_name)

        # Update index entry
        entry["parentKey"] = new_parent_key
        if new_parent_key and new_parent_key in self._index:
            new_parent_entry = self._index[new_parent_key]
            entry["parentId"] = (
                new_parent_entry.get("id")
                if isinstance(new_parent_entry, dict)
                else None
            )
            # Add to new parent's children
            if isinstance(
                new_parent_entry, dict
            ) and issue_key not in new_parent_entry.get("children", []):
                new_parent_entry.setdefault("children", []).append(issue_key)
        else:
            entry["parentId"] = None

        self._save_index(self._index)
        return True

    def get_stats(self) -> dict[str, Any]:
        """
        Get storage statistics

        Returns:
            Dict with storage info
        """
        issues = self.list_issues()
        total_size = sum(
            f.stat().st_size
            for folder in self.storage_dir.iterdir()
            if folder.is_dir()
            for f in folder.rglob("*")
            if f.is_file()
        )

        return {
            "storage_dir": str(self.storage_dir.absolute()),
            "total_issues": len(issues),
            "total_size_bytes": total_size,
            "total_size_mb": round(total_size / (1024 * 1024), 2),
        }

    # Simple I/O helpers are inherited from BasePlatformStorage.
