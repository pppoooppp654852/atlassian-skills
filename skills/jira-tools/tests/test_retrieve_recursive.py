from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

from atlassian_tools.confluence_client.commands import ConfluenceCommands
from atlassian_tools.confluence_client.exceptions import ConfluenceAPIError, NotFoundError, PermissionError
from atlassian_tools.confluence_client.storage import PageStorage


def _page(page_id: str, title: str, parent_id: str | None = None) -> dict[str, Any]:
    adf = {"type": "doc", "version": 1, "content": [{"type": "paragraph", "content": [{"type": "text", "text": title}]}]}
    return {
        "id": page_id,
        "title": title,
        "parentId": parent_id,
        "version": {"number": 1},
        "spaceId": "99",
        "body": {"atlas_doc_format": {"value": json.dumps(adf)}},
    }


def _commands(tmp_path: Path, pages: dict[str, Any], descendants: list[dict[str, Any]]) -> tuple[ConfluenceCommands, MagicMock, list[str]]:
    def get_page(page_id: str, body_format: str) -> dict[str, Any]:
        page = pages[page_id]
        if isinstance(page, Exception):
            raise page
        return page

    client = MagicMock()
    client.get_page.side_effect = get_page
    client.get_page_descendants.return_value = descendants
    progress: list[str] = []
    return ConfluenceCommands(client=client, storage=PageStorage(str(tmp_path)), progress=progress.append), client, progress


def test_cached_child_is_not_fetched_again_but_moves_under_root(tmp_path: Path) -> None:
    pages = {"1": _page("1", "Root"), "2": _page("2", "Child", "1")}
    commands, client, _ = _commands(tmp_path, pages, [{"id": "2", "title": "Child", "parentId": "1"}])
    commands.storage.save_page(pages["2"])

    result = commands.retrieve_page_recursive("1")

    assert [c.args[0] for c in client.get_page.call_args_list] == ["1"]
    assert result == {"total": 2, "retrieved": 2, "skipped": 0, "path": str(tmp_path / "Root")}
    assert commands.storage._entity_folder("2") == tmp_path / "Root" / "Child"
    assert commands.storage._index["1"]["children"] == ["2"]


def test_force_fetches_cached_child_again(tmp_path: Path) -> None:
    pages = {"1": _page("1", "Root"), "2": _page("2", "Child", "1")}
    commands, client, _ = _commands(tmp_path, pages, [{"id": "2", "title": "Child", "parentId": "1"}])
    commands.storage.save_page(pages["2"])

    commands.retrieve_page_recursive("1", force=True)

    assert [c.args[0] for c in client.get_page.call_args_list] == ["1", "2"]


def test_children_that_fail_are_skipped_with_the_reason(tmp_path: Path) -> None:
    pages = {
        "1": _page("1", "Root"),
        "2": PermissionError("denied", status_code=403),
        "3": NotFoundError("gone", status_code=404),
        "4": ConfluenceAPIError("server exploded", status_code=500),
        "5": _page("5", "Fine", "1"),
    }
    descendants = [{"id": i, "title": f"P{i}", "parentId": "1"} for i in ("2", "3", "4", "5")]
    commands, _, progress = _commands(tmp_path, pages, descendants)

    result = commands.retrieve_page_recursive("1")

    assert (result["retrieved"], result["skipped"]) == (2, 3)
    assert [m for m in progress if "Skipping" in m] == [
        '[2/5] Skipping "P2" (permission denied)',
        '[3/5] Skipping "P3" (not found)',
        '[4/5] Skipping "P4" (server exploded)',
    ]
