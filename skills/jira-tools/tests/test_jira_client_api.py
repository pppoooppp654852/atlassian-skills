"""Unit tests for JiraClient API methods with mocked HTTP.

Mirrors test_confluence_client_api.py on the Jira side. Covers:

- get_issue / create_issue / update_issue / delete_issue
- add_comment (ADF conversion happens client-side)
- get_transitions / transition_issue
- get_issue_types / search_issues / search_children
- Attachment upload (multipart Content-Type contract)
- 204 empty-body decoding
- Error mapping (400/401/403/404/409 -> specific subclasses)
"""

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


# ──────────────────────────────────────────────
# Error mapping
# ──────────────────────────────────────────────


class TestErrorMapping:
    @pytest.mark.parametrize(
        "status,expected",
        [
            (400, ValidationError),
            (401, AuthenticationError),
            (403, JiraPerm),
            (404, NotFoundError),
            (409, ConflictError),
            (500, JiraAPIError),  # falls through to default
        ],
    )
    @responses.activate
    def test_status_maps_to_exception(
        self, client: JiraClient, status: int, expected: type[Exception]
    ) -> None:
        responses.add(responses.GET, f"{BASE}/issue/X-1", status=status, body="err")
        with pytest.raises(expected):
            client.get_issue("X-1")


# ──────────────────────────────────────────────
# Empty body handling (204 + DELETE)
# ──────────────────────────────────────────────


class TestEmptyResponse:
    @responses.activate
    def test_204_does_not_raise(self, client: JiraClient) -> None:
        """Jira returns 204 for transitions / watchers / delete. _request
        must decode that to {} rather than try to parse JSON -- otherwise
        json.loads raises on an empty body. transition_issue has no
        return value but its call path exercises the 204 branch."""
        responses.add(
            responses.POST,
            f"{BASE}/issue/X-1/transitions",
            status=204,
        )
        client.transition_issue("X-1", "11")  # must not raise
        assert len(responses.calls) == 1

    @responses.activate
    def test_delete_issue_on_204(self, client: JiraClient) -> None:
        responses.add(responses.DELETE, f"{BASE}/issue/X-1", status=204)
        client.delete_issue("X-1")  # must not raise
        assert len(responses.calls) == 1


# ──────────────────────────────────────────────
# get_issue / search / transitions
# ──────────────────────────────────────────────


class TestReadOps:
    @responses.activate
    def test_get_issue_returns_payload(self, client: JiraClient) -> None:
        responses.add(
            responses.GET,
            f"{BASE}/issue/X-1",
            json={"key": "X-1", "id": "1", "fields": {"summary": "T"}},
            status=200,
        )
        issue = client.get_issue("X-1")
        assert issue["key"] == "X-1"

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
    def test_get_transitions(self, client: JiraClient) -> None:
        responses.add(
            responses.GET,
            f"{BASE}/issue/X-1/transitions",
            json={"transitions": [{"id": "11", "name": "To Do"}]},
            status=200,
        )
        transitions = client.get_transitions("X-1")
        assert len(transitions) == 1
        assert transitions[0]["name"] == "To Do"

    @responses.activate
    def test_transition_issue_posts_id(self, client: JiraClient) -> None:
        responses.add(responses.POST, f"{BASE}/issue/X-1/transitions", status=204)
        client.transition_issue("X-1", "21")

        sent_body = responses.calls[0].request.body
        assert b'"id": "21"' in sent_body

    @responses.activate
    def test_get_issue_types(self, client: JiraClient) -> None:
        """get_issue_types returns the `issuetypes` list from the first
        project in createmeta."""
        responses.add(
            responses.GET,
            f"{BASE}/issue/createmeta",
            json={
                "projects": [
                    {
                        "key": "X",
                        "issuetypes": [
                            {"id": "1", "name": "Task"},
                            {"id": "2", "name": "Bug"},
                        ],
                    }
                ]
            },
            status=200,
        )
        types = client.get_issue_types("X")
        assert len(types) == 2

    @responses.activate
    def test_get_issue_types_empty_when_no_projects(self, client: JiraClient) -> None:
        responses.add(
            responses.GET,
            f"{BASE}/issue/createmeta",
            json={"projects": []},
            status=200,
        )
        assert client.get_issue_types("X") == []


# ──────────────────────────────────────────────
# Write ops: create / update / add_comment
# ──────────────────────────────────────────────


class TestWriteOps:
    @responses.activate
    def test_create_issue_payload_shape(self, client: JiraClient) -> None:
        """Payload structure: `fields.project.key`, `fields.issuetype.id`,
        `fields.summary`, plus any **extra_fields merged under fields."""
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
        # notifyUsers default is True.
        assert sent.params.get("notifyUsers") == "true"

    @responses.activate
    def test_update_issue_notify_users_false(self, client: JiraClient) -> None:
        responses.add(responses.PUT, f"{BASE}/issue/X-1", status=204)
        client.update_issue("X-1", {"summary": "New"}, notify_users=False)

        assert responses.calls[0].request.params.get("notifyUsers") == "false"

    @responses.activate
    def test_add_comment_converts_markdown_to_adf(self, client: JiraClient) -> None:
        """The helper pipes markdown through `markdown_to_adf` so
        callers can pass plain text."""
        responses.add(
            responses.POST,
            f"{BASE}/issue/X-1/comment",
            json={"id": "cmt-1"},
            status=201,
        )

        client.add_comment("X-1", "# Heading\nbody")

        body = responses.calls[0].request.body
        assert b'"type": "doc"' in body  # ADF shape

    @responses.activate
    def test_delete_issue(self, client: JiraClient) -> None:
        responses.add(responses.DELETE, f"{BASE}/issue/X-1", status=204)
        client.delete_issue("X-1")
        assert responses.calls[0].request.method == "DELETE"


