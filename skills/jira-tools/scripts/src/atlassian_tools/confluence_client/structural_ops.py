"""
Structural ADF operations for Confluence pages.

Each operation: GET(ADF) -> modify tree -> return modified ADF.
The caller is responsible for PUT back to Confluence.
"""

from typing import Any

from ..shared.adf_base import (
    create_expand,
    create_paragraph,
    find_by_type,
)


def add_table_row(
    adf: dict[str, Any],
    values: list[str],
    table_index: int = 0,
    row_index: int = -1,
) -> dict[str, Any]:
    """Insert a row into the nth table.

    Args:
        adf: ADF document
        values: Cell values for the new row
        table_index: Which table (0-based)
        row_index: Where to insert (-1 = append)

    Returns:
        Modified ADF document
    """
    tables = find_by_type(adf, "table")
    if table_index >= len(tables):
        raise IndexError(
            f"Table index {table_index} out of range ({len(tables)} tables)"
        )

    table = tables[table_index]
    rows = table.get("content", [])

    new_row = {
        "type": "tableRow",
        "content": [
            {"type": "tableCell", "content": [create_paragraph(v)]} for v in values
        ],
    }

    if row_index == -1 or row_index >= len(rows):
        rows.append(new_row)
    else:
        rows.insert(row_index, new_row)

    return adf


def add_list_item(
    adf: dict[str, Any],
    items: list[str],
    list_index: int = 0,
    list_type: str = "bulletList",
) -> dict[str, Any]:
    """Append items to the nth list.

    Args:
        adf: ADF document
        items: Text items to append
        list_index: Which list (0-based)
        list_type: "bulletList" or "orderedList"

    Returns:
        Modified ADF document
    """
    lists = find_by_type(adf, list_type)
    if list_index >= len(lists):
        raise IndexError(
            f"List index {list_index} out of range ({len(lists)} {list_type}s)"
        )

    target_list = lists[list_index]
    content = target_list.get("content", [])

    for item_text in items:
        content.append({"type": "listItem", "content": [create_paragraph(item_text)]})

    return adf


def _heading_plain_text(node: dict[str, Any]) -> str:
    """Extract the plain text from a heading node's inline children."""
    parts: list[str] = []

    def _walk(inline: dict[str, Any]) -> None:
        node_type = inline.get("type")
        if node_type == "text":
            parts.append(inline.get("text", ""))
        elif node_type in ("mention", "status"):
            parts.append(inline.get("attrs", {}).get("text", ""))
        elif node_type == "inlineCard":
            parts.append(inline.get("attrs", {}).get("url", ""))
        for child in inline.get("content") or []:
            _walk(child)

    for child in node.get("content") or []:
        _walk(child)
    return "".join(parts)


def _heading_level(node: dict[str, Any]) -> int:
    """Return a heading node's level as an int (default 1)."""
    try:
        return int(node.get("attrs", {}).get("level", 1))
    except (TypeError, ValueError):
        return 1


def _find_heading_index(
    doc_content: list[dict[str, Any]], heading_text: str
) -> int:
    """Return the index of the top-level heading matching ``heading_text``.

    Exact case-insensitive matches win over substring matches.

    Raises:
        ValueError: No heading matches.
    """
    needle = heading_text.strip().lower()

    for i, node in enumerate(doc_content):
        if node.get("type") == "heading" and (
            _heading_plain_text(node).strip().lower() == needle
        ):
            return i

    for i, node in enumerate(doc_content):
        if node.get("type") != "heading":
            continue
        if needle in _heading_plain_text(node).lower():
            return i

    raise ValueError(f"Heading containing '{heading_text}' not found")


def insert_section(
    adf: dict[str, Any],
    heading_text: str,
    content_markdown: str,
    after: bool = True,
) -> dict[str, Any]:
    """Insert content after (or before) a heading match.

    Args:
        adf: ADF document
        heading_text: Heading text to find (case-insensitive, exact first then
            substring)
        content_markdown: Markdown content; parsed into block nodes and
            inserted as-is (no multi-line paragraph wrapping)
        after: Insert after heading (True) or before (False)

    Returns:
        Modified ADF document

    Raises:
        ValueError: No heading matches ``heading_text``.
    """
    from .converter_adf import markdown_to_adf

    doc_content = adf.setdefault("content", [])
    insert_idx = _find_heading_index(doc_content, heading_text)
    insert_pos = insert_idx + 1 if after else insert_idx

    new_nodes = markdown_to_adf(content_markdown).get("content", [])
    if not new_nodes:
        new_nodes = [create_paragraph(content_markdown)]

    doc_content[insert_pos:insert_pos] = new_nodes
    return adf


