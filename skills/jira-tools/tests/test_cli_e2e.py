"""End-to-end CLI tests via `main()` entry points with mocked HTTP.

These tests call the real `main()` functions (confluence_cli,
jira_cli, __main__) and let argparse/subparser/handler/HTTP-session
flow execute, with `responses` intercepting network calls. Covers:

- __main__.py router (confluence / jira / auth dispatch, bad subcommand)
- argparse construction in main()
- Environment-driven credential loading
- End-to-end request flow: session -> HTTP -> JSON decode -> envelope

Subprocess is NOT used -- we invoke main() in-process so pytest-cov
can instrument the code, and so we can redirect argv / env cleanly
with monkeypatch.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
import responses
from atlassian_tools import __main__ as entry_main
from atlassian_tools import confluence_cli, jira_cli

CONFLUENCE_DOMAIN = "test.atlassian.net"
JIRA_DOMAIN = "test.atlassian.net"


# ──────────────────────────────────────────────
# Fixtures
# ──────────────────────────────────────────────


@pytest.fixture()
def fake_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Seed environment so both CLIs pick basic auth from env vars."""
    storage = tmp_path / "storage"
    monkeypatch.setenv("ATLASSIAN_EMAIL", "test@example.com")
    monkeypatch.setenv("ATLASSIAN_API_TOKEN", "dummy-token")
    monkeypatch.setenv("ATLASSIAN_DOMAIN", CONFLUENCE_DOMAIN)
    monkeypatch.setenv("ATLASSIAN_STORAGE_ROOT", str(storage))
    # Defensively unset Jira tuning vars that may leak from the host
    # shell and silently change CLI behavior (e.g. JIRA_PROJECT_KEY
    # making `priorities` go project-scoped). Individual tests
    # re-set them as needed.
    for var in (
        "JIRA_PROJECT_KEY",
        "JIRA_SPRINT_NAME_PATTERN",
        "JIRA_DEFAULT_LABELS",
    ):
        monkeypatch.delenv(var, raising=False)
    return storage


