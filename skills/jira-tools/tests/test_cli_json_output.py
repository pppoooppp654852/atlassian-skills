"""Unit tests for CLI `--json` envelopes on both confluence_cli and jira_cli.

These tests exercise the command handlers directly with a mocked Commands
facade, so they don't need network or storage. The contract under test is
the `{type, data}` envelope shape documented in SKILL.md "JSON output
schemas".
"""

from __future__ import annotations

import argparse
import json
from typing import Any
from unittest.mock import MagicMock

import pytest
from atlassian_tools import confluence_cli, jira_cli
from atlassian_tools.confluence_client.exceptions import (
    AuthenticationError,
    ConfluenceAPIError,
    NotFoundError,
)
from atlassian_tools.jira_client.exceptions import (
    JiraAPIError,
)
from atlassian_tools.jira_client.exceptions import (
    NotFoundError as JiraNotFoundError,
)


def _parse_envelope(captured: str) -> dict[str, Any]:
    """Extract the last JSON line from captured stdout.

    Some commands still `print(...)` progress before emitting JSON in edge
    cases; taking the last non-empty line is robust against that.
    """
    lines = [line for line in captured.strip().splitlines() if line.strip()]
    assert lines, "no stdout captured"
    return json.loads(lines[-1])


# ──────────────────────────────────────────────
# Confluence: retrieve
# ──────────────────────────────────────────────


