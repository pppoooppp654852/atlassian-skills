"""
Jira REST API v3 Client

Simple, focused API client following the same pattern as ConfluenceClient.
Each method does one thing. HTTP plumbing lives in `shared.base_client`.
"""

import logging
from pathlib import Path
from typing import Any

import requests

from ..shared.base_client import BaseAtlassianClient
from .adf_converter import markdown_to_adf
from .exceptions import (
    AuthenticationError,
    ConflictError,
    JiraAPIError,
    NotFoundError,
    PermissionError,
    ValidationError,
)

logger = logging.getLogger(__name__)


class JiraClient(BaseAtlassianClient):
    """Simple Jira REST API v3 client"""

    default_error_class = JiraAPIError
    error_map = {
        400: ValidationError,
        401: AuthenticationError,
        403: PermissionError,
        404: NotFoundError,
        409: ConflictError,
    }

    @classmethod
    def _api_base_url(cls, domain: str) -> str:
        return f"https://{domain}/rest/api/3"

    @classmethod
    def _oauth_api_base_url(cls, cloud_id: str) -> str:
        return f"https://api.atlassian.com/ex/jira/{cloud_id}"

    def _is_empty_response(self, method: str, response: requests.Response) -> bool:
        """Jira returns 204 No Content for transitions/watchers."""
        return response.status_code == 204 or super()._is_empty_response(
            method, response
        )

    def test_connection(self) -> bool:
        """
        Test API connection

        Returns:
            True if successful

        Raises:
            JiraAPIError: If connection fails
        """
        self._request("GET", f"{self.base_url}/myself")
        return True

    def get_current_user(self) -> dict[str, Any]:
        """
        Get current user information

        Returns:
            User dict with accountId, displayName, emailAddress, etc.

        Raises:
            AuthenticationError: Invalid credentials
        """
        return self._request("GET", f"{self.base_url}/myself")

    def get_issue(
        self, issue_key: str, fields: list[str] | None = None
    ) -> dict[str, Any]:
        """
        Get issue by key

        Args:
            issue_key: Issue key (e.g., "PROJECT-123")
            fields: Optional list of fields to include

        Returns:
            Issue dict with fields, key, id, etc.

        Raises:
            NotFoundError: Issue not found
            AuthenticationError: Invalid credentials
        """
        params = {}
        if fields:
            params["fields"] = ",".join(fields)

        return self._request("GET", f"{self.base_url}/issue/{issue_key}", params=params)

    def create_issue(
        self,
        project_key: str,
        issue_type_id: str,
        summary: str,
        description: dict[str, Any] | None = None,
        parent_key: str | None = None,
        **extra_fields,
    ) -> dict[str, Any]:
        """
        Create a new issue

        Args:
            project_key: Project key (e.g., "PROJ")
            issue_type_id: Issue type ID (e.g., "10002" for Task, "10003" for Sub-task)
            summary: Issue summary/title
            description: Optional description in ADF format
            parent_key: Optional parent issue key (required for subtasks)
            **extra_fields: Additional fields (assignee, priority, labels, etc.)

        Returns:
            Created issue dict with key, id, self URL

        Raises:
            ValidationError: Invalid fields
            AuthenticationError: Invalid credentials
        """
        payload = {
            "fields": {
                "project": {"key": project_key},
                "issuetype": {"id": issue_type_id},
                "summary": summary,
                **extra_fields,
            }
        }

        if description:
            payload["fields"]["description"] = description

        if parent_key:
            payload["fields"]["parent"] = {"key": parent_key}

        return self._request("POST", f"{self.base_url}/issue", json=payload)

    def update_issue(
        self, issue_key: str, fields: dict[str, Any], notify_users: bool = True
    ) -> None:
        """
        Update issue fields

        Args:
            issue_key: Issue key
            fields: Dict of fields to update
            notify_users: Send notifications (default: True)

        Raises:
            NotFoundError: Issue not found
            ValidationError: Invalid fields
        """
        payload = {"fields": fields}
        params = {"notifyUsers": str(notify_users).lower()}

        self._request(
            "PUT", f"{self.base_url}/issue/{issue_key}", json=payload, params=params
        )

    def delete_issue(self, issue_key: str) -> None:
        """
        Delete an issue

        Args:
            issue_key: Issue key

        Raises:
            NotFoundError: Issue not found
            PermissionError: Insufficient permissions
        """
        self._request("DELETE", f"{self.base_url}/issue/{issue_key}")

    def add_comment(self, issue_key: str, comment: str) -> dict[str, Any]:
        """
        Add comment to issue. Converts Markdown to ADF for proper rendering.

        Args:
            issue_key: Issue key
            comment: Comment text (Markdown supported)

        Returns:
            Created comment dict

        Raises:
            NotFoundError: Issue not found
        """
        payload = {"body": markdown_to_adf(comment)}

        return self._request(
            "POST", f"{self.base_url}/issue/{issue_key}/comment", json=payload
        )

    def get_issue_types(self, project_key: str) -> list[dict[str, Any]]:
        """
        Get available issue types for a project

        Args:
            project_key: Project key

        Returns:
            List of issue type dicts

        Raises:
            NotFoundError: Project not found
        """
        params = {"projectKeys": project_key, "expand": "projects.issuetypes.fields"}

        response = self._request(
            "GET", f"{self.base_url}/issue/createmeta", params=params
        )

        if "projects" in response and len(response["projects"]) > 0:
            return response["projects"][0].get("issuetypes", [])

        return []

    def search_issues(
        self,
        jql: str,
        start_at: int = 0,
        max_results: int = 50,
        fields: list[str] | None = None,
    ) -> dict[str, Any]:
        """
        Search issues using JQL

        Args:
            jql: JQL query string
            start_at: Starting index for pagination
            max_results: Maximum results to return
            fields: Optional list of fields to include

        Returns:
            Search results with issues, total, etc.

        Raises:
            ValidationError: Invalid JQL
        """
        # Use GET method with query parameters
        params = {"jql": jql, "startAt": start_at, "maxResults": max_results}

        if fields:
            params["fields"] = ",".join(fields)

        return self._request("GET", f"{self.base_url}/search/jql", params=params)

    def get_transitions(self, issue_key: str) -> list[dict[str, Any]]:
        """
        Get available transitions for an issue

        Args:
            issue_key: Issue key

        Returns:
            List of available transitions

        Raises:
            NotFoundError: Issue not found
        """
        response = self._request(
            "GET", f"{self.base_url}/issue/{issue_key}/transitions"
        )
        return response.get("transitions", [])

    def transition_issue(self, issue_key: str, transition_id: str) -> None:
        """
        Transition issue to a new status

        Args:
            issue_key: Issue key
            transition_id: Transition ID

        Raises:
            NotFoundError: Issue not found
            ValidationError: Invalid transition
        """
        payload = {"transition": {"id": transition_id}}

        self._request(
            "POST", f"{self.base_url}/issue/{issue_key}/transitions", json=payload
        )

    def search_children(self, parent_key: str) -> list[dict[str, Any]]:
        """
        Find all direct children of an issue using JQL.

        Args:
            parent_key: Parent issue key (e.g., "PROJ-100")

        Returns:
            List of child issue dicts with fields

        Raises:
            NotFoundError: Parent issue not found
            ValidationError: Invalid JQL (should not happen with valid parent key)
        """
        jql = f"parent = {parent_key}"
        results = self.search_issues(
            jql=jql,
            max_results=200,
            fields=["summary", "status", "issuetype", "parent", "assignee"],
        )
        return results.get("issues", [])

    def download_attachment(self, url: str, dest_path: Path) -> int:
        """
        Download a Jira attachment to a local file.

        Args:
            url: Attachment content URL (from issue fields.attachment[].content)
            dest_path: Full destination path including filename

        Returns:
            Number of bytes written

        Raises:
            JiraAPIError: On download failure or invalid URL
        """
        from urllib.parse import urlparse

        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname != self.domain:
            raise JiraAPIError(f"Refusing to download from untrusted URL: {url}")

        dest_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self._session.get(url, stream=True, timeout=(10, 60)) as response:
                response.raise_for_status()

                bytes_written = 0
                with open(dest_path, "wb") as f:
                    for chunk in response.iter_content(chunk_size=8192):
                        f.write(chunk)
                        bytes_written += len(chunk)
                return bytes_written
        except requests.exceptions.HTTPError:
            self._raise_api_error(response)
        except (requests.exceptions.RequestException, OSError) as e:
            dest_path.unlink(missing_ok=True)
            raise JiraAPIError(f"Download failed for {url}: {e}") from e

    # ── Issue Links ──────────────────────────────────────────────────

    def get_issue_link_types(self) -> list[dict[str, Any]]:
        """List available issue link types (Blocks, Duplicates, Relates, etc.)."""
        resp = self._request("GET", f"{self.base_url}/issueLinkType")
        return resp.get("issueLinkTypes", [])

    def create_issue_link(
        self,
        link_type: str,
        inward_key: str,
        outward_key: str,
        comment: str | None = None,
    ) -> dict[str, Any]:
        """Create a link between two issues.

        For directional types like "Blocks": inward = blocker, outward = blocked.
        (e.g. "A blocks B" -> inward=A, outward=B)

        Args:
            link_type: Link type name (e.g., "Blocks", "Duplicates", "Relates")
            inward_key: Inward issue key (e.g., the blocker)
            outward_key: Outward issue key (e.g., the blocked)
            comment: Optional comment text

        Raises:
            NotFoundError: Issue not found
            ValidationError: Invalid link type
        """
        payload: dict[str, Any] = {
            "type": {"name": link_type},
            "inwardIssue": {"key": inward_key},
            "outwardIssue": {"key": outward_key},
        }
        if comment:
            payload["comment"] = {"body": comment}
        return self._request("POST", f"{self.base_url}/issueLink", json=payload)

    def delete_issue_link(self, link_id: str) -> bool:
        """Delete an issue link by ID.

        Args:
            link_id: Link ID (from issue details)

        Raises:
            NotFoundError: Link not found
        """
        self._request("DELETE", f"{self.base_url}/issueLink/{link_id}")
        return True

    # ── Watchers ─────────────────────────────────────────────────────

    def get_watchers(self, issue_key: str) -> dict[str, Any]:
        """Get watchers for an issue.

        Args:
            issue_key: Issue key

        Returns:
            Dict with watchCount, isWatching, watchers list

        Raises:
            NotFoundError: Issue not found
        """
        return self._request("GET", f"{self.base_url}/issue/{issue_key}/watchers")

    def add_watcher(self, issue_key: str, account_id: str) -> bool:
        """Add a watcher to an issue.

        Jira expects a raw quoted JSON string as body, not a JSON object.

        Args:
            issue_key: Issue key
            account_id: Atlassian account ID

        Raises:
            NotFoundError: Issue not found
        """
        resp = self._session.request(
            "POST",
            f"{self.base_url}/issue/{issue_key}/watchers",
            json=account_id,
        )
        if resp.status_code not in (200, 204):
            self._raise_api_error(resp)
        return True

    def remove_watcher(self, issue_key: str, account_id: str) -> bool:
        """Remove a watcher from an issue.

        Args:
            issue_key: Issue key
            account_id: Atlassian account ID

        Raises:
            NotFoundError: Issue not found
        """
        self._request(
            "DELETE",
            f"{self.base_url}/issue/{issue_key}/watchers",
            params={"accountId": account_id},
        )
        return True

    # ── Worklogs ─────────────────────────────────────────────────────

    def add_worklog(
        self, issue_key: str, time_spent: str, comment: str = ""
    ) -> dict[str, Any]:
        """Add a worklog entry to an issue.

        Args:
            issue_key: Issue key
            time_spent: Time spent (e.g. "2h", "30m", "1d")
            comment: Optional comment text

        Returns:
            Created worklog dict

        Raises:
            NotFoundError: Issue not found
            ValidationError: Invalid time format
        """
        payload: dict[str, Any] = {"timeSpent": time_spent}
        if comment:
            payload["comment"] = {
                "type": "doc",
                "version": 1,
                "content": [
                    {
                        "type": "paragraph",
                        "content": [{"type": "text", "text": comment}],
                    }
                ],
            }
        return self._request(
            "POST", f"{self.base_url}/issue/{issue_key}/worklog", json=payload
        )

    def get_worklogs(self, issue_key: str) -> list[dict[str, Any]]:
        """List worklogs for an issue.

        Args:
            issue_key: Issue key

        Returns:
            List of worklog dicts

        Raises:
            NotFoundError: Issue not found
        """
        resp = self._request("GET", f"{self.base_url}/issue/{issue_key}/worklog")
        return resp.get("worklogs", [])

    # ── Attachments (upload) ─────────────────────────────────────────

    def upload_attachment(self, issue_key: str, file_path: str) -> list[dict[str, Any]]:
        """Upload a file as attachment to an issue.

        Args:
            issue_key: Issue key
            file_path: Path to the file to upload

        Returns:
            List of created attachment dicts

        Raises:
            FileNotFoundError: File does not exist
            JiraAPIError: Upload failure
        """
        import mimetypes

        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")
        mime_type = mimetypes.guess_type(str(path))[0] or "application/octet-stream"

        # Session carries Content-Type: application/json which requests
        # merges into per-call headers unless we explicitly drop it.
        # Setting it to None tells requests to skip that header, so
        # urllib3 can generate the multipart boundary.
        upload_headers: dict[str, str | None] = {
            k: v for k, v in self.headers.items() if k != "Content-Type"
        }
        upload_headers["X-Atlassian-Token"] = "no-check"
        upload_headers["Content-Type"] = None

        with open(path, "rb") as f:
            resp = self._session.post(
                f"{self.base_url}/issue/{issue_key}/attachments",
                headers=upload_headers,
                files={"file": (path.name, f, mime_type)},
            )
        if resp.status_code not in (200, 201):
            self._raise_api_error(resp)
        return resp.json()

    # ── Users ────────────────────────────────────────────────────────

    def search_users(self, query: str, max_results: int = 10) -> list[dict[str, Any]]:
        """Search for users by email, displayName, or accountId fragment.

        Calls `GET /rest/api/3/user/search?query=<q>`. Atlassian's user
        search returns up to 50 by default; we cap at `max_results` for
        agent-friendly candidate lists.

        Args:
            query: Email, displayName fragment, or accountId
            max_results: Cap on returned candidates

        Returns:
            List of user dicts with accountId, displayName, emailAddress, active
        """
        params = {"query": query, "maxResults": max_results}
        result = self._request("GET", f"{self.base_url}/user/search", params=params)
        if isinstance(result, list):
            return result
        return []

    def assign_issue(self, issue_key: str, account_id: str | None) -> None:
        """Assign issue to a specific user (or unassign with None).

        Uses the dedicated `PUT /issue/{key}/assignee` endpoint rather
        than a fields update — separate call is safer because some
        permission schemes accept assignee changes but reject combined
        fields PATCH.

        Args:
            issue_key: Issue key
            account_id: Atlassian accountId, or None to unassign

        Raises:
            NotFoundError: Issue not found
        """
        payload = {"accountId": account_id}
        self._request(
            "PUT", f"{self.base_url}/issue/{issue_key}/assignee", json=payload
        )

    # ── Priorities ──────────────────────────────────────────────────

    def get_priorities(self) -> list[dict[str, Any]]:
        """List site-level priorities.

        Calls `GET /rest/api/3/priority/search` (paginated). Returns
        all priorities visible on the tenant — does not filter by
        project. For project-scoped values use `get_issue_types` and
        inspect each type's `fields.priority.allowedValues`.

        Returns:
            List of priority dicts with id, name, description
        """
        priorities: list[dict[str, Any]] = []
        start_at = 0
        while True:
            params = {"startAt": start_at, "maxResults": 50}
            resp = self._request(
                "GET", f"{self.base_url}/priority/search", params=params
            )
            values = resp.get("values", []) if isinstance(resp, dict) else []
            priorities.extend(values)
            # An empty page must always terminate the loop, regardless of
            # what `isLast` says: a malformed `{values:[], isLast:false}`
            # would otherwise spin forever.
            if not values:
                break
            if not isinstance(resp, dict) or resp.get("isLast", True):
                break
            start_at += len(values)
        return priorities

    def get_project_priorities(self, project_key: str) -> list[dict[str, Any]]:
        """Return priorities allowed for the given project.

        Pulled from createmeta — looks at the first issue type's
        `fields.priority.allowedValues`. Falls back to site-level
        `get_priorities()` if createmeta doesn't expose priority for
        any issue type (some projects don't have priority
        configured on every type).

        Args:
            project_key: Project key (e.g. "PROJ")

        Returns:
            List of priority dicts with id, name
        """
        params = {
            "projectKeys": project_key,
            "expand": "projects.issuetypes.fields",
        }
        response = self._request(
            "GET", f"{self.base_url}/issue/createmeta", params=params
        )
        if not (isinstance(response, dict) and response.get("projects")):
            return self.get_priorities()
        project = response["projects"][0]
        for issue_type in project.get("issuetypes", []):
            fields = issue_type.get("fields", {}) or {}
            priority_field = fields.get("priority", {}) or {}
            allowed = priority_field.get("allowedValues")
            if allowed:
                return list(allowed)
        return self.get_priorities()
