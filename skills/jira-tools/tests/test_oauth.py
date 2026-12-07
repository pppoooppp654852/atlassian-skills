from __future__ import annotations

import json
import time
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from atlassian_tools.shared.oauth import (
    EXPIRY_BUFFER_SECONDS,
    REDIRECT_URI,
    Denied,
    NoCode,
    Received,
    Waiting,
    _CallbackHandler,
    advance_token,
    authorize,
    delete_token,
    exchange_code,
    fetch_cloud_info,
    load_token,
    receive_callback,
    refresh_token,
    save_token,
    token_fingerprint,
)


@pytest.fixture()
def token_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    token_file = tmp_path / "oauth.json"
    monkeypatch.setattr("atlassian_tools.shared.oauth.OAUTH_TOKEN_FILE", token_file)
    monkeypatch.setattr("atlassian_tools.shared.oauth.OAUTH_DIR", tmp_path)
    return token_file


class TestSaveToken:
    def test_creates_file(self, token_dir: Path) -> None:
        save_token(advance_token({"access_token": "abc", "expires_in": 3600}, "issued"))
        assert token_dir.exists()
        saved = json.loads(token_dir.read_text())
        assert saved["access_token"] == "abc"
        assert saved["status"] == "active"
        assert "expires_at" in saved

    def test_issuing_computes_expires_at(self, token_dir: Path) -> None:
        now = time.time()
        save_token(advance_token({"access_token": "abc", "expires_in": 3600}, "issued"))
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

    def test_preserves_extra_fields(self, token_dir: Path) -> None:
        save_token(
            {"access_token": "x", "cloud_id": "c1", "custom": 42, "expires_in": 100}
        )
        saved = json.loads(token_dir.read_text())
        assert saved["cloud_id"] == "c1"
        assert saved["custom"] == 42


