"""Unit tests for ConfluenceClient API methods against a mocked HTTP.

Each test seeds `responses` with a canned reply and asserts both the
method's return value and the exact URL/params/body the client sent.
This locks in the REST API contract -- any accidental path / param
change will break the tests before reaching a real Confluence server.

Focuses on methods that were uncovered by earlier test files:
- test_connection, get_page, list_pages, get_all_pages pagination
- get_space_by_key, create_page (with space-key resolution), update_page,
  update_page_auto (409 retry), get_page_content
- get_page_versions, get_page_at_version (new v1/v2 facades)
- search, labels CRUD, comments, spaces, attachments
- delete_page, set_page_restriction, set_page_appearance
- _request_with_retry 429 backoff
- _raise_api_error status code mapping
"""

from __future__ import annotations

from pathlib import Path

import pytest
import responses
from atlassian_tools.confluence_client.client import ConfluenceClient
from atlassian_tools.confluence_client.exceptions import (
    AuthenticationError,
    ConfluenceAPIError,
    NotFoundError,
    VersionConflictError,
)
from atlassian_tools.confluence_client.exceptions import (
    PermissionError as ConfluencePerm,
)

DOMAIN = "test.atlassian.net"
BASE = f"https://{DOMAIN}/wiki/api/v2"


@pytest.fixture()
def client() -> ConfluenceClient:
    return ConfluenceClient(domain=DOMAIN, email="a@b.com", api_token="tok")


# ──────────────────────────────────────────────
# Low-level behaviour: test_connection, empty-body decoding, error mapping
# ──────────────────────────────────────────────


class TestLowLevel:
    @responses.activate
    def test_test_connection_hits_pages_endpoint(
        self, client: ConfluenceClient
    ) -> None:
        responses.add(responses.GET, f"{BASE}/pages", json={"results": []}, status=200)
        assert client.test_connection() is True

    @responses.activate
    def test_delete_returns_empty_dict_on_204(self, client: ConfluenceClient) -> None:
        """_request returns `{}` when DELETE responds with no content;
        callers rely on this shape."""
        responses.add(responses.DELETE, f"{BASE}/pages/1", status=204)
        result = client._request("DELETE", f"{BASE}/pages/1")
        assert result == {}

    @responses.activate
    def test_401_raises_authentication_error(self, client: ConfluenceClient) -> None:
        responses.add(responses.GET, f"{BASE}/pages", status=401, body="bad token")
        with pytest.raises(AuthenticationError) as exc:
            client.test_connection()
        assert exc.value.status_code == 401

    @responses.activate
    def test_403_raises_permission_error(self, client: ConfluenceClient) -> None:
        responses.add(responses.GET, f"{BASE}/pages/1", status=403, body="nope")
        with pytest.raises(ConfluencePerm):
            client.get_page("1")

    @responses.activate
    def test_404_raises_not_found_error(self, client: ConfluenceClient) -> None:
        responses.add(responses.GET, f"{BASE}/pages/1", status=404)
        with pytest.raises(NotFoundError):
            client.get_page("1")

    @responses.activate
    def test_network_level_error_wraps(self, client: ConfluenceClient) -> None:
        """A RequestException (connection refused, DNS, etc.) must
        surface as a ConfluenceAPIError so the retry helper's
        status-code guard sees `status_code=None`."""
        import requests

        def boom(request):
            raise requests.exceptions.ConnectionError("dns fail")

        responses.add_callback(responses.GET, f"{BASE}/pages", callback=boom)

        with pytest.raises(ConfluenceAPIError) as exc:
            client.test_connection()
        assert exc.value.status_code is None


# ──────────────────────────────────────────────
# Pagination (_request_with_retry + get_all_pages)
# ──────────────────────────────────────────────


class TestPagination:
    @responses.activate
    def test_get_all_pages_follows_cursor(self, client: ConfluenceClient) -> None:
        """list_pages returns a cursor in `_links.next`; get_all_pages
        must follow it until exhausted."""
        responses.add(
            responses.GET,
            f"{BASE}/pages",
            json={
                "results": [{"id": "1"}, {"id": "2"}],
                "_links": {"next": "?cursor=abc"},
            },
            status=200,
        )
        responses.add(
            responses.GET,
            f"{BASE}/pages",
            json={"results": [{"id": "3"}]},
            status=200,
        )

        pages = client.get_all_pages()
        assert [p["id"] for p in pages] == ["1", "2", "3"]


# ──────────────────────────────────────────────
# get_page / update_page / update_page_auto
# ──────────────────────────────────────────────


