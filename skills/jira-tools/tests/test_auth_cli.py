"""Tests for auth_cli.py - Auth subcommand."""

from __future__ import annotations

import json
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from atlassian_tools.auth_cli import cmd_export, cmd_login, cmd_logout, cmd_status


@pytest.fixture()
def token_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redirect oauth token file to a temp directory."""
    token_file = tmp_path / "oauth.json"
    monkeypatch.setattr("atlassian_tools.shared.oauth.OAUTH_TOKEN_FILE", token_file)
    monkeypatch.setattr("atlassian_tools.shared.oauth.OAUTH_DIR", tmp_path)
    monkeypatch.setattr("atlassian_tools.auth_cli.OAUTH_TOKEN_FILE", token_file)
    return token_file


@pytest.fixture()
def mock_args() -> type:
    """Create a minimal args namespace."""

    class Args:
        json = False

    return Args


# -- cmd_login -----------------------------------------------------------------


class TestCmdLogin:
    def test_missing_client_id(
        self, monkeypatch: pytest.MonkeyPatch, token_dir: Path
    ) -> None:
        monkeypatch.delenv("ATLASSIAN_CLIENT_ID", raising=False)
        monkeypatch.delenv("ATLASSIAN_CLIENT_SECRET", raising=False)

        with pytest.raises(SystemExit):
            cmd_login(type("A", (), {})())

    def test_missing_client_secret(
        self, monkeypatch: pytest.MonkeyPatch, token_dir: Path
    ) -> None:
        monkeypatch.setenv("ATLASSIAN_CLIENT_ID", "cid")
        monkeypatch.delenv("ATLASSIAN_CLIENT_SECRET", raising=False)

        with pytest.raises(SystemExit):
            cmd_login(type("A", (), {})())

    def test_authorize_failure(
        self, monkeypatch: pytest.MonkeyPatch, token_dir: Path
    ) -> None:
        monkeypatch.setenv("ATLASSIAN_CLIENT_ID", "cid")
        monkeypatch.setenv("ATLASSIAN_CLIENT_SECRET", "csec")

        with (
            patch(
                "atlassian_tools.auth_cli.authorize",
                side_effect=RuntimeError("timeout"),
            ),
            pytest.raises(SystemExit),
        ):
            cmd_login(type("A", (), {})())

    def test_full_flow_success(
        self, monkeypatch: pytest.MonkeyPatch, token_dir: Path
    ) -> None:
        monkeypatch.setenv("ATLASSIAN_CLIENT_ID", "cid")
        monkeypatch.setenv("ATLASSIAN_CLIENT_SECRET", "csec")

        token_resp = {
            "access_token": "at",
            "refresh_token": "rt",
            "expires_in": 3600,
            "scope": "read:jira-work",
        }

        with (
            patch("atlassian_tools.auth_cli.authorize", return_value="code123"),
            patch("atlassian_tools.auth_cli.exchange_code", return_value=token_resp),
            patch(
                "atlassian_tools.auth_cli.fetch_cloud_info",
                return_value=("cloud-1", "https://mysite.atlassian.net"),
            ),
        ):
            cmd_login(type("A", (), {})())

        assert token_dir.exists()
        saved = json.loads(token_dir.read_text())
        assert saved["access_token"] == "at"
        assert saved["cloud_id"] == "cloud-1"
        assert saved["site_url"] == "https://mysite.atlassian.net"

    def test_exchange_failure(
        self, monkeypatch: pytest.MonkeyPatch, token_dir: Path
    ) -> None:
        monkeypatch.setenv("ATLASSIAN_CLIENT_ID", "cid")
        monkeypatch.setenv("ATLASSIAN_CLIENT_SECRET", "csec")

        with (
            patch("atlassian_tools.auth_cli.authorize", return_value="code"),
            patch(
                "atlassian_tools.auth_cli.exchange_code",
                side_effect=RuntimeError("bad code"),
            ),
            pytest.raises(SystemExit),
        ):
            cmd_login(type("A", (), {})())

    def test_fetch_cloud_info_failure(
        self, monkeypatch: pytest.MonkeyPatch, token_dir: Path
    ) -> None:
        monkeypatch.setenv("ATLASSIAN_CLIENT_ID", "cid")
        monkeypatch.setenv("ATLASSIAN_CLIENT_SECRET", "csec")

        token_resp = {"access_token": "at", "expires_in": 3600}
        with (
            patch("atlassian_tools.auth_cli.authorize", return_value="code"),
            patch("atlassian_tools.auth_cli.exchange_code", return_value=token_resp),
            patch(
                "atlassian_tools.auth_cli.fetch_cloud_info",
                side_effect=RuntimeError("no sites"),
            ),
            pytest.raises(SystemExit),
        ):
            cmd_login(type("A", (), {})())


# -- cmd_status ----------------------------------------------------------------


class TestCmdStatus:
    def test_status_oauth(
        self,
        monkeypatch: pytest.MonkeyPatch,
        token_dir: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        data = {
            "access_token": "mytoken",
            "cloud_id": "cloud-1",
            "site_url": "https://site.atlassian.net",
            "expires_at": time.time() + 3600,
            "scope": "read:jira-work",
            "refresh_token": "rt",
        }
        token_dir.write_text(json.dumps(data))

        cmd_status(type("A", (), {})())
        output = capsys.readouterr().out
        assert "OAuth 2.0" in output
        assert "cloud-1" in output
        assert "site.atlassian.net" in output
        assert "read:jira-work" in output

    def test_status_basic(
        self,
        monkeypatch: pytest.MonkeyPatch,
        token_dir: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.delenv("ATLASSIAN_TOKEN", raising=False)
        monkeypatch.delenv("ATLASSIAN_CLOUD_ID", raising=False)
        monkeypatch.setenv("ATLASSIAN_DOMAIN", "site.atlassian.net")
        monkeypatch.setenv("ATLASSIAN_EMAIL", "user@test.com")
        monkeypatch.setenv("ATLASSIAN_API_TOKEN", "secret_token")

        cmd_status(type("A", (), {})())
        output = capsys.readouterr().out
        assert "API Token" in output
        assert "user@test.com" in output

    def test_status_none(
        self,
        monkeypatch: pytest.MonkeyPatch,
        token_dir: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.delenv("ATLASSIAN_TOKEN", raising=False)
        monkeypatch.delenv("ATLASSIAN_CLOUD_ID", raising=False)
        monkeypatch.delenv("ATLASSIAN_EMAIL", raising=False)
        monkeypatch.delenv("ATLASSIAN_API_TOKEN", raising=False)

        cmd_status(type("A", (), {})())
        output = capsys.readouterr().out
        assert "none" in output

    def test_status_expired_token(
        self,
        monkeypatch: pytest.MonkeyPatch,
        token_dir: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Expired token shows expired status."""
        monkeypatch.delenv("ATLASSIAN_CLIENT_ID", raising=False)
        data = {
            "access_token": "old",
            "cloud_id": "c",
            "site_url": "https://x.atlassian.net",
            "expires_at": time.time() - 100,
        }
        token_dir.write_text(json.dumps(data))

        cmd_status(type("A", (), {})())
        output = capsys.readouterr().out
        assert "expired" in output.lower() or "auto-refresh" in output.lower()


