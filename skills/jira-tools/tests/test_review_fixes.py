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


class TestImageUploadIsImageFlag:
    def test_non_image_ref_is_skipped(self, tmp_path: Path) -> None:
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
        md = (
            "![a|b](00000000-0000-0000-0000-000000000000)\n"
            "<!-- adf-media-meta: id=00000000-0000-0000-0000-000000000000 -->"
        )
        adf = markdown_to_adf(md)
        media = _first_media_node(adf)
        assert media is not None
        assert media["attrs"].get("alt") == "a|b"

    def test_filename_with_space_roundtrips_via_meta(self) -> None:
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
        md = "![standalone](some-file.png)"
        adf = markdown_to_adf(md)
        media = _first_media_node(adf)
        assert media is not None
        assert media["attrs"].get("type") == "external"
        assert media["attrs"].get("url") == "some-file.png"
        assert "id" not in media["attrs"]


class TestUpdatePageAutoMaxRetriesGuard:
    def test_zero_retries_raises_valueerror(self) -> None:
        client = ConfluenceClient.__new__(ConfluenceClient)
        with pytest.raises(ValueError, match="max_retries"):
            client.update_page_auto(page_id="1", body_value="x", max_retries=0)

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
        storage._index["X"] = {"path": str(folder), "children": []}
        storage._save_index(storage._index)

        commands = ConfluenceCommands(client, storage=storage)
        result = commands.diff_page("X")
        assert result.startswith("(remote ADF unparseable")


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
