"""
Markdown to/from Atlassian Document Format (ADF) converter for Jira.

Thin wrapper around shared ADF modules, adding Jira-specific media handling.
"""

import re
from typing import Any

from ..shared.adf_base import convert_node as _shared_convert_node
from ..shared.adf_base import create_doc
from ..shared.adf_markdown_base import (
    collect_paragraph_lines,
    parse_blockquote,
    parse_code_block,
    parse_heading,
    parse_inline,
    parse_nested_bullet_list,
    parse_nested_ordered_list,
    parse_table,
)

# Re-export for existing consumers
__all__ = ["adf_to_markdown", "markdown_to_adf"]

# =============================================================================
# ADF to Markdown conversion
# =============================================================================


def adf_to_markdown(adf: dict[str, Any], attachments: list[dict] | None = None) -> str:
    """
    Convert ADF document to Markdown.

    Args:
        adf: ADF document dict
        attachments: Optional list of issue attachments to resolve media URLs

    Returns:
        Markdown string
    """
    if not adf or not isinstance(adf, dict):
        return ""

    content = adf.get("content", [])
    if not content:
        return ""

    # Build Jira-specific extra_handlers for media nodes
    extra_handlers = _build_jira_handlers(attachments)

    parts = []
    for node in content:
        md = _shared_convert_node(node, indent_level=0, extra_handlers=extra_handlers)
        if md:
            parts.append(md)

    return "\n\n".join(parts).strip()


def _build_jira_handlers(
    attachments: list[dict] | None,
) -> dict[str, Any]:
    """Build extra_handlers dict for Jira media nodes."""

    def handle_media_single(node: dict, indent_level: int = 0, **kwargs: Any) -> str:
        return _convert_media_single(node, attachments)

    def handle_media_group(node: dict, indent_level: int = 0, **kwargs: Any) -> str:
        return _convert_media_group(node, attachments)

    def handle_media(node: dict, indent_level: int = 0, **kwargs: Any) -> str:
        return _convert_media(node, attachments)

    return {
        "mediaSingle": handle_media_single,
        "mediaGroup": handle_media_group,
        "media": handle_media,
    }


# =============================================================================
# Jira-specific media converters (kept from original)
# =============================================================================


def _convert_media_single(
    node: dict[str, Any], attachments: list[dict] | None = None
) -> str:
    """Convert mediaSingle node (container for media) - preserve for round-trip."""
    attrs = node.get("attrs", {})
    layout = attrs.get("layout", "")

    content = node.get("content", [])
    if not content:
        return ""

    media_node = None
    for child in content:
        if child.get("type") == "media":
            media_node = child
            break

    if not media_node:
        return ""

    media_attrs = media_node.get("attrs", {})
    media_id = media_attrs.get("id", "")
    media_type = media_attrs.get("type", "file")
    alt = media_attrs.get("alt", "")
    width = media_attrs.get("width", "")
    height = media_attrs.get("height", "")
    collection = media_attrs.get("collection", "")
    url = media_attrs.get("url", "")

    attachment_url = ""
    if attachments and alt:
        for att in attachments:
            if att.get("filename") == alt:
                attachment_url = att.get("content", "")
                break

    parts = [f"id: {media_id}"]
    parts.append(f"type: {media_type}")
    if alt:
        parts.append(f"alt: {alt}")
    if width:
        parts.append(f"width: {width}")
    if height:
        parts.append(f"height: {height}")
    if layout:
        parts.append(f"layout: {layout}")
    if collection:
        parts.append(f"collection: {collection}")
    if url:
        parts.append(f"url: {url}")
    if attachment_url:
        parts.append(f"attachment_url: {attachment_url}")

    param_str = "\n".join(parts)
    return f"<!-- jira-media\n{param_str}\n-->"


def _resolve_attachment_url(
    media_id: str, attachments: list[dict] | None = None
) -> str:
    """Resolve attachment URL by matching media ID in filename."""
    if not attachments or not media_id:
        return ""

    for att in attachments:
        filename = att.get("filename", "")
        if media_id in filename:
            return att.get("content", "")

    return ""


def _convert_media_group(
    node: dict[str, Any], attachments: list[dict] | None = None
) -> str:
    """Convert mediaGroup node (contains multiple media items)."""
    content = node.get("content", [])
    if not content:
        return ""

    parts = []
    for media_node in content:
        if media_node.get("type") == "media":
            parts.append(_convert_media(media_node, attachments))

    return "\n\n".join(parts)


