"""Tests for page management commands (move, rename, diff, upload-folder)."""

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

from atlassian_tools.confluence_client.commands import (
    ConfluenceCommands,
    ContentReductionError,
    _format_file_title,
    _format_folder_name,
)
from atlassian_tools.confluence_client.storage import PageStorage


class TestFormatFolderName:
    def test_numbered_prefix(self) -> None:
        assert _format_folder_name("02-requirements") == "02 - Requirements"

    def test_numbered_underscore(self) -> None:
        assert _format_folder_name("03_high_level_design") == "03 - High Level Design"

    def test_no_prefix(self) -> None:
        assert _format_folder_name("context") == "Context"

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

    def test_single_word(self) -> None:
        assert _format_file_title("readme") == "Readme"


class TestContentReductionError:
    def test_is_exception(self) -> None:
        err = ContentReductionError("50% reduction")
        assert isinstance(err, Exception)
        assert "50%" in str(err)


# =============================================================================
# ADF-primary storage tests
# =============================================================================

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
    """Test PageStorage.load_adf convenience method."""

    def test_returns_parsed_dict(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=tmp_path)
        # Create page folder + files
        folder = tmp_path / "test-page"
        folder.mkdir()
        (folder / "metadata.json").write_text(
            json.dumps({"id": "123", "title": "Test Page"}), encoding="utf-8"
        )
        (folder / "test-page.adf.json").write_text(
            json.dumps(_SAMPLE_ADF), encoding="utf-8"
        )
        storage._index["123"] = str(folder)
        storage._save_index(storage._index)

        result = storage.load_adf("123")
        assert result is not None
        assert result["type"] == "doc"
        assert result["content"][0]["content"][0]["text"] == "Hello world"

    def test_returns_none_when_no_adf(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=tmp_path)
        folder = tmp_path / "test-page"
        folder.mkdir()
        (folder / "metadata.json").write_text(
            json.dumps({"id": "456", "title": "Test Page"}), encoding="utf-8"
        )
        storage._index["456"] = str(folder)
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
        storage._index["789"] = str(folder)
        storage._save_index(storage._index)

        result = storage.load_adf("789")
        assert result is None


class TestSyncPageAdf:
    """Test sync_page fetches ADF format."""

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

        # Verify get_page was called with ADF format
        client.get_page.assert_called_once_with("111", body_format="atlas_doc_format")
        assert result["was_updated"] is True

        # Verify ADF was stored
        adf = storage.load_adf("111")
        assert adf is not None
        assert adf["type"] == "doc"


class TestDiffPageAdf:
    """Test diff_page uses local ADF for consistent comparison."""

    def test_diff_uses_local_adf(self, tmp_path: Path) -> None:
        """Both sides should go through adf_to_markdown for consistency."""
        client = MagicMock()
        # Remote returns same ADF -> diff should be empty
        client.get_page.return_value = {
            "body": {
                "atlas_doc_format": {
                    "value": json.dumps(_SAMPLE_ADF),
                }
            }
        }

        storage = PageStorage(storage_dir=tmp_path)
        # Pre-populate local storage with same ADF
        folder = tmp_path / "diff-test"
        folder.mkdir()
        (folder / "metadata.json").write_text(
            json.dumps({"id": "222", "title": "Diff Test"}), encoding="utf-8"
        )
        (folder / "diff-test.adf.json").write_text(
            json.dumps(_SAMPLE_ADF), encoding="utf-8"
        )
        storage._index["222"] = str(folder)
        storage._save_index(storage._index)

        commands = ConfluenceCommands(client, storage=storage)
        result = commands.diff_page("222")

        # Same ADF on both sides -> no diff
        assert result == ""

    def test_diff_fallback_to_markdown(self, tmp_path: Path) -> None:
        """When no .adf.json exists, fall back to stored .md."""
        client = MagicMock()
        client.get_page.return_value = {
            "body": {
                "atlas_doc_format": {
                    "value": json.dumps(_SAMPLE_ADF),
                }
            }
        }

        storage = PageStorage(storage_dir=tmp_path)
        # Only store markdown, no ADF
        folder = tmp_path / "md-only"
        folder.mkdir()
        (folder / "metadata.json").write_text(
            json.dumps({"id": "333", "title": "Md Only"}), encoding="utf-8"
        )
        (folder / "md-only.md").write_text("Hello world", encoding="utf-8")
        storage._index["333"] = str(folder)
        storage._save_index(storage._index)

        commands = ConfluenceCommands(client, storage=storage)
        result = commands.diff_page("333")

        # Should not crash -- either empty diff or valid diff output
        assert isinstance(result, str)

    def test_diff_no_local_copy(self, tmp_path: Path) -> None:
        client = MagicMock()
        storage = PageStorage(storage_dir=tmp_path)
        commands = ConfluenceCommands(client, storage=storage)

        result = commands.diff_page("999")
        assert result == "(no local copy found)"


# =============================================================================
# Regression: stale HTML pruning on ADF-only sync (code-review blocker 1)
# =============================================================================


