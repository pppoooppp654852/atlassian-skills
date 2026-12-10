from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Literal

logger = logging.getLogger(__name__)

IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".bmp"})
ImageUploadStatus = Literal["uploaded", "not_found", "not_image", "failed"]
BLOCKING_STATUSES: frozenset[ImageUploadStatus] = frozenset({"not_found", "failed", "not_image"})
FIXED_LINE_LENGTH = 760
WIDE_LINE_LENGTH = 1800
_SVG_TAG_RE = re.compile(rb"<svg\b[^>]*>", re.I)
_ATTR_RE = re.compile(rb"""([\w:.-]+)\s*=\s*["']([^"']*)["']""")


def line_length(appearance: str | None) -> int:
    return WIDE_LINE_LENGTH if appearance in ("full-width", "max") else FIXED_LINE_LENGTH


def fit_width(attrs: dict[str, Any], width: int, max_width: int, *, breakout: bool) -> None:
    """Show an image `width` px wide in a page whose column is `max_width`.

    A wider image shrinks to the column, except a `breakout` one (an SVG drawn
    wide on purpose): it leaves the column, centered, up to the widest page.
    """
    if breakout and width > max_width:
        attrs.update(layout="full-width", width=min(width, WIDE_LINE_LENGTH), widthType="pixel")
        return
    if attrs.get("layout") in ("wide", "full-width"):
        attrs["layout"] = "center"
    attrs.update(width=min(width, max_width), widthType="pixel")


def natural_width(data: bytes) -> int | None:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        width = int.from_bytes(data[16:20], "big")
    elif data[:6] in (b"GIF87a", b"GIF89a"):
        width = int.from_bytes(data[6:8], "little")
    elif data[:2] == b"BM":
        width = int.from_bytes(data[18:22], "little")
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        width = _webp_width(data)
    elif data[:2] == b"\xff\xd8":
        width = _jpeg_width(data)
    else:
        width = _svg_width(data)
    return width or None


def _webp_width(data: bytes) -> int:
    kind = data[12:16]
    if kind == b"VP8X":
        return int.from_bytes(data[24:27], "little") + 1
    if kind == b"VP8L":
        return (int.from_bytes(data[21:25], "little") & 0x3FFF) + 1
    if kind == b"VP8 ":
        return int.from_bytes(data[26:28], "little") & 0x3FFF
    return 0


def _jpeg_width(data: bytes) -> int:
    i = 2
    while i + 9 <= len(data) and data[i] == 0xFF:
        marker = data[i + 1]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            return int.from_bytes(data[i + 7 : i + 9], "big")
        i += 2 + int.from_bytes(data[i + 2 : i + 4], "big")
    return 0


def _svg_width(data: bytes) -> int:
    tag = _SVG_TAG_RE.search(data)
    if not tag:
        return 0
    attrs = dict(_ATTR_RE.findall(tag.group(0)))
    width = re.fullmatch(rb"\s*(\d+(?:\.\d+)?)\s*(?:px)?\s*", attrs.get(b"width", b""))
    if width:
        return round(float(width.group(1)))
    box = attrs.get(b"viewBox", b"").replace(b",", b" ").split()
    try:
        return round(float(box[2])) if len(box) == 4 else 0
    except ValueError:
        return 0

_REF_RE = re.compile(
    r"!\[(?P<alt>(?:[^\]\\]|\\.)*)\]\((?P<ref><(?:[^>\\]|\\.)*>|[^)\n]+?)\)"
    r"(?P<marker><!--\s*adf-media(?:-meta)?:)?"
)


def colon_alts(adf: Any) -> list[str]:
    """Alt texts Confluence Cloud drops on save: it keeps no alt that holds a colon."""
    alts: list[str] = []
    if isinstance(adf, dict):
        alt = (adf.get("attrs") or {}).get("alt") if adf.get("type") == "media" else None
        if isinstance(alt, str) and (":" in alt or "\uff1a" in alt):
            alts.append(alt)
        for child in adf.get("content") or []:
            alts += colon_alts(child)
    return alts


def find_local_images(markdown: str, base_dir: Path | None = None) -> list[dict[str, Any]]:
    images = []
    for m in _REF_RE.finditer(markdown):
        ref = m.group("ref").strip()
        if ref.startswith("<"):
            ref = re.sub(r"\\(.)", r"\1", ref[1:-1])
        if m.group("marker") or re.match(r"[A-Za-z][A-Za-z0-9+.\-]*:", ref):
            continue
        path = Path(ref)
        if base_dir and not path.is_absolute():
            path = base_dir / path
        images.append(
            {
                "alt": m.group("alt"),
                "path": ref,
                "resolved_path": str(path),
                "exists": path.is_file(),
                "is_image": path.suffix.lower() in IMAGE_EXTENSIONS,
                "match_start": m.start(),
                "match_end": m.end(),
            }
        )
    return images


def upload_images_and_rewrite(
    client: Any,
    page_id: str,
    markdown: str,
    base_dir: Path | None = None,
    max_width: int = FIXED_LINE_LENGTH,
) -> tuple[str, list[dict[str, Any]]]:
    images = find_local_images(markdown, base_dir)
    results: list[dict[str, Any]] = []
    replacements: list[tuple[int, int, str]] = []
    for img in images:
        if not img["exists"]:
            results.append({**img, "status": "not_found", "error": "file not found"})
            continue
        if not img["is_image"]:
            results.append({**img, "status": "not_image", "error": "not an image; use `attach` for other files"})
            continue
        filename = Path(img["resolved_path"]).name
        try:
            uploaded = client.upload_attachment(page_id, img["resolved_path"])
        except Exception as e:
            logger.error(f"Failed to upload {filename}: {e}")
            results.append({**img, "status": "failed", "error": str(e)})
            continue
        file_id = uploaded.get("fileId") or uploaded.get("id", "")
        collection = uploaded.get("collection") or f"contentId-{page_id}"
        attrs: dict[str, Any] = {"layout": "center"}
        width = natural_width(Path(img["resolved_path"]).read_bytes())
        if width:
            fit_width(attrs, width, max_width, breakout=filename.lower().endswith(".svg"))
        media = {
            "type": "mediaSingle",
            "attrs": attrs,
            "content": [
                {
                    "type": "media",
                    "attrs": {"type": "file", "id": file_id, "collection": collection, "__fileName": filename},
                }
            ],
        }
        marker = json.dumps(media, ensure_ascii=False).replace("--", "-\\u002d").replace("|", "\\u007c")
        ref = filename if re.fullmatch(r"[^\s<>()\\]+", filename) else f"<{filename}>"
        replacements.append((img["match_start"], img["match_end"], f"![{img['alt']}]({ref})<!-- adf-media: {marker} -->"))
        results.append({**img, "status": "uploaded", "file_id": file_id})
        logger.info(f"Uploaded image: {img['path']} -> {file_id}")

    for start, end, new in sorted(replacements, reverse=True):
        markdown = markdown[:start] + new + markdown[end:]
    return markdown, results
