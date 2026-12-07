"""Tests for shared/auth.py - Unified credential loading."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from atlassian_tools.shared.auth import (
    AtlassianCredentials,
    load_credentials,
)


@pytest.fixture()
def no_oauth_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure no OAuth token file exists."""
    token_file = tmp_path / "oauth.json"
    monkeypatch.setattr("atlassian_tools.shared.oauth.OAUTH_TOKEN_FILE", token_file)
    monkeypatch.setattr("atlassian_tools.shared.oauth.OAUTH_DIR", tmp_path)


@pytest.fixture()
def oauth_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create a valid OAuth token file."""
    token_file = tmp_path / "oauth.json"
    monkeypatch.setattr("atlassian_tools.shared.oauth.OAUTH_TOKEN_FILE", token_file)
    monkeypatch.setattr("atlassian_tools.shared.oauth.OAUTH_DIR", tmp_path)
    data = {
        "access_token": "oauth_token_123",
        "cloud_id": "cloud-abc",
        "site_url": "https://mysite.atlassian.net",
        "expires_at": time.time() + 3600,
    }
    token_file.write_text(json.dumps(data))
    return token_file


# -- Priority tests ------------------------------------------------------------


class TestLoadCredentialsPriority:
    def test_oauth_file_first(
        self, oauth_file: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """OAuth file takes priority over env vars."""
        monkeypatch.setenv("ATLASSIAN_TOKEN", "env_token")
        monkeypatch.setenv("ATLASSIAN_CLOUD_ID", "env_cloud")
        monkeypatch.setenv("ATLASSIAN_EMAIL", "user@test.com")
        monkeypatch.setenv("ATLASSIAN_API_TOKEN", "api_token")

        creds = load_credentials(silent=True)
        assert creds.auth_type == "oauth"
        assert creds.access_token == "oauth_token_123"
        assert creds.cloud_id == "cloud-abc"

    def test_oauth_env_over_basic(
        self, no_oauth_file: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """OAuth env vars take priority over Basic Auth."""
        monkeypatch.setenv("ATLASSIAN_TOKEN", "env_token")
        monkeypatch.setenv("ATLASSIAN_CLOUD_ID", "env_cloud")
        monkeypatch.setenv("ATLASSIAN_EMAIL", "user@test.com")
        monkeypatch.setenv("ATLASSIAN_API_TOKEN", "api_token")

        creds = load_credentials(silent=True)
        assert creds.auth_type == "oauth"
        assert creds.access_token == "env_token"
        assert creds.cloud_id == "env_cloud"

    def test_basic_auth_fallback(
        self, no_oauth_file: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Falls back to Basic Auth when no OAuth available."""
        monkeypatch.delenv("ATLASSIAN_TOKEN", raising=False)
        monkeypatch.delenv("ATLASSIAN_CLOUD_ID", raising=False)
        monkeypatch.setenv("ATLASSIAN_DOMAIN", "site.atlassian.net")
        monkeypatch.setenv("ATLASSIAN_EMAIL", "user@test.com")
        monkeypatch.setenv("ATLASSIAN_API_TOKEN", "api_token")

        creds = load_credentials(silent=True)
        assert creds.auth_type == "basic"
        assert creds.email == "user@test.com"
        assert creds.domain == "site.atlassian.net"

    def test_basic_auth_custom_domain(
        self, no_oauth_file: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("ATLASSIAN_TOKEN", raising=False)
        monkeypatch.delenv("ATLASSIAN_CLOUD_ID", raising=False)
        monkeypatch.setenv("ATLASSIAN_DOMAIN", "custom.atlassian.net")
        monkeypatch.setenv("ATLASSIAN_EMAIL", "user@test.com")
        monkeypatch.setenv("ATLASSIAN_API_TOKEN", "tok")

        creds = load_credentials(silent=True)
        assert creds.auth_type == "basic"
        assert creds.domain == "custom.atlassian.net"

    def test_no_credentials_silent(
        self, no_oauth_file: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Silent mode returns auth_type='none' instead of sys.exit."""
        monkeypatch.delenv("ATLASSIAN_TOKEN", raising=False)
        monkeypatch.delenv("ATLASSIAN_CLOUD_ID", raising=False)
        monkeypatch.delenv("ATLASSIAN_EMAIL", raising=False)
        monkeypatch.delenv("ATLASSIAN_API_TOKEN", raising=False)

        creds = load_credentials(silent=True)
        assert creds.auth_type == "none"

    def test_no_credentials_exits(
        self, no_oauth_file: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Non-silent mode calls sys.exit(1) when no credentials."""
        monkeypatch.delenv("ATLASSIAN_TOKEN", raising=False)
        monkeypatch.delenv("ATLASSIAN_CLOUD_ID", raising=False)
        monkeypatch.delenv("ATLASSIAN_EMAIL", raising=False)
        monkeypatch.delenv("ATLASSIAN_API_TOKEN", raising=False)

        with pytest.raises(SystemExit) as exc_info:
            load_credentials(silent=False)
        assert exc_info.value.code == 1


# -- Partial env var edge cases ------------------------------------------------


class TestPartialEnvVars:
    def test_oauth_env_token_only_no_cloud_id(
        self, no_oauth_file: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """ATLASSIAN_TOKEN without CLOUD_ID falls through to Basic Auth."""
        monkeypatch.setenv("ATLASSIAN_TOKEN", "tok")
        monkeypatch.delenv("ATLASSIAN_CLOUD_ID", raising=False)
        monkeypatch.setenv("ATLASSIAN_DOMAIN", "site.atlassian.net")
        monkeypatch.setenv("ATLASSIAN_EMAIL", "user@test.com")
        monkeypatch.setenv("ATLASSIAN_API_TOKEN", "api_tok")

        creds = load_credentials(silent=True)
        assert creds.auth_type == "basic"

    def test_oauth_env_cloud_id_only_no_token(
        self, no_oauth_file: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """ATLASSIAN_CLOUD_ID without TOKEN falls through to Basic Auth."""
        monkeypatch.delenv("ATLASSIAN_TOKEN", raising=False)
        monkeypatch.setenv("ATLASSIAN_CLOUD_ID", "cid")
        monkeypatch.setenv("ATLASSIAN_DOMAIN", "site.atlassian.net")
        monkeypatch.setenv("ATLASSIAN_EMAIL", "user@test.com")
        monkeypatch.setenv("ATLASSIAN_API_TOKEN", "api_tok")

        creds = load_credentials(silent=True)
        assert creds.auth_type == "basic"

    def test_basic_auth_email_only(
        self, no_oauth_file: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """EMAIL without API_TOKEN -> no credentials."""
        monkeypatch.delenv("ATLASSIAN_TOKEN", raising=False)
        monkeypatch.delenv("ATLASSIAN_CLOUD_ID", raising=False)
        monkeypatch.setenv("ATLASSIAN_EMAIL", "user@test.com")
        monkeypatch.delenv("ATLASSIAN_API_TOKEN", raising=False)

        creds = load_credentials(silent=True)
        assert creds.auth_type == "none"

    def test_basic_auth_api_token_only(
        self, no_oauth_file: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """API_TOKEN without EMAIL -> no credentials."""
        monkeypatch.delenv("ATLASSIAN_TOKEN", raising=False)
        monkeypatch.delenv("ATLASSIAN_CLOUD_ID", raising=False)
        monkeypatch.delenv("ATLASSIAN_EMAIL", raising=False)
        monkeypatch.setenv("ATLASSIAN_API_TOKEN", "tok")

        creds = load_credentials(silent=True)
        assert creds.auth_type == "none"


# -- OAuth file edge cases -----------------------------------------------------


class TestOAuthFileEdgeCases:
    def test_oauth_file_missing_cloud_id_falls_through(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """OAuth file without cloud_id falls through to env vars."""
        token_file = tmp_path / "oauth.json"
        monkeypatch.setattr("atlassian_tools.shared.oauth.OAUTH_TOKEN_FILE", token_file)
        monkeypatch.setattr("atlassian_tools.shared.oauth.OAUTH_DIR", tmp_path)
        # Token without cloud_id
        token_file.write_text(
            json.dumps(
                {
                    "access_token": "tok",
                    "expires_at": time.time() + 3600,
                }
            )
        )
        monkeypatch.setenv("ATLASSIAN_DOMAIN", "site.atlassian.net")
        monkeypatch.setenv("ATLASSIAN_EMAIL", "u@t.com")
        monkeypatch.setenv("ATLASSIAN_API_TOKEN", "api")

        creds = load_credentials(silent=True)
        assert creds.auth_type == "basic"

    def test_oauth_file_empty_access_token_falls_through(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """OAuth file with empty access_token falls through."""
        token_file = tmp_path / "oauth.json"
        monkeypatch.setattr("atlassian_tools.shared.oauth.OAUTH_TOKEN_FILE", token_file)
        monkeypatch.setattr("atlassian_tools.shared.oauth.OAUTH_DIR", tmp_path)
        token_file.write_text(
            json.dumps(
                {
                    "access_token": "",
                    "cloud_id": "c",
                }
            )
        )
        monkeypatch.setenv("ATLASSIAN_DOMAIN", "site.atlassian.net")
        monkeypatch.setenv("ATLASSIAN_EMAIL", "u@t.com")
        monkeypatch.setenv("ATLASSIAN_API_TOKEN", "api")

        creds = load_credentials(silent=True)
        assert creds.auth_type == "basic"


# -- Default values ------------------------------------------------------------


class TestDefaultValues:
    def test_oauth_env_site_url_from_domain(
        self, no_oauth_file: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ATLASSIAN_TOKEN", "tok")
        monkeypatch.setenv("ATLASSIAN_CLOUD_ID", "cid")
        monkeypatch.delenv("ATLASSIAN_SITE_URL", raising=False)
        monkeypatch.setenv("ATLASSIAN_DOMAIN", "site.atlassian.net")

        creds = load_credentials(silent=True)
        assert creds.site_url == "https://site.atlassian.net"

    def test_oauth_env_custom_site_url(
        self, no_oauth_file: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ATLASSIAN_TOKEN", "tok")
        monkeypatch.setenv("ATLASSIAN_CLOUD_ID", "cid")
        monkeypatch.setenv("ATLASSIAN_SITE_URL", "https://other.atlassian.net")

        creds = load_credentials(silent=True)
        assert creds.site_url == "https://other.atlassian.net"

    def test_basic_auth_requires_domain(
        self,
        no_oauth_file: None,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.delenv("ATLASSIAN_TOKEN", raising=False)
        monkeypatch.delenv("ATLASSIAN_CLOUD_ID", raising=False)
        monkeypatch.delenv("ATLASSIAN_DOMAIN", raising=False)
        monkeypatch.setenv("ATLASSIAN_EMAIL", "u@t.com")
        monkeypatch.setenv("ATLASSIAN_API_TOKEN", "tok")

        assert load_credentials(silent=True).auth_type == "none"
        with pytest.raises(SystemExit):
            load_credentials()
        assert "ATLASSIAN_DOMAIN is not set" in capsys.readouterr().err


# -- Client from_credentials --------------------------------------------------


class TestClientFromCredentials:
    def test_confluence_oauth(self) -> None:
        from atlassian_tools.confluence_client.client import ConfluenceClient

        creds = AtlassianCredentials(
            auth_type="oauth",
            access_token="bearer_tok",
            cloud_id="cloud-123",
            site_url="https://mysite.atlassian.net",
        )
        client = ConfluenceClient.from_credentials(creds)
        assert client.base_url == "https://api.atlassian.com/ex/confluence/cloud-123"
        assert client.headers["Authorization"] == "Bearer bearer_tok"
        assert client.domain == "mysite.atlassian.net"

    def test_confluence_basic(self) -> None:
        from atlassian_tools.confluence_client.client import ConfluenceClient

        creds = AtlassianCredentials(
            auth_type="basic",
            domain="test.atlassian.net",
            email="user@test.com",
            api_token="tok",
        )
        client = ConfluenceClient.from_credentials(creds)
        assert client.base_url == "https://test.atlassian.net/wiki/api/v2"
        assert "Basic" in client.headers["Authorization"]

    def test_confluence_oauth_none_site_url(self) -> None:
        from atlassian_tools.confluence_client.client import ConfluenceClient

        creds = AtlassianCredentials(
            auth_type="oauth",
            access_token="tok",
            cloud_id="c",
            site_url=None,
        )
        client = ConfluenceClient.from_credentials(creds)
        assert client.domain == ""

    def test_jira_oauth(self) -> None:
        from atlassian_tools.jira_client.client import JiraClient

        creds = AtlassianCredentials(
            auth_type="oauth",
            access_token="bearer_tok",
            cloud_id="cloud-456",
            site_url="https://mysite.atlassian.net",
        )
        client = JiraClient.from_credentials(creds)
        assert client.base_url == "https://api.atlassian.com/ex/jira/cloud-456"
        assert client.headers["Authorization"] == "Bearer bearer_tok"

    def test_jira_basic(self) -> None:
        from atlassian_tools.jira_client.client import JiraClient

        creds = AtlassianCredentials(
            auth_type="basic",
            domain="test.atlassian.net",
            email="user@test.com",
            api_token="tok",
        )
        client = JiraClient.from_credentials(creds)
        assert client.base_url == "https://test.atlassian.net/rest/api/3"
        assert "Basic" in client.headers["Authorization"]

    def test_jira_oauth_none_site_url(self) -> None:
        from atlassian_tools.jira_client.client import JiraClient

        creds = AtlassianCredentials(
            auth_type="oauth",
            access_token="tok",
            cloud_id="c",
            site_url=None,
        )
        client = JiraClient.from_credentials(creds)
        assert client.domain == ""

    def test_oauth_headers_have_json_content_type(self) -> None:
        from atlassian_tools.confluence_client.client import ConfluenceClient

        creds = AtlassianCredentials(
            auth_type="oauth",
            access_token="tok",
            cloud_id="c",
            site_url="https://x.atlassian.net",
        )
        client = ConfluenceClient.from_credentials(creds)
        assert client.headers["Accept"] == "application/json"
        assert client.headers["Content-Type"] == "application/json"
