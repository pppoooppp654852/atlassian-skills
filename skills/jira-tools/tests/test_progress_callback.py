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
    def test_custom_callback_receives_messages(self) -> None:
        client = MagicMock()
        client.get_page_descendants.return_value = [
            {"id": "2", "title": "child", "parentId": "1"},
        ]
        client.get_page.side_effect = [
            {"id": "1", "title": "root", "parentId": None},
            {"id": "2", "title": "child", "parentId": "1"},
        ]
        storage = MagicMock()
        storage.is_cached.return_value = False
        storage.save_page.return_value = "/tmp/root"

        received: list[str] = []
        commands = _make_commands(client, storage, progress=received.append)
        commands.retrieve_page_recursive("1")

        assert any("Discovering" in msg for msg in received)
        assert any("Found 2 pages" in msg for msg in received)
        assert any("[1/2]" in msg for msg in received)
        assert any("[2/2]" in msg for msg in received)

    def test_skip_messages_route_through_callback_not_stderr(self) -> None:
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

        commands = _make_commands(client, storage)
        result = commands.retrieve_page_recursive("1")

        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == ""
        assert result["skipped"] == 1
