"""Unit tests for CLI command handlers (human-output path + branch coverage).

test_cli_json_output.py already covers the `--json` envelope contract.
This file covers:
- Human-readable output paths (what users see in the terminal)
- Branch coverage on handlers with non-trivial logic
- Error-message routing through stderr for agent-friendliness

Handlers that are pure pass-throughs (args -> commands -> print) still
get one sanity test per CLI file but no exhaustive per-field checks.
"""

from __future__ import annotations

import argparse
from typing import Any
from unittest.mock import MagicMock

import pytest
from atlassian_tools import confluence_cli, jira_cli
from atlassian_tools.confluence_client.exceptions import (
    ConfluenceAPIError,
    NotFoundError,
    VersionConflictError,
)
from atlassian_tools.jira_client.exceptions import (
    NotFoundError as JiraNotFound,
)


def _args(**kwargs: Any) -> argparse.Namespace:
    return argparse.Namespace(**kwargs)


# ──────────────────────────────────────────────
# Confluence retrieve -- human output branches
# ──────────────────────────────────────────────


class TestConfluenceRetrieveHuman:
    def test_single_retrieve_prints_path(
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

        confluence_cli.cmd_retrieve(
            commands,
            _args(page_id="123", recursive=False, force=False, json=False),
        )

        out = capsys.readouterr().out
        assert "Page saved to" in out
        assert "/tmp/hello" in out

    def test_recursive_retrieve_prints_summary(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        commands = MagicMock()
        commands.retrieve_page_recursive.return_value = {
            "retrieved": 3,
            "skipped": 1,
            "total": 4,
            "path": "/tmp/root",
        }

        confluence_cli.cmd_retrieve(
            commands,
            _args(page_id="123", recursive=True, force=False, json=False),
        )

        out = capsys.readouterr().out
        # Progress line says "Retrieved 3/4 pages (1 skipped)".
        assert "3/4" in out
        assert "1 skipped" in out


# ──────────────────────────────────────────────
# Confluence edit -- all error branches
# ──────────────────────────────────────────────


# ──────────────────────────────────────────────
# Image uploads before update / replace-section
# ──────────────────────────────────────────────


class TestAbortOnFailedUploads:
    def test_failed_upload_exits_before_save(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        results = [
            {"status": "uploaded", "path": "./a.png", "file_id": "f1"},
            {"status": "failed", "path": "./big.png", "error": "API error 413"},
        ]
        with pytest.raises(SystemExit) as exc:
            confluence_cli._abort_on_failed_uploads(results)
        assert exc.value.code == 1
        out = capsys.readouterr().out
        assert "./big.png: API error 413" in out
        assert "Page not updated" in out

    @pytest.mark.parametrize("status", ["not_found", "not_image", "failed"])
    def test_any_unusable_image_blocks_the_save(self, status: str) -> None:
        with pytest.raises(SystemExit):
            confluence_cli._abort_on_failed_uploads([{"status": status, "path": "x.png", "error": "e"}])

    def test_uploaded_images_proceed(self) -> None:
        confluence_cli._abort_on_failed_uploads([{"status": "uploaded", "path": "./a.png", "file_id": "f1"}])


# ──────────────────────────────────────────────
# Confluence sync (single + --all)
# ──────────────────────────────────────────────


class TestConfluenceSync:
    def test_sync_single(self, capsys: pytest.CaptureFixture[str]) -> None:
        commands = MagicMock()
        confluence_cli.cmd_sync(commands, _args(page_id="123", all=False))
        assert "synced successfully" in capsys.readouterr().out

    def test_sync_all_iterates(self, capsys: pytest.CaptureFixture[str]) -> None:
        commands = MagicMock()
        commands.storage.list_pages.return_value = [
            {"id": "1", "title": "A"},
            {"id": "2", "title": "B"},
        ]

        confluence_cli.cmd_sync(commands, _args(page_id=None, all=True))

        out = capsys.readouterr().out
        assert "2 succeeded" in out
        assert commands.sync_page.call_count == 2

    def test_sync_all_reports_failures(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        commands = MagicMock()
        commands.storage.list_pages.return_value = [
            {"id": "1", "title": "A"},
            {"id": "2", "title": "B"},
        ]
        commands.sync_page.side_effect = [None, ConfluenceAPIError("boom")]

        confluence_cli.cmd_sync(commands, _args(page_id=None, all=True))

        out = capsys.readouterr().out
        assert "1 succeeded" in out
        assert "1 failed" in out

    def test_sync_missing_page_id_without_all_errors(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        commands = MagicMock()
        with pytest.raises(SystemExit):
            confluence_cli.cmd_sync(commands, _args(page_id=None, all=False))

        err = capsys.readouterr().err
        assert "page_id is required" in err


# ──────────────────────────────────────────────
# Confluence list / info / delete -- human output
# ──────────────────────────────────────────────


class TestConfluenceReadHuman:
    def test_list_prints_pages(self, capsys: pytest.CaptureFixture[str]) -> None:
        commands = MagicMock()
        commands.list_local_pages.return_value = [
            {"id": "1", "title": "Alpha"},
            {"id": "2", "title": "Beta"},
        ]
        confluence_cli.cmd_list(commands, _args(json=False))

        out = capsys.readouterr().out
        assert "Alpha" in out
        assert "Beta" in out
        assert "2 total" in out

    def test_list_empty(self, capsys: pytest.CaptureFixture[str]) -> None:
        commands = MagicMock()
        commands.list_local_pages.return_value = []
        confluence_cli.cmd_list(commands, _args(json=False))
        assert "No local pages" in capsys.readouterr().out

    def test_info_prints_metadata(self, capsys: pytest.CaptureFixture[str]) -> None:
        commands = MagicMock()
        commands.show_page_info.return_value = {
            "title": "Hello",
            "version": {"number": 3},
            "space_key": "DEV",
            "url": "https://x",
            "content_length": 1234,
            "folder_path": "/tmp/Hello",
        }
        confluence_cli.cmd_info(commands, _args(page_id="123", json=False))

        out = capsys.readouterr().out
        assert "Hello" in out
        assert "DEV" in out
        assert "1234" in out

# ──────────────────────────────────────────────
# Confluence labels / comments / spaces (pass-through shape)
# ──────────────────────────────────────────────


class TestConfluenceSimplePassThroughs:
    def test_labels_prints_names(self, capsys: pytest.CaptureFixture[str]) -> None:
        commands = MagicMock()
        commands.client.get_page_labels.return_value = [
            {"name": "bug", "id": "1", "prefix": "global"},
            {"name": "docs", "id": "2", "prefix": "global"},
        ]
        confluence_cli.cmd_labels(commands, _args(page_id="123"))

        out = capsys.readouterr().out
        assert "bug" in out and "docs" in out

    def test_add_label(self, capsys: pytest.CaptureFixture[str]) -> None:
        """argparse defines `labels` with nargs='+' -- the handler
        receives a list, not a comma-separated string."""
        commands = MagicMock()
        confluence_cli.cmd_add_label(
            commands, _args(page_id="123", labels=["foo", "bar"])
        )
        commands.client.add_page_labels.assert_called_once_with("123", ["foo", "bar"])

    def test_remove_label(self, capsys: pytest.CaptureFixture[str]) -> None:
        commands = MagicMock()
        confluence_cli.cmd_remove_label(commands, _args(page_id="123", labels=["foo", "bar"]))
        assert [c.args for c in commands.client.remove_page_label.call_args_list] == [("123", "foo"), ("123", "bar")]


# ──────────────────────────────────────────────
# Jira handlers -- human output
# ──────────────────────────────────────────────


class TestJiraGetHuman:
    def test_get_prints_summary_line(self, capsys: pytest.CaptureFixture[str]) -> None:
        commands = MagicMock()
        commands.get_issue_info.return_value = {
            "key": "PROJ-1",
            "summary": "Broken thing",
            "status": "To Do",
            "issue_type": "Bug",
            "assignee": "Alice",
            "url": "https://x/browse/PROJ-1",
            "folder_path": "/tmp/PROJ-1",
            "was_cached": False,
        }

        jira_cli.cmd_get(
            commands,
            _args(issue_key="PROJ-1", recursive=False, force=False, json=False),
        )

        out = capsys.readouterr().out
        assert "PROJ-1" in out
        assert "Broken thing" in out
        assert "To Do" in out

    def test_get_cached_indicator(self, capsys: pytest.CaptureFixture[str]) -> None:
        commands = MagicMock()
        commands.get_issue_info.return_value = {
            "key": "PROJ-1",
            "summary": "x",
            "status": "To Do",
            "issue_type": "Task",
            "assignee": "me",
            "url": "https://x",
            "folder_path": "/tmp/x",
            "was_cached": True,
        }

        jira_cli.cmd_get(
            commands,
            _args(issue_key="PROJ-1", recursive=False, force=False, json=False),
        )

        assert "cached" in capsys.readouterr().out.lower()

    def test_get_not_found(self, capsys: pytest.CaptureFixture[str]) -> None:
        commands = MagicMock()
        commands.get_issue_info.side_effect = JiraNotFound("nope")

        with pytest.raises(SystemExit):
            jira_cli.cmd_get(
                commands,
                _args(
                    issue_key="X-999",
                    recursive=False,
                    force=False,
                    json=False,
                ),
            )

        assert "not found" in capsys.readouterr().out.lower()


class TestJiraListHuman:
    def test_list_prints_issues(self, capsys: pytest.CaptureFixture[str]) -> None:
        commands = MagicMock()
        commands.list_local_issues.return_value = [
            {
                "key": "PROJ-1",
                "summary": "One",
                "status": "Done",
                "issue_type": "Bug",
            },
        ]
        jira_cli.cmd_list(commands, _args(json=False))

        out = capsys.readouterr().out
        assert "PROJ-1" in out and "One" in out

    def test_list_empty(self, capsys: pytest.CaptureFixture[str]) -> None:
        commands = MagicMock()
        commands.list_local_issues.return_value = []
        jira_cli.cmd_list(commands, _args(json=False))
        assert "No local issues" in capsys.readouterr().out


# ──────────────────────────────────────────────
# extract_page_id: URL parsing branches
# ──────────────────────────────────────────────


class TestExtractPageId:
    """Covers the URL-parsing regex branches. Agents often paste URLs;
    the CLI must extract the page id before calling the API."""

    def test_numeric_id_passthrough(self) -> None:
        assert confluence_cli.extract_page_id("12345") == "12345"

    def test_pages_url(self) -> None:
        url = "https://x.atlassian.net/wiki/spaces/DEV/pages/987654/Title"
        assert confluence_cli.extract_page_id(url) == "987654"

    def test_page_id_query_param(self) -> None:
        url = "https://x.atlassian.net/wiki/page?pageId=42"
        assert confluence_cli.extract_page_id(url) == "42"

    def test_non_matching_returns_as_is(self) -> None:
        """If no pattern fits, pass through -- the caller may still be
        a raw id, just not numeric."""
        assert confluence_cli.extract_page_id("some-weird-string") == (
            "some-weird-string"
        )
