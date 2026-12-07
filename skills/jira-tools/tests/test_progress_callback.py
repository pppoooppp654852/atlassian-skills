"""Tests for ConfluenceCommands progress-callback plumbing.

These tests verify that:
- When no progress callback is supplied, nothing reaches stdout/stderr
  (JSON mode and quiet consumers depend on this for clean output).
- When a callback is supplied, recursive retrieval emits one message per
  page plus a discovery line.
- Skip / error messages route through the callback (not hard-coded stderr),
  so JSON / quiet consumers can suppress or redirect them.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from atlassian_tools.confluence_client.commands import ConfluenceCommands


def _make_commands(
    client: Any, storage: Any, *, progress: Any = None
) -> ConfluenceCommands:
    return ConfluenceCommands(client=client, storage=storage, progress=progress)


class TestProgressCallback:
    def test_default_progress_is_silent_on_stdout(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        client = MagicMock()
        client.get_page.return_value = {
            "id": "1",
            "title": "root",
            "parentId": None,
        }
        client.get_page_descendants.return_value = []
        storage = MagicMock()
        storage.save_page.return_value = "/tmp/root"

        commands = _make_commands(client, storage)  # no progress
        commands.retrieve_page_recursive("1")

        captured = capsys.readouterr()
        assert captured.out == ""  # nothing leaked to stdout

    def test_custom_callback_receives_messages(self) -> None:
        client = MagicMock()
        client.get_page.return_value = {
            "id": "1",
            "title": "root",
            "parentId": None,
        }
        client.get_page_descendants.return_value = [
            {"id": "2", "title": "child", "parentId": "1"},
        ]
        # Make the descendant fetch succeed too.
        client.get_page.side_effect = [
            {"id": "1", "title": "root", "parentId": None},  # initial root fetch
            {"id": "2", "title": "child", "parentId": "1"},  # descendant fetch
        ]
        storage = MagicMock()
        storage.page_exists.return_value = False
        storage.save_page.return_value = "/tmp/root"

        received: list[str] = []
        commands = _make_commands(client, storage, progress=received.append)
        commands.retrieve_page_recursive("1")

        # Expect: one discovery line, one "Found ... hierarchy" line,
        # one retrieve line for the root, and one for the child.
        assert any("Discovering" in msg for msg in received)
        assert any("Found 2 pages" in msg for msg in received)
        assert any("[1/2]" in msg for msg in received)
        assert any("[2/2]" in msg for msg in received)

    def test_skip_messages_route_through_callback_not_stderr(self) -> None:
        """Skip messages must go through the progress callback so JSON /
        quiet consumers can suppress or redirect them. Previously these
        sites hard-coded `print(file=sys.stderr)`, which leaked output
        in JSON mode and ignored the caller's `progress=` choice
        entirely."""
        client = MagicMock()
        client.get_page.return_value = {
            "id": "1",
            "title": "root",
            "parentId": None,
        }
        client.get_page_descendants.return_value = []
        storage = MagicMock()
        from atlassian_tools.confluence_client.exceptions import ConfluenceAPIError

        storage.save_page.side_effect = ConfluenceAPIError("boom")

        received: list[str] = []
        commands = _make_commands(client, storage, progress=received.append)
        result = commands.retrieve_page_recursive("1")

        assert any("Skipping" in msg for msg in received)
        assert result["skipped"] == 1

    def test_silent_progress_means_no_stderr_leak(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """With the default no-op progress sink, a skipped page must NOT
        leak to stderr — that would break JSON-mode callers and contradict
        the module docstring ('Returns data, doesn't print')."""
        client = MagicMock()
        client.get_page.return_value = {
            "id": "1",
            "title": "root",
            "parentId": None,
        }
        client.get_page_descendants.return_value = []
        storage = MagicMock()
        from atlassian_tools.confluence_client.exceptions import ConfluenceAPIError

        storage.save_page.side_effect = ConfluenceAPIError("boom")

        commands = _make_commands(client, storage)  # default no-op progress
        result = commands.retrieve_page_recursive("1")

        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == ""
        # Skip is still counted in the return value — only the side-channel
        # print is suppressed.
        assert result["skipped"] == 1