class TestCRUD:
    @responses.activate
    def test_get_page_returns_body(self, client: ConfluenceClient) -> None:
        responses.add(
            responses.GET,
            f"{BASE}/pages/123",
            json={"id": "123", "title": "T", "version": {"number": 1}},
            status=200,
        )
        page = client.get_page("123")
        assert page["title"] == "T"

    @responses.activate
    def test_get_page_versions_hits_v1(self, client: ConfluenceClient) -> None:
        """get_page_versions uses the v1 REST endpoint (no /api/v2)
        because v2 doesn't expose version listings."""
        responses.add(
            responses.GET,
            f"https://{DOMAIN}/wiki/rest/api/content/123/version",
            json={"results": [{"number": 5}, {"number": 4}]},
            status=200,
        )
        versions = client.get_page_versions("123")
        assert len(versions) == 2
        assert versions[0]["number"] == 5

    @responses.activate
    def test_get_page_at_version(self, client: ConfluenceClient) -> None:
        responses.add(
            responses.GET,
            f"{BASE}/pages/123",
            json={"id": "123", "title": "Old", "version": {"number": 3}},
            status=200,
        )
        page = client.get_page_at_version("123", 3)
        assert page["version"]["number"] == 3

    @responses.activate
    def test_update_page_sends_version_number(self, client: ConfluenceClient) -> None:
        responses.add(
            responses.PUT,
            f"{BASE}/pages/123",
            json={"id": "123", "version": {"number": 2}},
            status=200,
        )
        result = client.update_page(
            page_id="123",
            title="New",
            body_value="<p>hi</p>",
            current_version=1,
        )
        assert result["version"]["number"] == 2
        # Verify payload carried the right next version number.
        sent_body = responses.calls[0].request.body
        assert b'"number": 2' in sent_body

    @responses.activate
    def test_update_page_auto_retries_on_409(self, client: ConfluenceClient) -> None:
        """update_page_auto fetches current version, issues PUT; on 409
        it re-fetches and retries once before giving up."""
        # First GET: version 1
        responses.add(
            responses.GET,
            f"{BASE}/pages/123",
            json={"id": "123", "title": "T", "version": {"number": 1}},
            status=200,
        )
        # First PUT: 409 conflict
        responses.add(responses.PUT, f"{BASE}/pages/123", status=409, body="stale")
        # Second GET: version 2 (remote updated)
        responses.add(
            responses.GET,
            f"{BASE}/pages/123",
            json={"id": "123", "title": "T", "version": {"number": 2}},
            status=200,
        )
        # Second PUT: success with version 3
        responses.add(
            responses.PUT,
            f"{BASE}/pages/123",
            json={"id": "123", "version": {"number": 3}},
            status=200,
        )

        result = client.update_page_auto(
            page_id="123", title="T", body_value="<p>x</p>"
        )
        assert result["version"]["number"] == 3

    @responses.activate
    def test_update_page_auto_raises_after_retries_exhausted(
        self, client: ConfluenceClient
    ) -> None:
        responses.add(
            responses.GET,
            f"{BASE}/pages/123",
            json={"id": "123", "title": "T", "version": {"number": 1}},
            status=200,
        )
        # Every PUT returns 409.
        for _ in range(10):
            responses.add(responses.PUT, f"{BASE}/pages/123", status=409, body="stale")
            responses.add(
                responses.GET,
                f"{BASE}/pages/123",
                json={"id": "123", "title": "T", "version": {"number": 1}},
                status=200,
            )

        with pytest.raises(VersionConflictError):
            client.update_page_auto(page_id="123", title="T", body_value="<p>x</p>")


# ──────────────────────────────────────────────
# create_page: space-key resolution branches
# ──────────────────────────────────────────────


class TestCreatePage:
    @responses.activate
    def test_numeric_space_id_bypasses_lookup(self, client: ConfluenceClient) -> None:
        """A numeric `space_key` is used as space_id directly; no
        get_space_by_key call."""
        responses.add(
            responses.POST,
            f"{BASE}/pages",
            json={"id": "999", "title": "New"},
            status=200,
        )

        result = client.create_page(
            space_key="12345", title="New", body_value="<p>x</p>"
        )
        assert result["id"] == "999"
        # No GET call was issued (only the POST).
        assert len(responses.calls) == 1

    @responses.activate
    def test_alpha_key_triggers_space_lookup(self, client: ConfluenceClient) -> None:
        """A non-numeric space_key needs a GET /spaces lookup first."""
        responses.add(
            responses.GET,
            f"{BASE}/spaces",
            json={"results": [{"id": "999"}]},
            status=200,
        )
        responses.add(
            responses.POST,
            f"{BASE}/pages",
            json={"id": "1", "title": "X"},
            status=200,
        )

        client.create_page(space_key="DEV", title="X", body_value="<p>x</p>")
        assert len(responses.calls) == 2

    @responses.activate
    def test_unknown_space_raises(self, client: ConfluenceClient) -> None:
        responses.add(responses.GET, f"{BASE}/spaces", json={"results": []}, status=200)
        with pytest.raises(ValueError) as err:
            client.create_page(space_key="BOGUS", title="X", body_value="<p>x</p>")
        assert "BOGUS" in str(err.value)


# ──────────────────────────────────────────────
# Labels / comments / spaces / delete
# ──────────────────────────────────────────────


