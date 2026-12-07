import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

from atlassian_tools.confluence_client.commands import (
    ConfluenceCommands,
    _format_file_title,
    _format_folder_name,
)
from atlassian_tools.confluence_client.storage import PageStorage


class TestFormatFolderName:
    def test_numbered_prefix(self) -> None:
        assert _format_folder_name("02-requirements") == "02 - Requirements"

    def test_numbered_underscore(self) -> None:
        assert _format_folder_name("03_high_level_design") == "03 - High Level Design"

    def test_multi_word_no_prefix(self) -> None:
        assert _format_folder_name("high-level-design") == "High Level Design"

    def test_single_digit_prefix(self) -> None:
        assert _format_folder_name("1-intro") == "1 - Intro"


class TestFormatFileTitle:
    def test_numbered_underscore(self) -> None:
        assert _format_file_title("01_REQUIREMENT_DRAFT") == "01 - Requirement Draft"

    def test_numbered_dash(self) -> None:
        assert (
            _format_file_title("00-implementation-plan") == "00 - Implementation Plan"
        )

    def test_no_prefix(self) -> None:
        assert _format_file_title("design-doc") == "Design Doc"

_SAMPLE_ADF: dict[str, Any] = {
    "type": "doc",
    "version": 1,
    "content": [
        {
            "type": "paragraph",
            "content": [{"type": "text", "text": "Hello world"}],
        }
    ],
}


class TestLoadAdf:
    def test_returns_none_when_no_adf(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=tmp_path)
        folder = tmp_path / "test-page"
        folder.mkdir()
        (folder / "metadata.json").write_text(
            json.dumps({"id": "456", "title": "Test Page"}), encoding="utf-8"
        )
        storage._index["456"] = {"path": str(folder), "children": []}
        storage._save_index(storage._index)

        result = storage.load_adf("456")
        assert result is None

    def test_returns_none_for_unknown_page(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=tmp_path)
        assert storage.load_adf("nonexistent") is None

    def test_returns_none_for_invalid_json(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=tmp_path)
        folder = tmp_path / "bad-page"
        folder.mkdir()
        (folder / "metadata.json").write_text(
            json.dumps({"id": "789", "title": "Bad Page"}), encoding="utf-8"
        )
        (folder / "bad-page.adf.json").write_text("not valid json{", encoding="utf-8")
        storage._index["789"] = {"path": str(folder), "children": []}
        storage._save_index(storage._index)

        result = storage.load_adf("789")
        assert result is None


class TestSyncPageAdf:
    def test_sync_fetches_adf_format(self, tmp_path: Path) -> None:
        client = MagicMock()
        client.get_page.return_value = {
            "id": "111",
            "title": "Synced Page",
            "version": {"number": 5},
            "body": {
                "atlas_doc_format": {
                    "value": json.dumps(_SAMPLE_ADF),
                }
            },
        }
        storage = PageStorage(storage_dir=tmp_path)
        commands = ConfluenceCommands(client, storage=storage)

        result = commands.sync_page("111")

        client.get_page.assert_called_once_with("111", body_format="atlas_doc_format")
        assert result["was_updated"] is True

        adf = storage.load_adf("111")
        assert adf is not None
        assert adf["type"] == "doc"


class TestDiffPageAdf:
    def test_diff_uses_local_adf(self, tmp_path: Path) -> None:
        client = MagicMock()
        client.get_page.return_value = {
            "body": {
                "atlas_doc_format": {
                    "value": json.dumps(_SAMPLE_ADF),
                }
            }
        }

        storage = PageStorage(storage_dir=tmp_path)
        folder = tmp_path / "diff-test"
        folder.mkdir()
        (folder / "metadata.json").write_text(
            json.dumps({"id": "222", "title": "Diff Test"}), encoding="utf-8"
        )
        (folder / "diff-test.adf.json").write_text(
            json.dumps(_SAMPLE_ADF), encoding="utf-8"
        )
        storage._index["222"] = {"path": str(folder), "children": []}
        storage._save_index(storage._index)

        commands = ConfluenceCommands(client, storage=storage)
        result = commands.diff_page("222")

        assert result == ""

    def test_diff_fallback_to_markdown(self, tmp_path: Path) -> None:
        client = MagicMock()
        client.get_page.return_value = {
            "body": {
                "atlas_doc_format": {
                    "value": json.dumps(_SAMPLE_ADF),
                }
            }
        }

        storage = PageStorage(storage_dir=tmp_path)
        folder = tmp_path / "md-only"
        folder.mkdir()
        (folder / "metadata.json").write_text(
            json.dumps({"id": "333", "title": "Md Only"}), encoding="utf-8"
        )
        (folder / "md-only.md").write_text("Hello world", encoding="utf-8")
        storage._index["333"] = {"path": str(folder), "children": []}
        storage._save_index(storage._index)

        commands = ConfluenceCommands(client, storage=storage)
        result = commands.diff_page("333")

        assert isinstance(result, str)

    def test_diff_no_local_copy(self, tmp_path: Path) -> None:
        client = MagicMock()
        storage = PageStorage(storage_dir=tmp_path)
        commands = ConfluenceCommands(client, storage=storage)

        result = commands.diff_page("999")
        assert result == "(no local copy found)"


class TestSavePagePrunesStaleHtml:
    def _prime_page_with_html(self, tmp_path: Path) -> tuple[PageStorage, Path]:
        storage = PageStorage(storage_dir=tmp_path)
        first = {
            "id": "555",
            "title": "Original",
            "version": {"number": 1},
            "body": {
                "storage": {"value": "<p>original html</p>"},
                "atlas_doc_format": {"value": json.dumps(_SAMPLE_ADF)},
            },
        }
        folder = storage.save_page(first)
        html = folder / "original.html"
        assert html.exists(), "fixture precondition: initial .html must be written"
        return storage, html

    def test_preserves_html_when_storage_body_present(self, tmp_path: Path) -> None:
        storage, html = self._prime_page_with_html(tmp_path)

        both = {
            "id": "555",
            "title": "Original",
            "version": {"number": 3},
            "body": {
                "storage": {"value": "<p>updated html</p>"},
                "atlas_doc_format": {"value": json.dumps(_SAMPLE_ADF)},
            },
        }
        storage.save_page(both)

        assert html.exists()
        assert "updated html" in html.read_text(encoding="utf-8")


