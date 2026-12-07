"""SVG images as local files the agent can read and edit.

``retrieve`` saves every SVG image a page shows under ``attachments/`` next to
its Markdown and points the image reference there::

    ![Flow](attachments/flow.svg)<!-- adf-media: {...} -->

The marker still decides what the page shows, so the converter stays lossless;
the visible path only says where the file is. ``update`` uploads an SVG that
was edited since the retrieve as a new version of the same attachment.
Confluence shows the latest version of an attachment by its name, so the
marker needs only its size cleared, which Confluence then reads from the file.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Any

from .converter_adf import _dest, _json

logger = logging.getLogger(__name__)

SVG_DIR = "attachments"

_MARKER_RE = re.compile(
    r"!\[(?:[^\]\\]|\\.)*\]\((?P<ref><(?:[^>\\]|\\.)*>|[^)\n]+?)\)"
    r"<!--\s*adf-media:\s*(?P<meta>\{.*?\})\s*-->"
)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _undest(ref: str) -> str:
    """The path a link destination written by ``_dest`` names."""
    ref = ref.strip()
    if ref.startswith("<"):
        ref = ref[1:-1]
    return re.sub(r"\\(.)", r"\1", ref)


def _media_attrs(meta: dict[str, Any]) -> dict[str, Any]:
    content = meta.get("content") or [{}]
    return content[0].get("attrs") or {}


def _is_svg(att: dict[str, Any]) -> bool:
    media_type = (att.get("extensions") or {}).get("mediaType", "")
    return media_type == "image/svg+xml" or att.get("title", "").lower().endswith(".svg")


def shown_file_ids(adf: dict[str, Any]) -> set[str]:
    """Media ids of the attachments the page shows as images."""
    ids: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "mediaSingle":
                for child in node.get("content") or []:
                    attrs = child.get("attrs") or {}
                    if child.get("type") == "media" and attrs.get("type") == "file" and attrs.get("id"):
                        ids.add(attrs["id"])
            for child in node.get("content") or []:
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)

    walk(adf)
    return ids


def fetch(client: Any, page_id: str, adf: dict[str, Any]) -> dict[str, tuple[str, bytes]]:
    """Download the SVG images the page shows: ``{file_id: (title, bytes)}``."""
    ids = shown_file_ids(adf)
    if not ids:
        return {}
    out: dict[str, tuple[str, bytes]] = {}
    for att in client.list_attachments(page_id):
        file_id = (att.get("extensions") or {}).get("fileId")
        if file_id in ids and _is_svg(att):
            out[file_id] = (att["title"], client.download_attachment(page_id, att["id"]))
    return out


def localize(markdown: str, refs: dict[str, str]) -> str:
    """Point ``![alt](attachment)`` of each media id in *refs* at its file."""
    if not refs:
        return markdown

    def sub(m: re.Match[str]) -> str:
        if _undest(m.group("ref")) != "attachment":
            return m.group(0)
        try:
            file_id = _media_attrs(json.loads(m.group("meta"))).get("id")
        except ValueError:
            return m.group(0)
        if file_id not in refs:
            return m.group(0)
        start, end = m.span("ref")
        whole = m.group(0)
        return whole[: start - m.start()] + _dest(refs[file_id]) + whole[end - m.start():]

    return _MARKER_RE.sub(sub, markdown)


def find_edited(markdown: str, base_dir: Path, recorded: dict[str, dict[str, str]]) -> list[dict[str, Any]]:
    """SVG files retrieve wrote that differ from what it wrote.

    Only references whose path is the one retrieve recorded for that media id
    count; anything else is left to the marker, as for other images.
    """
    edited: dict[str, dict[str, Any]] = {}
    for m in _MARKER_RE.finditer(markdown):
        ref = _undest(m.group("ref"))
        try:
            file_id = _media_attrs(json.loads(m.group("meta"))).get("id")
        except ValueError:
            continue
        rec = recorded.get(file_id or "")
        if not rec or Path(ref).as_posix() != rec.get("path") or file_id in edited:
            continue
        path = base_dir / ref
        if not path.is_file():
            continue
        data = path.read_bytes()
        if sha256(data) != rec.get("sha256"):
            edited[file_id] = {"path": ref, "resolved_path": str(path), "file_id": file_id, "data": data}
    return list(edited.values())


def upload_edited(client: Any, page_id: str, edited: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Upload each edited SVG as a new version of its attachment.

    Each result has ``status``: ``uploaded`` (with ``new_id`` and the old and
    new text), ``unchanged`` (same bytes as the attachment), ``conflict`` (the
    attachment was replaced or removed since the retrieve: nothing of the
    batch is uploaded) or ``failed``.
    """
    current = {(a.get("extensions") or {}).get("fileId"): a for a in client.list_attachments(page_id)}
    conflicts = [e for e in edited if e["file_id"] not in current]
    if conflicts:
        return [
            {**e, "status": "conflict", "error": "changed on Confluence after your retrieve"}
            for e in conflicts
        ]
    results = []
    for e in edited:
        att = current[e["file_id"]]
        old = client.download_attachment(page_id, att["id"])
        if old == e["data"]:
            results.append({**e, "status": "unchanged"})
            continue
        try:
            up = client.upload_attachment(page_id, e["resolved_path"], filename=att["title"])
        except Exception as exc:  # noqa: BLE001 - reported to the caller, which aborts
            results.append({**e, "status": "failed", "error": str(exc)})
            continue
        results.append({**e, "status": "uploaded", "new_id": up.get("fileId", ""), "old_data": old})
    return results


def apply_uploads(markdown: str, uploads: list[dict[str, Any]]) -> str:
    """Point the markers of uploaded SVGs at the new version and clear their
    size, so Confluence reads it from the new file. A display width equal to
    the old natural width (shown at natural size) is cleared too; a custom
    width stays."""
    ids = {}
    for u in uploads:
        if u.get("status") == "uploaded" and u.get("new_id"):
            ids[u["file_id"]] = u["new_id"]
            ids[u["new_id"]] = u["new_id"]
    if not ids:
        return markdown

    def sub(m: re.Match[str]) -> str:
        try:
            meta = json.loads(m.group("meta"))
        except ValueError:
            return m.group(0)
        media = _media_attrs(meta)
        if media.get("id") not in ids:
            return m.group(0)
        media["id"] = ids[media["id"]]
        old_width = media.pop("width", None)
        media.pop("height", None)
        attrs = meta.get("attrs") or {}
        if attrs.get("widthType", "pixel") == "pixel" and attrs.get("width") == old_width:
            attrs.pop("width", None)
            attrs.pop("widthType", None)
        start = m.start("meta") - m.start()
        end = m.end("meta") - m.start()
        whole = m.group(0)
        return whole[:start] + _json(meta) + whole[end:]

    return _MARKER_RE.sub(sub, markdown)


def diff_lines(uploads: list[dict[str, Any]]) -> list[str]:
    """``path:`` and the unified diff of each uploaded SVG."""
    lines: list[str] = []
    for u in uploads:
        if u.get("status") != "uploaded":
            continue
        old = u["old_data"].decode("utf-8", "replace").splitlines()
        new = u["data"].decode("utf-8", "replace").splitlines()
        lines.append(f"{u['path']}:")
        lines += [
            ln
            for ln in difflib.unified_diff(old, new, lineterm="", n=0)
            if not ln.startswith(("---", "+++", "@@"))
        ]
    return lines
