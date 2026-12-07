from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from atlassian_tools.confluence_client.commands import ConfluenceCommands
from atlassian_tools.confluence_client.storage import PageStorage
from atlassian_tools.jira_client.storage import IssueStorage
from atlassian_tools.shared import base_storage
from atlassian_tools.shared.base_storage import advance_cache

SRC = Path(base_storage.__file__).resolve().parents[1]


def _page(page_id: str = "1", title: str = "Plan") -> dict[str, Any]:
    adf = {"type": "doc", "version": 1, "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Hi"}]}]}
    return {
        "id": page_id, "title": title, "status": "current", "spaceId": "9", "version": {"number": 1},
        "body": {"atlas_doc_format": {"value": json.dumps(adf)}},
    }


def _issue(key: str = "PROJ-1") -> dict[str, Any]:
    return {"id": "1", "key": key, "fields": {"summary": "S", "status": {"name": "To Do"}}}


@pytest.mark.parametrize(
    ("status", "event", "expected"),
    [
        (None, "write_started", "writing"),
        ("writing", "write_started", "writing"),
        ("cached", "write_started", "writing"),
        ("writing", "write_finished", "cached"),
        (None, "found_on_disk", "cached"),
    ],
)
def test_allowed_transitions(status: Any, event: Any, expected: str) -> None:
    assert advance_cache(status, event) == expected


@pytest.mark.parametrize(
    ("status", "event"),
    [(None, "write_finished"), ("cached", "write_finished"), ("cached", "found_on_disk"), ("writing", "found_on_disk")],
)
def test_impossible_transitions_are_rejected(status: Any, event: Any) -> None:
    with pytest.raises(RuntimeError, match="cannot go from"):
        advance_cache(status, event)


def test_saved_page_and_issue_are_cached(tmp_path: Path) -> None:
    pages = PageStorage(str(tmp_path / "pages"))
    pages.save_page(_page())
    issues = IssueStorage(str(tmp_path / "issues"))
    issues.save_issue(_issue())

    assert pages._index["1"]["cache"] == "cached" and pages.is_cached("1")
    assert issues._index["PROJ-1"]["cache"] == "cached" and issues.is_cached("PROJ-1")


def test_interrupted_write_is_not_cached_and_is_fetched_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    storage = PageStorage(str(tmp_path))
    client = MagicMock()
    client.get_page.return_value = _page()
    client.list_attachments.return_value = []
    commands = ConfluenceCommands(client, storage=storage)

    def disk_full(*_args: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(storage, "_write_text", disk_full)
    with pytest.raises(OSError):
        commands.retrieve_page("1")
    assert storage._index["1"]["cache"] == "writing"
    assert not storage.is_cached("1")

    monkeypatch.undo()
    result = commands.retrieve_page("1")
    assert result["was_cached"] is False
    assert storage.is_cached("1")


def test_cleared_page_is_not_cached_until_saved_again(tmp_path: Path) -> None:
    storage = PageStorage(str(tmp_path))
    storage.save_page(_page())
    storage.clear_page_cache("1")
    assert not storage.is_cached("1")
    storage.save_page(_page())
    assert storage.is_cached("1")


def test_index_from_an_older_version_is_adopted(tmp_path: Path) -> None:
    storage = PageStorage(str(tmp_path))
    storage.save_page(_page("1", "Kept"))
    storage.save_page(_page("2", "Gone"))
    index = json.loads(storage.index_file.read_text())
    for entry in index.values():
        del entry["cache"]
    (tmp_path / "Gone" / "metadata.json").unlink()
    storage.index_file.write_text(json.dumps(index))

    reloaded = PageStorage(str(tmp_path))

    assert reloaded.is_cached("1")
    assert not reloaded.is_cached("2")
    assert json.loads(reloaded.index_file.read_text())["1"]["cache"] == "cached"


def test_rebuilt_index_marks_pages_on_disk_cached(tmp_path: Path) -> None:
    PageStorage(str(tmp_path)).save_page(_page())
    (tmp_path / ".index.json").write_text("{not json")

    assert PageStorage(str(tmp_path)).is_cached("1")


def test_page_whose_folder_was_removed_by_hand_is_fetched_again(tmp_path: Path) -> None:
    import shutil

    storage = PageStorage(str(tmp_path))
    client = MagicMock()
    client.get_page.return_value = _page()
    client.list_attachments.return_value = []
    commands = ConfluenceCommands(client, storage=storage)
    commands.retrieve_page("1")
    shutil.rmtree(tmp_path / "Plan")

    result = commands.retrieve_page("1")

    assert result["was_cached"] is False
    assert Path(result["markdown_file"]).is_file()


def _writes_of(key: str, tree: ast.AST) -> list[str]:
    found = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) and t.slice.value == key for t in targets):
                found.append(ast.unparse(node.value))
        if isinstance(node, ast.Dict):
            found += [ast.unparse(v) for k, v in zip(node.keys, node.values) if isinstance(k, ast.Constant) and k.value == key]
    return found


@pytest.mark.parametrize("module", ["shared/base_storage.py", "confluence_client/storage.py", "jira_client/storage.py"])
def test_cache_status_is_written_only_by_advance_cache(module: str) -> None:
    writes = _writes_of("cache", ast.parse((SRC / module).read_text(encoding="utf-8")))
    assert writes
    assert all(w.startswith("advance_cache(") for w in writes), writes
