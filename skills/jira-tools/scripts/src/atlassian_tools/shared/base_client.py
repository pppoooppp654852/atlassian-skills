from __future__ import annotations

import base64
import logging
from typing import Any, NoReturn, TypeVar

import requests

from .exceptions import AtlassianAPIError

_ClientT = TypeVar("_ClientT", bound="BaseAtlassianClient")

logger = logging.getLogger(__name__)


class BaseAtlassianClient:
    default_error_class: type[AtlassianAPIError] = AtlassianAPIError
    error_map: dict[int, type[AtlassianAPIError]] = {}


    @classmethod
    def _api_base_url(cls, domain: str) -> str:
        raise NotImplementedError

    @classmethod
    def _oauth_api_base_url(cls, cloud_id: str) -> str:
        raise NotImplementedError

    def _is_empty_response(self, method: str, response: requests.Response) -> bool:
        return method == "DELETE" or not response.content


    def __init__(self, domain: str, email: str, api_token: str) -> None:
        self.base_url = self._api_base_url(domain)
        self.domain = domain
        self._session = requests.Session()
        self._session.headers.update(self._make_headers(email, api_token))

    @property
    def headers(self) -> dict[str, str]:
        return dict(self._session.headers)

    @classmethod
    def from_credentials(cls: type[_ClientT], creds: Any) -> _ClientT:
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
        auth = base64.b64encode(f"{email}:{api_token}".encode("ascii")).decode("ascii")
        return {
            "Authorization": f"Basic {auth}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }


    def _request(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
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
        error_class = self.error_map.get(response.status_code, self.default_error_class)
        message = f"API error {response.status_code}: {response.text[:200]}"
        raise error_class(message, response.status_code, response.text)

