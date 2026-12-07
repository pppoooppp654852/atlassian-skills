from __future__ import annotations

from pathlib import Path

import pytest
import responses
from atlassian_tools.jira_client.client import JiraClient
from atlassian_tools.jira_client.exceptions import (
    AuthenticationError,
    ConflictError,
    JiraAPIError,
    NotFoundError,
    ValidationError,
)
from atlassian_tools.jira_client.exceptions import (
    PermissionError as JiraPerm,
)

DOMAIN = "test.atlassian.net"
BASE = f"https://{DOMAIN}/rest/api/3"


@pytest.fixture()
def client() -> JiraClient:
    return JiraClient(domain=DOMAIN, email="a@b.com", api_token="tok")


class TestErrorMapping:
    @pytest.mark.parametrize(
        "status,expected",
        [
            (400, ValidationError),
            (401, AuthenticationError),
            (403, JiraPerm),
            (404, NotFoundError),
            (409, ConflictError),
            (500, JiraAPIError),
        ],
    )
    @responses.activate
    def test_status_maps_to_exception(
        self, client: JiraClient, status: int, expected: type[Exception]
    ) -> None:
        responses.add(responses.GET, f"{BASE}/issue/X-1", status=status, body="err")
        with pytest.raises(expected):
            client.get_issue("X-1")


class TestReadOps:
    @responses.activate
    def test_search_issues_sends_jql(self, client: JiraClient) -> None:
        responses.add(
            responses.GET,
            f"{BASE}/search/jql",
            json={"issues": [], "total": 0},
            status=200,
        )
        client.search_issues("project = X")
        assert responses.calls[0].request.params["jql"] == "project = X"

    @responses.activate
    def test_transition_issue_posts_id(self, client: JiraClient) -> None:
        responses.add(responses.POST, f"{BASE}/issue/X-1/transitions", status=204)
        client.transition_issue("X-1", "21")

        sent_body = responses.calls[0].request.body
        assert b'"id": "21"' in sent_body

    @responses.activate
    def test_get_issue_types_empty_when_no_projects(self, client: JiraClient) -> None:
        responses.add(
            responses.GET,
            f"{BASE}/issue/createmeta",
            json={"projects": []},
            status=200,
        )
        assert client.get_issue_types("X") == []


class TestWriteOps:
    @responses.activate
    def test_create_issue_payload_shape(self, client: JiraClient) -> None:
        responses.add(
            responses.POST,
            f"{BASE}/issue",
            json={"key": "X-1", "id": "1"},
            status=201,
        )
        client.create_issue(
            project_key="X",
            issue_type_id="2",
            summary="New",
            description={"type": "doc", "version": 1, "content": []},
            assignee={"accountId": "me"},
        )

        body = responses.calls[0].request.body
        assert b'"project": {"key": "X"}' in body
        assert b'"issuetype": {"id": "2"}' in body
        assert b'"summary": "New"' in body

    @responses.activate
    def test_update_issue_sends_put(self, client: JiraClient) -> None:
        responses.add(responses.PUT, f"{BASE}/issue/X-1", status=204)

        client.update_issue("X-1", {"summary": "New"})

        sent = responses.calls[0].request
        assert b'"summary": "New"' in sent.body
        assert sent.params.get("notifyUsers") == "true"

    @responses.activate
    def test_update_issue_notify_users_false(self, client: JiraClient) -> None:
        responses.add(responses.PUT, f"{BASE}/issue/X-1", status=204)
        client.update_issue("X-1", {"summary": "New"}, notify_users=False)

        assert responses.calls[0].request.params.get("notifyUsers") == "false"

    @responses.activate
    def test_add_comment_converts_markdown_to_adf(self, client: JiraClient) -> None:
        responses.add(
            responses.POST,
            f"{BASE}/issue/X-1/comment",
            json={"id": "cmt-1"},
            status=201,
        )

        client.add_comment("X-1", "# Heading\nbody")

        body = responses.calls[0].request.body
        assert b'"type": "doc"' in body

class TestAttachmentUpload:
    @responses.activate
    def test_upload_sends_multipart_and_csrf_header(
        self, client: JiraClient, tmp_path: Path
    ) -> None:
        responses.add(
            responses.POST,
            f"{BASE}/issue/X-1/attachments",
            json=[{"id": "att-1", "filename": "f.txt"}],
            status=200,
        )
        f = tmp_path / "f.txt"
        f.write_bytes(b"content")

        client.upload_attachment("X-1", str(f))

        sent = responses.calls[0].request
        ctype = sent.headers.get("Content-Type", "")
        assert ctype.startswith("multipart/form-data")
        assert sent.headers.get("X-Atlassian-Token") == "no-check"

    def test_upload_missing_file_raises(self, client: JiraClient) -> None:
        with pytest.raises(FileNotFoundError):
            client.upload_attachment("X-1", "/does/not/exist")


class TestUserOps:
    @responses.activate
    def test_search_users_handles_non_list_response(self, client: JiraClient) -> None:
        responses.add(
            responses.GET,
            f"{BASE}/user/search",
            json={"errorMessages": []},
            status=200,
        )
        users = client.search_users("nobody")
        assert users == []

    @responses.activate
    def test_assign_issue_unassign_sends_null(self, client: JiraClient) -> None:
        responses.add(
            responses.PUT,
            f"{BASE}/issue/X-1/assignee",
            status=204,
        )
        client.assign_issue("X-1", None)
        body = responses.calls[0].request.body
        assert b"null" in (body if isinstance(body, bytes) else body.encode())


class TestPriorities:
    @responses.activate
    def test_get_priorities_paginated(self, client: JiraClient) -> None:
        responses.add(
            responses.GET,
            f"{BASE}/priority/search",
            json={
                "values": [{"id": "1", "name": "P0"}],
                "isLast": False,
            },
            status=200,
        )
        responses.add(
            responses.GET,
            f"{BASE}/priority/search",
            json={
                "values": [{"id": "2", "name": "P1"}],
                "isLast": True,
            },
            status=200,
        )
        priorities = client.get_priorities()
        assert [p["name"] for p in priorities] == ["P0", "P1"]

    @responses.activate
    def test_get_priorities_terminates_on_empty_page_even_if_islast_false(
        self, client: JiraClient
    ) -> None:
        responses.add(
            responses.GET,
            f"{BASE}/priority/search",
            json={"values": [], "isLast": False},
            status=200,
        )
        priorities = client.get_priorities()
        assert priorities == []
        assert len(responses.calls) == 1

    @responses.activate
    def test_get_project_priorities_falls_back_to_site(
        self, client: JiraClient
    ) -> None:
        responses.add(
            responses.GET,
            f"{BASE}/issue/createmeta",
            json={"projects": [{"issuetypes": [{"fields": {}}]}]},
            status=200,
        )
        responses.add(
            responses.GET,
            f"{BASE}/priority/search",
            json={"values": [{"id": "1", "name": "P0"}], "isLast": True},
            status=200,
        )
        priorities = client.get_project_priorities("PROJ")
        assert priorities[0]["name"] == "P0"
