from __future__ import annotations

import socket
import time
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
import requests
from atlassian_tools import jira_cli
from atlassian_tools.confluence_client.client import ConfluenceClient
from atlassian_tools.confluence_client.exceptions import ConfluenceAPIError
from atlassian_tools.jira_client.client import JiraClient
from atlassian_tools.shared.base_client import DEFAULT_TIMEOUT, TimeoutSession

SHORT = (1, 0.5)


@pytest.fixture
def silent_server() -> Iterator[str]:
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(8)
    yield f"http://127.0.0.1:{server.getsockname()[1]}"
    server.close()


def oauth_creds() -> SimpleNamespace:
    return SimpleNamespace(
        auth_type="oauth",
        cloud_id="cid",
        site_url="https://x.atlassian.net",
        access_token="oauth-token",
    )


@pytest.mark.parametrize("client_cls", [ConfluenceClient, JiraClient], ids=["confluence", "jira"])
def test_every_client_session_has_a_timeout(client_cls: type) -> None:
    for client in (client_cls("x.atlassian.net", "a@b", "tok"), client_cls.from_credentials(oauth_creds())):
        assert isinstance(client._session, TimeoutSession)
        assert client._session.timeout == DEFAULT_TIMEOUT


def test_a_silent_server_fails_the_request_instead_of_hanging(silent_server: str) -> None:
    client = ConfluenceClient("x.atlassian.net", "a@b", "tok")
    client._session.timeout = SHORT
    started = time.monotonic()
    with pytest.raises(ConfluenceAPIError, match="timed out"):
        client._request("GET", f"{silent_server}/wiki/api/v2/pages/1")
    assert time.monotonic() - started < 5


def test_a_silent_server_fails_an_upload_instead_of_hanging(silent_server: str) -> None:
    client = ConfluenceClient("x.atlassian.net", "a@b", "tok")
    client._session.timeout = SHORT
    started = time.monotonic()
    with pytest.raises(ConfluenceAPIError, match="timed out"):
        client._request_multipart(
            "POST",
            f"{silent_server}/wiki/rest/api/content/1/child/attachment",
            files={"file": ("flow.svg", b"<svg/>", "image/svg+xml")},
        )
    assert time.monotonic() - started < 5


def test_an_explicit_timeout_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []

    def send(self: Any, request: Any, **kwargs: Any) -> requests.Response:
        seen.append(kwargs["timeout"])
        response = requests.Response()
        response.status_code = 200
        response._content = b"{}"
        return response

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    session = TimeoutSession(timeout=(3, 4))
    session.get("https://x.atlassian.net/a")
    session.get("https://x.atlassian.net/b", timeout=60)
    assert seen == [(3, 4), 60]


def test_jira_agile_calls_have_a_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    timeouts: list[Any] = []

    def fake(*args: Any, **kwargs: Any) -> SimpleNamespace:
        timeouts.append(kwargs.get("timeout"))
        return SimpleNamespace(status_code=500, json=dict)

    monkeypatch.setattr(requests, "get", fake)
    monkeypatch.setattr(requests, "post", fake)
    client = JiraClient("x.atlassian.net", "a@b", "tok")
    jira_cli.get_project_board_id(client, "PROJ")
    jira_cli.get_active_sprints(client, 1)
    jira_cli.add_issue_to_sprint(client, 1, ["PROJ-1"])
    assert timeouts == [DEFAULT_TIMEOUT] * 3
