from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from atlassian_tools.jira_client.storage import IssueStorage


def _issue(
    key: str,
    *,
    summary: str = "",
    parent_key: str | None = None,
    status: str = "To Do",
    issue_type: str = "Task",
    description_adf: dict[str, Any] | None = None,
    subtasks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "summary": summary or f"Issue {key}",
        "status": {"name": status},
        "issuetype": {"name": issue_type},
        "project": {"key": key.split("-")[0]},
        "assignee": {"displayName": "Alice"},
        "reporter": {"displayName": "Bob"},
        "priority": {"name": "Medium"},
        "created": "2026-01-01T00:00:00.000+0000",
        "updated": "2026-01-02T00:00:00.000+0000",
        "subtasks": subtasks or [],
    }
    if parent_key:
        fields["parent"] = {"key": parent_key, "id": "0"}
    if description_adf:
        fields["description"] = description_adf
    return {"key": key, "id": key.replace("-", ""), "fields": fields}


class TestSaveLoad:
    def test_save_then_load_roundtrip(self, tmp_path: Path) -> None:
        storage = IssueStorage(storage_dir=str(tmp_path))
        storage.save_issue(_issue("PROJ-1", summary="Hello world"))

        loaded = storage.load_metadata("PROJ-1")
        assert loaded is not None
        assert loaded["key"] == "PROJ-1"
        assert loaded["summary"] == "Hello world"
        assert loaded["status"] == "To Do"
        assert loaded["issue_type"] == "Task"
        assert loaded["project"] == "PROJ"
        assert loaded["assignee"] == "Alice"

    def test_save_writes_full_data_verbatim(self, tmp_path: Path) -> None:
        storage = IssueStorage(storage_dir=str(tmp_path))
        data = _issue("PROJ-1")
        data["fields"]["customfield_10042"] = "secret sauce"
        storage.save_issue(data)

        folder = storage._entity_folder("PROJ-1")
        assert folder is not None
        full = json.loads((folder / "full_data.json").read_text(encoding="utf-8"))
        assert full["fields"]["customfield_10042"] == "secret sauce"

    def test_load_missing_issue_returns_none(self, tmp_path: Path) -> None:
        storage = IssueStorage(storage_dir=str(tmp_path))
        assert storage.load_metadata("NOPE-999") is None
        assert storage.load_description("NOPE-999") is None

    def test_description_saved_when_adf_present(self, tmp_path: Path) -> None:
        storage = IssueStorage(storage_dir=str(tmp_path))
        adf = {
            "type": "doc",
            "version": 1,
            "content": [
                {
                    "type": "paragraph",
                    "content": [{"type": "text", "text": "hello from adf"}],
                }
            ],
        }
        storage.save_issue(_issue("PROJ-1", description_adf=adf))

        desc = storage.load_description("PROJ-1")
        assert desc is not None
        assert "hello from adf" in desc

    def test_subtasks_saved_when_present(self, tmp_path: Path) -> None:
        storage = IssueStorage(storage_dir=str(tmp_path))
        subtasks = [
            {
                "key": "PROJ-2",
                "fields": {
                    "summary": "Sub A",
                    "status": {"name": "In Progress"},
                },
            },
            {
                "key": "PROJ-3",
                "fields": {"summary": "Sub B", "status": {"name": "Done"}},
            },
        ]
        storage.save_issue(_issue("PROJ-1", subtasks=subtasks))

        folder = storage._entity_folder("PROJ-1")
        assert folder is not None
        with open(folder / "subtasks.json") as f:
            recorded = json.load(f)
        assert [s["key"] for s in recorded] == ["PROJ-2", "PROJ-3"]
        assert recorded[1]["status"] == "Done"


class TestListAndDelete:
    def test_list_returns_all_saved(self, tmp_path: Path) -> None:
        storage = IssueStorage(storage_dir=str(tmp_path))
        storage.save_issue(_issue("PROJ-1", summary="A"))
        storage.save_issue(_issue("PROJ-2", summary="B"))
        storage.save_issue(_issue("PROJ-3", summary="C"))

        listed = storage.list_issues()
        assert {i["key"] for i in listed} == {"PROJ-1", "PROJ-2", "PROJ-3"}

    def test_delete_removes_folder_and_index(self, tmp_path: Path) -> None:
        storage = IssueStorage(storage_dir=str(tmp_path))
        storage.save_issue(_issue("PROJ-1"))
        folder = storage._entity_folder("PROJ-1")
        assert folder is not None and folder.exists()

        assert storage.delete_entity("PROJ-1") is True
        assert not folder.exists()
        assert storage.is_cached("PROJ-1") is False
        assert storage.load_metadata("PROJ-1") is None

    def test_delete_missing_is_no_op(self, tmp_path: Path) -> None:
        storage = IssueStorage(storage_dir=str(tmp_path))
        assert storage.delete_entity("NOPE-1") is False