def replace_section(
    adf: dict[str, Any],
    heading_text: str,
    content_markdown: str,
    keep_heading: bool = True,
    full_width_tables: bool = True,
) -> dict[str, Any]:
    """Replace the body of a section identified by its heading.

    The section runs from the matched heading up to (but excluding) the next
    top-level heading of the same or a higher level. A ``rule`` immediately
    preceding the next section is treated as a section separator and preserved
    unless the replacement content ends with its own ``rule``.

    Args:
        adf: ADF document
        heading_text: Heading text to match (case-insensitive, exact first then
            substring)
        content_markdown: Markdown for the new section content. May either
            include the heading itself or only the body below it.
        keep_heading: Keep the original heading node unless ``content_markdown``
            starts with a heading of the same level
        full_width_tables: Apply full-width layout to tables in the new content

    Returns:
        Modified ADF document

    Raises:
        ValueError: No heading matches ``heading_text``.
    """
    from .converter_adf import markdown_to_adf
    from .page_layout import apply_table_layout

    doc_content = adf.setdefault("content", [])
    start_idx = _find_heading_index(doc_content, heading_text)
    orig_heading = doc_content[start_idx]
    target_level = _heading_level(orig_heading)

    end_idx = len(doc_content)
    for j in range(start_idx + 1, len(doc_content)):
        node = doc_content[j]
        if node.get("type") == "heading" and _heading_level(node) <= target_level:
            end_idx = j
            break

    new_doc = markdown_to_adf(content_markdown)
    if full_width_tables:
        new_doc = apply_table_layout(new_doc, layout="full-width")
    new_nodes = new_doc.get("content", [])

    # Preserve the horizontal rule that separates this section from the next.
    if (
        end_idx > start_idx + 1
        and doc_content[end_idx - 1].get("type") == "rule"
        and (not new_nodes or new_nodes[-1].get("type") != "rule")
    ):
        end_idx -= 1

    includes_heading = bool(
        new_nodes
        and new_nodes[0].get("type") == "heading"
        and (
            not keep_heading
            or _heading_level(new_nodes[0]) == target_level
            or heading_text.strip().lower() in _heading_plain_text(new_nodes[0]).lower()
        )
    )

    if includes_heading:
        # Keep inline comments anchored to the original heading.
        local_id = orig_heading.get("attrs", {}).get("localId")
        if local_id:
            new_nodes[0].setdefault("attrs", {})["localId"] = local_id
        doc_content[start_idx:end_idx] = new_nodes
    elif not keep_heading:
        doc_content[start_idx:end_idx] = new_nodes
    else:
        doc_content[start_idx + 1 : end_idx] = new_nodes

    return adf


def add_panel(
    adf: dict[str, Any],
    panel_type: str,
    text: str,
) -> dict[str, Any]:
    """Append an info/warning/note/tip panel.

    Args:
        adf: ADF document
        panel_type: "info", "warning", "note", or "tip"
        text: Panel content text

    Returns:
        Modified ADF document
    """
    valid_types = ("info", "warning", "note", "tip")
    if panel_type not in valid_types:
        raise ValueError(f"Panel type must be one of {valid_types}, got '{panel_type}'")

    panel_node = {
        "type": "bodiedExtension",
        "attrs": {
            "extensionKey": panel_type,
            "extensionType": "com.atlassian.confluence.macro.core",
        },
        "content": [create_paragraph(text)],
    }

    adf.get("content", []).append(panel_node)
    return adf


def append_to_code(
    adf: dict[str, Any],
    lines: str,
    code_index: int = 0,
) -> dict[str, Any]:
    """Append lines to the nth code block.

    Args:
        adf: ADF document
        lines: Text to append
        code_index: Which code block (0-based)

    Returns:
        Modified ADF document
    """
    code_blocks = find_by_type(adf, "codeBlock")
    if code_index >= len(code_blocks):
        raise IndexError(
            f"Code block index {code_index} out of range ({len(code_blocks)} blocks)"
        )

    block = code_blocks[code_index]
    existing_content = block.get("content", [])

    existing_text = ""
    if existing_content:
        existing_text = existing_content[0].get("text", "")

    new_text = existing_text + "\n" + lines if existing_text else lines
    block["content"] = [{"type": "text", "text": new_text}]

    return adf


