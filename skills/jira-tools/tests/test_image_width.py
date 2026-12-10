from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
import responses
from atlassian_tools.confluence_client.client import ConfluenceClient
from atlassian_tools.confluence_client.converter_adf import markdown_to_adf
from atlassian_tools.confluence_client.image_upload import (
    colon_alts,
    line_length,
    natural_width,
    upload_images_and_rewrite,
)

APPEARANCE = "https://example.atlassian.net/wiki/rest/api/content/123/property/content-appearance-published"


def _png(width: int) -> bytes:
    return b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + width.to_bytes(4, "big") + (90).to_bytes(4, "big") + b"\x08\x02\x00\x00\x00"


def _jpeg(width: int) -> bytes:
    app0 = b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    dht = b"\xff\xc4\x00\x06\x00\x01\x02\x03"
    sof = b"\xff\xc0\x00\x11\x08" + (77).to_bytes(2, "big") + width.to_bytes(2, "big") + b"\x03" + b"\x00" * 9
    return b"\xff\xd8" + app0 + dht + sof


def _webp(kind: bytes, body: bytes) -> bytes:
    return b"RIFF\x00\x00\x00\x00WEBP" + kind + b"\x00\x00\x00\x00" + body


@pytest.mark.parametrize(
    ("data", "width"),
    [
        (_png(1080), 1080),
        (b"GIF89a" + (640).to_bytes(2, "little") + (480).to_bytes(2, "little"), 640),
        (b"GIF87a" + (12).to_bytes(2, "little") + (8).to_bytes(2, "little"), 12),
        (b"BM" + b"\x00" * 16 + (800).to_bytes(4, "little") + (-600).to_bytes(4, "little", signed=True), 800),
        (_jpeg(1234), 1234),
        (_webp(b"VP8X", b"\x00" * 4 + (999).to_bytes(3, "little") + (99).to_bytes(3, "little")), 1000),
        (_webp(b"VP8L", b"\x2f" + (499 | (99 << 14)).to_bytes(4, "little")), 500),
        (_webp(b"VP8 ", b"\x00\x00\x00\x9d\x01\x2a" + (321).to_bytes(2, "little") + (45).to_bytes(2, "little")), 321),
        (b'<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="590">', 1080),
        (b'<?xml version="1.0"?>\n<!-- c -->\n<svg width="512.4px" height="10" xmlns="http://www.w3.org/2000/svg">', 512),
        (b'<svg width="100%" viewBox="0 0 640 480" xmlns="http://www.w3.org/2000/svg">', 640),
        (b"<svg viewBox='0,0,320,200' xmlns='http://www.w3.org/2000/svg'>", 320),
    ],
)
def test_natural_width_reads_each_image_format(data: bytes, width: int) -> None:
    assert natural_width(data) == width


@pytest.mark.parametrize(
    "data",
    [b"\x89PNG\r\n", b"not an image", b'<svg xmlns="http://www.w3.org/2000/svg">', b"<svg viewBox='0 0 x 1'>", _webp(b"ALPH", b""),
     b"\xff\xd8\xff\xe0\x00\x10"],
)
def test_unknown_width_is_none(data: bytes) -> None:
    assert natural_width(data) is None


@pytest.mark.parametrize(("appearance", "width"), [("full-width", 1800), ("max", 1800), ("fixed-width", 760), (None, 760)])
def test_line_length_follows_the_page_width(appearance: str | None, width: int) -> None:
    assert line_length(appearance) == width


def _uploaded_attrs(tmp_path: Path, data: bytes, **kwargs: Any) -> dict[str, Any]:
    (tmp_path / "pic.png").write_bytes(data)
    client = MagicMock()
    client.upload_attachment.return_value = {"fileId": "f1"}
    markdown, _ = upload_images_and_rewrite(client, "123", "![pic](pic.png)", base_dir=tmp_path, **kwargs)
    return json.loads(re.search(r"adf-media: (\{.*\}) -->", markdown).group(1))["attrs"]


@pytest.mark.parametrize(
    ("width", "kwargs", "shown"),
    [(1080, {}, 760), (300, {}, 300), (1080, {"max_width": 1800}, 1080), (2400, {"max_width": 1800}, 1800)],
)
def test_uploaded_image_is_centered_and_no_wider_than_the_column(
    tmp_path: Path, width: int, kwargs: dict[str, Any], shown: int
) -> None:
    assert _uploaded_attrs(tmp_path, _png(width), **kwargs) == {"layout": "center", "width": shown, "widthType": "pixel"}


@pytest.mark.parametrize(
    ("width", "kwargs", "attrs"),
    [(1624, {}, {"layout": "full-width", "width": 1624, "widthType": "pixel"}),
     (2400, {}, {"layout": "full-width", "width": 1800, "widthType": "pixel"}),
     (700, {}, {"layout": "center", "width": 700, "widthType": "pixel"}),
     (1624, {"max_width": 1800}, {"layout": "center", "width": 1624, "widthType": "pixel"})],
)
def test_svg_wider_than_the_column_breaks_out_centered(
    tmp_path: Path, width: int, kwargs: dict[str, Any], attrs: dict[str, Any]
) -> None:
    (tmp_path / "flow.svg").write_bytes(f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="800">'.encode())
    client = MagicMock()
    client.upload_attachment.return_value = {"fileId": "f1"}
    markdown, _ = upload_images_and_rewrite(client, "123", "![flow](flow.svg)", base_dir=tmp_path, **kwargs)
    assert json.loads(re.search(r"adf-media: (\{.*\}) -->", markdown).group(1))["attrs"] == attrs


def test_image_of_unknown_width_is_centered_without_a_width(tmp_path: Path) -> None:
    assert _uploaded_attrs(tmp_path, b"\x89PNG\r\n") == {"layout": "center"}


@pytest.fixture
def client() -> ConfluenceClient:
    return ConfluenceClient("example.atlassian.net", "a@example.com", "token")


@responses.activate
@pytest.mark.parametrize(
    ("status", "body", "appearance"),
    [(200, {"value": "full-width"}, "full-width"), (200, {"value": {"contentWidth": "full-width"}}, None), (404, {}, None)],
)
def test_get_page_appearance(client: ConfluenceClient, status: int, body: dict[str, Any], appearance: str | None) -> None:
    responses.add(responses.GET, APPEARANCE, json=body, status=status)
    assert client.get_page_appearance("123") == appearance


@responses.activate
def test_set_page_appearance_writes_the_width_as_the_value(client: ConfluenceClient) -> None:
    responses.add(responses.GET, APPEARANCE, json={"value": "fixed-width", "version": {"number": 3}})
    responses.add(responses.PUT, APPEARANCE, json={})
    client.set_page_appearance("123", "full-width")
    assert json.loads(responses.calls[1].request.body) == {
        "key": "content-appearance-published", "value": "full-width", "version": {"number": 4}}


@responses.activate
def test_set_page_appearance_creates_the_property_when_missing(client: ConfluenceClient) -> None:
    responses.add(responses.GET, APPEARANCE, json={}, status=404)
    responses.add(responses.POST, "https://example.atlassian.net/wiki/rest/api/content/123/property", json={})
    client.set_page_appearance("123", "fixed-width")
    assert json.loads(responses.calls[1].request.body) == {"key": "content-appearance-published", "value": "fixed-width"}


def test_colon_alts_lists_the_alt_texts_confluence_drops() -> None:
    md = "![a: b](x.png)\n\n![a, b](y.png)\n\n![原圖：760](z.png)\n\n![](w.png)\n"
    assert colon_alts(markdown_to_adf(md)) == ["a: b", "原圖：760"]
