"""Regression test: upload_folder must NOT refetch the parent page per file.

Before the fix, a folder with N files issued N+1 GET requests for the
parent page. With many files and network latency this was the dominant
cost of `upload-folder`.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from atlassian_tools.confluence_client.commands import ConfluenceCommands


def test_upload_folder_fetches_parent_once(tmp_path: Path) -> None:
    """upload_folder should call client.get_page exactly once regardless
    of how many files the folder contains."""
    folder = tmp_path / "batch"
    folder.mkdir()
    for i in range(5):
        (folder / f"doc{i}.md").write_text(f"# Doc {i}\nBody {i}\n", encoding="utf-8")

    client = MagicMock()
    client.get_page.return_value = {"spaceId": "9999", "title": "Parent"}
    client.create_page.side_effect = [
        {"id": f"page{i}", "title": f"Doc {i}"} for i in range(5)
    ]
    storage = MagicMock()

    commands = ConfluenceCommands(client=client, storage=storage)
    result = commands.upload_folder(
        parent_id="100", folder_path=str(folder), create_parent=False
    )

    # Parent fetched once before the loop, never inside.
    assert client.get_page.call_count == 1
    # All five files produced a create_page call.
    assert client.create_page.call_count == 5
    assert result["created"] == 5
