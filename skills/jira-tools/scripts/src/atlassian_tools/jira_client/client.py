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

    def get_current_user(self) -> dict[str, Any]:
        return self._request("GET", f"{self.base_url}/myself")

    def get_issue(
        self, issue_key: str, fields: list[str] | None = None
    ) -> dict[str, Any]:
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
        payload = {"fields": fields}
        params = {"notifyUsers": str(notify_users).lower()}

        self._request(
            "PUT", f"{self.base_url}/issue/{issue_key}", json=payload, params=params
        )

    def delete_issue(self, issue_key: str) -> None:
        self._request("DELETE", f"{self.base_url}/issue/{issue_key}")

    def add_comment(self, issue_key: str, comment: str) -> dict[str, Any]:
        payload = {"body": markdown_to_adf(comment)}

        return self._request(
            "POST", f"{self.base_url}/issue/{issue_key}/comment", json=payload
        )

    def get_issue_types(self, project_key: str) -> list[dict[str, Any]]:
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
        params = {"jql": jql, "startAt": start_at, "maxResults": max_results}

        if fields:
            params["fields"] = ",".join(fields)

        return self._request("GET", f"{self.base_url}/search/jql", params=params)

    def get_transitions(self, issue_key: str) -> list[dict[str, Any]]:
        response = self._request(
            "GET", f"{self.base_url}/issue/{issue_key}/transitions"
        )
        return response.get("transitions", [])

    def transition_issue(self, issue_key: str, transition_id: str) -> None:
        payload = {"transition": {"id": transition_id}}

        self._request(
            "POST", f"{self.base_url}/issue/{issue_key}/transitions", json=payload
        )

    def search_children(self, parent_key: str) -> list[dict[str, Any]]:
        jql = f"parent = {parent_key}"
        results = self.search_issues(
            jql=jql,
            max_results=200,
            fields=["summary", "status", "issuetype", "parent", "assignee"],
        )
        return results.get("issues", [])

    def download_attachment(self, url: str, dest_path: Path) -> int:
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


    def get_issue_link_types(self) -> list[dict[str, Any]]:
        resp = self._request("GET", f"{self.base_url}/issueLinkType")
        return resp.get("issueLinkTypes", [])

    def create_issue_link(
        self,
        link_type: str,
        inward_key: str,
        outward_key: str,
        comment: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": {"name": link_type},
            "inwardIssue": {"key": inward_key},
            "outwardIssue": {"key": outward_key},
        }
        if comment:
            payload["comment"] = {"body": comment}
        return self._request("POST", f"{self.base_url}/issueLink", json=payload)

    def delete_issue_link(self, link_id: str) -> bool:
        self._request("DELETE", f"{self.base_url}/issueLink/{link_id}")
        return True


    def get_watchers(self, issue_key: str) -> dict[str, Any]:
        return self._request("GET", f"{self.base_url}/issue/{issue_key}/watchers")

    def add_watcher(self, issue_key: str, account_id: str) -> bool:
        resp = self._session.request(
            "POST",
            f"{self.base_url}/issue/{issue_key}/watchers",
            json=account_id,
        )
        if resp.status_code not in (200, 204):
            self._raise_api_error(resp)
        return True

    def remove_watcher(self, issue_key: str, account_id: str) -> bool:
        self._request(
            "DELETE",
            f"{self.base_url}/issue/{issue_key}/watchers",
            params={"accountId": account_id},
        )
        return True


    def add_worklog(
        self, issue_key: str, time_spent: str, comment: str = ""
    ) -> dict[str, Any]:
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
        resp = self._request("GET", f"{self.base_url}/issue/{issue_key}/worklog")
        return resp.get("worklogs", [])


    def upload_attachment(self, issue_key: str, file_path: str) -> list[dict[str, Any]]:
        import mimetypes

        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")
        mime_type = mimetypes.guess_type(str(path))[0] or "application/octet-stream"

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


    def search_users(self, query: str, max_results: int = 10) -> list[dict[str, Any]]:
        params = {"query": query, "maxResults": max_results}
        result = self._request("GET", f"{self.base_url}/user/search", params=params)
        if isinstance(result, list):
            return result
        return []

    def assign_issue(self, issue_key: str, account_id: str | None) -> None:
        payload = {"accountId": account_id}
        self._request(
            "PUT", f"{self.base_url}/issue/{issue_key}/assignee", json=payload
        )


    def get_priorities(self) -> list[dict[str, Any]]:
        priorities: list[dict[str, Any]] = []
        start_at = 0
        while True:
            params = {"startAt": start_at, "maxResults": 50}
            resp = self._request(
                "GET", f"{self.base_url}/priority/search", params=params
            )
            values = resp.get("values", []) if isinstance(resp, dict) else []
            priorities.extend(values)
            if not values:
                break
            if not isinstance(resp, dict) or resp.get("isLast", True):
                break
            start_at += len(values)
        return priorities

    def get_project_priorities(self, project_key: str) -> list[dict[str, Any]]:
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