def _run_cli(
    cli_main: Any,
    argv: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Invoke a CLI's `main()` with a fabricated argv."""
    monkeypatch.setattr(sys, "argv", argv)
    cli_main()


# ──────────────────────────────────────────────
# __main__ router
# ──────────────────────────────────────────────


class TestMainRouter:
    def test_no_args_prints_usage_and_exits(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sys, "argv", ["atlassian-tools"])

        with pytest.raises(SystemExit) as exc:
            entry_main.main()
        assert exc.value.code == 1
        assert "Usage:" in capsys.readouterr().out

    def test_help_prints_usage_and_exits_zero(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sys, "argv", ["atlassian-tools", "--help"])

        with pytest.raises(SystemExit) as exc:
            entry_main.main()
        assert exc.value.code == 0
        assert "confluence" in capsys.readouterr().out

    def test_short_help_flag(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sys, "argv", ["atlassian-tools", "-h"])
        with pytest.raises(SystemExit):
            entry_main.main()
        assert "Usage:" in capsys.readouterr().out

    def test_unknown_subcommand_exits_nonzero(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sys, "argv", ["atlassian-tools", "banana"])
        with pytest.raises(SystemExit) as exc:
            entry_main.main()
        assert exc.value.code == 1
        assert "Unknown subcommand" in capsys.readouterr().out

    @pytest.mark.parametrize("flag", ["--version", "-V"])
    def test_version_reports_installed_version(
        self,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
        flag: str,
    ) -> None:
        """Distinguishes a stale uvx cached build from a fresh one."""
        from atlassian_tools import __version__

        monkeypatch.setattr(sys, "argv", ["atlassian-tools", flag])
        with pytest.raises(SystemExit) as exc:
            entry_main.main()
        assert exc.value.code == 0
        assert capsys.readouterr().out.strip() == __version__


# ──────────────────────────────────────────────
# Confluence CLI end-to-end (list)
# ──────────────────────────────────────────────


class TestConfluenceCliE2E:
    def test_list_empty_storage_emits_envelope(
        self,
        fake_env: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """`confluence-cli list --json` drives the full argparse -> handler
        path and produces exactly one envelope line on stdout."""
        _run_cli(
            confluence_cli.main,
            ["confluence-cli", "list", "--json"],
            monkeypatch,
        )

        out = capsys.readouterr().out
        envelope = json.loads(out.strip().splitlines()[-1])
        assert envelope["type"] == "page_list"
        assert envelope["data"] == {"count": 0, "pages": []}

    @responses.activate
    def test_retrieve_with_mocked_api(
        self,
        fake_env: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Full round trip: CLI -> ConfluenceCommands -> Client ->
        requests.Session -> mocked HTTP -> back through the stack."""
        page_payload = {
            "id": "123",
            "title": "E2E Page",
            "status": "current",
            "version": {"number": 1},
            "spaceId": "99",
            "body": {
                "atlas_doc_format": {
                    "value": json.dumps(
                        {
                            "type": "doc",
                            "version": 1,
                            "content": [
                                {
                                    "type": "paragraph",
                                    "content": [{"type": "text", "text": "hello"}],
                                }
                            ],
                        }
                    )
                }
            },
            "_links": {"base": "https://test.atlassian.net", "webui": "/wiki/p/123"},
        }
        responses.add(
            responses.GET,
            f"https://{CONFLUENCE_DOMAIN}/wiki/api/v2/pages/123",
            json=page_payload,
            status=200,
        )

        _run_cli(
            confluence_cli.main,
            ["confluence-cli", "retrieve", "123", "--json"],
            monkeypatch,
        )

        out = capsys.readouterr().out
        env = json.loads(out.strip().splitlines()[-1])
        assert env["type"] == "retrieve_result"
        assert env["data"]["page_id"] == "123"
        assert env["data"]["title"] == "E2E Page"
        assert env["data"]["markdown_file"] is not None

    @responses.activate
    def test_retrieve_404_emits_not_found_envelope(
        self,
        fake_env: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        responses.add(
            responses.GET,
            f"https://{CONFLUENCE_DOMAIN}/wiki/api/v2/pages/999",
            json={"errors": [{"title": "Page not found"}]},
            status=404,
        )

        with pytest.raises(SystemExit) as exc:
            _run_cli(
                confluence_cli.main,
                ["confluence-cli", "retrieve", "999", "--json"],
                monkeypatch,
            )
        assert exc.value.code == 1

        env = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert env["type"] == "error"
        assert env["data"]["kind"] == "not_found"


# ──────────────────────────────────────────────
# Jira CLI end-to-end (list + get)
# ──────────────────────────────────────────────


class TestJiraCliE2E:
    def test_list_empty_storage_emits_envelope(
        self,
        fake_env: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _run_cli(jira_cli.main, ["jira-cli", "list", "--json"], monkeypatch)

        envelope = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert envelope["type"] == "issue_list"
        assert envelope["data"] == {"count": 0, "issues": []}

    @responses.activate
    def test_get_with_mocked_api(
        self,
        fake_env: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        issue_payload = {
            "key": "PROJ-1",
            "id": "10001",
            "fields": {
                "summary": "E2E issue",
                "status": {"name": "To Do"},
                "issuetype": {"name": "Task"},
                "project": {"key": "PROJ"},
                "assignee": {"displayName": "Alice"},
                "reporter": {"displayName": "Bob"},
                "priority": {"name": "Medium"},
                "created": "2026-01-01T00:00:00.000+0000",
                "updated": "2026-01-02T00:00:00.000+0000",
            },
        }
        responses.add(
            responses.GET,
            f"https://{JIRA_DOMAIN}/rest/api/3/issue/PROJ-1",
            json=issue_payload,
            status=200,
        )

        _run_cli(
            jira_cli.main,
            ["jira-cli", "get", "PROJ-1", "--json"],
            monkeypatch,
        )

        env = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert env["type"] == "issue_get_result"
        assert env["data"]["key"] == "PROJ-1"
        assert env["data"]["summary"] == "E2E issue"
        assert env["data"]["recursive"] is False

    @responses.activate
    def test_get_404_emits_not_found(
        self,
        fake_env: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        responses.add(
            responses.GET,
            f"https://{JIRA_DOMAIN}/rest/api/3/issue/X-999",
            json={"errorMessages": ["Issue does not exist"]},
            status=404,
        )

        with pytest.raises(SystemExit):
            _run_cli(
                jira_cli.main,
                ["jira-cli", "get", "X-999", "--json"],
                monkeypatch,
            )

        env = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert env["type"] == "error"
        assert env["data"]["kind"] == "not_found"

    # ───────── whoami (v2.1.0) ─────────

    @responses.activate
    def test_whoami_prints_account_fields(
        self,
        fake_env: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        responses.add(
            responses.GET,
            f"https://{JIRA_DOMAIN}/rest/api/3/myself",
            json={
                "accountId": "712020:aaa",
                "displayName": "Hank Liao",
                "emailAddress": "hank@example.com",
            },
            status=200,
        )
        _run_cli(jira_cli.main, ["jira-cli", "whoami"], monkeypatch)
        out = capsys.readouterr().out
        assert "712020:aaa" in out
        assert "Hank Liao" in out
        assert "hank@example.com" in out
        assert "api-token" in out  # auth method detected from Basic auth header

    # ───────── priorities (v2.1.0) ─────────

    @responses.activate
    def test_priorities_site_level(
        self,
        fake_env: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Site-level path requires no JIRA_PROJECT_KEY default in env;
        # the user's shell may have one set, so clear it explicitly.
        monkeypatch.delenv("JIRA_PROJECT_KEY", raising=False)
        responses.add(
            responses.GET,
            f"https://{JIRA_DOMAIN}/rest/api/3/priority/search",
            json={
                "values": [
                    {"id": "1", "name": "P0", "description": "Critical"},
                    {"id": "2", "name": "P1"},
                ],
                "isLast": True,
            },
            status=200,
        )
        _run_cli(jira_cli.main, ["jira-cli", "priorities"], monkeypatch)
        out = capsys.readouterr().out
        assert "P0" in out
        assert "P1" in out
        assert "site-level" in out

    @responses.activate
    def test_priorities_project_scoped(
        self,
        fake_env: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        responses.add(
            responses.GET,
            f"https://{JIRA_DOMAIN}/rest/api/3/issue/createmeta",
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
        _run_cli(jira_cli.main, ["jira-cli", "priorities", "PROJ"], monkeypatch)
        out = capsys.readouterr().out
        assert "for PROJ" in out
        assert "P0" in out
        assert "P1" in out

    # ───────── open (v2.1.0) ─────────

    def test_open_calls_webbrowser(
        self,
        fake_env: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """`jira open <key>` must call webbrowser.open with the browse URL."""
        import webbrowser

        captured: dict[str, Any] = {}

        def fake_open(url: str, *args: Any, **kwargs: Any) -> bool:
            captured["url"] = url
            return True

        monkeypatch.setattr(webbrowser, "open", fake_open)
        _run_cli(jira_cli.main, ["jira-cli", "open", "PROJ-123"], monkeypatch)

        assert captured["url"] == f"https://{JIRA_DOMAIN}/browse/PROJ-123"
        assert "Opened" in capsys.readouterr().out

    # ───────── assign (v2.1.0) ─────────

    @responses.activate
    def test_assign_resolves_email_and_puts_assignee(
        self,
        fake_env: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # /user/search returns one active match → resolves clean
        responses.add(
            responses.GET,
            f"https://{JIRA_DOMAIN}/rest/api/3/user/search",
            json=[
                {
                    "accountId": "712020:bbb",
                    "displayName": "Jane Doe",
                    "emailAddress": "jane_doe@example.com",
                    "active": True,
                }
            ],
            status=200,
        )
        # PUT /issue/.../assignee returns 204
        responses.add(
            responses.PUT,
            f"https://{JIRA_DOMAIN}/rest/api/3/issue/PROJ-1/assignee",
            status=204,
        )
        # The post-assign sync call fetches the issue
        responses.add(
            responses.GET,
            f"https://{JIRA_DOMAIN}/rest/api/3/issue/PROJ-1",
            json={
                "key": "PROJ-1",
                "id": "10001",
                "fields": {
                    "summary": "test",
                    "status": {"name": "To Do"},
                    "issuetype": {"name": "Task"},
                    "project": {"key": "PROJ"},
                    "assignee": {"displayName": "Jane Doe"},
                    "reporter": {"displayName": "Hank"},
                    "priority": {"name": "P1"},
                    "created": "2026-01-01T00:00:00.000+0000",
                    "updated": "2026-01-02T00:00:00.000+0000",
                },
            },
            status=200,
        )

        _run_cli(
            jira_cli.main,
            [
                "jira-cli",
                "assign",
                "PROJ-1",
                "--user",
                "jane_doe@example.com",
            ],
            monkeypatch,
        )
        out = capsys.readouterr().out
        assert "Assigned PROJ-1" in out
        assert "712020:bbb" in out

    @responses.activate
    def test_assign_zero_match_exits_one(
        self,
        fake_env: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        responses.add(
            responses.GET,
            f"https://{JIRA_DOMAIN}/rest/api/3/user/search",
            json=[],
            status=200,
        )
        with pytest.raises(SystemExit) as exc:
            _run_cli(
                jira_cli.main,
                ["jira-cli", "assign", "PROJ-1", "--user", "ghost@example.com"],
                monkeypatch,
            )
        assert exc.value.code == 1
        err = capsys.readouterr().err
        assert "No user matches" in err

    # ───────── create --sprint / --assignee (v2.1.0) ─────────

    @responses.activate
    def test_create_with_sprint_id(
        self,
        fake_env: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """--sprint with a numeric id calls the Agile API directly,
        bypassing the JIRA_SPRINT_NAME_PATTERN auto-resolver."""
        monkeypatch.setenv("JIRA_PROJECT_KEY", "PROJ")

        # createmeta lookup
        responses.add(
            responses.GET,
            f"https://{JIRA_DOMAIN}/rest/api/3/issue/createmeta",
            json={"projects": [{"issuetypes": [{"id": "10001", "name": "Task"}]}]},
            status=200,
        )
        # create_issue
        responses.add(
            responses.POST,
            f"https://{JIRA_DOMAIN}/rest/api/3/issue",
            json={"key": "PROJ-99", "id": "20001"},
            status=201,
        )
        # current user lookup (auto-assignee fallback when --assignee absent)
        responses.add(
            responses.GET,
            f"https://{JIRA_DOMAIN}/rest/api/3/myself",
            json={"accountId": "me-123", "displayName": "Me"},
            status=200,
        )
        # Sprint-add via Agile API
        responses.add(
            responses.POST,
            f"https://{JIRA_DOMAIN}/rest/agile/1.0/sprint/42/issue",
            status=204,
        )

        _run_cli(
            jira_cli.main,
            [
                "jira-cli",
                "create",
                "Task",
                "Quick fix",
                "--sprint",
                "42",
                "-p",
                "P1",
            ],
            monkeypatch,
        )
        out = capsys.readouterr().out
        assert "Created: PROJ-99" in out
        assert "sprint id 42" in out


# ──────────────────────────────────────────────
# __main__ router dispatch to real subcommands
# ──────────────────────────────────────────────


class TestMainDispatch:
    def test_dispatches_to_confluence_main(
        self,
        fake_env: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """`atlassian-tools confluence list --json` reaches the
        Confluence CLI via the router."""
        monkeypatch.setattr(
            sys,
            "argv",
            ["atlassian-tools", "confluence", "list", "--json"],
        )
        entry_main.main()

        env = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert env["type"] == "page_list"

    def test_dispatches_to_jira_main(
        self,
        fake_env: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(sys, "argv", ["atlassian-tools", "jira", "list", "--json"])
        entry_main.main()

        env = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert env["type"] == "issue_list"