class TestHierarchicalLayout:
    def test_child_nests_under_parent_when_hierarchical(self, tmp_path: Path) -> None:
        storage = IssueStorage(storage_dir=str(tmp_path))
        storage.save_issue(_issue("PROJ-1"), hierarchical=True)
        storage.save_issue(_issue("PROJ-2", parent_key="PROJ-1"), hierarchical=True)

        parent_folder = storage._entity_folder("PROJ-1")
        child_folder = storage._entity_folder("PROJ-2")
        assert parent_folder is not None and child_folder is not None
        assert child_folder.parent == parent_folder

    def test_cached_child_moves_under_parent_fetched_later(self, tmp_path: Path) -> None:
        storage = IssueStorage(storage_dir=str(tmp_path))
        storage.save_issue(_issue("PROJ-2", parent_key="PROJ-1"), hierarchical=True)
        assert storage._entity_folder("PROJ-2") == tmp_path / "PROJ-2"

        storage.save_issue(_issue("PROJ-1"), hierarchical=True)
        storage.save_issue(_issue("PROJ-2", parent_key="PROJ-1"), hierarchical=True)

        assert IssueStorage(storage_dir=str(tmp_path))._entity_folder("PROJ-2") == tmp_path / "PROJ-1" / "PROJ-2"
        assert not (tmp_path / "PROJ-2").exists()

    def test_flat_layout_without_hierarchical_flag(self, tmp_path: Path) -> None:
        storage = IssueStorage(storage_dir=str(tmp_path))
        storage.save_issue(_issue("PROJ-1"))
        storage.save_issue(_issue("PROJ-2", parent_key="PROJ-1"))

        parent_folder = storage._entity_folder("PROJ-1")
        child_folder = storage._entity_folder("PROJ-2")
        assert parent_folder is not None and parent_folder.parent == tmp_path
        assert child_folder is not None and child_folder.parent == tmp_path

    def test_move_issue_to_new_parent(self, tmp_path: Path) -> None:
        storage = IssueStorage(storage_dir=str(tmp_path))
        storage.save_issue(_issue("PROJ-A"), hierarchical=True)
        storage.save_issue(_issue("PROJ-B"), hierarchical=True)
        storage.save_issue(_issue("PROJ-C", parent_key="PROJ-A"), hierarchical=True)

        assert storage.move_issue_to_parent("PROJ-C", "PROJ-B") is True

        new_folder = storage._entity_folder("PROJ-C")
        parent_b_folder = storage._entity_folder("PROJ-B")
        assert new_folder is not None and parent_b_folder is not None
        assert new_folder.parent == parent_b_folder

    def test_move_to_root_clears_parent(self, tmp_path: Path) -> None:
        storage = IssueStorage(storage_dir=str(tmp_path))
        storage.save_issue(_issue("PROJ-A"), hierarchical=True)
        storage.save_issue(_issue("PROJ-B", parent_key="PROJ-A"), hierarchical=True)

        assert storage.move_issue_to_parent("PROJ-B", None) is True

        folder = storage._entity_folder("PROJ-B")
        assert folder is not None and folder.parent == tmp_path


class TestIndexMigrationAndRebuild:
    def test_flat_index_migrates_on_load(self, tmp_path: Path) -> None:
        storage_dir = tmp_path
        (storage_dir / "PROJ-1").mkdir()
        (storage_dir / "PROJ-1" / "metadata.json").write_text(
            json.dumps({"key": "PROJ-1", "summary": "Legacy A"}),
            encoding="utf-8",
        )
        (storage_dir / ".index.json").write_text(
            json.dumps({"PROJ-1": "PROJ-1"}), encoding="utf-8"
        )

        storage = IssueStorage(storage_dir=str(storage_dir))

        entry = storage._index["PROJ-1"]
        assert entry["path"] == "PROJ-1"
        assert entry["title"] == "Legacy A"
        assert entry["parentId"] is None
        assert entry["parentKey"] is None

    def test_rebuild_index_when_corrupted(self, tmp_path: Path) -> None:
        storage = IssueStorage(storage_dir=str(tmp_path))
        storage.save_issue(_issue("PROJ-1", summary="Alpha"))
        storage.save_issue(_issue("PROJ-2", summary="Beta"))

        (tmp_path / ".index.json").write_text("not json at all", encoding="utf-8")

        fresh = IssueStorage(storage_dir=str(tmp_path))
        keys = {e for e in fresh._index}
        assert keys == {"PROJ-1", "PROJ-2"}
        assert fresh._index["PROJ-1"]["title"] == "Alpha"

    def test_rebuild_wires_parentkey_children(self, tmp_path: Path) -> None:
        storage = IssueStorage(storage_dir=str(tmp_path))
        storage.save_issue(_issue("PROJ-A"), hierarchical=True)
        storage.save_issue(_issue("PROJ-B", parent_key="PROJ-A"), hierarchical=True)
        storage.save_issue(_issue("PROJ-C", parent_key="PROJ-A"), hierarchical=True)

        (tmp_path / ".index.json").write_text("{]", encoding="utf-8")
        fresh = IssueStorage(storage_dir=str(tmp_path))

        assert set(fresh._index["PROJ-A"]["children"]) == {"PROJ-B", "PROJ-C"}
        assert fresh._index["PROJ-B"]["parentKey"] == "PROJ-A"


def test_get_stats_counts(tmp_path: Path) -> None:
    storage = IssueStorage(storage_dir=str(tmp_path))
    storage.save_issue(
        _issue(
            "PROJ-1",
            description_adf={
                "type": "doc",
                "version": 1,
                "content": [
                    {
                        "type": "paragraph",
                        "content": [{"type": "text", "text": "x"}],
                    }
                ],
            },
        )
    )
    storage.save_issue(_issue("PROJ-2"))
    storage.save_issue(
        _issue(
            "PROJ-3",
            subtasks=[{"key": "PROJ-4", "fields": {"summary": "s"}}],
        )
    )

    stats = storage.get_stats()
    assert stats["total_issues"] == 3
    assert Path(stats["storage_dir"]) == tmp_path.resolve()
    assert stats["total_size_bytes"] > 0