def add_expand(
    adf: dict[str, Any],
    title: str,
    body_text: str,
) -> dict[str, Any]:
    """Append an expand/collapse section.

    Args:
        adf: ADF document
        title: Expand section title
        body_text: Content text inside the expand

    Returns:
        Modified ADF document
    """
    expand_node = create_expand(title, [create_paragraph(body_text)])
    adf.get("content", []).append(expand_node)
    return adf


def add_image(
    adf: dict[str, Any],
    media_id: str,
    alt: str = "",
    width: int | None = None,
    height: int | None = None,
    collection: str = "",
    layout: str = "center",
) -> dict[str, Any]:
    """Append an image reference.

    Args:
        adf: ADF document
        media_id: Media attachment UUID
        alt: Alt text
        width: Display width
        height: Display height
        collection: Space collection ID
        layout: Image layout (center, wide, full-width)

    Returns:
        Modified ADF document
    """
    media_attrs: dict[str, Any] = {"id": media_id, "type": "file"}
    if alt:
        media_attrs["alt"] = alt
    if width is not None:
        media_attrs["width"] = width
    if height is not None:
        media_attrs["height"] = height
    if collection:
        media_attrs["collection"] = collection

    image_node = {
        "type": "mediaSingle",
        "attrs": {"layout": layout},
        "content": [{"type": "media", "attrs": media_attrs}],
    }

    adf.get("content", []).append(image_node)
    return adf


def remove_image(
    adf: dict[str, Any],
    *,
    file_id: str | None = None,
    alt: str | None = None,
) -> dict[str, Any]:
    """Remove a mediaSingle node matching file_id or alt text.

    Raises:
        ValueError: If no matching image is found
    """
    if not file_id and not alt:
        raise ValueError("Must specify file_id or alt")

    removed = _remove_image_recursive(adf, file_id=file_id, alt=alt)
    if not removed:
        target = file_id or alt
        raise ValueError(f"No matching image found for: {target}")

    return adf


def _remove_image_recursive(
    node: dict[str, Any],
    *,
    file_id: str | None,
    alt: str | None,
) -> bool:
    """In-place remove matching mediaSingle nodes from any depth.

    Walks every ``content`` list (tables, panels, expands, list items, etc.)
    so images nested inside container nodes are also removable.

    Returns:
        True if at least one node was removed.
    """
    children = node.get("content")
    if not isinstance(children, list):
        return False

    removed_any = False
    new_children: list[dict[str, Any]] = []
    for child in children:
        if _is_matching_media_single(child, file_id=file_id, alt=alt):
            removed_any = True
            continue
        # Recurse before keeping -- supports images nested in tables/panels.
        if _remove_image_recursive(child, file_id=file_id, alt=alt):
            removed_any = True
        new_children.append(child)

    node["content"] = new_children
    return removed_any


def _is_matching_media_single(
    node: dict[str, Any],
    *,
    file_id: str | None,
    alt: str | None,
) -> bool:
    if node.get("type") != "mediaSingle":
        return False
    media_children = [c for c in node.get("content", []) if c.get("type") == "media"]
    if not media_children:
        return False
    attrs = media_children[0].get("attrs", {})
    if file_id and attrs.get("id") == file_id:
        return True
    return bool(alt and attrs.get("alt") == alt)


# =============================================================================
# Additional inline and block operations
# =============================================================================


def add_emoji(
    adf: dict[str, Any],
    shortname: str,
    emoji_id: str = "",
    text: str = "",
) -> dict[str, Any]:
    """Append an emoji to the last paragraph (or create one).

    Args:
        adf: ADF document
        shortname: Emoji shortname (e.g. ":thumbsup:")
        emoji_id: Optional Atlassian emoji ID
        text: Optional fallback text

    Returns:
        Modified ADF document
    """
    emoji_node: dict[str, Any] = {
        "type": "emoji",
        "attrs": {"shortName": shortname},
    }
    if emoji_id:
        emoji_node["attrs"]["id"] = emoji_id
    if text:
        emoji_node["attrs"]["text"] = text

    _append_inline(adf, emoji_node)
    return adf


