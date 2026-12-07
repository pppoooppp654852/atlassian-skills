"""
High-level commands for Jira operations

Simple wrappers that combine client + storage operations.
Returns data, doesn't print (caller decides what to show).
"""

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

# Atlassian accountIds look like "712020:36485c61-..." (GDPR-era) or a bare
# 24-hex string (legacy). The "<digits>:<uuid>" form is the canonical Cloud
# shape and the one we treat as "use as-is, skip search".
_ACCOUNT_ID_RE = re.compile(r"^\d+:[0-9a-f-]{36}$")


class UserResolutionError(ValidationError):
    """Raised when --user / --assignee cannot be resolved to a single account."""

    def __init__(self, message: str, candidates: list[dict[str, Any]] | None = None):
        super().__init__(message)
        self.candidates = candidates or []


class JiraCommands:
    """High-level commands for Jira operations"""

    def __init__(self, client: JiraClient, storage: IssueStorage | None = None):
        """
        Initialize commands

        Args:
            client: JiraClient instance
            storage: IssueStorage instance (default: ./storage/jira/issues)
        """
        self.client = client
        self.storage = storage or IssueStorage()
        self._current_user_account_id: str | None = None

    def _get_current_user_account_id(self) -> str:
        """Get and cache current user's account ID"""
        if self._current_user_account_id is None:
            user = self.client.get_current_user()
            self._current_user_account_id = user["accountId"]
        return self._current_user_account_id

    def get_issue_info(self, issue_key: str, force: bool = False) -> dict[str, Any]:
        """
        Get comprehensive issue information and save locally

        Args:
            issue_key: Issue key (e.g., "PROJ-123")
            force: Force re-fetch even if cached

        Returns:
            Dict with issue details and storage info

        Raises:
            NotFoundError: Issue not found
        """
        # Check cache
        if not force and self.storage.issue_exists(issue_key):
            logger.info(f"Issue '{issue_key}' already cached")
            metadata = self.storage.load_issue(issue_key)
            if metadata:
                return {
                    **metadata,
                    "url": f"https://{self.client.domain}/browse/{issue_key}",
                    "was_cached": True,
                    "folder_path": str(self.storage._get_issue_folder(issue_key)),
                }

        # Fetch from API
        logger.info(f"Fetching issue {issue_key}...")
        issue = self.client.get_issue(issue_key)

        # Save to storage
        saved_path = self.storage.save_issue(issue)

        fields = issue.get("fields", {})
        assignee = fields.get("assignee")
        reporter = fields.get("reporter")
        status = fields.get("status")
        issuetype = fields.get("issuetype")
        project = fields.get("project")

        return {
            "key": issue["key"],
            "id": issue["id"],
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
            "created": fields.get("created", ""),
            "updated": fields.get("updated", ""),
            "url": f"https://{self.client.domain}/browse/{issue['key']}",
            "was_cached": False,
            "folder_path": str(saved_path),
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
    ) -> dict[str, Any]:
        """
        Create a new ticket (issue)

        Args:
            project_key: Project key (e.g., "PROJ")
            issue_type: Issue type name (e.g., "Task", "Bug", "Story")
            summary: Issue summary
            description: Optional description
            assignee: Optional assignee account ID
            priority: Optional priority name
            labels: Optional list of labels

        Returns:
            Dict with created issue info

        Raises:
            ValidationError: Invalid fields
        """
        # Get issue types to find the ID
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

        # Build extra fields
        extra_fields = {}
        # Auto-assign to current user if no assignee specified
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

        # Convert description to ADF (parse markdown)
        description_adf = None
        if description:
            description_adf = markdown_to_adf(description)

        logger.info(f"Creating {issue_type} in {project_key}...")
        created = self.client.create_issue(
            project_key=project_key,
            issue_type_id=issue_type_id,
            summary=summary,
            description=description_adf,
            **extra_fields,
        )

        return {
            "key": created["key"],
            "id": created["id"],
            "url": f"https://{self.client.domain}/browse/{created['key']}",
        }

    def assign_to_me(self, issue_key: str, update_local: bool = True) -> dict[str, Any]:
        """
        Assign issue to current user

        Args:
            issue_key: Issue key
            update_local: Auto-sync local storage after update (default True)

        Returns:
            Dict with assignment result

        Raises:
            NotFoundError: Issue not found
        """
        account_id = self._get_current_user_account_id()
        logger.info(f"Assigning {issue_key} to current user...")
        self.client.assign_issue(issue_key, account_id)

        # Auto-sync: fetch updated issue and save to local storage
        folder_path = None
        if update_local:
            issue = self.client.get_issue(issue_key)
            saved_path = self.storage.save_issue(issue, hierarchical=True)
            folder_path = str(saved_path)

        return {"key": issue_key, "assigned": True, "folder_path": folder_path}

    def resolve_user_account_id(self, user_query: str) -> str:
        """Resolve an email / displayName / accountId fragment to a single accountId.

        Resolution order:
        1. If `user_query` matches the accountId regex, return it as-is.
        2. Else call /user/search; require exactly one active match.
        3. 0 matches or N > 1 → raise UserResolutionError with candidates.

        Args:
            user_query: Email, displayName fragment, or accountId

        Returns:
            Resolved accountId

        Raises:
            UserResolutionError: 0 or >1 matches
        """
        if _ACCOUNT_ID_RE.match(user_query):
            return user_query

        candidates = self.client.search_users(user_query, max_results=10)
        active = [u for u in candidates if u.get("active", True)]

        if len(active) == 1:
            return str(active[0]["accountId"])

        if not active:
            # Inactive-only matches must NOT be reported as "Multiple users
            # match" — those accounts are deactivated and cannot receive
            # assignments. Surface them in the error so the user understands
            # why no active candidate was found.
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
        """Assign an issue to a user resolved from email / name / accountId.

        Args:
            issue_key: Issue key
            user_query: Email, displayName fragment, or accountId
            update_local: Auto-sync local storage after assignment (default True)

        Returns:
            Dict with key, account_id, assigned, folder_path

        Raises:
            UserResolutionError: 0 or >1 user matches
            NotFoundError: Issue not found
        """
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
        """List valid priorities (site-level, or filtered to a project).

        Args:
            project_key: Optional project key. If given, filters to that
                project's createmeta allowed values.

        Returns:
            List of priority dicts with id, name, description (when available)
        """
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
        """
        Update ticket fields

        Args:
            issue_key: Issue key
            summary: New summary
            description: New description
            assignee: New assignee account ID
            priority: New priority name
            labels: New labels list
            update_local: Auto-sync local storage after update (default True)

        Returns:
            Dict with update result

        Raises:
            NotFoundError: Issue not found
        """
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

        # Auto-sync: fetch updated issue and save to local storage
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
        """
        Add comment to issue

        Args:
            issue_key: Issue key
            comment: Comment text
            update_local: Auto-sync local storage after update (default True)

        Returns:
            Dict with comment info

        Raises:
            NotFoundError: Issue not found
        """
        logger.info(f"Adding comment to {issue_key}...")
        result = self.client.add_comment(issue_key, comment)

        # Auto-sync: fetch updated issue and save to local storage
        folder_path = None
        if update_local:
            issue = self.client.get_issue(issue_key)
            saved_path = self.storage.save_issue(issue, hierarchical=True)
            folder_path = str(saved_path)

        return {"id": result["id"], "issue_key": issue_key, "folder_path": folder_path}

    def delete_issue(self, issue_key: str) -> dict[str, Any]:
        """
        Delete issue from Jira

        Args:
            issue_key: Issue key

        Returns:
            Dict with deletion result

        Raises:
            NotFoundError: Issue not found
            PermissionError: Insufficient permissions
        """
        logger.info(f"Deleting issue {issue_key} from Jira...")
        self.client.delete_issue(issue_key)

        # Also delete from local storage if exists
        if self.storage.issue_exists(issue_key):
            self.storage.delete_issue(issue_key)

        return {"key": issue_key, "deleted": True}

    def transition_ticket(
        self, issue_key: str, status_name: str, update_local: bool = True
    ) -> dict[str, Any]:
        """
        Transition ticket to a new status

        Args:
            issue_key: Issue key
            status_name: Target status name (e.g., "In Progress", "Done")
            update_local: Auto-sync local storage after update (default True)

        Returns:
            Dict with transition result

        Raises:
            NotFoundError: Issue not found
            ValidationError: Invalid status
        """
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

        # Auto-sync: fetch updated issue and save to local storage
        folder_path = None
        if update_local:
            issue = self.client.get_issue(issue_key)
            saved_path = self.storage.save_issue(issue, hierarchical=True)
            folder_path = str(saved_path)

        return {"key": issue_key, "new_status": status_name, "folder_path": folder_path}

    def search_issues(self, jql: str, max_results: int = 50) -> list[dict[str, Any]]:
        """
        Search issues using JQL

        Args:
            jql: JQL query string
            max_results: Maximum results

        Returns:
            List of issue summaries

        Raises:
            ValidationError: Invalid JQL
        """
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
        """
        List available issue types for a project

        Args:
            project_key: Project key

        Returns:
            List of issue type info

        Raises:
            NotFoundError: Project not found
        """
        logger.info(f"Getting issue types for {project_key}...")
        issue_types = self.client.get_issue_types(project_key)

        return [
            {"id": it["id"], "name": it["name"], "subtask": it.get("subtask", False)}
            for it in issue_types
        ]

    # Storage management methods

    def list_local_issues(self) -> list[dict[str, Any]]:
        """
        List locally stored issues

        Returns:
            List of issue metadata dicts
        """
        return self.storage.list_issues()

    def sync_issue(self, issue_key: str) -> dict[str, Any]:
        """
        Sync local issue with remote

        Args:
            issue_key: Issue key

        Returns:
            Dict with sync info

        Raises:
            NotFoundError: Issue not found
        """
        logger.info(f"Syncing issue {issue_key}...")
        issue = self.client.get_issue(issue_key)
        self.storage.save_issue(issue)

        return {"key": issue_key, "synced": True}

    def show_issue_details(self, issue_key: str) -> dict[str, Any] | None:
        """
        Get detailed issue info from local storage

        Args:
            issue_key: Issue key

        Returns:
            Detailed issue dict or None if not found
        """
        if not self.storage.issue_exists(issue_key):
            return None

        metadata = self.storage.load_issue(issue_key)
        description = self.storage.load_description(issue_key)

        return {
            **metadata,
            "description": description,
            "folder_path": str(self.storage._get_issue_folder(issue_key)),
        }

    def delete_local_issue(self, issue_key: str) -> bool:
        """
        Delete issue from local storage

        Args:
            issue_key: Issue key

        Returns:
            True if deleted, False if not found
        """
        if self.storage.delete_issue(issue_key):
            logger.info(f"Deleted issue {issue_key}")
            return True
        return False

    def get_storage_info(self) -> dict[str, Any]:
        """
        Get storage statistics

        Returns:
            Storage info dict
        """
        return self.storage.get_stats()

    def get_issue_recursive(
        self,
        issue_key: str,
        force: bool = False,
        progress_callback: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """
        Retrieve issue and all descendants with hierarchical storage.

        Args:
            issue_key: Root issue key (e.g., "PROJ-100")
            force: Force re-fetch even if cached
            progress_callback: Optional callback(current, total, issue_key) for progress

        Returns:
            Dict with:
                - issues: List of retrieved issue info
                - skipped: List of skipped issue keys (permission errors)
                - tree: Hierarchical tree structure for display
                - root_path: Path to root issue folder

        Raises:
            NotFoundError: Root issue not found
            JiraAPIError: Rate limit or other API errors (fail fast)
        """
        # Track all issues to retrieve
        to_fetch = deque([(issue_key, None)])  # (key, parent_key)
        fetched = []
        skipped = []
        total_count = 1

        # Progress helper
        def report_progress(current: int, key: str):
            if progress_callback:
                progress_callback(current, total_count, key)

        current = 0
        while to_fetch:
            key, parent_key = to_fetch.popleft()
            current += 1
            report_progress(current, key)

            try:
                # Fetch issue from API
                logger.info(f"Fetching issue {key}...")
                issue = self.client.get_issue(key)

                # Save with hierarchical storage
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

                # Find children
                children = self.client.search_children(key)
                for child in children:
                    child_key = child["key"]
                    if not self.storage.issue_exists(child_key) or force:
                        to_fetch.append((child_key, key))
                        total_count += 1
                    else:
                        # Already cached and not forcing refresh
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

        # Build tree structure for display
        tree = self._build_issue_tree(fetched)

        # Get root folder path
        root_folder = self.storage._get_issue_folder(issue_key)

        return {
            "issues": fetched,
            "skipped": skipped,
            "tree": tree,
            "root_path": str(root_folder) if root_folder else None,
            "total": len(fetched),
            "skipped_count": len(skipped),
        }

    def _build_issue_tree(self, issues: list[dict[str, Any]]) -> dict[str, Any]:
        """
        Build hierarchical tree from flat list of issues.

        Args:
            issues: List of issue dicts with parent_key field

        Returns:
            Tree structure with nested children
        """
        # Index by key
        by_key = {i["key"]: dict(i) for i in issues}

        # Build tree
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
        """
        Set or clear parent issue.

        Args:
            issue_key: Issue to update
            parent_key: New parent key, or None to clear parent

        Returns:
            Dict with update result

        Raises:
            NotFoundError: Issue or parent not found
            ValidationError: Invalid operation (circular, wrong type, etc.)
        """
        if parent_key:
            # Set parent
            logger.info(f"Setting parent of {issue_key} to {parent_key}...")
            self.client.update_issue(issue_key, {"parent": {"key": parent_key}})
        else:
            # Clear parent
            logger.info(f"Clearing parent of {issue_key}...")
            self.client.update_issue(issue_key, {"parent": None})

        # Re-fetch issue to update local storage
        issue = self.client.get_issue(issue_key)
        self.storage.save_issue(issue, hierarchical=True)

        # Update local folder structure if stored hierarchically
        self.storage.move_issue_to_parent(issue_key, parent_key)

        # If parent specified, re-fetch parent to update its children
        if parent_key:
            try:
                parent_issue = self.client.get_issue(parent_key)
                self.storage.save_issue(parent_issue, hierarchical=True)
            except (NotFoundError, PermissionError):
                pass  # Parent may not be locally stored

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
        """
        Create a new ticket with description from a markdown file.

        Args:
            project_key: Project key (e.g., "PROJ")
            issue_type: Issue type name (e.g., "Task", "Bug", "Story")
            summary: Issue summary
            description_file: Path to markdown file for description
            parent_key: Optional parent issue key
            priority: Optional priority name
            labels: Optional list of labels
            assignee: Optional assignee accountId (resolved by caller); when
                None, the create defaults to the current user.

        Returns:
            Dict with created issue info

        Raises:
            FileNotFoundError: Description file not found
            ValidationError: Invalid fields or markdown parse error
        """
        # Validate file exists and is readable
        file_path = Path(description_file)
        if not file_path.exists():
            raise FileNotFoundError(f"Description file not found: {description_file}")

        try:
            markdown_content = file_path.read_text(encoding="utf-8")
        except OSError as e:
            raise ValidationError(f"Cannot read description file: {e}") from e

        # Convert markdown to ADF
        try:
            description_adf = markdown_to_adf(markdown_content)
        except Exception as e:
            raise ValidationError(f"Failed to parse markdown: {e}") from e

        # Get issue type ID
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

        # Build extra fields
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

        logger.info(f"Creating {issue_type} in {project_key}...")
        created = self.client.create_issue(
            project_key=project_key,
            issue_type_id=issue_type_id,
            summary=summary,
            description=description_adf,
            parent_key=parent_key,
            **extra_fields,
        )

        # Auto-sync: retrieve and store newly created issue locally
        new_issue = self.client.get_issue(created["key"])
        saved_path = self.storage.save_issue(new_issue, hierarchical=True)

        # If parent specified, re-fetch parent to update its children
        if parent_key:
            try:
                parent_issue = self.client.get_issue(parent_key)
                self.storage.save_issue(parent_issue, hierarchical=True)
                self.storage.update_parent_children(parent_key, created["key"])
            except (NotFoundError, PermissionError):
                pass  # Parent may not be accessible

        return {
            "key": created["key"],
            "id": created["id"],
            "url": f"https://{self.client.domain}/browse/{created['key']}",
            "folder_path": str(saved_path),
        }

    def download_issue_attachments(
        self,
        issue_key: str,
        dest_dir: Path,
    ) -> dict[str, Any]:
        """
        Download all attachments of a Jira issue to a local directory.

        Args:
            issue_key: Issue key (e.g., "PROJ-456")
            dest_dir: Directory to save attachments into

        Returns:
            Dict with:
                - downloaded: list of {filename, size_bytes, dest_path}
                - failed: list of {filename, error}
                - total: int
                - success_count: int
                - fail_count: int

        Raises:
            NotFoundError: Issue not found
        """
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

            # Sanitize filename to prevent path traversal
            safe_name = Path(filename).name
            if not safe_name:
                failed.append({"filename": filename, "error": "Invalid filename"})
                continue

            dest_path = dest_dir / safe_name
            # Handle duplicate filenames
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
