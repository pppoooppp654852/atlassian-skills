"""Tests for stale symlink replacement in PageStorage.save_page().

These tests use ADF body format (body.atlas_doc_format.value) to verify
that save_page() correctly converts ADF to markdown and handles symlinks.
"""

from __future__ import annotations

import json
from pathlib import Path

from atlassian_tools.confluence_client.storage import PageStorage


def _make_page_data(page_id: str = "123", title: str = "Test Page") -> dict:
    """Create page data with ADF body format."""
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
    """save_page() replaces stale .md symlinks with real converted content."""

    def test_symlink_replaced_on_sync(self, tmp_path: Path) -> None:
        """When .md is a stale symlink and no source_markdown_file passed, replace with real file."""
        storage = PageStorage(str(tmp_path))

        # First save with a source markdown symlink
        source_md = tmp_path / "original.md"
        source_md.write_text("# Original\n", encoding="utf-8")

        page_data = _make_page_data()
        storage.save_page(page_data, source_markdown_file=source_md)

        folder = storage._get_page_folder("123")
        md_file = folder / "test-page.md"
        assert md_file.is_symlink()

        # Now save again WITHOUT source_markdown_file (simulating sync)
        # The stale symlink should be replaced with a real converted file
        storage.save_page(page_data)

        assert md_file.exists()
        assert not md_file.is_symlink()
        content = md_file.read_text(encoding="utf-8")
        assert "Hello world" in content

    def test_real_file_not_touched(self, tmp_path: Path) -> None:
        """When .md is already a real file, save_page() overwrites normally."""
        storage = PageStorage(str(tmp_path))

        page_data = _make_page_data()
        storage.save_page(page_data)

        folder = storage._get_page_folder("123")
        md_file = folder / "test-page.md"
        assert md_file.exists()
        assert not md_file.is_symlink()

        # Save again -- should overwrite without error
        storage.save_page(page_data)
        assert md_file.exists()
        assert not md_file.is_symlink()
        content = md_file.read_text(encoding="utf-8")
        assert "Hello world" in content

    def test_symlink_to_deleted_target_replaced(self, tmp_path: Path) -> None:
        """When symlink target has been deleted, save_page() still replaces it."""
        storage = PageStorage(str(tmp_path))

        # Create source, save with symlink, then delete source
        source_md = tmp_path / "will-be-deleted.md"
        source_md.write_text("# Will be deleted\n", encoding="utf-8")

        page_data = _make_page_data()
        storage.save_page(page_data, source_markdown_file=source_md)

        folder = storage._get_page_folder("123")
        md_file = folder / "test-page.md"
        assert md_file.is_symlink()

        # Delete the source -- symlink is now dangling
        source_md.unlink()
        assert not md_file.exists()  # dangling symlink reports False for exists()
        assert md_file.is_symlink()  # but is_symlink() still True

        # Save without source -- should replace dangling symlink with real file
        storage.save_page(page_data)
        assert md_file.exists()
        assert not md_file.is_symlink()
        content = md_file.read_text(encoding="utf-8")
        assert "Hello world" in content

    def test_source_markdown_file_still_creates_symlink(self, tmp_path: Path) -> None:
        """Passing source_markdown_file always creates/updates symlink (no regression)."""
        storage = PageStorage(str(tmp_path))

        source_md = tmp_path / "mysource.md"
        source_md.write_text("# Source\n", encoding="utf-8")

        page_data = _make_page_data()
        storage.save_page(page_data, source_markdown_file=source_md)

        folder = storage._get_page_folder("123")
        assert folder is not None
        md_file = folder / "test-page.md"
        assert md_file.is_symlink()
        assert md_file.resolve() == source_md.resolve()
