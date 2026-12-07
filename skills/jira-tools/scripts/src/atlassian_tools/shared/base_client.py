"""Shared base for Confluence/Jira REST API clients.

Before this module, both `ConfluenceClient` and `JiraClient` carried
character-for-character copies of `from_credentials`, `_make_headers`,
`_request`, and `_raise_api_error` -- about 120 duplicated lines whose
drift would have been invisible in review. Pulling the plumbing down
here lets each platform keep only what genuinely differs (API version
string, error map, and for Jira, an extra empty-body status code).
"""

from __future__ import annotations

import base64
import logging
from typing import Any, NoReturn, TypeVar

import requests

from .exceptions import AtlassianAPIError

# Return-type variable for classmethod factories so subclasses do not
# need to re-declare `from_credentials` just to refine the return type.
_ClientT = TypeVar("_ClientT", bound="BaseAtlassianClient")

logger = logging.getLogger(__name__)


class BaseAtlassianClient:
    """Shared HTTP plumbing for Atlassian REST API clients.

    Subclasses override:
    - `_api_base_url(domain)` -- REST API base URL shape (Confluence's
      v2 path differs from Jira's v3).
    - `_oauth_api_base_url(cloud_id)` -- OAuth proxy URL shape.
    - `default_error_class` -- class to raise when status is not in
      the error map.
    - `error_map` -- status_code -> subclass of AtlassianAPIError.

    Subclasses may additionally override `_is_empty_response` -- the
    default handles the common "DELETE returns nothing" case and the
    "content is empty" catch-all. Jira returns 204 No Content for
    transitions and watchers, so its client overrides to add that.
    """

    default_error_class: type[AtlassianAPIError] = AtlassianAPIError
    error_map: dict[int, type[AtlassianAPIError]] = {}

    # ---- Subclass hooks -----------------------------------------------

    @classmethod
    def _api_base_url(cls, domain: str) -> str:
        raise NotImplementedError

    @classmethod
    def _oauth_api_base_url(cls, cloud_id: str) -> str:
        raise NotImplementedError

    def _is_empty_response(self, method: str, response: requests.Response) -> bool:
        """Return True when a 2xx response should decode to `{}`.

        DELETE has no body, and any call may return an empty body on
        success (e.g., some PUT endpoints). Subclasses may add extra
        status codes (Jira's 204).
        """
        return method == "DELETE" or not response.content

    # ---- Construction -------------------------------------------------

    def __init__(self, domain: str, email: str, api_token: str) -> None:
        """Basic-auth construction.

        OAuth callers use `from_credentials` which bypasses this
        constructor via `cls.__new__` to avoid carrying throwaway email
        / token arguments.
        """
        self.base_url = self._api_base_url(domain)
        self.domain = domain
        # Persistent HTTP session so TCP connections stay warm across
        # bulk operations (recursive retrieve, backup). Auth lives on
        # the session so every request inherits it.
        self._session = requests.Session()
        self._session.headers.update(self._make_headers(email, api_token))

    @property
    def headers(self) -> dict[str, str]:
        """Snapshot of session headers as a plain dict.

        Callers may freely mutate the returned dict (multipart paths
        copy-and-strip Content-Type). Writes do NOT propagate back to
        the session -- `self._session.headers` is the single writer.
        """
        return dict(self._session.headers)

    @classmethod
    def from_credentials(cls: type[_ClientT], creds: Any) -> _ClientT:
        """Create a client from AtlassianCredentials (OAuth or Basic).

        OAuth path bypasses `__init__` so we do not need dummy
        email/token values; instead we populate base_url / domain /
        session directly.

        Return type is bound to `cls` so callers of
        `ConfluenceClient.from_credentials(...)` see a `ConfluenceClient`
        (and likewise Jira), not the `BaseAtlassianClient` base.
        """
        if creds.auth_type == "oauth":
            instance = cls.__new__(cls)
            instance.base_url = cls._oauth_api_base_url(creds.cloud_id)
            site = creds.site_url or ""
            instance.domain = site.replace("https://", "").replace("http://", "")
            instance._session = requests.Session()
            instance._session.headers.update(
                {
                    "Authorization": f"Bearer {creds.access_token}",
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                }
            )
            return instance
        return cls(creds.domain, creds.email, creds.api_token)

    @staticmethod
    def _make_headers(email: str, api_token: str) -> dict[str, str]:
        """Build Basic-auth + JSON headers."""
        auth = base64.b64encode(f"{email}:{api_token}".encode("ascii")).decode("ascii")
        return {
            "Authorization": f"Basic {auth}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    # ---- HTTP plumbing ------------------------------------------------

    def _request(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        """Issue an HTTP request through the session and decode JSON.

        Raises a subclass of `AtlassianAPIError` on non-2xx responses.
        Returns `{}` when the response body is empty per
        `_is_empty_response`.
        """
        try:
            response = self._session.request(method, url, **kwargs)
            response.raise_for_status()
            if self._is_empty_response(method, response):
                return {}
            return response.json()
        except requests.exceptions.HTTPError:
            self._raise_api_error(response)
        except requests.exceptions.RequestException as e:
            raise self.default_error_class(f"Request failed: {e}") from e

    def _raise_api_error(self, response: requests.Response) -> NoReturn:
        """Map status_code to an exception class and raise."""
        error_class = self.error_map.get(response.status_code, self.default_error_class)
        message = f"API error {response.status_code}: {response.text[:200]}"
        raise error_class(message, response.status_code, response.text)

    def close(self) -> None:
        """Release the session's connection pool.

        CLI processes exit after each invocation and the OS reclaims
        sockets, so this matters only for long-running imports of the
        client. Exposed as a public method so callers can clean up
        without reaching into `_session`.
        """
        self._session.close()

    def __enter__(self: _ClientT) -> _ClientT:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
