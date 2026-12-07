from typing import Any

from atlassian_tools.confluence_client.image_upload import find_local_images
from atlassian_tools.confluence_client.page_layout import (
    apply_table_layout,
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


class TestApplyTableLayout:
    def test_colwidths_applied(self) -> None:
        doc = make_doc([make_table(3)])
        result = apply_table_layout(doc, "full-width", colwidths=[30, 30, 40])
        assert result["content"][0]["attrs"]["colwidths"] == [30, 30, 40]

    def test_colwidths_mismatch_ignored(self) -> None:
        doc = make_doc([make_table(2)])
        result = apply_table_layout(doc, "full-width", colwidths=[10, 20, 30])
        assert "colwidths" not in result["content"][0].get("attrs", {})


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

    def test_nonexistent_file(self) -> None:
        md = "![missing](./nonexistent.png)"
        images = find_local_images(md)
        assert images[0]["exists"] is False
