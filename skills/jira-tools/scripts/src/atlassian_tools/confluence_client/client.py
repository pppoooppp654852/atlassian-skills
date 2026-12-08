import logging
import time
from pathlib import Path
from typing import Any

import requests

from ..shared.base_client import BaseAtlassianClient
from .exceptions import (
    AuthenticationError,
    ConfluenceAPIError,
    NotFoundError,
    PermissionError,
    VersionConflictError,
)

logger = logging.getLogger(__name__)


class ConfluenceClient(BaseAtlassianClient):
    default_error_class = ConfluenceAPIError
    error_map = {
        401: AuthenticationError,
        403: PermissionError,
        404: NotFoundError,
        409: VersionConflictError,
    }

    @classmethod
    def _api_base_url(cls, domain: str) -> str:
        return f"https://{domain}/wiki/api/v2"

    @classmethod
    def _oauth_api_base_url(cls, cloud_id: str) -> str:
        return f"https://api.atlassian.com/ex/confluence/{cloud_id}"

    def _request_multipart(
        self,
        method: str,
        url: str,
        *,
        files: dict[str, Any] | None = None,
        data: dict[str, str] | None = None,
    ) -> requests.Response:
        upload_headers: dict[str, str | None] = {
            k: v for k, v in self.headers.items() if k != "Content-Type"
        }
        upload_headers["X-Atlassian-Token"] = "no-check"
        upload_headers["Content-Type"] = None
        try:
            response = self._session.request(
                method,
                url,
                headers=upload_headers,
                files=files,
                data=data,
            )
            if response.status_code not in (200, 201):
                self._raise_api_error(response)
            return response
        except requests.exceptions.RequestException as e:
            raise ConfluenceAPIError(f"Multipart request failed: {e}") from e

    def _request_with_retry(
        self, method: str, url: str, max_retries: int = 3, **kwargs
    ) -> dict[str, Any]:
        backoff_delays = [1, 2, 4]

        for attempt in range(max_retries + 1):
            try:
                return self._request(method, url, **kwargs)
            except ConfluenceAPIError as e:
                if e.status_code == 429 and attempt < max_retries:
                    delay = backoff_delays[attempt]
                    logger.warning(f"Rate limited, retrying in {delay}s...")
                    time.sleep(delay)
                    continue
                raise

    def get_page(
        self, page_id: str, include_body: bool = True, body_format: str = "storage"
    ) -> dict[str, Any]:
        params = {}
        if include_body:
            params["body-format"] = body_format

        return self._request("GET", f"{self.base_url}/pages/{page_id}", params=params)

    def list_pages(
        self, space_key: str | None = None, limit: int = 50, cursor: str | None = None
    ) -> dict[str, Any]:
        params = {"limit": min(limit, 250)}
        if space_key:
            params["space-key"] = space_key
        if cursor:
            params["cursor"] = cursor

        return self._request("GET", f"{self.base_url}/pages", params=params)

    def get_page_versions(self, page_id: str, limit: int = 20) -> list[dict[str, Any]]:
        resp = self._request(
            "GET",
            f"https://{self.domain}/wiki/rest/api/content/{page_id}/version",
            params={"limit": limit, "expand": "content.version"},
        )
        return resp.get("results", [])

    def get_page_at_version(
        self, page_id: str, version: int, body_format: str = "atlas_doc_format"
    ) -> dict[str, Any]:
        return self._request(
            "GET",
            f"{self.base_url}/pages/{page_id}",
            params={"version": version, "body-format": body_format},
        )

    def get_space_by_key(self, space_key: str) -> dict[str, Any]:
        return self._request(
            "GET", f"{self.base_url}/spaces", params={"keys": space_key}
        )

    def create_page(
        self,
        space_key: str,
        title: str,
        body_value: str,
        body_representation: str = "storage",
        parent_id: str | None = None,
    ) -> dict[str, Any]:
        if space_key.isdigit():
            space_id = space_key
        else:
            space_info = self.get_space_by_key(space_key)
            if space_info.get("results"):
                space_id = str(space_info["results"][0]["id"])
            else:
                raise ValueError(f"Space key '{space_key}' not found")

        payload = {
            "spaceId": int(space_id),
            "status": "current",
            "title": title,
            "body": {
                "representation": body_representation,
                "value": body_value,
            },
        }

        if parent_id:
            payload["parentId"] = parent_id

        return self._request("POST", f"{self.base_url}/pages", json=payload)

    def update_page(
        self,
        page_id: str,
        title: str,
        body_value: str,
        current_version: int,
        version_message: str = "Updated via API",
        body_representation: str = "storage",
    ) -> dict[str, Any]:
        payload = {
            "id": page_id,
            "status": "current",
            "title": title,
            "body": {"representation": body_representation, "value": body_value},
            "version": {"number": current_version + 1, "message": version_message},
        }

        resp = self._request("PUT", f"{self.base_url}/pages/{page_id}", json=payload)

        if isinstance(resp, dict) and body_value:
            body_dict = resp.setdefault("body", {})
            if isinstance(body_dict, dict) and not body_dict.get(
                body_representation, {}
            ).get("value"):
                body_dict[body_representation] = {
                    "representation": body_representation,
                    "value": body_value,
                }

        return resp

    def update_page_auto(
        self,
        page_id: str,
        title: str | None = None,
        body_value: str | None = None,
        version_message: str = "Updated via API",
        body_format: str = "storage",
        parent_id: str | None = None,
        max_retries: int = 3,
    ) -> dict[str, Any]:
        if max_retries <= 0:
            raise ValueError(
                f"max_retries must be >= 1 (got {max_retries}); "
                "use 1 for no retries instead of 0"
            )

        for attempt in range(max_retries):
            try:
                current = self.get_page(
                    page_id, include_body=True, body_format=body_format
                )
                new_title = title if title is not None else current["title"]

                if body_value is not None:
                    new_body = body_value
                elif body_format == "atlas_doc_format":
                    adf_body = current.get("body", {}).get("atlas_doc_format", {})
                    new_body = adf_body.get("value", "")
                else:
                    new_body = current["body"]["storage"]["value"]

                current_version = current["version"]["number"]
                body_representation = body_format

                result = self.update_page(
                    page_id=page_id,
                    title=new_title,
                    body_value=new_body,
                    current_version=current_version,
                    version_message=version_message,
                    body_representation=body_representation,
                )

                if parent_id is not None:
                    move_version = result["version"]["number"]
                    payload = {
                        "id": page_id,
                        "status": "current",
                        "title": new_title,
                        "parentId": parent_id,
                        "version": {
                            "number": move_version + 1,
                            "message": "Move page",
                        },
                    }
                    result = self._request(
                        "PUT", f"{self.base_url}/pages/{page_id}", json=payload
                    )

                return result

            except VersionConflictError:
                if attempt < max_retries - 1:
                    delay = 0.5 * (attempt + 1)
                    logger.warning(
                        f"Version conflict on page {page_id} "
                        f"(attempt {attempt + 1}/{max_retries}), "
                        f"retrying in {delay}s"
                    )
                    time.sleep(delay)
                else:
                    raise


    def resolve_account_id(self, email: str) -> str | None:
        url = f"https://{self.domain}/rest/api/3/user/search"
        try:
            results = self._request(
                "GET",
                url,
                params={"query": email, "maxResults": 10},
            )
            if not isinstance(results, list):
                results = (
                    results.get("results", []) if isinstance(results, dict) else []
                )
            for user in results:
                if user.get("emailAddress", "").lower() == email.lower():
                    return user.get("accountId")
            if results:
                logger.warning(
                    f"No exact email match for '{email}'; "
                    f"closest result: {results[0].get('emailAddress', 'N/A')} — skipping"
                )
        except (ConfluenceAPIError, requests.RequestException) as e:
            logger.warning(f"Could not resolve accountId for {email}: {e}")
        return None

    def set_page_restriction(
        self,
        page_id: str,
        account_ids: list[str],
        operation: str = "read",
    ) -> None:
        v1_url = f"https://{self.domain}/wiki/rest/api/content/{page_id}/restriction"

        if not account_ids:
            self._request("DELETE", v1_url)
            logger.info(f"Cleared all restrictions on page {page_id}")
            return

        payload = [
            {
                "operation": operation,
                "restrictions": {
                    "user": [
                        {"type": "known", "accountId": aid} for aid in account_ids
                    ],
                    "group": [],
                },
            }
        ]
        self._request("POST", v1_url, json=payload)
        logger.info(
            f"Set {operation} restriction on page {page_id} to {len(account_ids)} user(s)"
        )

    def upload_attachment(
        self,
        page_id: str,
        file_path: str,
        comment: str = "",
        filename: str | None = None,
    ) -> dict[str, Any]:
        import mimetypes
        import os

        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")

        filename = filename or path.name
        media_type, _ = mimetypes.guess_type(filename)
        if not media_type:
            media_type = "application/octet-stream"

        base_url = (
            f"https://{self.domain}/wiki/rest/api/content/{page_id}/child/attachment"
        )

        existing_id = None
        try:
            check_data = self._request(
                "GET",
                base_url,
                params={"filename": filename, "expand": "version"},
            )
            results = check_data.get("results", [])
            if results:
                existing_id = results[0]["id"]
        except ConfluenceAPIError:
            pass

        def _post_upload(target_url: str) -> requests.Response:
            with open(path, "rb") as fh:
                files = {"file": (filename, fh, media_type)}
                data = {"comment": comment} if comment else {}
                return self._request_multipart(
                    "POST",
                    target_url,
                    files=files,
                    data=data,
                )

        upload_url = f"{base_url}/{existing_id}/data" if existing_id else base_url
        try:
            response = _post_upload(upload_url)
        except ConfluenceAPIError:
            if existing_id:
                raise
            existing_id = self._find_attachment_id(base_url, filename)
            if not existing_id:
                raise
            response = _post_upload(f"{base_url}/{existing_id}/data")

        raw = response.json()
        attachments = raw.get("results", [raw]) if isinstance(raw, dict) else [raw]
        att = attachments[0] if attachments else raw

        att_id = att.get("id", "")
        att_title = att.get("title", filename)
        ext = att.get("extensions", {})
        download_path = att.get("_links", {}).get("download", "")
        download_url = (
            f"https://{self.domain}/wiki{download_path}" if download_path else ""
        )

        file_id = ext.get("fileId", "")
        if not file_id and att_id:
            try:
                v2_att = self._request("GET", f"{self.base_url}/attachments/{att_id}")
                file_id = v2_att.get("fileId", "")
            except ConfluenceAPIError:
                file_id = ""

        logger.info(f"Uploaded attachment '{filename}' (id={att_id}) to page {page_id}")
        return {
            "id": att_id,
            "fileId": file_id,
            "collection": f"contentId-{page_id}",
            "title": att_title,
            "filename": filename,
            "size": os.path.getsize(path),
            "mediaType": ext.get("mediaType", media_type),
            "download_url": download_url,
        }

    def list_attachments(self, page_id: str) -> list[dict[str, Any]]:
        url = f"https://{self.domain}/wiki/rest/api/content/{page_id}/child/attachment"
        results: list[dict[str, Any]] = []
        start = 0
        while True:
            data = self._request("GET", url, params={"limit": 200, "start": start})
            batch = data.get("results", [])
            results.extend(batch)
            if not batch or not data.get("_links", {}).get("next"):
                return results
            start += len(batch)

    def download_attachment(self, page_id: str, attachment_id: str) -> bytes:
        url = (
            f"https://{self.domain}/wiki/rest/api/content/{page_id}"
            f"/child/attachment/{attachment_id}/download"
        )
        try:
            response = self._session.get(url, headers={"Accept": "*/*"}, timeout=60)
        except requests.exceptions.RequestException as e:
            raise ConfluenceAPIError(f"Download failed: {e}") from e
        if response.status_code != 200:
            self._raise_api_error(response)
        return response.content

    def _find_attachment_id(self, base_url: str, filename: str) -> str | None:
        try:
            data = self._request("GET", base_url, params={"limit": 200})
        except ConfluenceAPIError:
            return None
        if not isinstance(data, dict):
            return None
        for item in data.get("results", []):
            if item.get("title") == filename and item.get("id"):
                return str(item["id"])
        return None

    def _appearance_url(self, page_id: str) -> str:
        return f"https://{self.domain}/wiki/rest/api/content/{page_id}/property/content-appearance-published"

    def get_page_appearance(self, page_id: str) -> str | None:
        try:
            value = self._request("GET", self._appearance_url(page_id)).get("value")
        except NotFoundError:
            return None
        return value if isinstance(value, str) else None

    def set_page_appearance(self, page_id: str, width: str) -> dict[str, Any]:
        url = self._appearance_url(page_id)
        try:
            existing = self._request("GET", url)
            version = existing.get("version", {}).get("number", 1)
            return self._request(
                "PUT",
                url,
                json={
                    "key": "content-appearance-published",
                    "value": width,
                    "version": {"number": version + 1},
                },
            )
        except ConfluenceAPIError:
            post_url = f"https://{self.domain}/wiki/rest/api/content/{page_id}/property"
            return self._request(
                "POST",
                post_url,
                json={"key": "content-appearance-published", "value": width},
            )


    def add_page_labels(self, page_id: str, labels: list[str]) -> list[dict[str, Any]]:
        v1_url = f"https://{self.domain}/wiki/rest/api/content/{page_id}/label"
        body = [{"name": label, "prefix": "global"} for label in labels]
        resp = self._request("POST", v1_url, json=body)
        return resp.get("results", [])

    def get_page_labels(self, page_id: str) -> list[dict[str, Any]]:
        v1_url = f"https://{self.domain}/wiki/rest/api/content/{page_id}/label"
        resp = self._request("GET", v1_url)
        return resp.get("results", [])

    def remove_page_label(self, page_id: str, label_name: str) -> bool:
        v1_url = (
            f"https://{self.domain}/wiki/rest/api/content/{page_id}/label/{label_name}"
        )
        self._request("DELETE", v1_url)
        return True


    def get_page_comments(
        self,
        page_id: str,
        limit: int = 25,
        body_format: str = "atlas_doc_format",
    ) -> list[dict[str, Any]]:
        v1_url = f"https://{self.domain}/wiki/rest/api/content/{page_id}/child/comment"
        resp = self._request(
            "GET", v1_url, params={"limit": limit, "expand": f"body.{body_format}"}
        )
        return resp.get("results", [])

    def add_page_comment(
        self,
        page_id: str,
        body_value: str,
        body_format: str = "atlas_doc_format",
    ) -> dict[str, Any]:
        v1_url = f"https://{self.domain}/wiki/rest/api/content"
        return self._request(
            "POST",
            v1_url,
            json={
                "type": "comment",
                "container": {"id": page_id, "type": "page", "status": "current"},
                "body": {
                    body_format: {
                        "value": body_value,
                        "representation": body_format,
                    }
                },
            },
        )


    def list_spaces(
        self, limit: int = 25, space_type: str | None = None
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"limit": min(limit, 250)}
        if space_type:
            params["type"] = space_type
        resp = self._request("GET", f"{self.base_url}/spaces", params=params)
        return resp.get("results", [])

    def find_users(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        quoted = '"' + query.replace("\\", "\\\\").replace('"', '\\"') + '"'
        resp = self._request(
            "GET",
            f"https://{self.domain}/wiki/rest/api/search/user",
            params={"cql": f"user.fullname ~ {quoted}", "limit": limit},
        )
        users = []
        for item in resp.get("results", []):
            user = item.get("user") or {}
            if user.get("accountId"):
                users.append(
                    {"account_id": user["accountId"], "name": user.get("displayName"), "email": user.get("email")}
                )
        return users

    CONTENT_ENDPOINTS = ("pages", "whiteboards", "databases", "folders", "embeds")

    def find_content(self, content_id: str) -> tuple[str, str] | None:
        for endpoint in self.CONTENT_ENDPOINTS:
            try:
                item = self._request("GET", f"{self.base_url}/{endpoint}/{content_id}")
            except ConfluenceAPIError:
                continue
            return endpoint, item.get("title", content_id)
        return None

    def delete_page(self, page_id: str) -> bool:
        self._request("DELETE", f"{self.base_url}/pages/{page_id}")
        logger.info(f"Deleted page {page_id} from Confluence")
        return True


    _CONTENT_TYPE_ENDPOINTS = {
        "whiteboard": "whiteboards",
        "database": "databases",
        "embed": "embeds",
        "folder": "folders",
    }

    def _content_endpoint(self, content_type: str) -> str:
        endpoint = self._CONTENT_TYPE_ENDPOINTS.get(content_type)
        if not endpoint:
            types = ", ".join(sorted(self._CONTENT_TYPE_ENDPOINTS))
            raise ValueError(f"Unsupported content type: {content_type}. Use: {types}")
        return endpoint

    def create_content(
        self,
        content_type: str,
        space_id: str,
        title: str,
        parent_id: str | None = None,
        embed_url: str | None = None,
        template_key: str | None = None,
        private: bool = False,
    ) -> dict[str, Any]:
        endpoint = self._content_endpoint(content_type)

        payload: dict[str, Any] = {"spaceId": space_id, "title": title}
        if parent_id:
            payload["parentId"] = parent_id

        if content_type == "embed" and embed_url:
            payload["embedUrl"] = embed_url
        if content_type == "whiteboard" and template_key:
            payload["templateKey"] = template_key

        params: dict[str, str] = {}
        if private and content_type in ("whiteboard", "database"):
            params["private"] = "true"

        return self._request(
            "POST", f"{self.base_url}/{endpoint}", json=payload, params=params or None
        )

    def delete_content(self, content_type: str, content_id: str) -> bool:
        endpoint = self._content_endpoint(content_type)
        self._request("DELETE", f"{self.base_url}/{endpoint}/{content_id}")
        logger.info(f"Deleted {content_type} {content_id}")
        return True

    def get_page_descendants(self, page_id: str) -> list[dict[str, Any]]:
        all_descendants = []
        pages_to_process = [page_id]
        processed = set()

        while pages_to_process:
            current_id = pages_to_process.pop(0)
            if current_id in processed:
                continue
            processed.add(current_id)

            cursor = None
            while True:
                params = {"limit": 250}
                if cursor:
                    params["cursor"] = cursor

                try:
                    response = self._request_with_retry(
                        "GET",
                        f"{self.base_url}/pages/{current_id}/children",
                        params=params,
                    )
                except ConfluenceAPIError as e:
                    if e.status_code in (403, 404):
                        logger.warning(
                            f"Cannot access children of page {current_id}: {e}"
                        )
                        break
                    raise

                children = response.get("results", [])
                for child in children:
                    child_id = child.get("id")
                    if child_id and child_id not in processed:
                        child["parentId"] = current_id
                        all_descendants.append(child)
                        pages_to_process.append(child_id)

                next_link = response.get("_links", {}).get("next")
                if not next_link or "?cursor=" not in next_link:
                    break
                cursor = next_link.split("?cursor=")[1].split("&")[0]

        return all_descendants

    def search_pages(
        self,
        query: str,
        *,
        limit: int = 10,
        cursor: str | None = None,
        space: str | None = None,
        order_by: str | None = None,
    ) -> dict[str, Any]:
        if not query.strip():
            raise ValueError("Search query cannot be empty")
        if not 1 <= limit <= 50:
            raise ValueError(f"Limit must be between 1 and 50, got: {limit}")

        url = f"https://{self.domain}/wiki/rest/api/search"
        params = {"cql": self._build_search_cql(query, space, order_by), "limit": limit}
        if cursor:
            params["cursor"] = cursor
        response = self._parse_search_response(self._request("GET", url, params=params), query)
        if cursor:
            return response

        title_cql = self._build_search_cql(query, space, order_by, field="title")
        titles = self._parse_search_response(
            self._request("GET", url, params={"cql": title_cql, "limit": limit}), query
        )["results"]
        wanted = query.strip().lower()
        titles.sort(key=lambda r: (r.get("title") or "").strip().lower() != wanted)
        seen = {r["page_id"] for r in titles}
        merged = titles + [r for r in response["results"] if r["page_id"] not in seen]
        response["results"] = merged[:limit]
        response["returned_count"] = len(response["results"])
        return response

    def _build_search_cql(
        self, query: str, space: str | None, order_by: str | None, field: str = "text"
    ) -> str:
        def quote(value: str) -> str:
            return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

        cql = f"{field} ~ {quote(query)} and type = page"
        if space:
            cql += f" and space = {quote(space)}"
        if order_by:
            cql += f" order by {order_by} desc"
        return cql

    def _parse_search_response(self, api_response: dict, original_query: str) -> dict:
        results = []
        for item in api_response.get("results", []):
            content = item.get("content", {})
            space = content.get("space", {})
            results.append(
                {
                    "page_id": content.get("id"),
                    "title": content.get("title"),
                    "space_key": space.get("key"),
                    "space_name": space.get("name"),
                    "url": f"https://{self.domain}/wiki{item.get('url', '')}",
                    "excerpt": item.get("excerpt", ""),
                    "score": item.get("score"),
                    "last_modified": item.get("lastModified"),
                }
            )

        links = api_response.get("_links", {})
        next_link = links.get("next", "")
        next_cursor = next_link.split("cursor=")[-1] if "cursor=" in next_link else None

        return {
            "query": original_query,
            "results": results,
            "total_count": api_response.get("totalSize", 0),
            "returned_count": len(results),
            "has_more": next_cursor is not None,
            "next_cursor": next_cursor,
            "search_duration_ms": api_response.get("searchDuration"),
        }
