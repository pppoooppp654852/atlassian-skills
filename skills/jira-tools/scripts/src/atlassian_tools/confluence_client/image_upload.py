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

_REF_RE = re.compile(
    r"!\[(?P<alt>(?:[^\]\\]|\\.)*)\]\((?P<ref><(?:[^>\\]|\\.)*>|[^)\n]+?)\)"
    r"(?P<marker><!--\s*adf-media(?:-meta)?:)?"
)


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
        media = {
            "type": "mediaSingle",
            "attrs": {"layout": "center"},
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
