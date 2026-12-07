"""Tests that both API clients use a requests.Session for connection reuse.

The concrete behaviour we care about:
- Basic-auth construction creates a Session and installs the auth headers
  on it.
- OAuth construction (`from_credentials` path) also gets a Session.
- `_request` flows through the session, so a monkey-patched session
  sees every call.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
import requests
from atlassian_tools.confluence_client.client import ConfluenceClient
from atlassian_tools.jira_client.client import JiraClient

# ──────────────────────────────────────────────
# Session creation
# ──────────────────────────────────────────────


class TestSessionInstalled:
    def test_confluence_basic_auth_installs_session(self) -> None:
        c = ConfluenceClient("x.atlassian.net", "a@b", "tok")
        assert isinstance(c._session, requests.Session)
        # Auth header must live on the session so every call inherits it.
        assert c._session.headers.get("Authorization", "").startswith("Basic ")

    def test_jira_basic_auth_installs_session(self) -> None:
        c = JiraClient("x.atlassian.net", "a@b", "tok")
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

    def test_jira_oauth_installs_session(self) -> None:
        creds = SimpleNamespace(
            auth_type="oauth",
            cloud_id="cid",
            site_url="https://x.atlassian.net",
            access_token="oauth-token",
        )
        c = JiraClient.from_credentials(creds)
        assert isinstance(c._session, requests.Session)
        assert c._session.headers.get("Authorization") == "Bearer oauth-token"


# ──────────────────────────────────────────────
# _request routes through the session
# ──────────────────────────────────────────────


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

    # Replace the session with a mock that captures calls. Restoring isn't
    # needed -- the client is local to this test.
    fake_session = MagicMock(spec=requests.Session)
    fake_session.request.return_value = _fake_response()
    fake_session.headers = client._session.headers  # preserve headers
    client._session = fake_session

    client._request("GET", "https://example/endpoint")

    assert fake_session.request.called
    # The legacy code path passed `headers=self.headers` per call; the
    # session-based path must NOT, because headers now live on the
    # session. Verify no kwarg `headers` for plain JSON requests.
    call = fake_session.request.call_args
    assert "headers" not in call.kwargs


# ──────────────────────────────────────────────
# Multipart must drop Content-Type so urllib3 can set the boundary
# ──────────────────────────────────────────────


def test_confluence_multipart_drops_content_type() -> None:
    """Session keeps `Content-Type: application/json` by default; multipart
    uploads must explicitly set it to None so requests skips the header
    and urllib3 can generate the multipart boundary."""
    client = ConfluenceClient("x.atlassian.net", "a@b", "tok")
    fake_session = MagicMock(spec=requests.Session)
    fake_response = _fake_response(status=200)
    fake_session.request.return_value = fake_response
    fake_session.headers = client._session.headers
    client._session = fake_session

    client._request_multipart(
        "POST",
        "https://x/api/v2/upload",
        files={"file": ("a.bin", b"data", "application/octet-stream")},
    )

    call_headers = fake_session.request.call_args.kwargs["headers"]
    # Explicit None -- not absent -- is what tells requests to drop the
    # session default. Absent would inherit `application/json`.
    assert "Content-Type" in call_headers
    assert call_headers["Content-Type"] is None
    assert call_headers.get("X-Atlassian-Token") == "no-check"


def test_jira_attachment_upload_drops_content_type(tmp_path: Any) -> None:
    """Same invariant for the Jira attachment path."""
    client = JiraClient("x.atlassian.net", "a@b", "tok")
    fake_session = MagicMock(spec=requests.Session)
    fake_response = _fake_response(status=200, json_data=[{"id": "1"}])
    fake_session.post.return_value = fake_response
    fake_session.headers = client._session.headers
    client._session = fake_session

    file = tmp_path / "x.txt"
    file.write_bytes(b"data")

    client.upload_attachment("PROJ-1", str(file))

    call_headers = fake_session.post.call_args.kwargs["headers"]
    assert "Content-Type" in call_headers
    assert call_headers["Content-Type"] is None
    assert call_headers.get("X-Atlassian-Token") == "no-check"