# -- cmd_logout ----------------------------------------------------------------


class TestCmdLogout:
    def test_logout_with_token(
        self, token_dir: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        token_dir.write_text("{}")
        cmd_logout(type("A", (), {})())
        assert not token_dir.exists()
        output = capsys.readouterr().out
        assert "removed" in output.lower()

    def test_logout_no_token(
        self, token_dir: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        cmd_logout(type("A", (), {})())
        output = capsys.readouterr().out
        assert "No OAuth token" in output


# -- cmd_export ----------------------------------------------------------------


class TestCmdExport:
    def test_export_env_vars(
        self, token_dir: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        data = {
            "access_token": "my_token",
            "cloud_id": "cloud-abc",
            "site_url": "https://site.atlassian.net",
            "expires_at": time.time() + 3600,
        }
        token_dir.write_text(json.dumps(data))

        args = type("A", (), {"json": False})()
        cmd_export(args)
        output = capsys.readouterr().out
        assert 'export ATLASSIAN_TOKEN="my_token"' in output
        assert 'export ATLASSIAN_CLOUD_ID="cloud-abc"' in output
        assert 'export ATLASSIAN_SITE_URL="https://site.atlassian.net"' in output

    def test_export_json(
        self, token_dir: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        data = {
            "access_token": "tok",
            "cloud_id": "c",
            "expires_at": time.time() + 3600,
        }
        token_dir.write_text(json.dumps(data))

        args = type("A", (), {"json": True})()
        cmd_export(args)
        output = capsys.readouterr().out
        parsed = json.loads(output)
        assert parsed["access_token"] == "tok"
        assert parsed["cloud_id"] == "c"

    def test_export_no_token(self, token_dir: Path) -> None:
        args = type("A", (), {"json": False})()
        with pytest.raises(SystemExit):
            cmd_export(args)