class TestSavePagePrunesStaleHtml:
    """ADF-only sync must not leave a stale .html file behind.

    Motivation: sync_page fetches with body_format="atlas_doc_format", so the
    API response has no body.storage. A previously-synced page on disk may
    still have an old .html; without pruning, show_page_info and any caller
    of load_content(format="html") would return outdated data.
    """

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

    def test_prunes_html_when_adf_only_response(self, tmp_path: Path) -> None:
        storage, html = self._prime_page_with_html(tmp_path)

        adf_only = {
            "id": "555",
            "title": "Original",
            "version": {"number": 2},
            "body": {"atlas_doc_format": {"value": json.dumps(_SAMPLE_ADF)}},
        }
        storage.save_page(adf_only)

        assert not html.exists(), "stale .html must be pruned on ADF-only save"
        # metadata must not claim html format anymore
        metadata = storage.load_page("555")
        assert metadata is not None
        assert "html" not in metadata.get("formats", [])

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


class TestLoadContentDefaultMarkdown:
    """load_content default format is markdown so callers get fresh content.

    ADF is the source of truth; markdown is regenerated from ADF on every
    save. HTML is only present when the API response carries body.storage,
    which is not guaranteed for sync_page (ADF-only fetch). Defaulting to
    markdown avoids silently returning stale HTML.
    """

    def test_default_returns_markdown(self, tmp_path: Path) -> None:
        storage = PageStorage(storage_dir=tmp_path)
        page = {
            "id": "777",
            "title": "Doc",
            "version": {"number": 1},
            "body": {"atlas_doc_format": {"value": json.dumps(_SAMPLE_ADF)}},
        }
        storage.save_page(page)

        default = storage.load_content("777")
        assert default is not None
        # Markdown derived from ADF paragraph text
        assert "Hello world" in default


# =============================================================================
# Regression: edit_page body_format symmetry (code-review blocker 2)
# =============================================================================


class TestEditPageBodyFormatSymmetry:
    """edit_page must pass body_format symmetrically to update and reduction.

    Motivation: previously edit_page forwarded CLI --content (declared as
    HTML) to update_page_auto (default body_format="storage", HTML) while
    the reduction safety check used the new default body_format=
    "atlas_doc_format", causing apples-to-oranges byte-length comparison.
    """

    def _fake_client_with_body(self, stored_body: dict[str, Any]) -> MagicMock:
        client = MagicMock()
        client.get_page.return_value = {
            "id": "999",
            "title": "Edit Target",
            "version": {"number": 1},
            "body": stored_body,
        }
        client.update_page_auto.return_value = {
            "id": "999",
            "title": "Edit Target",
            "version": {"number": 2},
        }
        return client

    def test_default_storage_format_compares_html_to_html(self, tmp_path: Path) -> None:
        # HTML-of-same-size server page; new HTML is identical. No reduction.
        html = "<p>same sized body</p>"
        client = self._fake_client_with_body({"storage": {"value": html}})
        storage = PageStorage(storage_dir=tmp_path)
        commands = ConfluenceCommands(client, storage=storage)

        commands.edit_page(page_id="999", content=html, update_local=False)

        # Reduction check must fetch storage (HTML), not atlas_doc_format
        fetch_call = client.get_page.call_args_list[0]
        assert fetch_call.kwargs.get("body_format") == "storage"

        # Update must also use storage format
        update_kwargs = client.update_page_auto.call_args.kwargs
        assert update_kwargs.get("body_format") == "storage"

    def test_explicit_adf_format_compares_adf_to_adf(self, tmp_path: Path) -> None:
        adf_json = json.dumps(_SAMPLE_ADF)
        client = self._fake_client_with_body({"atlas_doc_format": {"value": adf_json}})
        storage = PageStorage(storage_dir=tmp_path)
        commands = ConfluenceCommands(client, storage=storage)

        commands.edit_page(
            page_id="999",
            content=adf_json,
            body_format="atlas_doc_format",
            update_local=False,
        )

        fetch_call = client.get_page.call_args_list[0]
        assert fetch_call.kwargs.get("body_format") == "atlas_doc_format"

        update_kwargs = client.update_page_auto.call_args.kwargs
        assert update_kwargs.get("body_format") == "atlas_doc_format"

    def test_force_skips_reduction_check(self, tmp_path: Path) -> None:
        client = self._fake_client_with_body({"storage": {"value": "<p>x</p>"}})
        # Reset for clean call-list inspection
        storage = PageStorage(storage_dir=tmp_path)
        commands = ConfluenceCommands(client, storage=storage)

        commands.edit_page(
            page_id="999",
            content="<p>much shorter</p>",
            force=True,
            update_local=False,
        )

        # With force=True, _check_content_reduction is not called, so the
        # only get_page call (if any) originates from update_page_auto which
        # is mocked -- no get_page is expected.
        assert client.get_page.call_count == 0
        update_kwargs = client.update_page_auto.call_args.kwargs
        assert update_kwargs.get("body_format") == "storage"
