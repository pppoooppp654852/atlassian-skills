import logging
import re
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .adf_converter import markdown_to_adf
from .client import JiraClient
from .exceptions import JiraAPIError, NotFoundError, PermissionError, ValidationError
from .storage import IssueStorage

logger = logging.getLogger(__name__)

_ACCOUNT_ID_RE = re.compile(r"^\d+:[0-9a-f-]{36}$")


class UserResolutionError(ValidationError):
    def __init__(self, message: str, candidates: list[dict[str, Any]] | None = None):
        super().__init__(message)
        self.candidates = candidates or []


class JiraCommands:
    def __init__(self, client: JiraClient, storage: IssueStorage | None = None):
        self.client = client
        self.storage = storage or IssueStorage()
        self._current_user_account_id: str | None = None

    def _get_current_user_account_id(self) -> str:
        if self._current_user_account_id is None:
            user = self.client.get_current_user()
            self._current_user_account_id = user["accountId"]
        return self._current_user_account_id

    def get_issue_info(self, issue_key: str, force: bool = False) -> dict[str, Any]:
        if not force and self.storage.is_cached(issue_key):
            logger.info(f"Issue '{issue_key}' already cached")
            metadata = self.storage.load_metadata(issue_key)
            if metadata:
                return self._issue_info(issue_key, metadata, was_cached=True)

        logger.info(f"Fetching issue {issue_key}...")
        issue = self.client.get_issue(issue_key)
        self.storage.save_issue(issue)
        key = issue["key"]
        return self._issue_info(key, self.storage.load_metadata(key) or {}, was_cached=False)

    def _issue_info(self, issue_key: str, metadata: dict[str, Any], was_cached: bool) -> dict[str, Any]:
        return {
            **metadata,
            "url": f"https://{self.client.domain}/browse/{issue_key}",
            "was_cached": was_cached,
            "folder_path": str(self.storage._entity_folder(issue_key)),
        }

    def create_ticket(
        self,
        project_key: str,
        issue_type: str,
        summary: str,
        description: str | None = None,
        assignee: str | None = None,
        priority: str | None = None,
        labels: list[str] | None = None,
        parent_key: str | None = None,
    ) -> dict[str, Any]:
        logger.info(f"Getting issue types for project {project_key}...")
        issue_types = self.client.get_issue_types(project_key)

        issue_type_id = None
        for it in issue_types:
            if it["name"].lower() == issue_type.lower():
                issue_type_id = it["id"]
                break

        if not issue_type_id:
            available = [it["name"] for it in issue_types]
            raise ValidationError(
                f"Issue type '{issue_type}' not found. Available: {', '.join(available)}"
            )

        extra_fields = {}
        if assignee:
            extra_fields["assignee"] = {"accountId": assignee}
        else:
            extra_fields["assignee"] = {
                "accountId": self._get_current_user_account_id()
            }
        if priority:
            extra_fields["priority"] = {"name": priority}
        if labels:
            extra_fields["labels"] = labels

        description_adf = None
        if description:
            description_adf = markdown_to_adf(description)

        logger.info(f"Creating {issue_type} in {project_key}...")
        created = self.client.create_issue(
            project_key=project_key,
            issue_type_id=issue_type_id,
            summary=summary,
            description=description_adf,
            parent_key=parent_key,
            **extra_fields,
        )

        return {
            "key": created["key"],
            "id": created["id"],
            "url": f"https://{self.client.domain}/browse/{created['key']}",
        }

    def assign_to_me(self, issue_key: str, update_local: bool = True) -> dict[str, Any]:
        account_id = self._get_current_user_account_id()
        logger.info(f"Assigning {issue_key} to current user...")
        self.client.assign_issue(issue_key, account_id)

        folder_path = None
        if update_local:
            issue = self.client.get_issue(issue_key)
            saved_path = self.storage.save_issue(issue, hierarchical=True)
            folder_path = str(saved_path)

        return {"key": issue_key, "assigned": True, "folder_path": folder_path}

    def resolve_user_account_id(self, user_query: str) -> str:
        if _ACCOUNT_ID_RE.match(user_query):
            return user_query

        candidates = self.client.search_users(user_query, max_results=10)
        active = [u for u in candidates if u.get("active", True)]

        if len(active) == 1:
            return str(active[0]["accountId"])

        if not active:
            inactive_count = len(candidates)
            if inactive_count:
                raise UserResolutionError(
                    f"No active user matches '{user_query}' "
                    f"({inactive_count} deactivated account(s) ignored). "
                    f"Pass an exact accountId to assign anyway."
                )
            raise UserResolutionError(
                f"No user matches '{user_query}'. Try an exact email or accountId."
            )

        listing = "\n".join(
            f"  - {u.get('displayName', '?')} <{u.get('emailAddress', 'no-email')}> "
            f"({u['accountId']})"
            for u in active[:10]
        )
        raise UserResolutionError(
            f"Multiple users match '{user_query}'. Disambiguate with an exact "
            f"email or accountId:\n{listing}",
            candidates=active,
        )

    def assign_user(
        self, issue_key: str, user_query: str, update_local: bool = True
    ) -> dict[str, Any]:
        account_id = self.resolve_user_account_id(user_query)
        logger.info(f"Assigning {issue_key} to {account_id}...")
        self.client.assign_issue(issue_key, account_id)

        folder_path = None
        if update_local:
            issue = self.client.get_issue(issue_key)
            saved_path = self.storage.save_issue(issue, hierarchical=True)
            folder_path = str(saved_path)

        return {
            "key": issue_key,
            "account_id": account_id,
            "assigned": True,
            "folder_path": folder_path,
        }

    def list_priorities(self, project_key: str | None = None) -> list[dict[str, Any]]:
        if project_key:
            return self.client.get_project_priorities(project_key)
        return self.client.get_priorities()

    def update_ticket(
        self,
        issue_key: str,
        summary: str | None = None,
        description: str | None = None,
        assignee: str | None = None,
        priority: str | None = None,
        labels: list[str] | None = None,
        update_local: bool = True,
    ) -> dict[str, Any]:
        fields = {}

        if summary is not None:
            fields["summary"] = summary

        if description is not None:
            fields["description"] = markdown_to_adf(description)

        if assignee is not None:
            fields["assignee"] = {"accountId": assignee}

        if priority is not None:
            fields["priority"] = {"name": priority}

        if labels is not None:
            fields["labels"] = labels

        if not fields:
            raise ValueError("No fields to update")

        logger.info(f"Updating issue {issue_key}...")
        self.client.update_issue(issue_key, fields)

        folder_path = None
        if update_local:
            issue = self.client.get_issue(issue_key)
            saved_path = self.storage.save_issue(issue, hierarchical=True)
            folder_path = str(saved_path)

        return {
            "key": issue_key,
            "updated_fields": list(fields.keys()),
            "folder_path": folder_path,
        }

    def add_comment(
        self, issue_key: str, comment: str, update_local: bool = True
    ) -> dict[str, Any]:
        logger.info(f"Adding comment to {issue_key}...")
        result = self.client.add_comment(issue_key, comment)

        folder_path = None
        if update_local:
            issue = self.client.get_issue(issue_key)
            saved_path = self.storage.save_issue(issue, hierarchical=True)
            folder_path = str(saved_path)

        return {"id": result["id"], "issue_key": issue_key, "folder_path": folder_path}

    def delete_issue(self, issue_key: str) -> dict[str, Any]:
        logger.info(f"Deleting issue {issue_key} from Jira...")
        self.client.delete_issue(issue_key)

        self.storage.delete_entity(issue_key)

        return {"key": issue_key, "deleted": True}

    def transition_ticket(
        self, issue_key: str, status_name: str, update_local: bool = True
    ) -> dict[str, Any]:
        logger.info(f"Getting transitions for {issue_key}...")
        transitions = self.client.get_transitions(issue_key)

        transition_id = None
        for t in transitions:
            if t["name"].lower() == status_name.lower():
                transition_id = t["id"]
                break

        if not transition_id:
            available = [t["name"] for t in transitions]
            raise ValidationError(
                f"Status '{status_name}' not available. Available: {', '.join(available)}"
            )

        logger.info(f"Transitioning {issue_key} to '{status_name}'...")
        self.client.transition_issue(issue_key, transition_id)

        folder_path = None
        if update_local:
            issue = self.client.get_issue(issue_key)
            saved_path = self.storage.save_issue(issue, hierarchical=True)
            folder_path = str(saved_path)

        return {"key": issue_key, "new_status": status_name, "folder_path": folder_path}

    def search_issues(self, jql: str, max_results: int = 50) -> list[dict[str, Any]]:
        logger.info(f"Searching with JQL: {jql}")
        results = self.client.search_issues(
            jql=jql,
            max_results=max_results,
            fields=["summary", "status", "issuetype", "assignee"],
        )

        issues = []
        for issue in results.get("issues", []):
            fields = issue.get("fields", {})
            assignee = fields.get("assignee")
            status = fields.get("status")
            issuetype = fields.get("issuetype")

            issues.append(
                {
                    "key": issue["key"],
                    "summary": fields.get("summary", ""),
                    "status": status.get("name", "") if status else "",
                    "type": issuetype.get("name", "") if issuetype else "",
                    "assignee": assignee.get("displayName", "Unassigned")
                    if assignee
                    else "Unassigned",
                }
            )

        return issues

    def list_issue_types(self, project_key: str) -> list[dict[str, str]]:
        logger.info(f"Getting issue types for {project_key}...")
        issue_types = self.client.get_issue_types(project_key)

        return [
            {"id": it["id"], "name": it["name"], "subtask": it.get("subtask", False)}
            for it in issue_types
        ]


    def sync_issue(self, issue_key: str) -> dict[str, Any]:
        logger.info(f"Syncing issue {issue_key}...")
        issue = self.client.get_issue(issue_key)
        self.storage.save_issue(issue)

        return {"key": issue_key, "synced": True}

    def show_issue_details(self, issue_key: str) -> dict[str, Any] | None:
        metadata = self.storage.load_metadata(issue_key) if self.storage.is_cached(issue_key) else None
        if metadata is None:
            return None

        description = self.storage.load_description(issue_key)

        return {
            **metadata,
            "description": description,
            "folder_path": str(self.storage._entity_folder(issue_key)),
        }

    def delete_local_issue(self, issue_key: str) -> bool:
        if self.storage.delete_entity(issue_key):
            logger.info(f"Deleted issue {issue_key}")
            return True
        return False

    def get_issue_recursive(
        self,
        issue_key: str,
        force: bool = False,
        progress_callback: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        to_fetch = deque([(issue_key, None)])
        fetched = []
        skipped = []
        total_count = 1

        def report_progress(current: int, key: str):
            if progress_callback:
                progress_callback(current, total_count, key)

        current = 0
        while to_fetch:
            key, parent_key = to_fetch.popleft()
            current += 1
            report_progress(current, key)

            try:
                logger.info(f"Fetching issue {key}...")
                issue = self.client.get_issue(key)

                self.storage.save_issue(issue, hierarchical=True)

                fields = issue.get("fields", {})
                assignee = fields.get("assignee")
                status = fields.get("status")
                issuetype = fields.get("issuetype")

                issue_info = {
                    "key": issue["key"],
                    "summary": fields.get("summary", ""),
                    "status": status.get("name", "") if status else "",
                    "type": issuetype.get("name", "") if issuetype else "",
                    "assignee": assignee.get("displayName", "Unassigned")
                    if assignee
                    else "Unassigned",
                    "parent_key": parent_key,
                    "children": [],
                }
                fetched.append(issue_info)

                children = self.client.search_children(key)
                for child in children:
                    child_key = child["key"]
                    if not self.storage.is_cached(child_key) or force:
                        to_fetch.append((child_key, key))
                        total_count += 1
                    else:
                        child_fields = child.get("fields", {})
                        child_status = child_fields.get("status")
                        child_type = child_fields.get("issuetype")
                        issue_info["children"].append(
                            {
                                "key": child_key,
                                "summary": child_fields.get("summary", ""),
                                "status": child_status.get("name", "")
                                if child_status
                                else "",
                                "type": child_type.get("name", "")
                                if child_type
                                else "",
                                "cached": True,
                            }
                        )

            except PermissionError:
                logger.warning(f"Permission denied for {key}, skipping")
                skipped.append(key)
                continue

        tree = self._build_issue_tree(fetched)

        root_folder = self.storage._entity_folder(issue_key)

        return {
            "issues": fetched,
            "skipped": skipped,
            "tree": tree,
            "root_path": str(root_folder) if root_folder else None,
            "total": len(fetched),
            "skipped_count": len(skipped),
        }

    def _build_issue_tree(self, issues: list[dict[str, Any]]) -> dict[str, Any]:
        by_key = {i["key"]: dict(i) for i in issues}

        roots = []
        for issue in issues:
            parent_key = issue.get("parent_key")
            if parent_key and parent_key in by_key:
                parent = by_key[parent_key]
                if "tree_children" not in parent:
                    parent["tree_children"] = []
                parent["tree_children"].append(by_key[issue["key"]])
            else:
                roots.append(by_key[issue["key"]])

        return {"roots": roots}

    def set_parent(self, issue_key: str, parent_key: str | None) -> dict[str, Any]:
        if parent_key:
            logger.info(f"Setting parent of {issue_key} to {parent_key}...")
            self.client.update_issue(issue_key, {"parent": {"key": parent_key}})
        else:
            logger.info(f"Clearing parent of {issue_key}...")
            self.client.update_issue(issue_key, {"parent": None})

        issue = self.client.get_issue(issue_key)
        self.storage.save_issue(issue, hierarchical=True)

        self.storage.move_issue_to_parent(issue_key, parent_key)

        if parent_key:
            try:
                parent_issue = self.client.get_issue(parent_key)
                self.storage.save_issue(parent_issue, hierarchical=True)
            except (NotFoundError, PermissionError):
                pass

        return {
            "key": issue_key,
            "parent_key": parent_key,
            "cleared": parent_key is None,
        }

    def create_ticket_with_file(
        self,
        project_key: str,
        issue_type: str,
        summary: str,
        description_file: str,
        parent_key: str | None = None,
        priority: str | None = None,
        labels: list[str] | None = None,
        assignee: str | None = None,
    ) -> dict[str, Any]:
        file_path = Path(description_file)
        if not file_path.exists():
            raise FileNotFoundError(f"Description file not found: {description_file}")

        try:
            markdown_content = file_path.read_text(encoding="utf-8")
        except OSError as e:
            raise ValidationError(f"Cannot read description file: {e}") from e

        created = self.create_ticket(
            project_key,
            issue_type,
            summary,
            description=markdown_content,
            assignee=assignee,
            priority=priority,
            labels=labels,
            parent_key=parent_key,
        )

        new_issue = self.client.get_issue(created["key"])
        saved_path = self.storage.save_issue(new_issue, hierarchical=True)

        if parent_key:
            try:
                parent_issue = self.client.get_issue(parent_key)
                self.storage.save_issue(parent_issue, hierarchical=True)
                self.storage.update_parent_children(parent_key, created["key"])
            except (NotFoundError, PermissionError):
                pass

        return {**created, "folder_path": str(saved_path)}

    def download_issue_attachments(
        self,
        issue_key: str,
        dest_dir: Path,
    ) -> dict[str, Any]:
        issue = self.client.get_issue(issue_key, fields=["attachment"])
        attachments = issue.get("fields", {}).get("attachment", [])

        dest_dir = Path(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)

        downloaded = []
        failed = []

        for att in attachments:
            filename = att.get("filename", f"attachment_{att.get('id', 'unknown')}")
            content_url = att.get("content", "")
            if not content_url:
                failed.append({"filename": filename, "error": "No content URL"})
                continue

            safe_name = Path(filename).name
            if not safe_name:
                failed.append({"filename": filename, "error": "Invalid filename"})
                continue

            dest_path = dest_dir / safe_name
            if dest_path.exists():
                stem = dest_path.stem
                suffix = dest_path.suffix
                dest_path = dest_dir / f"{stem}_{att.get('id', '')}{suffix}"

            try:
                size = self.client.download_attachment(content_url, dest_path)
                downloaded.append(
                    {
                        "filename": filename,
                        "size_bytes": size,
                        "dest_path": str(dest_path),
                        "attachment_id": att.get("id", ""),
                        "mime_type": att.get("mimeType", ""),
                        "created": att.get("created", ""),
                        "author": att.get("author", {}).get("displayName", "Unknown"),
                    }
                )
            except JiraAPIError as e:
                failed.append({"filename": filename, "error": str(e)})
            except OSError as e:
                failed.append({"filename": filename, "error": f"OS error: {e}"})

        return {
            "downloaded": downloaded,
            "failed": failed,
            "total": len(attachments),
            "success_count": len(downloaded),
            "fail_count": len(failed),
        }