def _convert_media(node: dict[str, Any], attachments: list[dict] | None = None) -> str:
    """Convert standalone media node - preserve for round-trip."""
    attrs = node.get("attrs", {})
    media_id = attrs.get("id", "")
    media_type = attrs.get("type", "file")
    alt = attrs.get("alt", "")
    width = attrs.get("width", "")
    height = attrs.get("height", "")
    collection = attrs.get("collection", "")

    attachment_url = _resolve_attachment_url(media_id, attachments)

    parts = [f"id: {media_id}"]
    parts.append(f"type: {media_type}")
    if alt:
        parts.append(f"alt: {alt}")
    if width:
        parts.append(f"width: {width}")
    if height:
        parts.append(f"height: {height}")
    if collection:
        parts.append(f"collection: {collection}")
    if attachment_url:
        parts.append(f"attachment_url: {attachment_url}")

    param_str = "\n".join(parts)
    return f"<!-- jira-media\n{param_str}\n-->"


# =============================================================================
# Markdown to ADF conversion
# =============================================================================


def markdown_to_adf(markdown: str) -> dict[str, Any]:
    """
    Convert Markdown to ADF format.

    Args:
        markdown: Markdown text

    Returns:
        ADF document dict
    """
    if not markdown or not markdown.strip():
        return create_doc([])

    # Jira-specific: restore preserved media comments
    markdown = _restore_media_comments(markdown)

    lines = markdown.split("\n")
    content: list[dict[str, Any]] = []
    i = 0

    while i < len(lines):
        line = lines[i]

        # Code block
        if line.startswith("```"):
            block, consumed = parse_code_block(lines, i)
            if block:
                content.append(block)
            i += consumed
            continue

        # Heading
        if line.startswith("#"):
            heading = parse_heading(line)
            if heading:
                content.append(heading)
                i += 1
                continue

        # Horizontal rule
        if re.match(r"^([-*_])\1{2,}\s*$", line):
            content.append({"type": "rule"})
            i += 1
            continue

        # Blockquote
        if line.startswith(">"):
            blockquote, consumed = parse_blockquote(lines, i)
            if blockquote:
                content.append(blockquote)
            i += consumed
            continue

        # Table
        if re.match(r"^\|", line):
            next_line = lines[i + 1] if i + 1 < len(lines) else ""
            if re.match(r"^[\|\s\-:]+$", next_line):
                table_node, consumed = parse_table(lines, i)
                if table_node:
                    content.append(table_node)
                i += consumed
                continue

        # Bullet list
        if re.match(r"^[-*+]\s", line):
            list_node, consumed = parse_nested_bullet_list(lines, i, indent=0)
            if list_node:
                content.append(list_node)
            i += consumed
            continue

        # Numbered list
        if re.match(r"^\d+\.\s", line):
            list_node, consumed = parse_nested_ordered_list(lines, i, indent=0)
            if list_node:
                content.append(list_node)
            i += consumed
            continue

        # Jira media placeholder (external URL)
        if line.startswith("__JIRA_MEDIA_EXTERNAL__"):
            media_node = _parse_media_placeholder(line)
            if media_node:
                content.append(media_node)
            i += 1
            continue

        # Empty line
        if not line.strip():
            i += 1
            continue

        # Regular paragraph
        para_lines, consumed = collect_paragraph_lines(lines, i)
        if para_lines:
            text = " ".join(para_lines)
            content.append({"type": "paragraph", "content": parse_inline(text)})
        i += consumed

    return create_doc(content)


# =============================================================================
# Jira-specific media round-trip helpers (kept from original)
# =============================================================================


def _parse_media_placeholder(line: str) -> dict[str, Any] | None:
    """Parse media placeholder: __JIRA_MEDIA_EXTERNAL__|url=...|layout=...|__END__"""
    if not line.startswith("__JIRA_MEDIA_EXTERNAL__"):
        return None

    params: dict[str, str] = {}
    parts = line.split("|")
    for part in parts:
        if "=" in part:
            key, value = part.split("=", 1)
            params[key] = value

    url = params.get("url", "")
    layout = params.get("layout", "align-start")

    if not url:
        return None

    return {
        "type": "mediaSingle",
        "attrs": {"layout": layout},
        "content": [{"type": "media", "attrs": {"type": "external", "url": url}}],
    }


def _restore_media_comments(markdown: str) -> str:
    """Convert preserved media comments back to ADF-compatible placeholders."""
    pattern = r"<!-- jira-media\n(.*?)\n-->"

    def replace_media(match: re.Match[str]) -> str:
        body = match.group(1)
        params: dict[str, str] = {}
        for line in body.strip().split("\n"):
            line = line.strip()
            if line and ": " in line:
                key, value = line.split(": ", 1)
                params[key.strip()] = value.strip()

        attachment_url = params.get("attachment_url", "")
        url = params.get("url", "")
        layout = params.get("layout", "align-start")
        media_url = attachment_url or url

        if media_url:
            return f"__JIRA_MEDIA_EXTERNAL__|url={media_url}|layout={layout}|__END__"
        return ""

    return re.sub(pattern, replace_media, markdown, flags=re.DOTALL)