# ──────────────────────────────────────────────
# Multipart attachment upload
# ──────────────────────────────────────────────


class TestAttachmentUpload:
    @responses.activate
    def test_upload_sends_multipart_and_csrf_header(
        self, client: JiraClient, tmp_path: Path
    ) -> None:
        """The Jira attachment endpoint requires multipart body AND the
        anti-CSRF `X-Atlassian-Token: no-check` header. Must not send
        JSON Content-Type from the session."""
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


# ──────────────────────────────────────────────
# User search + assign (v2.1.0)
# ──────────────────────────────────────────────


class TestUserOps:
    @responses.activate
    def test_search_users_returns_list(self, client: JiraClient) -> None:
        responses.add(
            responses.GET,
            f"{BASE}/user/search",
            json=[
                {"accountId": "712020:aaa", "displayName": "Alice", "active": True},
                {"accountId": "712020:bbb", "displayName": "Bob", "active": True},
            ],
            status=200,
        )
        users = client.search_users("a@b.com")
        assert len(users) == 2
        assert users[0]["accountId"] == "712020:aaa"

    @responses.activate
    def test_search_users_handles_non_list_response(self, client: JiraClient) -> None:
        """If Jira returns a dict (e.g. on certain error edges) we must
        not raise — return an empty list so the resolver can give a
        clean 'no match' error."""
        responses.add(
            responses.GET,
            f"{BASE}/user/search",
            json={"errorMessages": []},
            status=200,
        )
        users = client.search_users("nobody")
        assert users == []

    @responses.activate
    def test_assign_issue_puts_accountid(self, client: JiraClient) -> None:
        """Must use the dedicated PUT /issue/{key}/assignee endpoint
        with a single-field payload — not a generic fields update."""
        responses.add(
            responses.PUT,
            f"{BASE}/issue/X-1/assignee",
            status=204,
        )
        client.assign_issue("X-1", "712020:aaa")
        body = responses.calls[0].request.body
        assert body is not None
        # Body should serialize {"accountId": "712020:aaa"}
        assert b"712020:aaa" in (body if isinstance(body, bytes) else body.encode())
        assert b"accountId" in (body if isinstance(body, bytes) else body.encode())

    @responses.activate
    def test_assign_issue_unassign_sends_null(self, client: JiraClient) -> None:
        """Passing None unassigns. JSON null serializes correctly."""
        responses.add(
            responses.PUT,
            f"{BASE}/issue/X-1/assignee",
            status=204,
        )
        client.assign_issue("X-1", None)
        body = responses.calls[0].request.body
        assert b"null" in (body if isinstance(body, bytes) else body.encode())


# ──────────────────────────────────────────────
# Priorities (v2.1.0)
# ──────────────────────────────────────────────


class TestPriorities:
    @responses.activate
    def test_get_priorities_single_page(self, client: JiraClient) -> None:
        responses.add(
            responses.GET,
            f"{BASE}/priority/search",
            json={
                "values": [
                    {"id": "1", "name": "P0", "description": "Critical"},
                    {"id": "2", "name": "P1"},
                ],
                "isLast": True,
            },
            status=200,
        )
        priorities = client.get_priorities()
        assert [p["name"] for p in priorities] == ["P0", "P1"]

    @responses.activate
    def test_get_priorities_paginated(self, client: JiraClient) -> None:
        """Two-page response: client must follow until isLast == True."""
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
        """Defends against a malformed `{values:[], isLast:false}` tail
        page that would otherwise cause the pagination loop to spin
        forever. `responses` blocks unmatched requests, so an infinite
        loop here would surface as a flooded mock or a hang; we assert a
        single call and a clean empty result."""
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
    def test_get_project_priorities_from_createmeta(self, client: JiraClient) -> None:
        responses.add(
            responses.GET,
            f"{BASE}/issue/createmeta",
            json={
                "projects": [
                    {
                        "issuetypes": [
                            {
                                "fields": {
                                    "priority": {
                                        "allowedValues": [
                                            {"id": "1", "name": "P0"},
                                            {"id": "2", "name": "P1"},
                                            {"id": "3", "name": "P2"},
                                        ]
                                    }
                                }
                            }
                        ]
                    }
                ]
            },
            status=200,
        )
        priorities = client.get_project_priorities("PROJ")
        assert [p["name"] for p in priorities] == ["P0", "P1", "P2"]

    @responses.activate
    def test_get_project_priorities_falls_back_to_site(
        self, client: JiraClient
    ) -> None:
        """When createmeta exposes no priority field, fall back to /priority/search."""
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
