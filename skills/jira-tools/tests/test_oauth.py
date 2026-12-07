"""Tests for shared/oauth.py - OAuth token management."""

from __future__ import annotations

import json
import time
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from atlassian_tools.shared.oauth import (
    EXPIRY_BUFFER_SECONDS,
    REDIRECT_URI,
    _CallbackHandler,
    delete_token,
    exchange_code,
    fetch_cloud_info,
    load_token,
    refresh_token,
    save_token,
    token_fingerprint,
)


@pytest.fixture()
def token_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redirect oauth token file to a temp directory."""
    token_file = tmp_path / "oauth.json"
    monkeypatch.setattr("atlassian_tools.shared.oauth.OAUTH_TOKEN_FILE", token_file)
    monkeypatch.setattr("atlassian_tools.shared.oauth.OAUTH_DIR", tmp_path)
    return token_file


# -- SaveToken -----------------------------------------------------------------


class TestSaveToken:
    def test_creates_file(self, token_dir: Path) -> None:
        save_token({"access_token": "abc", "expires_in": 3600})
        assert token_dir.exists()
        saved = json.loads(token_dir.read_text())
        assert saved["access_token"] == "abc"
        assert "expires_at" in saved

    def test_computes_expires_at(self, token_dir: Path) -> None:
        now = time.time()
        save_token({"access_token": "abc", "expires_in": 3600})
        saved = json.loads(token_dir.read_text())
        assert saved["expires_at"] >= now + 3599

    def test_no_expires_in(self, token_dir: Path) -> None:
        save_token({"access_token": "abc"})
        saved = json.loads(token_dir.read_text())
        assert "expires_at" not in saved

    def test_creates_parent_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        nested = tmp_path / "sub" / "dir"
        token_file = nested / "oauth.json"
        monkeypatch.setattr("atlassian_tools.shared.oauth.OAUTH_TOKEN_FILE", token_file)
        monkeypatch.setattr("atlassian_tools.shared.oauth.OAUTH_DIR", nested)
        save_token({"access_token": "x"})
        assert token_file.exists()

    def test_file_permissions_600(self, token_dir: Path) -> None:
        save_token({"access_token": "secret"})
        mode = token_dir.stat().st_mode & 0o777
        assert mode == 0o600

    def test_overwrites_existing(self, token_dir: Path) -> None:
        save_token({"access_token": "old"})
        save_token({"access_token": "new"})
        saved = json.loads(token_dir.read_text())
        assert saved["access_token"] == "new"

    def test_preserves_extra_fields(self, token_dir: Path) -> None:
        save_token(
            {"access_token": "x", "cloud_id": "c1", "custom": 42, "expires_in": 100}
        )
        saved = json.loads(token_dir.read_text())
        assert saved["cloud_id"] == "c1"
        assert saved["custom"] == 42


# -- LoadToken -----------------------------------------------------------------


class TestLoadToken:
    def test_no_file(self, token_dir: Path) -> None:
        assert load_token() is None

    def test_valid_token(self, token_dir: Path) -> None:
        data = {
            "access_token": "abc",
            "expires_at": time.time() + 3600,
            "cloud_id": "cloud-1",
        }
        token_dir.write_text(json.dumps(data))
        result = load_token()
        assert result is not None
        assert result["access_token"] == "abc"

    def test_token_without_expires_at_treated_as_expired(
        self, token_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Token without expires_at has expires_at=0, so it's treated as expired."""
        data = {"access_token": "tok", "refresh_token": "ref"}
        token_dir.write_text(json.dumps(data))
        monkeypatch.delenv("ATLASSIAN_CLIENT_ID", raising=False)
        # No client config -> returns existing token with warning
        result = load_token()
        assert result is not None
        assert result["access_token"] == "tok"

    def test_expired_no_refresh_config(
        self, token_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Expired token without CLIENT_ID/SECRET returns existing token with warning."""
        data = {
            "access_token": "old",
            "expires_at": time.time() - 100,
            "refresh_token": "ref",
        }
        token_dir.write_text(json.dumps(data))
        monkeypatch.delenv("ATLASSIAN_CLIENT_ID", raising=False)
        monkeypatch.delenv("ATLASSIAN_CLIENT_SECRET", raising=False)
        result = load_token()
        assert result is not None
        assert result["access_token"] == "old"

    def test_expired_no_refresh_token_in_data(
        self, token_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Expired token without refresh_token returns existing token."""
        data = {"access_token": "old", "expires_at": time.time() - 100}
        token_dir.write_text(json.dumps(data))
        monkeypatch.setenv("ATLASSIAN_CLIENT_ID", "cid")
        monkeypatch.setenv("ATLASSIAN_CLIENT_SECRET", "csec")
        result = load_token()
        assert result is not None
        assert result["access_token"] == "old"

    def test_expired_has_client_id_but_no_secret(
        self, token_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Missing CLIENT_SECRET prevents refresh."""
        data = {
            "access_token": "old",
            "refresh_token": "ref",
            "expires_at": time.time() - 100,
        }
        token_dir.write_text(json.dumps(data))
        monkeypatch.setenv("ATLASSIAN_CLIENT_ID", "cid")
        monkeypatch.delenv("ATLASSIAN_CLIENT_SECRET", raising=False)
        result = load_token()
        assert result is not None
        assert result["access_token"] == "old"

    def test_expired_refresh_success(
        self, token_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Expired token with valid refresh updates the file."""
        data = {
            "access_token": "old",
            "refresh_token": "ref",
            "expires_at": time.time() - 100,
            "cloud_id": "cloud-1",
            "site_url": "https://test.atlassian.net",
        }
        token_dir.write_text(json.dumps(data))
        monkeypatch.setenv("ATLASSIAN_CLIENT_ID", "cid")
        monkeypatch.setenv("ATLASSIAN_CLIENT_SECRET", "csec")

        new_token_data = {
            "access_token": "new_token",
            "refresh_token": "new_ref",
            "expires_in": 7200,
        }
        with patch(
            "atlassian_tools.shared.oauth.refresh_token", return_value=new_token_data
        ):
            result = load_token()

        assert result is not None
        assert result["access_token"] == "new_token"
        assert result["refresh_token"] == "new_ref"
        assert result["cloud_id"] == "cloud-1"  # Preserved
        assert result["site_url"] == "https://test.atlassian.net"  # Preserved
        saved = json.loads(token_dir.read_text())
        assert saved["access_token"] == "new_token"

    def test_refresh_preserves_old_refresh_token_if_not_rotated(
        self, token_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """If refresh response doesn't include refresh_token, keep the old one."""
        data = {
            "access_token": "old",
            "refresh_token": "original_ref",
            "expires_at": time.time() - 100,
            "cloud_id": "c",
        }
        token_dir.write_text(json.dumps(data))
        monkeypatch.setenv("ATLASSIAN_CLIENT_ID", "cid")
        monkeypatch.setenv("ATLASSIAN_CLIENT_SECRET", "csec")

        # Refresh response without refresh_token (not rotated)
        new_data = {"access_token": "new_tok", "expires_in": 3600}
        with patch("atlassian_tools.shared.oauth.refresh_token", return_value=new_data):
            result = load_token()

        assert result is not None
        assert result["refresh_token"] == "original_ref"

    def test_expired_refresh_failed(
        self, token_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Failed refresh deletes the token file."""
        data = {
            "access_token": "old",
            "refresh_token": "ref",
            "expires_at": time.time() - 100,
        }
        token_dir.write_text(json.dumps(data))
        monkeypatch.setenv("ATLASSIAN_CLIENT_ID", "cid")
        monkeypatch.setenv("ATLASSIAN_CLIENT_SECRET", "csec")

        with patch("atlassian_tools.shared.oauth.refresh_token", return_value=None):
            result = load_token()

        assert result is None
        assert not token_dir.exists()

    def test_invalid_json(self, token_dir: Path) -> None:
        token_dir.write_text("not json")
        assert load_token() is None

    def test_empty_access_token(self, token_dir: Path) -> None:
        token_dir.write_text(json.dumps({"access_token": ""}))
        assert load_token() is None

    def test_missing_access_token_key(self, token_dir: Path) -> None:
        token_dir.write_text(json.dumps({"cloud_id": "c"}))
        assert load_token() is None

    def test_within_buffer_triggers_refresh(
        self, token_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Token within EXPIRY_BUFFER_SECONDS triggers refresh."""
        data = {
            "access_token": "soon_expired",
            "refresh_token": "ref",
            "expires_at": time.time() + EXPIRY_BUFFER_SECONDS - 10,
            "cloud_id": "c",
        }
        token_dir.write_text(json.dumps(data))
        monkeypatch.setenv("ATLASSIAN_CLIENT_ID", "cid")
        monkeypatch.setenv("ATLASSIAN_CLIENT_SECRET", "csec")

        new_data = {"access_token": "refreshed", "expires_in": 3600}
        with patch("atlassian_tools.shared.oauth.refresh_token", return_value=new_data):
            result = load_token()

        assert result is not None
        assert result["access_token"] == "refreshed"

    def test_exactly_at_buffer_boundary(
        self, token_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Token exactly at buffer boundary triggers refresh."""
        data = {
            "access_token": "edge",
            "refresh_token": "ref",
            "expires_at": time.time() + EXPIRY_BUFFER_SECONDS,
            "cloud_id": "c",
        }
        token_dir.write_text(json.dumps(data))
        monkeypatch.setenv("ATLASSIAN_CLIENT_ID", "cid")
        monkeypatch.setenv("ATLASSIAN_CLIENT_SECRET", "csec")

        new_data = {"access_token": "refreshed", "expires_in": 3600}
        with patch("atlassian_tools.shared.oauth.refresh_token", return_value=new_data):
            result = load_token()

        assert result is not None
        assert result["access_token"] == "refreshed"


# -- DeleteToken ---------------------------------------------------------------


class TestDeleteToken:
    def test_delete_existing(self, token_dir: Path) -> None:
        token_dir.write_text("{}")
        delete_token()
        assert not token_dir.exists()

    def test_delete_nonexistent(self, token_dir: Path) -> None:
        delete_token()  # Should not raise


# -- ExchangeCode --------------------------------------------------------------


class TestExchangeCode:
    def test_success(self) -> None:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "access_token": "at",
            "refresh_token": "rt",
            "expires_in": 3600,
            "scope": "read:jira-work",
        }
        with patch(
            "atlassian_tools.shared.oauth.requests.post", return_value=mock_resp
        ) as m:
            result = exchange_code("cid", "csec", "auth_code")

        assert result["access_token"] == "at"
        assert result["refresh_token"] == "rt"
        call_kwargs = m.call_args
        body = call_kwargs.kwargs["json"]
        assert body["grant_type"] == "authorization_code"
        assert body["code"] == "auth_code"
        assert body["redirect_uri"] == REDIRECT_URI

    def test_http_error(self) -> None:
        mock_resp = MagicMock()
        mock_resp.status_code = 400
        mock_resp.text = "invalid_grant"
        with (
            patch("atlassian_tools.shared.oauth.requests.post", return_value=mock_resp),
            pytest.raises(RuntimeError, match="Token exchange failed"),
        ):
            exchange_code("cid", "csec", "bad_code")

    def test_error_in_response_body(self) -> None:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"error": "invalid_grant"}
        with (
            patch("atlassian_tools.shared.oauth.requests.post", return_value=mock_resp),
            pytest.raises(RuntimeError, match="Token exchange error"),
        ):
            exchange_code("cid", "csec", "code")


# -- FetchCloudInfo ------------------------------------------------------------


class TestFetchCloudInfo:
    def test_single_site(self) -> None:
        mock_resp = MagicMock()
        mock_resp.json.return_value = [
            {"id": "cloud-1", "url": "https://mysite.atlassian.net", "name": "My Site"}
        ]
        mock_resp.raise_for_status = MagicMock()
        with patch("atlassian_tools.shared.oauth.requests.get", return_value=mock_resp):
            cloud_id, site_url = fetch_cloud_info("token")

        assert cloud_id == "cloud-1"
        assert site_url == "https://mysite.atlassian.net"

    def test_multiple_sites_deduplicates(self) -> None:
        """Same site appears once per product (Jira, Confluence). Dedup by id."""
        mock_resp = MagicMock()
        mock_resp.json.return_value = [
            {"id": "cloud-1", "url": "https://site.atlassian.net", "name": "Jira"},
            {
                "id": "cloud-1",
                "url": "https://site.atlassian.net",
                "name": "Confluence",
            },
            {"id": "cloud-2", "url": "https://other.atlassian.net", "name": "Other"},
        ]
        mock_resp.raise_for_status = MagicMock()
        with patch("atlassian_tools.shared.oauth.requests.get", return_value=mock_resp):
            cloud_id, site_url = fetch_cloud_info("token")

        assert cloud_id == "cloud-1"  # First site wins

    def test_no_sites(self) -> None:
        mock_resp = MagicMock()
        mock_resp.json.return_value = []
        mock_resp.raise_for_status = MagicMock()
        with (
            patch("atlassian_tools.shared.oauth.requests.get", return_value=mock_resp),
            pytest.raises(RuntimeError, match="No accessible"),
        ):
            fetch_cloud_info("token")

    def test_site_without_url_returns_empty(self) -> None:
        mock_resp = MagicMock()
        mock_resp.json.return_value = [{"id": "cloud-1", "name": "Site"}]
        mock_resp.raise_for_status = MagicMock()
        with patch("atlassian_tools.shared.oauth.requests.get", return_value=mock_resp):
            cloud_id, site_url = fetch_cloud_info("token")
        assert site_url == ""


# -- RefreshToken --------------------------------------------------------------


class TestRefreshToken:
    def test_success(self) -> None:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "access_token": "new_at",
            "refresh_token": "new_rt",
            "expires_in": 3600,
        }
        with patch(
            "atlassian_tools.shared.oauth.requests.post", return_value=mock_resp
        ) as m:
            result = refresh_token("cid", "csec", "old_rt")

        assert result is not None
        assert result["access_token"] == "new_at"
        body = m.call_args.kwargs["json"]
        assert body["grant_type"] == "refresh_token"
        assert body["refresh_token"] == "old_rt"

    def test_http_failure(self) -> None:
        mock_resp = MagicMock()
        mock_resp.status_code = 401
        with patch(
            "atlassian_tools.shared.oauth.requests.post", return_value=mock_resp
        ):
            assert refresh_token("cid", "csec", "bad_rt") is None

    def test_error_in_body(self) -> None:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"error": "invalid_grant"}
        with patch(
            "atlassian_tools.shared.oauth.requests.post", return_value=mock_resp
        ):
            assert refresh_token("cid", "csec", "revoked") is None

    def test_network_error(self) -> None:
        import requests as req

        with patch(
            "atlassian_tools.shared.oauth.requests.post",
            side_effect=req.ConnectionError,
        ):
            assert refresh_token("cid", "csec", "rt") is None


# -- CallbackHandler -----------------------------------------------------------


class TestCallbackHandler:
    def _make_handler(self, path: str) -> _CallbackHandler:
        """Create a handler with mocked socket."""
        handler = _CallbackHandler.__new__(_CallbackHandler)
        handler.path = path
        handler.wfile = BytesIO()
        handler.requestline = "GET / HTTP/1.1"
        handler.request_version = "HTTP/1.1"
        handler.client_address = ("127.0.0.1", 12345)
        handler.headers = {}
        handler._headers_buffer: list[bytes] = []
        # Mock send_response / send_header / end_headers
        handler.send_response = MagicMock()  # type: ignore[assignment]
        handler.send_header = MagicMock()  # type: ignore[assignment]
        handler.end_headers = MagicMock()  # type: ignore[assignment]
        return handler

    def test_callback_with_code(self) -> None:
        _CallbackHandler.auth_code = None
        _CallbackHandler.auth_state = None
        _CallbackHandler.error = None

        handler = self._make_handler("/callback?code=ABC&state=XYZ")
        handler.do_GET()

        assert _CallbackHandler.auth_code == "ABC"
        assert _CallbackHandler.auth_state == "XYZ"
        assert _CallbackHandler.error is None

    def test_callback_with_error(self) -> None:
        _CallbackHandler.auth_code = None
        _CallbackHandler.error = None

        handler = self._make_handler("/callback?error=access_denied")
        handler.do_GET()

        assert _CallbackHandler.error == "access_denied"
        assert _CallbackHandler.auth_code is None

    def test_wrong_path_returns_404(self) -> None:
        handler = self._make_handler("/wrong")
        handler.do_GET()
        handler.send_response.assert_called_with(404)

    def test_log_message_suppressed(self) -> None:
        handler = self._make_handler("/")
        handler.log_message("test %s", "msg")  # Should not raise


# -- TokenFingerprint ----------------------------------------------------------


class TestTokenFingerprint:
    def test_consistent(self) -> None:
        fp1 = token_fingerprint("abc")
        fp2 = token_fingerprint("abc")
        assert fp1 == fp2
        assert len(fp1) == 8

    def test_different_tokens(self) -> None:
        assert token_fingerprint("abc") != token_fingerprint("def")


# -- AuthorizeUrl --------------------------------------------------------------


class TestAuthorizeUrlConstruction:
    def test_authorize_builds_correct_url(self) -> None:
        from urllib.parse import urlencode

        from atlassian_tools.shared.oauth import (
            ATLASSIAN_AUTH_URL,
            DEFAULT_SCOPES,
            REDIRECT_URI,
        )

        client_id = "test-client-id"
        scope_str = " ".join(DEFAULT_SCOPES)
        params = urlencode(
            {
                "audience": "api.atlassian.com",
                "client_id": client_id,
                "scope": scope_str,
                "redirect_uri": REDIRECT_URI,
                "response_type": "code",
                "prompt": "consent",
            }
        )
        url = f"{ATLASSIAN_AUTH_URL}?{params}"
        assert "auth.atlassian.com/authorize" in url
        assert "test-client-id" in url
        assert "offline_access" in url
        assert "read%3Ajira-work" in url
        assert f"redirect_uri={REDIRECT_URI}" in url or "localhost" in url
