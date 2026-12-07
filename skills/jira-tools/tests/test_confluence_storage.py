from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from atlassian_tools.confluence_client.storage import PageStorage


def _page(
    page_id: str,
    *,
    title: str = "Test",
    parent_id: str | None = None,
    adf_body: dict[str, Any] | None = None,
    html_body: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {}
    if adf_body is not None:
        body["atlas_doc_format"] = {"value": json.dumps(adf_body)}
    if html_body is not None:
        body["storage"] = {"value": html_body, "representation": "storage"}

    return {
        "id": page_id,
        "title": title,
        "status": "current",
        "version": {"number": 1},
        "spaceId": "99",
        "parentId": parent_id,
        "body": body,
        "_links": {
            "base": "https://test.atlassian.net",
            "webui": f"/wiki/spaces/DEV/pages/{page_id}",
        },
    }


def _simple_adf(text: str = "hello") -> dict[str, Any]:
    return {
        "type": "doc",
        "version": 1,
        "content": [
            {
                "type": "paragraph",
                "content": [{"type": "text", "text": text}],
            }
        ],
    }


class TestSaveLoad:
    def test_save_then_load_page_metadata(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("123", title="Hello", adf_body=_simple_adf()))

        loaded = storage.load_metadata("123")
        assert loaded is not None
        assert loaded["id"] == "123"
        assert loaded["title"] == "Hello"
        assert loaded["spaceId"] == "99"

    def test_save_writes_adf_and_markdown(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(
            _page("1", title="Roundtrip", adf_body=_simple_adf("adf text"))
        )

        folder = storage._entity_folder("1")
        assert folder is not None
        adf_files = list(folder.glob("*.adf.json"))
        md_files = list(folder.glob("*.md"))
        assert len(adf_files) == 1
        assert len(md_files) == 1
        assert "adf text" in md_files[0].read_text(encoding="utf-8")

    def test_save_prunes_stale_html_on_adf_only_refresh(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("1", adf_body=_simple_adf(), html_body="<p>A</p>"))
        folder = storage._entity_folder("1")
        assert folder is not None
        assert list(folder.glob("*.html"))

        storage.save_page(_page("1", adf_body=_simple_adf("new body")))
        assert not list(folder.glob("*.html")), "stale HTML should be pruned"

    def test_load_adf_returns_parsed_dict(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("1", adf_body=_simple_adf("x")))

        adf = storage.load_adf("1")
        assert adf is not None
        assert adf["type"] == "doc"

    def test_load_content_returns_markdown_by_default(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("1", adf_body=_simple_adf("md content")))

        content = storage.load_content("1")
        assert content is not None
        assert "md content" in content

    def test_load_missing_page_returns_none(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        assert storage.load_metadata("999") is None
        assert storage.load_adf("999") is None
        assert storage.load_content("999") is None


class TestListingsAndDelete:
    def test_list_returns_saved_pages(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("1", title="A", adf_body=_simple_adf()))
        storage.save_page(_page("2", title="B", adf_body=_simple_adf()))

        listed = storage.list_pages()
        assert {p["id"] for p in listed} == {"1", "2"}

    def test_delete_removes_folder_and_index(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("1", adf_body=_simple_adf()))
        folder = storage._entity_folder("1")
        assert folder is not None and folder.exists()

        assert storage.delete_entity("1") is True
        assert not folder.exists()
        assert storage.is_cached("1") is False

    def test_delete_missing_is_no_op(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        assert storage.delete_entity("nope") is False

    def test_clear_page_cache_drops_content_but_keeps_index(
        self, tmp_path: Path
    ) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("1", adf_body=_simple_adf()))
        folder = storage._entity_folder("1")
        assert folder is not None
        assert list(folder.glob("*.adf.json"))

        storage.clear_page_cache("1")

        assert not list(folder.glob("*.adf.json"))
        assert "1" in storage._index


class TestHierarchicalLayout:
    def test_child_nests_under_parent(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(
            _page("100", title="Parent", adf_body=_simple_adf()),
            hierarchical=True,
        )
        storage.save_page(
            _page("200", title="Child", parent_id="100", adf_body=_simple_adf()),
            hierarchical=True,
        )

        parent_folder = storage._entity_folder("100")
        child_folder = storage._entity_folder("200")
        assert parent_folder is not None and child_folder is not None
        assert child_folder.parent == parent_folder

    def test_flat_save_is_top_level(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("1", adf_body=_simple_adf()))
        storage.save_page(
            _page("2", parent_id="1", adf_body=_simple_adf()), hierarchical=False
        )

        p1 = storage._entity_folder("1")
        p2 = storage._entity_folder("2")
        assert p1 is not None and p1.parent == tmp_path
        assert p2 is not None and p2.parent == tmp_path

    def test_consolidate_if_needed_moves_child(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("200", title="Child", adf_body=_simple_adf()))
        storage.save_page(
            _page("100", title="Parent", adf_body=_simple_adf()),
            hierarchical=True,
        )

        storage.consolidate_if_needed("200", parent_id="100", title="Child")

        new_child = storage._entity_folder("200")
        parent = storage._entity_folder("100")
        assert new_child is not None and parent is not None
        assert new_child.parent == parent


class TestFolderFollowsPage:
    def test_renamed_page_moves_its_folder_and_descendants(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("1", title="Old", adf_body=_simple_adf("root")), hierarchical=True)
        storage.save_page(_page("2", title="Child", parent_id="1", adf_body=_simple_adf("child")), hierarchical=True)

        storage.save_page(_page("1", title="New", adf_body=_simple_adf("root")), hierarchical=True)
        assert PageStorage(storage_dir=str(tmp_path))._entity_folder("2") == tmp_path / "New" / "Child"
        storage.save_page(_page("2", title="Kid", parent_id="1", adf_body=_simple_adf("child")), hierarchical=True)

        reloaded = PageStorage(storage_dir=str(tmp_path))
        assert reloaded._entity_folder("1") == tmp_path / "New"
        assert reloaded._entity_folder("2") == tmp_path / "New" / "Kid"
        assert sorted(p.name for p in tmp_path.iterdir() if p.is_dir()) == ["New"]
        assert reloaded.load_content("2") == "child\n"

    def test_cached_child_moves_under_parent_fetched_later(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("2", title="Child", parent_id="1", adf_body=_simple_adf()), hierarchical=True)
        assert storage._entity_folder("2") == tmp_path / "Child"

        storage.save_page(_page("1", title="Root", adf_body=_simple_adf()), hierarchical=True)
        storage.save_page(_page("2", title="Child", parent_id="1", adf_body=_simple_adf()), hierarchical=True)

        assert PageStorage(storage_dir=str(tmp_path))._entity_folder("2") == tmp_path / "Root" / "Child"
        assert not (tmp_path / "Child").exists()


class TestFilenameNormalisation:
    def test_non_ascii_title_is_sanitised(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("1", title="你好世界", adf_body=_simple_adf()))

        folder = storage._entity_folder("1")
        assert folder is not None and folder.exists()

    def test_title_with_slashes_is_sanitised(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("1", title="path/with/slashes", adf_body=_simple_adf()))

        folder = storage._entity_folder("1")
        assert folder is not None
        assert "/" not in folder.name

    def test_filename_base_is_normalized_kebab(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        assert storage._normalize_filename("My Wiki Page") == "my-wiki-page"
        assert storage._normalize_filename("  spaces   ") == "spaces"
        assert storage._normalize_filename("") == "untitled"


class TestIndexMigrationAndRebuild:
    def test_rebuild_from_corrupt_index(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("1", title="Alpha", adf_body=_simple_adf()))
        storage.save_page(_page("2", title="Beta", adf_body=_simple_adf()))

        (tmp_path / ".index.json").write_text("not json at all", encoding="utf-8")

        fresh = PageStorage(storage_dir=str(tmp_path))
        assert {k for k in fresh._index} == {"1", "2"}

    def test_legacy_flat_index_migrates(self, tmp_path: Path) -> None:
        (tmp_path / "Page_One").mkdir()
        (tmp_path / "Page_One" / "metadata.json").write_text(
            json.dumps({"id": "1", "title": "Legacy One"}), encoding="utf-8"
        )
        (tmp_path / ".index.json").write_text(
            json.dumps({"1": "Page_One"}), encoding="utf-8"
        )

        storage = PageStorage(storage_dir=str(tmp_path))

        assert storage._index["1"]["path"] == "Page_One"
        assert storage._index["1"]["title"] == "Legacy One"
        assert storage._index["1"]["parentId"] is None


def test_failed_force_retrieve_keeps_the_cached_page(tmp_path: Path) -> None:
    from unittest.mock import MagicMock

    from atlassian_tools.confluence_client.commands import ConfluenceCommands
    from atlassian_tools.confluence_client.exceptions import ConfluenceAPIError

    page = {
        "id": "123", "title": "Plan", "status": "current", "spaceId": "9", "version": {"number": 1},
        "body": {"atlas_doc_format": {"value": json.dumps({"type": "doc", "version": 1, "content": []})}},
    }
    client = MagicMock()
    client.get_page.return_value = page
    client.list_attachments.return_value = []
    commands = ConfluenceCommands(client, storage=PageStorage(str(tmp_path)))
    commands.retrieve_page("123")

    client.get_page.side_effect = ConfluenceAPIError("network down", status_code=None)
    with pytest.raises(ConfluenceAPIError):
        commands.retrieve_page("123", force=True)

    cached = commands.retrieve_page("123")
    assert cached["was_cached"] is True
    assert cached["title"] == "Plan"
    assert Path(cached["markdown_file"]).is_file()
