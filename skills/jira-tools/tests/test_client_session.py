from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
import requests
from atlassian_tools.confluence_client.client import ConfluenceClient
from atlassian_tools.jira_client.client import JiraClient


class TestSessionInstalled:
    def test_confluence_basic_auth_installs_session(self) -> None:
        c = ConfluenceClient("x.atlassian.net", "a@b", "tok")
        assert isinstance(c._session, requests.Session)
        assert c._session.headers.get("Authorization", "").startswith("Basic ")

    def test_confluence_oauth_installs_session(self) -> None:
        creds = SimpleNamespace(
            auth_type="oauth",
            cloud_id="cid",
            site_url="https://x.atlassian.net",
            access_token="oauth-token",
        )
        c = ConfluenceClient.from_credentials(creds)
        assert isinstance(c._session, requests.Session)
        assert c._session.headers.get("Authorization") == "Bearer oauth-token"

def _fake_response(status: int = 200, json_data: Any = None) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status
    resp.content = b'{"ok": true}'
    resp.json.return_value = json_data if json_data is not None else {"ok": True}
    resp.raise_for_status.return_value = None
    return resp


@pytest.mark.parametrize(
    "client_cls,ctor_args",
    [
        (ConfluenceClient, ("x.atlassian.net", "a@b", "tok")),
        (JiraClient, ("x.atlassian.net", "a@b", "tok")),
    ],
    ids=["confluence", "jira"],
)
def test_request_uses_session(client_cls: type, ctor_args: tuple[str, ...]) -> None:
    client = client_cls(*ctor_args)

    fake_session = MagicMock(spec=requests.Session)
    fake_session.request.return_value = _fake_response()
    fake_session.headers = client._session.headers
    client._session = fake_session

    client._request("GET", "https://example/endpoint")

    assert fake_session.request.called
    call = fake_session.request.call_args
    assert "headers" not in call.kwargs


