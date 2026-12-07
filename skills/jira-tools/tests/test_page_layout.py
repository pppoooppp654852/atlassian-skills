"""Tests for page_layout.py and image_upload.py"""

from pathlib import Path
from typing import Any

from atlassian_tools.confluence_client.image_upload import find_local_images
from atlassian_tools.confluence_client.page_layout import (
    apply_table_layout,
    build_page_layout_props,
    extract_layout_from_frontmatter,
    parse_frontmatter,
)


def make_doc(content: list[dict[str, Any]]) -> dict[str, Any]:
    return {"type": "doc", "version": 1, "content": content}


def make_table(cols: int = 2) -> dict[str, Any]:
    header = {
        "type": "tableRow",
        "content": [
            {
                "type": "tableHeader",
                "content": [
                    {
                        "type": "paragraph",
                        "content": [{"type": "text", "text": f"H{i}"}],
                    }
                ],
            }
            for i in range(cols)
        ],
    }
    row = {
        "type": "tableRow",
        "content": [
            {
                "type": "tableCell",
                "content": [
                    {
                        "type": "paragraph",
                        "content": [{"type": "text", "text": f"C{i}"}],
                    }
                ],
            }
            for i in range(cols)
        ],
    }
    return {"type": "table", "content": [header, row]}


class TestParseFrontmatter:
    def test_with_frontmatter(self) -> None:
        md = "---\ntitle: Test\n---\n# Content"
        fm, body = parse_frontmatter(md)
        assert fm["title"] == "Test"
        assert body.strip() == "# Content"

    def test_without_frontmatter(self) -> None:
        md = "# Just content"
        fm, body = parse_frontmatter(md)
        assert fm == {}
        assert body == md

    def test_confluence_frontmatter(self) -> None:
        md = '---\nconfluence:\n  id: "123"\n  width: full\n---\nBody'
        fm, body = parse_frontmatter(md)
        assert fm["confluence"]["id"] == "123"


class TestBuildPageLayoutProps:
    def test_full_width(self) -> None:
        props = build_page_layout_props("full")
        assert props is not None
        assert props["value"]["contentWidth"] == "full-width"

    def test_narrow(self) -> None:
        props = build_page_layout_props("narrow")
        assert props["value"]["contentWidth"] == "fixed"

    def test_default_returns_none(self) -> None:
        assert build_page_layout_props("default") is None


class TestApplyTableLayout:
    def test_full_width(self) -> None:
        doc = make_doc([make_table()])
        result = apply_table_layout(doc, "full-width")
        assert result["content"][0]["attrs"]["layout"] == "full-width"

    def test_colwidths_applied(self) -> None:
        doc = make_doc([make_table(3)])
        result = apply_table_layout(doc, "full-width", colwidths=[30, 30, 40])
        assert result["content"][0]["attrs"]["colwidths"] == [30, 30, 40]

    def test_colwidths_mismatch_ignored(self) -> None:
        doc = make_doc([make_table(2)])
        result = apply_table_layout(doc, "full-width", colwidths=[10, 20, 30])
        assert "colwidths" not in result["content"][0].get("attrs", {})


class TestExtractLayoutFromFrontmatter:
    def test_full_config(self) -> None:
        fm = {
            "confluence": {
                "id": "123",
                "width": "narrow",
                "table": {"layout": "default", "colwidths": [50, 50]},
            }
        }
        result = extract_layout_from_frontmatter(fm)
        assert result["page_id"] == "123"
        assert result["width"] == "narrow"
        assert result["table_layout"] == "default"
        assert result["colwidths"] == [50, 50]

    def test_defaults(self) -> None:
        result = extract_layout_from_frontmatter({})
        assert result["width"] == "full"
        assert result["table_layout"] == "full-width"
        assert result["colwidths"] is None

    def test_partial(self) -> None:
        fm = {"confluence": {"width": "full"}}
        result = extract_layout_from_frontmatter(fm)
        assert result["width"] == "full"
        assert result["table_layout"] == "full-width"


class TestFindLocalImages:
    def test_finds_local_images(self) -> None:
        md = "![screenshot](./images/shot.png)\n![diagram](./dia.svg)"
        images = find_local_images(md)
        assert len(images) == 2
        assert images[0]["alt"] == "screenshot"
        assert images[0]["path"] == "./images/shot.png"

    def test_skips_urls(self) -> None:
        md = "![remote](https://example.com/img.png)"
        images = find_local_images(md)
        assert len(images) == 0

    def test_skips_data_urls(self) -> None:
        md = "![data](data:image/png;base64,abc)"
        images = find_local_images(md)
        assert len(images) == 0

    def test_resolves_path(self, tmp_path: Path) -> None:
        img = tmp_path / "test.png"
        img.write_bytes(b"PNG")
        md = "![test](test.png)"
        images = find_local_images(md, base_dir=tmp_path)
        assert images[0]["exists"] is True
        assert images[0]["is_image"] is True

    def test_nonexistent_file(self) -> None:
        md = "![missing](./nonexistent.png)"
        images = find_local_images(md)
        assert images[0]["exists"] is False
