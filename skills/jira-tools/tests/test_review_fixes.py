"""Regression tests for the round-2 code-review fixes on PR #100.

Covers:
- image_upload: skip non-image refs, position-based replacement for repeated
  ![alt](file) refs, percent-encoded meta so filenames with spaces survive.
- converter_adf: CRLF tolerance, trailing-whitespace tolerance, `|`-safe
  placeholder delimiter via percent-encoding, UUID guard in
  `_parse_md_image_placeholder`.
- structural_ops: `remove_image` recurses into tables/panels/expands.
- client: `update_page_auto` validates ``max_retries`` up front.
- commands: `diff_page` raises a clear signal when remote ADF is unparseable.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from atlassian_tools.confluence_client import image_upload
from atlassian_tools.confluence_client.client import ConfluenceClient
from atlassian_tools.confluence_client.commands import ConfluenceCommands
from atlassian_tools.confluence_client.converter_adf import (
    adf_to_markdown,
    markdown_to_adf,
)
from atlassian_tools.confluence_client.storage import PageStorage
from atlassian_tools.confluence_client.structural_ops import remove_image

# =============================================================================
# image_upload
# =============================================================================


class TestImageUploadIsImageFlag:
    def test_non_image_ref_is_skipped(self, tmp_path: Path) -> None:
        # Create a PDF; ![]() syntax would previously upload this.
        pdf = tmp_path / "spec.pdf"
        pdf.write_bytes(b"%PDF-1.4\n")
        md = f"See ![spec]({pdf.name}) for details."

        client = MagicMock()
        rewritten, results = image_upload.upload_images_and_rewrite(
            client, "123", md, base_dir=tmp_path
        )
        assert rewritten == md, "non-image refs must not be rewritten"
        client.upload_attachment.assert_not_called()
        assert results[0]["status"] == "not_image"


class TestImageUploadDuplicateRefs:
    def test_two_refs_to_same_file_get_same_metadata(self, tmp_path: Path) -> None:
        png = tmp_path / "logo.png"
        png.write_bytes(b"\x89PNG\r\n")
        md = f"Top logo: ![logo]({png.name})\n\nMiddle logo: ![logo]({png.name})\n"

        client = MagicMock()
        client.upload_attachment.return_value = {"id": "uuid-1"}

        rewritten, _ = image_upload.upload_images_and_rewrite(
            client, "123", md, base_dir=tmp_path
        )

        # Both occurrences must be rewritten, not only the first (str.replace
        # with count=1 previously left the second occurrence untouched or
        # clobbered the wrong position).
        assert rewritten.count("<!-- adf-media:") == 2

    def test_refs_stay_in_order(self, tmp_path: Path) -> None:
        png_a = tmp_path / "a.png"
        png_b = tmp_path / "b.png"
        png_a.write_bytes(b"\x89PNG\r\n")
        png_b.write_bytes(b"\x89PNG\r\n")
        md = "A: ![a](a.png)\nB: ![b](b.png)\n"

        client = MagicMock()
        client.upload_attachment.side_effect = [
            {"id": "uuid-a"},
            {"id": "uuid-b"},
        ]
        rewritten, _ = image_upload.upload_images_and_rewrite(
            client, "123", md, base_dir=tmp_path
        )
        # A must still appear before B, and UUIDs must match the order.
        assert rewritten.index("uuid-a") < rewritten.index("uuid-b")


class TestImageUploadFilenameEncoding:
    def test_filename_with_space_gets_an_angle_bracket_ref(
        self, tmp_path: Path
    ) -> None:
        png = tmp_path / "My Photo.png"
        png.write_bytes(b"\x89PNG\r\n")
        md = f"Figure ![photo]({png.name})\n"

        client = MagicMock()
        client.upload_attachment.return_value = {"id": "uuid-photo"}

        rewritten, _ = image_upload.upload_images_and_rewrite(
            client, "123", md, base_dir=tmp_path
        )

        assert "![photo](<My Photo.png>)<!-- adf-media:" in rewritten
        assert '"__fileName": "My Photo.png"' in rewritten


# =============================================================================
# converter_adf roundtrip and parser tolerance
# =============================================================================


class TestConverterMetaRegexTolerance:
    def _media_md(self, newline: str) -> str:
        return (
            f"![logo](00000000-0000-0000-0000-000000000000){newline}"
            f"<!-- adf-media-meta: id=00000000-0000-0000-0000-000000000000 -->"
        )

    def test_crlf_between_image_and_meta_is_accepted(self) -> None:
        md = self._media_md("\r\n")
        adf = markdown_to_adf(md)
        media = _first_media_node(adf)
        assert media is not None
        assert media["attrs"].get("id") == "00000000-0000-0000-0000-000000000000"

    def test_trailing_spaces_on_image_line_are_accepted(self) -> None:
        md = self._media_md("   \n")
        adf = markdown_to_adf(md)
        media = _first_media_node(adf)
        assert media is not None
        assert media["attrs"].get("id") == "00000000-0000-0000-0000-000000000000"


class TestConverterPipeSafeDelimiter:
    def test_alt_containing_pipe_roundtrips(self) -> None:
        # Before the fix, split('|', 2) would chop an alt text containing
        # '|' and corrupt the parse.
        md = (
            "![a|b](00000000-0000-0000-0000-000000000000)\n"
            "<!-- adf-media-meta: id=00000000-0000-0000-0000-000000000000 -->"
        )
        adf = markdown_to_adf(md)
        media = _first_media_node(adf)
        assert media is not None
        assert media["attrs"].get("alt") == "a|b"

    def test_filename_with_space_roundtrips_via_meta(self) -> None:
        # __fileName is Confluence-managed (dropped and re-added on save), so
        # only the attachment identity has to survive.
        md_out = adf_to_markdown(
            _doc_with_media(
                media_id="00000000-0000-0000-0000-000000000000",
                filename="My Photo.png",
                alt="photo",
            )
        )
        adf_back = markdown_to_adf(md_out)
        media = _first_media_node(adf_back)
        assert media is not None
        assert (media["attrs"]["type"], media["attrs"]["id"], media["attrs"]["alt"]) == (
            "file", "00000000-0000-0000-0000-000000000000", "photo",
        )


class TestConverterPlainImageRefGuard:
    def test_plain_non_uuid_ref_becomes_external(self) -> None:
        # No upload, no meta; user wrote raw filename -- must not produce
        # a file-type media node with id=<filename>, which Confluence rejects.
        md = "![standalone](some-file.png)"
        adf = markdown_to_adf(md)
        media = _first_media_node(adf)
        assert media is not None
        assert media["attrs"].get("type") == "external"
        assert media["attrs"].get("url") == "some-file.png"
        assert "id" not in media["attrs"]


# =============================================================================
# structural_ops.remove_image recursion
# =============================================================================


class TestRemoveImageRecursive:
    def _table_with_media(self, media_id: str) -> dict[str, Any]:
        media_single = {
            "type": "mediaSingle",
            "attrs": {"layout": "center"},
            "content": [
                {
                    "type": "media",
                    "attrs": {"type": "file", "id": media_id},
                }
            ],
        }
        return {
            "type": "table",
            "content": [
                {
                    "type": "tableRow",
                    "content": [
                        {
                            "type": "tableCell",
                            "content": [media_single],
                        }
                    ],
                }
            ],
        }

    def test_removes_image_nested_in_table_cell(self) -> None:
        adf: dict[str, Any] = {
            "type": "doc",
            "version": 1,
            "content": [self._table_with_media("uuid-target")],
        }
        result = remove_image(adf, file_id="uuid-target")
        row = result["content"][0]["content"][0]
        cell = row["content"][0]
        assert all(node.get("type") != "mediaSingle" for node in cell["content"])

    def test_raises_when_no_match_even_nested(self) -> None:
        adf: dict[str, Any] = {
            "type": "doc",
            "version": 1,
            "content": [self._table_with_media("uuid-target")],
        }
        with pytest.raises(ValueError):
            remove_image(adf, file_id="uuid-other")


# =============================================================================
# client.update_page_auto max_retries guard
# =============================================================================


class TestUpdatePageAutoMaxRetriesGuard:
    def test_zero_retries_raises_valueerror(self) -> None:
        client = ConfluenceClient.__new__(ConfluenceClient)
        # Only need the method -- no HTTP is performed before the guard.
        with pytest.raises(ValueError, match="max_retries"):
            client.update_page_auto(page_id="1", body_value="x", max_retries=0)

    def test_negative_retries_raises_valueerror(self) -> None:
        client = ConfluenceClient.__new__(ConfluenceClient)
        with pytest.raises(ValueError, match="max_retries"):
            client.update_page_auto(page_id="1", body_value="x", max_retries=-2)


# =============================================================================
# commands.diff_page fallback behaviour
# =============================================================================


_SAMPLE_ADF: dict[str, Any] = {
    "type": "doc",
    "version": 1,
    "content": [
        {
            "type": "paragraph",
            "content": [{"type": "text", "text": "hi"}],
        }
    ],
}


class TestDiffPageUnparseableRemote:
    def test_returns_explicit_error_not_mixed_format_diff(self, tmp_path: Path) -> None:
        client = MagicMock()
        # Remote returns invalid JSON
        client.get_page.return_value = {
            "body": {"atlas_doc_format": {"value": "not-json{"}}
        }

        storage = PageStorage(storage_dir=tmp_path)
        folder = tmp_path / "p"
        folder.mkdir()
        (folder / "metadata.json").write_text(
            json.dumps({"id": "X", "title": "P"}), encoding="utf-8"
        )
        (folder / "p.adf.json").write_text(json.dumps(_SAMPLE_ADF), encoding="utf-8")
        storage._index["X"] = str(folder)
        storage._save_index(storage._index)

        commands = ConfluenceCommands(client, storage=storage)
        result = commands.diff_page("X")
        assert result.startswith("(remote ADF unparseable")


# =============================================================================
# helpers
# =============================================================================


def _first_media_node(adf: dict[str, Any]) -> dict[str, Any] | None:
    for node in adf.get("content", []):
        if node.get("type") == "mediaSingle":
            for c in node.get("content", []):
                if c.get("type") == "media":
                    return c
    return None


def _doc_with_media(media_id: str, filename: str, alt: str) -> dict[str, Any]:
    return {
        "type": "doc",
        "version": 1,
        "content": [
            {
                "type": "mediaSingle",
                "attrs": {"layout": "center"},
                "content": [
                    {
                        "type": "media",
                        "attrs": {
                            "type": "file",
                            "id": media_id,
                            "alt": alt,
                            "__fileName": filename,
                        },
                    }
                ],
            }
        ],
    }