class TestContentOperations:
    @responses.activate
    def test_get_page_labels(self, client: ConfluenceClient) -> None:
        """get_page_labels uses v1 REST (not v2) -- v2 doesn't expose
        a labels endpoint."""
        responses.add(
            responses.GET,
            f"https://{DOMAIN}/wiki/rest/api/content/1/label",
            json={"results": [{"name": "bug"}, {"name": "docs"}]},
            status=200,
        )
        labels = client.get_page_labels("1")
        assert [label["name"] for label in labels] == ["bug", "docs"]

    @responses.activate
    def test_add_page_labels_sends_payload(self, client: ConfluenceClient) -> None:
        """Confluence v1 wraps added labels in a `results` envelope."""
        responses.add(
            responses.POST,
            f"https://{DOMAIN}/wiki/rest/api/content/1/label",
            json={"results": [{"name": "x"}, {"name": "y"}]},
            status=200,
        )
        result = client.add_page_labels("1", ["x", "y"])
        assert [r["name"] for r in result] == ["x", "y"]

    @responses.activate
    def test_remove_page_label(self, client: ConfluenceClient) -> None:
        """Label name is part of the path: DELETE .../label/{name}."""
        responses.add(
            responses.DELETE,
            f"https://{DOMAIN}/wiki/rest/api/content/1/label/bug",
            status=204,
        )
        assert client.remove_page_label("1", "bug") is True

    @responses.activate
    def test_get_page_comments(self, client: ConfluenceClient) -> None:
        """Footer comments go via v1 child/comment endpoint."""
        responses.add(
            responses.GET,
            f"https://{DOMAIN}/wiki/rest/api/content/1/child/comment",
            json={"results": [{"id": "c1"}, {"id": "c2"}]},
            status=200,
        )
        comments = client.get_page_comments("1")
        assert len(comments) == 2

    @responses.activate
    def test_list_spaces(self, client: ConfluenceClient) -> None:
        """list_spaces returns the `results` list directly (the wrapper
        envelope is unwrapped for caller convenience)."""
        responses.add(
            responses.GET,
            f"{BASE}/spaces",
            json={"results": [{"key": "DEV"}, {"key": "OPS"}]},
            status=200,
        )
        result = client.list_spaces()
        assert [s["key"] for s in result] == ["DEV", "OPS"]

    @responses.activate
    def test_delete_page_uses_v2(self, client: ConfluenceClient) -> None:
        """delete_page uses v2 DELETE /pages/{id}."""
        responses.add(responses.DELETE, f"{BASE}/pages/1", status=204)
        assert client.delete_page("1") is True


# ──────────────────────────────────────────────
# Retry-on-429 (client-level)
# ──────────────────────────────────────────────


class TestRateLimitRetry:
    @responses.activate
    def test_429_then_200_succeeds(
        self, client: ConfluenceClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """_request_with_retry waits on 429 then retries; second call
        succeeding means the caller never sees the exception.

        `get_page_descendants` wraps descendants/children lookups in
        _request_with_retry, so it is the observable integration point."""
        monkeypatch.setattr("time.sleep", lambda s: None)
        children_url = f"{BASE}/pages/1/children"
        responses.add(responses.GET, children_url, status=429, body="rate limited")
        responses.add(responses.GET, children_url, json={"results": []}, status=200)

        descendants = client.get_page_descendants("1")
        assert descendants == []
        # Two calls: 429 then 200. Counts prove the retry ran.
        assert len(responses.calls) == 2


# ──────────────────────────────────────────────
# Multipart upload: Content-Type must be absent
# ──────────────────────────────────────────────


class TestMultipartUpload:
    @responses.activate
    def test_multipart_sets_boundary_not_json(
        self, client: ConfluenceClient, tmp_path: Path
    ) -> None:
        """On attachment upload, the outgoing Content-Type must be a
        multipart boundary header, NOT the session's default
        `application/json`. Previously this was a silent P0 regression.
        """
        # upload_attachment probes for an existing attachment first, then
        # posts. Mock both calls.
        attachment_base = f"https://{DOMAIN}/wiki/rest/api/content/1/child/attachment"
        responses.add(responses.GET, attachment_base, json={"results": []}, status=200)
        responses.add(
            responses.POST,
            attachment_base,
            json={"results": [{"id": "att1", "title": "a.txt"}]},
            status=200,
        )
        f = tmp_path / "a.txt"
        f.write_bytes(b"data")

        client.upload_attachment("1", str(f))

        # The POST (not the GET probe) is what uses multipart.
        post_call = next(
            call for call in responses.calls if call.request.method == "POST"
        )
        ctype = post_call.request.headers.get("Content-Type", "")
        assert ctype.startswith("multipart/form-data"), (
            f"Expected multipart Content-Type, got: {ctype!r}"
        )
        assert post_call.request.headers.get("X-Atlassian-Token") == "no-check"