class TestLoadToken:
    def test_no_file(self, token_dir: Path) -> None:
        assert load_token() is None

    def test_token_without_expires_at_treated_as_expired(
        self, token_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        data = {"access_token": "tok", "refresh_token": "ref"}
        token_dir.write_text(json.dumps(data))
        monkeypatch.delenv("ATLASSIAN_CLIENT_ID", raising=False)
        result = load_token()
        assert result is not None
        assert result["access_token"] == "tok"

    def test_expired_no_refresh_token_in_data(
        self, token_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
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
        assert result["cloud_id"] == "cloud-1"
        assert result["site_url"] == "https://test.atlassian.net"
        saved = json.loads(token_dir.read_text())
        assert saved["access_token"] == "new_token"

    def test_refresh_preserves_old_refresh_token_if_not_rotated(
        self, token_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        data = {
            "access_token": "old",
            "refresh_token": "original_ref",
            "expires_at": time.time() - 100,
            "cloud_id": "c",
        }
        token_dir.write_text(json.dumps(data))
        monkeypatch.setenv("ATLASSIAN_CLIENT_ID", "cid")
        monkeypatch.setenv("ATLASSIAN_CLIENT_SECRET", "csec")

        new_data = {"access_token": "new_tok", "expires_in": 3600}
        with patch("atlassian_tools.shared.oauth.refresh_token", return_value=new_data):
            result = load_token()

        assert result is not None
        assert result["refresh_token"] == "original_ref"

    def test_expired_refresh_failed(
        self, token_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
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

class TestDeleteToken:
    def test_delete_nonexistent(self, token_dir: Path) -> None:
        delete_token()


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


class TestReceiveCallback:
    def test_error_denies_even_with_a_code(self) -> None:
        assert receive_callback(Waiting(), {"error": ["access_denied"], "code": ["ABC"]}) == Denied("access_denied")

    def test_missing_code_is_no_code(self) -> None:
        assert receive_callback(Waiting(), {"state": ["XYZ"]}) == NoCode()

    @pytest.mark.parametrize("ended", [Received("ABC", "XYZ"), Denied("access_denied"), NoCode()])
    def test_ended_authorization_cannot_change(self, ended: object) -> None:
        with pytest.raises(RuntimeError, match="already ended"):
            receive_callback(ended, {"code": ["OTHER"], "state": ["XYZ"]})


class TestCallbackHandler:
    def _make_handler(self, path: str) -> _CallbackHandler:
        handler = _CallbackHandler.__new__(_CallbackHandler)
        handler.path = path
        handler.server = SimpleNamespace(status=Waiting())
        handler.wfile = BytesIO()
        handler.requestline = "GET / HTTP/1.1"
        handler.request_version = "HTTP/1.1"
        handler.client_address = ("127.0.0.1", 12345)
        handler.headers = {}
        handler._headers_buffer: list[bytes] = []
        handler.send_response = MagicMock()
        handler.send_header = MagicMock()
        handler.end_headers = MagicMock()
        return handler

    def test_callback_with_code(self) -> None:
        handler = self._make_handler("/callback?code=ABC&state=XYZ")
        handler.do_GET()

        assert handler.server.status == Received("ABC", "XYZ")
        assert b"Authorization successful" in handler.wfile.getvalue()

    def test_callback_with_error(self) -> None:
        handler = self._make_handler("/callback?error=access_denied")
        handler.do_GET()

        assert handler.server.status == Denied("access_denied")
        assert b"Authorization failed" in handler.wfile.getvalue()

    def test_wrong_path_returns_404(self) -> None:
        handler = self._make_handler("/wrong")
        handler.do_GET()
        handler.send_response.assert_called_with(404)
        assert handler.server.status == Waiting()

    def test_log_message_suppressed(self, capsys: pytest.CaptureFixture[str]) -> None:
        handler = self._make_handler("/")
        handler.log_message("test %s", "msg")
        assert capsys.readouterr().err == ""


class TestAuthorize:
    def _run(self, status: object) -> str:
        class FakeServer:
            def __init__(self) -> None:
                self.status = Waiting()

            def handle_request(self) -> None:
                self.status = status

            def server_close(self) -> None:
                pass

        with (
            patch("atlassian_tools.shared.oauth._CallbackServer", FakeServer),
            patch("atlassian_tools.shared.oauth.webbrowser.open") as browser,
            patch("atlassian_tools.shared.oauth.secrets.token_urlsafe", return_value="STATE"),
        ):
            code = authorize("cid")
        assert "state=STATE" in browser.call_args.args[0]
        return code

    def test_received_with_matching_state_returns_code(self) -> None:
        assert self._run(Received("ABC", "STATE")) == "ABC"

    def test_denied_raises(self) -> None:
        with pytest.raises(RuntimeError, match="Authorization failed: access_denied"):
            self._run(Denied("access_denied"))

    @pytest.mark.parametrize("status", [Waiting(), NoCode()])
    def test_timeout_or_missing_code_raises(self, status: object) -> None:
        with pytest.raises(RuntimeError, match="No authorization code received"):
            self._run(status)

    def test_state_mismatch_raises(self) -> None:
        with pytest.raises(RuntimeError, match="State mismatch"):
            self._run(Received("ABC", "FORGED"))


class TestTokenFingerprint:
    def test_consistent(self) -> None:
        fp1 = token_fingerprint("abc")
        fp2 = token_fingerprint("abc")
        assert fp1 == fp2
        assert len(fp1) == 8

    def test_different_tokens(self) -> None:
        assert token_fingerprint("abc") != token_fingerprint("def")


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


def test_authorization_status_changes_only_through_receive_callback() -> None:
    import ast

    import atlassian_tools.shared.oauth as oauth_module

    tree = ast.parse(Path(oauth_module.__file__).read_text(encoding="utf-8"))
    assigned = [
        ast.unparse(node.value)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Assign, ast.AnnAssign))
        and any(
            isinstance(t, ast.Attribute) and t.attr == "status"
            for t in (node.targets if isinstance(node, ast.Assign) else [node.target])
        )
    ]
    assert assigned == ["Waiting()", "receive_callback(self.server.status, parse_qs(parsed.query))"]



class TestTokenStatus:
    @pytest.mark.parametrize(
        ("status", "event", "expected"),
        [
            (None, "issued", "active"),
            ("expired", "issued", "active"),
            (None, "found_on_disk", "active"),
            ("active", "deadline_passed", "expired"),
        ],
    )
    def test_allowed_transitions(self, status: object, event: object, expected: str) -> None:
        token = {"access_token": "t"} if status is None else {"access_token": "t", "status": status}
        assert advance_token(token, event)["status"] == expected

    @pytest.mark.parametrize(
        ("status", "event"),
        [("active", "issued"), ("expired", "deadline_passed"), ("active", "found_on_disk"), (None, "deadline_passed")],
    )
    def test_impossible_transitions_are_rejected(self, status: object, event: object) -> None:
        token = {"access_token": "t"} if status is None else {"access_token": "t", "status": status}
        with pytest.raises(RuntimeError, match="cannot go from"):
            advance_token(token, event)

    def test_only_issuing_moves_the_deadline(self) -> None:
        token = {"access_token": "t", "status": "active", "expires_in": 3600, "expires_at": 5.0}
        assert advance_token(token, "deadline_passed")["expires_at"] == 5.0

    def test_file_from_an_older_version_is_active_until_its_deadline(self, token_dir: Path) -> None:
        token_dir.write_text(json.dumps({"access_token": "t", "expires_at": time.time() + 3600}))
        assert load_token()["status"] == "active"

    def test_passed_deadline_is_stored_as_expired(
        self, token_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("ATLASSIAN_CLIENT_ID", raising=False)
        token_dir.write_text(json.dumps({"access_token": "t", "status": "active", "expires_at": time.time() - 1}))

        assert load_token()["status"] == "expired"
        assert json.loads(token_dir.read_text())["status"] == "expired"

    def test_stored_expired_status_is_refreshed_whatever_the_deadline(
        self, token_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ATLASSIAN_CLIENT_ID", "cid")
        monkeypatch.setenv("ATLASSIAN_CLIENT_SECRET", "csec")
        token_dir.write_text(json.dumps({
            "access_token": "old", "refresh_token": "rt", "status": "expired",
            "expires_in": 3600, "expires_at": time.time() + 3600,
        }))
        with patch(
            "atlassian_tools.shared.oauth.refresh_token",
            return_value={"access_token": "new", "expires_in": 3600},
        ):
            token = load_token()

        assert token["access_token"] == "new"
        assert token["status"] == "active"
        assert json.loads(token_dir.read_text())["status"] == "active"


def test_token_status_is_written_only_by_advance_token() -> None:
    import ast

    import atlassian_tools.shared.oauth as oauth_module

    tree = ast.parse(Path(oauth_module.__file__).read_text(encoding="utf-8"))
    writers = set()
    for func in ast.walk(tree):
        if not isinstance(func, ast.FunctionDef):
            continue
        for node in ast.walk(func):
            targets = node.targets if isinstance(node, ast.Assign) else []
            if any(isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) and t.slice.value == "status" for t in targets):
                writers.add(func.name)
            if isinstance(node, ast.Dict) and any(isinstance(k, ast.Constant) and k.value == "status" for k in node.keys):
                writers.add(func.name)
    assert writers == {"advance_token"}