class TestConfluenceRetrieveJson:
    def test_single_retrieve_emits_envelope(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        commands = MagicMock()
        commands.retrieve_page.return_value = {
            "page_id": "123",
            "title": "Hello",
            "path": "/tmp/hello",
            "markdown_file": "/tmp/hello/hello.md",
            "was_cached": False,
        }
        args = argparse.Namespace(
            page_id="123", recursive=False, force=False, json=True
        )

        confluence_cli.cmd_retrieve(commands, args)

        env = _parse_envelope(capsys.readouterr().out)
        assert env["type"] == "retrieve_result"
        assert env["data"]["page_id"] == "123"
        assert env["data"]["recursive"] is False
        assert env["data"]["was_cached"] is False
        # Agent needs a zero-hop path to read the markdown.
        assert env["data"]["markdown_file"] == "/tmp/hello/hello.md"

    def test_recursive_retrieve_emits_envelope(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        commands = MagicMock()
        commands.retrieve_page_recursive.return_value = {
            "retrieved": 3,
            "skipped": 1,
            "total": 4,
            "path": "/tmp/root",
        }
        args = argparse.Namespace(page_id="123", recursive=True, force=False, json=True)

        confluence_cli.cmd_retrieve(commands, args)

        env = _parse_envelope(capsys.readouterr().out)
        assert env["type"] == "retrieve_result"
        assert env["data"]["recursive"] is True
        assert env["data"]["total"] == 4
        assert env["data"]["skipped"] == 1

    def test_not_found_emits_error_envelope(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        commands = MagicMock()
        commands.retrieve_page.side_effect = NotFoundError("nope")
        args = argparse.Namespace(
            page_id="123", recursive=False, force=False, json=True
        )

        with pytest.raises(SystemExit):
            confluence_cli.cmd_retrieve(commands, args)

        env = _parse_envelope(capsys.readouterr().out)
        assert env["type"] == "error"
        assert env["data"]["kind"] == "not_found"

    def test_auth_error_emits_error_envelope(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        commands = MagicMock()
        commands.retrieve_page.side_effect = AuthenticationError("bad token")
        args = argparse.Namespace(
            page_id="123", recursive=False, force=False, json=True
        )

        with pytest.raises(SystemExit):
            confluence_cli.cmd_retrieve(commands, args)

        env = _parse_envelope(capsys.readouterr().out)
        assert env["type"] == "error"
        assert env["data"]["kind"] == "auth"

    def test_api_error_emits_error_envelope(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        commands = MagicMock()
        commands.retrieve_page.side_effect = ConfluenceAPIError("500")
        args = argparse.Namespace(
            page_id="123", recursive=False, force=False, json=True
        )

        with pytest.raises(SystemExit):
            confluence_cli.cmd_retrieve(commands, args)

        env = _parse_envelope(capsys.readouterr().out)
        assert env["type"] == "error"
        assert env["data"]["kind"] == "api"

    def test_no_json_flag_keeps_human_output(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        commands = MagicMock()
        commands.retrieve_page.return_value = {
            "page_id": "123",
            "title": "Hello",
            "path": "/tmp/hello.md",
            "was_cached": False,
        }
        args = argparse.Namespace(
            page_id="123", recursive=False, force=False, json=False
        )

        confluence_cli.cmd_retrieve(commands, args)

        out = capsys.readouterr().out
        # Expect human output, not a JSON line.
        assert "Page saved to" in out
        with pytest.raises(json.JSONDecodeError):
            json.loads(out.strip().splitlines()[-1])


# ──────────────────────────────────────────────
# Confluence: list / info
# ──────────────────────────────────────────────


class TestConfluenceListInfoJson:
    def test_list_json(self, capsys: pytest.CaptureFixture[str]) -> None:
        commands = MagicMock()
        commands.list_local_pages.return_value = [
            {"id": "1", "title": "A"},
            {"id": "2", "title": "B"},
        ]
        args = argparse.Namespace(json=True)

        confluence_cli.cmd_list(commands, args)

        env = _parse_envelope(capsys.readouterr().out)
        assert env["type"] == "page_list"
        assert env["data"]["count"] == 2
        assert [p["id"] for p in env["data"]["pages"]] == ["1", "2"]

    def test_list_json_empty(self, capsys: pytest.CaptureFixture[str]) -> None:
        commands = MagicMock()
        commands.list_local_pages.return_value = []
        args = argparse.Namespace(json=True)

        confluence_cli.cmd_list(commands, args)

        env = _parse_envelope(capsys.readouterr().out)
        assert env == {"type": "page_list", "data": {"count": 0, "pages": []}}

    def test_info_json(self, capsys: pytest.CaptureFixture[str]) -> None:
        commands = MagicMock()
        commands.show_page_info.return_value = {
            "title": "Hello",
            "version": {"number": 3},
            "space_key": "DEV",
            "url": "https://x",
            "content_length": 1234,
            "folder_path": "/tmp/Hello",
        }
        args = argparse.Namespace(page_id="123", json=True)

        confluence_cli.cmd_info(commands, args)

        env = _parse_envelope(capsys.readouterr().out)
        assert env["type"] == "page_info"
        assert env["data"]["title"] == "Hello"
        assert env["data"]["content_length"] == 1234

    def test_info_missing_emits_error(self, capsys: pytest.CaptureFixture[str]) -> None:
        commands = MagicMock()
        commands.show_page_info.return_value = None
        args = argparse.Namespace(page_id="999", json=True)

        with pytest.raises(SystemExit):
            confluence_cli.cmd_info(commands, args)

        env = _parse_envelope(capsys.readouterr().out)
        assert env["type"] == "error"
        assert env["data"]["kind"] == "not_found_local"


# ──────────────────────────────────────────────
# Jira: get / list
# ──────────────────────────────────────────────


class TestJiraGetListJson:
    def test_get_single_json(self, capsys: pytest.CaptureFixture[str]) -> None:
        commands = MagicMock()
        commands.get_issue_info.return_value = {
            "key": "PROJ-1",
            "summary": "Fix bug",
            "status": "To Do",
            "issue_type": "Bug",
            "assignee": "me",
            "url": "https://x",
            "folder_path": "/tmp/PROJ-1",
            "was_cached": False,
        }
        args = argparse.Namespace(
            issue_key="PROJ-1", recursive=False, force=False, json=True
        )

        jira_cli.cmd_get(commands, args)

        env = _parse_envelope(capsys.readouterr().out)
        assert env["type"] == "issue_get_result"
        assert env["data"]["key"] == "PROJ-1"
        assert env["data"]["recursive"] is False

    def test_get_recursive_json(self, capsys: pytest.CaptureFixture[str]) -> None:
        commands = MagicMock()
        commands.get_issue_recursive.return_value = {
            "total": 5,
            "skipped": [],
            "skipped_count": 0,
            "tree": {"roots": []},
            "root_path": "/tmp/PROJ-1",
        }
        args = argparse.Namespace(
            issue_key="PROJ-1", recursive=True, force=False, json=True
        )

        jira_cli.cmd_get(commands, args)

        env = _parse_envelope(capsys.readouterr().out)
        assert env["type"] == "issue_get_result"
        assert env["data"]["recursive"] is True
        assert env["data"]["total"] == 5

    def test_get_recursive_with_skipped_preserves_list(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Mirror of the confluence `recursive_retrieve` test: non-empty
        `skipped` must flow into the envelope unchanged so the agent can
        report which issues were denied."""
        commands = MagicMock()
        commands.get_issue_recursive.return_value = {
            "total": 3,
            "skipped": ["PROJ-2", "PROJ-3"],
            "skipped_count": 2,
            "tree": {"roots": [{"key": "PROJ-1", "type": "Story"}]},
            "root_path": "/tmp/PROJ-1",
        }
        args = argparse.Namespace(
            issue_key="PROJ-1", recursive=True, force=False, json=True
        )

        jira_cli.cmd_get(commands, args)

        env = _parse_envelope(capsys.readouterr().out)
        assert env["type"] == "issue_get_result"
        assert env["data"]["skipped"] == ["PROJ-2", "PROJ-3"]
        assert env["data"]["skipped_count"] == 2
        assert env["data"]["recursive"] is True

    def test_get_auth_error_emits_kind_auth(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Jira 401 must surface as kind=auth so agents can distinguish
        credential failure from generic API errors."""
        from atlassian_tools.jira_client.exceptions import AuthenticationError

        commands = MagicMock()
        commands.get_issue_info.side_effect = AuthenticationError("401 bad token")
        args = argparse.Namespace(
            issue_key="X-1", recursive=False, force=False, json=True
        )

        with pytest.raises(SystemExit):
            jira_cli.cmd_get(commands, args)

        env = _parse_envelope(capsys.readouterr().out)
        assert env["type"] == "error"
        assert env["data"]["kind"] == "auth"

    def test_get_not_found_json(self, capsys: pytest.CaptureFixture[str]) -> None:
        commands = MagicMock()
        commands.get_issue_info.side_effect = JiraNotFoundError("nope")
        args = argparse.Namespace(
            issue_key="X-1", recursive=False, force=False, json=True
        )

        with pytest.raises(SystemExit):
            jira_cli.cmd_get(commands, args)

        env = _parse_envelope(capsys.readouterr().out)
        assert env["type"] == "error"
        assert env["data"]["kind"] == "not_found"

    def test_get_api_error_json(self, capsys: pytest.CaptureFixture[str]) -> None:
        commands = MagicMock()
        commands.get_issue_info.side_effect = JiraAPIError("500")
        args = argparse.Namespace(
            issue_key="X-1", recursive=False, force=False, json=True
        )

        with pytest.raises(SystemExit):
            jira_cli.cmd_get(commands, args)

        env = _parse_envelope(capsys.readouterr().out)
        assert env["type"] == "error"
        assert env["data"]["kind"] == "api"

    def test_list_json(self, capsys: pytest.CaptureFixture[str]) -> None:
        commands = MagicMock()
        commands.list_local_issues.return_value = [
            {"key": "PROJ-1", "summary": "A", "status": "Done", "issue_type": "Bug"},
        ]
        args = argparse.Namespace(json=True)

        jira_cli.cmd_list(commands, args)

        env = _parse_envelope(capsys.readouterr().out)
        assert env["type"] == "issue_list"
        assert env["data"]["count"] == 1
        assert env["data"]["issues"][0]["key"] == "PROJ-1"

    def test_list_json_empty(self, capsys: pytest.CaptureFixture[str]) -> None:
        commands = MagicMock()
        commands.list_local_issues.return_value = []
        args = argparse.Namespace(json=True)

        jira_cli.cmd_list(commands, args)

        env = _parse_envelope(capsys.readouterr().out)
        assert env == {"type": "issue_list", "data": {"count": 0, "issues": []}}
