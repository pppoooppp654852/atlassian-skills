from __future__ import annotations

import json
from pathlib import Path

from atlassian_tools.confluence_client.storage import PageStorage


def _make_page_data(page_id: str = "123", title: str = "Test Page") -> dict:
    adf_doc = {
        "type": "doc",
        "version": 1,
        "content": [
            {
                "type": "paragraph",
                "content": [{"type": "text", "text": "Hello world"}],
            }
        ],
    }
    return {
        "id": page_id,
        "title": title,
        "status": "current",
        "version": {"number": 2},
        "spaceId": "SPACE",
        "parentId": None,
        "body": {
            "atlas_doc_format": {
                "value": json.dumps(adf_doc),
            }
        },
        "_links": {},
    }


class TestSavePageStaleSymlink:
    def test_symlink_replaced_on_sync(self, tmp_path: Path) -> None:
        storage = PageStorage(str(tmp_path))

        source_md = tmp_path / "original.md"
        source_md.write_text("# Original\n", encoding="utf-8")

        page_data = _make_page_data()
        storage.save_page(page_data, source_markdown_file=source_md)

        folder = storage._entity_folder("123")
        md_file = folder / "test-page.md"
        assert md_file.is_symlink()

        storage.save_page(page_data)

        assert md_file.exists()
        assert not md_file.is_symlink()
        content = md_file.read_text(encoding="utf-8")
        assert "Hello world" in content

    def test_real_file_not_touched(self, tmp_path: Path) -> None:
        storage = PageStorage(str(tmp_path))

        page_data = _make_page_data()
        storage.save_page(page_data)

        folder = storage._entity_folder("123")
        md_file = folder / "test-page.md"
        assert md_file.exists()
        assert not md_file.is_symlink()

        storage.save_page(page_data)
        assert md_file.exists()
        assert not md_file.is_symlink()
        content = md_file.read_text(encoding="utf-8")
        assert "Hello world" in content

    def test_symlink_to_deleted_target_replaced(self, tmp_path: Path) -> None:
        storage = PageStorage(str(tmp_path))

        source_md = tmp_path / "will-be-deleted.md"
        source_md.write_text("# Will be deleted\n", encoding="utf-8")

        page_data = _make_page_data()
        storage.save_page(page_data, source_markdown_file=source_md)

        folder = storage._entity_folder("123")
        md_file = folder / "test-page.md"
        assert md_file.is_symlink()

        source_md.unlink()
        assert not md_file.exists()
        assert md_file.is_symlink()

        storage.save_page(page_data)
        assert md_file.exists()
        assert not md_file.is_symlink()
        content = md_file.read_text(encoding="utf-8")
        assert "Hello world" in content

    def test_source_markdown_file_still_creates_symlink(self, tmp_path: Path) -> None:
        storage = PageStorage(str(tmp_path))

        source_md = tmp_path / "mysource.md"
        source_md.write_text("# Source\n", encoding="utf-8")

        page_data = _make_page_data()
        storage.save_page(page_data, source_markdown_file=source_md)

        folder = storage._entity_folder("123")
        assert folder is not None
        md_file = folder / "test-page.md"
        assert md_file.is_symlink()
        assert md_file.resolve() == source_md.resolve()