def add_mention(
    adf: dict[str, Any],
    account_id: str,
    display_name: str = "",
) -> dict[str, Any]:
    """Append a user mention to the last paragraph (or create one).

    Args:
        adf: ADF document
        account_id: Atlassian account ID
        display_name: Display name for the mention

    Returns:
        Modified ADF document
    """
    mention_attrs: dict[str, Any] = {
        "id": account_id,
        "accessLevel": "",
    }
    if display_name:
        mention_attrs["text"] = f"@{display_name}"
    mention_node = {"type": "mention", "attrs": mention_attrs}

    _append_inline(adf, mention_node)
    return adf


def add_date(
    adf: dict[str, Any],
    timestamp: str,
) -> dict[str, Any]:
    """Append a date node to the last paragraph (or create one).

    Args:
        adf: ADF document
        timestamp: Milliseconds since epoch (string)

    Returns:
        Modified ADF document
    """
    date_node = {"type": "date", "attrs": {"timestamp": timestamp}}
    _append_inline(adf, date_node)
    return adf


def add_nested_expand(
    adf: dict[str, Any],
    title: str,
    sections: list[tuple[str, str]],
) -> dict[str, Any]:
    """Append a nested expand (expand containing sub-expands).

    Args:
        adf: ADF document
        title: Outer expand title
        sections: List of (sub_title, sub_body) tuples

    Returns:
        Modified ADF document
    """
    inner_nodes: list[dict[str, Any]] = []
    for sub_title, sub_body in sections:
        inner_nodes.append(create_expand(sub_title, [create_paragraph(sub_body)]))

    outer = create_expand(title, inner_nodes)
    adf.get("content", []).append(outer)
    return adf


def add_blockquote(
    adf: dict[str, Any],
    text: str,
) -> dict[str, Any]:
    """Append a blockquote.

    Args:
        adf: ADF document
        text: Blockquote text

    Returns:
        Modified ADF document
    """
    bq_node = {
        "type": "blockquote",
        "content": [create_paragraph(text)],
    }
    adf.get("content", []).append(bq_node)
    return adf


def add_media_group(
    adf: dict[str, Any],
    media_ids: list[dict[str, str]],
) -> dict[str, Any]:
    """Append a media group (multiple file cards).

    Args:
        adf: ADF document
        media_ids: List of dicts with 'id' and optional 'type', 'collection'

    Returns:
        Modified ADF document
    """
    media_nodes = []
    for item in media_ids:
        attrs: dict[str, Any] = {"id": item["id"], "type": item.get("type", "file")}
        if item.get("collection"):
            attrs["collection"] = item["collection"]
        media_nodes.append({"type": "media", "attrs": attrs})

    group_node = {"type": "mediaGroup", "content": media_nodes}
    adf.get("content", []).append(group_node)
    return adf


def add_inline_card(
    adf: dict[str, Any],
    url: str,
) -> dict[str, Any]:
    """Append an inline card (smart link) to the last paragraph.

    Args:
        adf: ADF document
        url: URL for the smart link

    Returns:
        Modified ADF document
    """
    card_node = {"type": "inlineCard", "attrs": {"url": url}}
    _append_inline(adf, card_node)
    return adf


def add_status(
    adf: dict[str, Any],
    text: str,
    color: str = "neutral",
) -> dict[str, Any]:
    """Append a status lozenge to the last paragraph.

    Args:
        adf: ADF document
        text: Status text
        color: Status color (neutral, purple, blue, green, yellow, red)

    Returns:
        Modified ADF document
    """
    status_node = {
        "type": "status",
        "attrs": {"text": text, "color": color, "style": ""},
    }
    _append_inline(adf, status_node)
    return adf


def add_rule(adf: dict[str, Any]) -> dict[str, Any]:
    """Append a horizontal rule.

    Args:
        adf: ADF document

    Returns:
        Modified ADF document
    """
    adf.get("content", []).append({"type": "rule"})
    return adf


# =============================================================================
# Helpers
# =============================================================================


def _append_inline(adf: dict[str, Any], inline_node: dict[str, Any]) -> None:
    """Append an inline node to the last paragraph, or create a new one."""
    content = adf.get("content", [])
    # Find last paragraph to append to
    if content and content[-1].get("type") == "paragraph":
        para_content = content[-1].get("content", [])
        para_content.append(inline_node)
        content[-1]["content"] = para_content
    else:
        content.append({"type": "paragraph", "content": [inline_node]})
