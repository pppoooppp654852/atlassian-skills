from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from atlassian_tools.confluence_client.commands import ConfluenceCommands


def test_upload_folder_fetches_parent_once(tmp_path: Path) -> None:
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

    assert client.get_page.call_count == 1
    assert client.create_page.call_count == 5
    assert result["created"] == 5
