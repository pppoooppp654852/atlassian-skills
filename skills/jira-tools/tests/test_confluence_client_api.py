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


class TestLowLevel:
    @responses.activate
    def test_delete_returns_empty_dict_on_204(self, client: ConfluenceClient) -> None:
        responses.add(responses.DELETE, f"{BASE}/pages/1", status=204)
        result = client._request("DELETE", f"{BASE}/pages/1")
        assert result == {}

    @responses.activate
    def test_401_raises_authentication_error(self, client: ConfluenceClient) -> None:
        responses.add(responses.GET, f"{BASE}/pages/1", status=401, body="bad token")
        with pytest.raises(AuthenticationError) as exc:
            client.get_page("1")
        assert exc.value.status_code == 401

    @responses.activate
    def test_network_level_error_wraps(self, client: ConfluenceClient) -> None:
        import requests

        def boom(request):
            raise requests.exceptions.ConnectionError("dns fail")

        responses.add_callback(responses.GET, f"{BASE}/pages/1", callback=boom)

        with pytest.raises(ConfluenceAPIError) as exc:
            client.get_page("1")
        assert exc.value.status_code is None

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

class TestCRUD:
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
        sent_body = responses.calls[0].request.body
        assert b'"number": 2' in sent_body

    @responses.activate
    def test_update_page_auto_retries_on_409(self, client: ConfluenceClient) -> None:
        responses.add(
            responses.GET,
            f"{BASE}/pages/123",
            json={"id": "123", "title": "T", "version": {"number": 1}},
            status=200,
        )
        responses.add(responses.PUT, f"{BASE}/pages/123", status=409, body="stale")
        responses.add(
            responses.GET,
            f"{BASE}/pages/123",
            json={"id": "123", "title": "T", "version": {"number": 2}},
            status=200,
        )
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


class TestCreatePage:
    @responses.activate
    def test_numeric_space_id_bypasses_lookup(self, client: ConfluenceClient) -> None:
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
        assert len(responses.calls) == 1

    @responses.activate
    def test_unknown_space_raises(self, client: ConfluenceClient) -> None:
        responses.add(responses.GET, f"{BASE}/spaces", json={"results": []}, status=200)
        with pytest.raises(ValueError) as err:
            client.create_page(space_key="BOGUS", title="X", body_value="<p>x</p>")
        assert "BOGUS" in str(err.value)


class TestContentOperations:
    @responses.activate
    def test_get_page_labels(self, client: ConfluenceClient) -> None:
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
        responses.add(
            responses.DELETE,
            f"https://{DOMAIN}/wiki/rest/api/content/1/label/bug",
            status=204,
        )
        assert client.remove_page_label("1", "bug") is True

    @responses.activate
    def test_delete_page_uses_v2(self, client: ConfluenceClient) -> None:
        responses.add(responses.DELETE, f"{BASE}/pages/1", status=204)
        assert client.delete_page("1") is True


class TestRateLimitRetry:
    @responses.activate
    def test_429_then_200_succeeds(
        self, client: ConfluenceClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("time.sleep", lambda s: None)
        children_url = f"{BASE}/pages/1/children"
        responses.add(responses.GET, children_url, status=429, body="rate limited")
        responses.add(responses.GET, children_url, json={"results": []}, status=200)

        descendants = client.get_page_descendants("1")
        assert descendants == []
        assert len(responses.calls) == 2


class TestMultipartUpload:
    @responses.activate
    def test_multipart_sets_boundary_not_json(
        self, client: ConfluenceClient, tmp_path: Path
    ) -> None:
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

        post_call = next(
            call for call in responses.calls if call.request.method == "POST"
        )
        ctype = post_call.request.headers.get("Content-Type", "")
        assert ctype.startswith("multipart/form-data"), (
            f"Expected multipart Content-Type, got: {ctype!r}"
        )
        assert post_call.request.headers.get("X-Atlassian-Token") == "no-check"
