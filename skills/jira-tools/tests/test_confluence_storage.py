"""Behavioural tests for confluence_client/storage.py.

Mirrors test_jira_storage.py for the Confluence side. Covers:

- save_page: writes metadata, ADF, HTML, markdown (roundtrip)
- load_page / load_content (markdown/adf/html format branches) / load_adf
- page_exists / list_pages / delete_page / clear_page_cache
- Hierarchical layout + consolidation (parent-child moves)
- Flat-index migration + rebuild on corruption
- Filename normalisation for non-ASCII titles

Confluence storage has more formats than Jira (adf + html + md +
metadata) so the test surface is broader.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from atlassian_tools.confluence_client.storage import PageStorage


def _page(
    page_id: str,
    *,
    title: str = "Test",
    parent_id: str | None = None,
    adf_body: dict[str, Any] | None = None,
    html_body: str | None = None,
) -> dict[str, Any]:
    """Build a minimal page dict matching the Confluence v2 response."""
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


# ──────────────────────────────────────────────
# save / load roundtrip
# ──────────────────────────────────────────────


class TestSaveLoad:
    def test_save_then_load_page_metadata(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("123", title="Hello", adf_body=_simple_adf()))

        loaded = storage.load_page("123")
        assert loaded is not None
        assert loaded["id"] == "123"
        assert loaded["title"] == "Hello"
        assert loaded["spaceId"] == "99"

    def test_save_writes_adf_and_markdown(self, tmp_path: Path) -> None:
        """An ADF body produces both `.adf.json` (source of truth) and
        a converted `.md`."""
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(
            _page("1", title="Roundtrip", adf_body=_simple_adf("adf text"))
        )

        folder = storage._get_page_folder("1")
        assert folder is not None
        adf_files = list(folder.glob("*.adf.json"))
        md_files = list(folder.glob("*.md"))
        assert len(adf_files) == 1
        assert len(md_files) == 1
        assert "adf text" in md_files[0].read_text(encoding="utf-8")

    def test_save_with_html_body_writes_html_file(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("1", adf_body=_simple_adf(), html_body="<p>H</p>"))

        folder = storage._get_page_folder("1")
        assert folder is not None
        assert list(folder.glob("*.html"))

    def test_save_prunes_stale_html_on_adf_only_refresh(self, tmp_path: Path) -> None:
        """If a page was saved with HTML and then re-saved without it
        (ADF-only sync), the stale .html must be pruned so downstream
        readers don't serve outdated content."""
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("1", adf_body=_simple_adf(), html_body="<p>A</p>"))
        folder = storage._get_page_folder("1")
        assert folder is not None
        assert list(folder.glob("*.html"))

        # Re-save without html_body.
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
        assert storage.load_page("999") is None
        assert storage.load_adf("999") is None
        assert storage.load_content("999") is None


# ──────────────────────────────────────────────
# list / exists / delete / clear_cache
# ──────────────────────────────────────────────


class TestListingsAndDelete:
    def test_list_returns_saved_pages(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("1", title="A", adf_body=_simple_adf()))
        storage.save_page(_page("2", title="B", adf_body=_simple_adf()))

        listed = storage.list_pages()
        assert {p["id"] for p in listed} == {"1", "2"}

    def test_page_exists(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("1", adf_body=_simple_adf()))
        assert storage.page_exists("1") is True
        assert storage.page_exists("999") is False

    def test_delete_removes_folder_and_index(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("1", adf_body=_simple_adf()))
        folder = storage._get_page_folder("1")
        assert folder is not None and folder.exists()

        assert storage.delete_page("1") is True
        assert not folder.exists()
        assert storage.page_exists("1") is False

    def test_delete_missing_is_no_op(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        assert storage.delete_page("nope") is False

    def test_clear_page_cache_drops_content_but_keeps_index(
        self, tmp_path: Path
    ) -> None:
        """clear_page_cache removes body files so the next retrieve
        re-fetches from the API, but leaves the index entry so
        page_exists() short-circuits still apply to the `force` flow."""
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("1", adf_body=_simple_adf()))
        folder = storage._get_page_folder("1")
        assert folder is not None
        assert list(folder.glob("*.adf.json"))

        storage.clear_page_cache("1")

        assert not list(folder.glob("*.adf.json"))
        # Index entry remains.
        assert "1" in storage._index


# ──────────────────────────────────────────────
# Hierarchical layout
# ──────────────────────────────────────────────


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

        parent_folder = storage._get_page_folder("100")
        child_folder = storage._get_page_folder("200")
        assert parent_folder is not None and child_folder is not None
        assert child_folder.parent == parent_folder

    def test_flat_save_is_top_level(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("1", adf_body=_simple_adf()))
        storage.save_page(
            _page("2", parent_id="1", adf_body=_simple_adf()), hierarchical=False
        )

        p1 = storage._get_page_folder("1")
        p2 = storage._get_page_folder("2")
        assert p1 is not None and p1.parent == tmp_path
        assert p2 is not None and p2.parent == tmp_path

    def test_consolidate_if_needed_moves_child(self, tmp_path: Path) -> None:
        """Calling consolidate on a cached child page after its parent
        is known should move it into the correct hierarchical location."""
        storage = PageStorage(storage_dir=str(tmp_path))
        # Seed child in flat layout first.
        storage.save_page(_page("200", title="Child", adf_body=_simple_adf()))
        # Then save parent hierarchical.
        storage.save_page(
            _page("100", title="Parent", adf_body=_simple_adf()),
            hierarchical=True,
        )

        storage.consolidate_if_needed("200", parent_id="100", title="Child")

        new_child = storage._get_page_folder("200")
        parent = storage._get_page_folder("100")
        assert new_child is not None and parent is not None
        assert new_child.parent == parent


# ──────────────────────────────────────────────
# Filename normalisation
# ──────────────────────────────────────────────


class TestFilenameNormalisation:
    def test_non_ascii_title_is_sanitised(self, tmp_path: Path) -> None:
        """Chinese / Japanese titles must produce a filesystem-safe
        folder name without raising."""
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("1", title="你好世界", adf_body=_simple_adf()))

        folder = storage._get_page_folder("1")
        assert folder is not None and folder.exists()

    def test_title_with_slashes_is_sanitised(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=str(tmp_path))
        storage.save_page(_page("1", title="path/with/slashes", adf_body=_simple_adf()))

        folder = storage._get_page_folder("1")
        assert folder is not None
        # The folder name must not contain path separators.
        assert "/" not in folder.name

    def test_filename_base_is_normalized_kebab(self, tmp_path: Path) -> None:
        """_normalize_filename produces lowercase-kebab form for the .md
        file name (users expect `my-wiki-page.md` not `My Wiki Page.md`)."""
        storage = PageStorage(storage_dir=str(tmp_path))
        assert storage._normalize_filename("My Wiki Page") == "my-wiki-page"
        assert storage._normalize_filename("  spaces   ") == "spaces"
        assert storage._normalize_filename("") == "untitled"


# ──────────────────────────────────────────────
# Index migration / rebuild
# ──────────────────────────────────────────────


class TestIndexMigrationAndRebuild:
    def test_rebuild_from_corrupt_index(self, tmp_path: Path) -> None:
        """Corrupt .index.json triggers a rebuild from on-disk metadata."""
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
        # Migration writes parentId=null (per the refactor contract).
        assert storage._index["1"]["parentId"] is None
