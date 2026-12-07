"""ADF node builders, tree traversal, and generic ADF-to-Markdown converters.

All functions are pure (no I/O, no external deps beyond stdlib).
Product-specific node types (Jira media, Confluence extensions) are handled
via the ``extra_handlers`` parameter on ``convert_node``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from typing import Any

# ---------------------------------------------------------------------------
# Node builders
# ---------------------------------------------------------------------------


def create_doc(content: list[dict[str, Any]]) -> dict[str, Any]:
    """Create an ADF document wrapper."""
    return {"type": "doc", "version": 1, "content": content}


def create_paragraph(text: str) -> dict[str, Any]:
    """Create a paragraph node with inline formatting parsed from *text*."""
    from .adf_markdown_base import parse_inline

    return {"type": "paragraph", "content": parse_inline(text)}


def create_text(
    value: str, marks: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Create a text node with optional marks."""
    node: dict[str, Any] = {"type": "text", "text": value}
    if marks:
        node["marks"] = marks
    return node


def create_heading(level: int, text: str) -> dict[str, Any]:
    """Create a heading node (level 1-6)."""
    from .adf_markdown_base import parse_inline

    return {
        "type": "heading",
        "attrs": {"level": level},
        "content": parse_inline(text),
    }


def create_status(text: str, color: str = "neutral") -> dict[str, Any]:
    """Create a status lozenge node."""
    return {"type": "status", "attrs": {"text": text, "color": color, "style": "bold"}}


def create_date(timestamp: str) -> dict[str, Any]:
    """Create a date node. *timestamp* is milliseconds since epoch as string."""
    return {"type": "date", "attrs": {"timestamp": timestamp}}


def create_expand(title: str, content: list[dict[str, Any]]) -> dict[str, Any]:
    """Create an expand/collapse section node."""
    return {"type": "expand", "attrs": {"title": title}, "content": content}


def create_inline_card(url: str) -> dict[str, Any]:
    """Create an inline Smart Link card node."""
    return {"type": "inlineCard", "attrs": {"url": url}}


def create_code_block(code: str, language: str | None = None) -> dict[str, Any]:
    """Create a code block node."""
    node: dict[str, Any] = {
        "type": "codeBlock",
        "content": [{"type": "text", "text": code}],
    }
    if language:
        node["attrs"] = {"language": language}
    return node


def create_rule() -> dict[str, Any]:
    """Create a horizontal rule node."""
    return {"type": "rule"}


def create_table(header: list[str], rows: list[list[str]]) -> dict[str, Any]:
    """Create a table node from header cells and data rows."""
    header_row = {
        "type": "tableRow",
        "content": [
            {
                "type": "tableHeader",
                "attrs": {},
                "content": [create_paragraph(cell)],
            }
            for cell in header
        ],
    }
    data_rows = [
        {
            "type": "tableRow",
            "content": [
                {
                    "type": "tableCell",
                    "attrs": {},
                    "content": [create_paragraph(cell)],
                }
                for cell in row
            ],
        }
        for row in rows
    ]
    return {
        "type": "table",
        "attrs": {"isNumberColumnEnabled": False, "layout": "default"},
        "content": [header_row, *data_rows],
    }


# ---------------------------------------------------------------------------
# Tree traversal
# ---------------------------------------------------------------------------


def walk(node: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """DFS walk over all nodes in an ADF tree, yielding each node."""
    if not isinstance(node, dict):
        return
    yield node
    for child in node.get("content", []):
        yield from walk(child)


def find_by_type(node: dict[str, Any], ntype: str) -> list[dict[str, Any]]:
    """Return all descendant nodes matching *ntype*."""
    return [n for n in walk(node) if n.get("type") == ntype]


def insert_after(
    parent: dict[str, Any], ref_node: dict[str, Any], new_node: dict[str, Any]
) -> bool:
    """Insert *new_node* after *ref_node* in *parent*'s content list.

    Returns True if insertion succeeded.
    """
    content = parent.get("content", [])
    for i, child in enumerate(content):
        if child is ref_node:
            content.insert(i + 1, new_node)
            return True
    return False


def replace_node(
    parent: dict[str, Any], old_node: dict[str, Any], new_node: dict[str, Any]
) -> bool:
    """Replace *old_node* with *new_node* in *parent*'s content list.

    Returns True if replacement succeeded.
    """
    content = parent.get("content", [])
    for i, child in enumerate(content):
        if child is old_node:
            content[i] = new_node
            return True
    return False


# ---------------------------------------------------------------------------
# ADF -> Markdown converters (generic, no product-specific logic)
# ---------------------------------------------------------------------------

# Type alias for the recursive converter callback.
ConvertFn = Callable[..., str]


def convert_node(
    node: dict[str, Any],
    indent_level: int = 0,
    extra_handlers: dict[str, Callable[..., str]] | None = None,
    **kwargs: Any,
) -> str:
    """Central dispatcher: convert an ADF node to Markdown.

    *extra_handlers* is a dict mapping ADF node type strings to callables
    with signature ``(node, indent_level, **kwargs) -> str``.  Product-
    specific handlers (Jira media, Confluence extensions) are injected here.
    """
    if not isinstance(node, dict):
        return ""

    node_type = node.get("type", "")

    # Product-specific handlers first
    if extra_handlers and node_type in extra_handlers:
        return extra_handlers[node_type](node, indent_level, **kwargs)

    # Build a convert_fn that threads extra_handlers through recursion
    def _convert(n: dict[str, Any], indent: int = 0, **kw: Any) -> str:
        merged = {**kwargs, **kw}
        return convert_node(n, indent, extra_handlers=extra_handlers, **merged)

    _HANDLERS: dict[str, Callable[[], str]] = {
        "paragraph": lambda: convert_paragraph(node),
        "heading": lambda: convert_heading(node),
        "bulletList": lambda: convert_bullet_list(node, indent_level, _convert),
        "orderedList": lambda: convert_ordered_list(node, indent_level, _convert),
        "listItem": lambda: convert_list_item(node, indent_level, _convert),
        "codeBlock": lambda: convert_code_block(node),
        "blockquote": lambda: convert_blockquote(node, _convert),
        "table": lambda: convert_table(node, _convert),
        "rule": lambda: "---",
        "text": lambda: convert_text(node),
        "hardBreak": lambda: "\n",
        # Native ADF types (verified against live Confluence)
        "status": lambda: convert_status(node),
        "date": lambda: convert_date(node),
        "mention": lambda: convert_mention(node),
        "expand": lambda: convert_expand(node, _convert),
        "inlineCard": lambda: convert_inline_card(node),
    }

    handler = _HANDLERS.get(node_type)
    if handler:
        return handler()

    # Fallback: recurse into content
    content = node.get("content", [])
    if content:
        return "".join(_convert(c, indent_level) for c in content)
    return ""


# --- Individual converters ------------------------------------------------


def convert_paragraph(node: dict[str, Any]) -> str:
    content = node.get("content", [])
    return convert_inline_content(content)


def convert_heading(node: dict[str, Any]) -> str:
    level = node.get("attrs", {}).get("level", 1)
    content = node.get("content", [])
    text = convert_inline_content(content)
    return f"{'#' * level} {text}"


def convert_bullet_list(
    node: dict[str, Any], indent_level: int, convert_fn: ConvertFn
) -> str:
    items = node.get("content", [])
    lines = []
    for item in items:
        item_md = _convert_list_item_inner(item, indent_level, "-", convert_fn)
        if item_md:
            lines.append(item_md)
    return "\n".join(lines)


def convert_ordered_list(
    node: dict[str, Any], indent_level: int, convert_fn: ConvertFn
) -> str:
    items = node.get("content", [])
    lines = []
    for i, item in enumerate(items, 1):
        item_md = _convert_list_item_inner(item, indent_level, f"{i}.", convert_fn)
        if item_md:
            lines.append(item_md)
    return "\n".join(lines)


def convert_list_item(
    node: dict[str, Any], indent_level: int, convert_fn: ConvertFn
) -> str:
    return _convert_list_item_inner(node, indent_level, "-", convert_fn)


def _convert_list_item_inner(
    node: dict[str, Any],
    indent_level: int,
    bullet: str,
    convert_fn: ConvertFn,
) -> str:
    content = node.get("content", [])
    indent = "  " * indent_level
    lines: list[str] = []

    for i, child in enumerate(content):
        child_type = child.get("type", "")

        if child_type == "paragraph":
            text = convert_paragraph(child)
            if i == 0:
                lines.append(f"{indent}{bullet} {text}")
            else:
                lines.append(f"{indent}  {text}")
        elif child_type == "bulletList":
            nested = convert_bullet_list(child, indent_level + 1, convert_fn)
            lines.append(nested)
        elif child_type == "orderedList":
            nested = convert_ordered_list(child, indent_level + 1, convert_fn)
            lines.append(nested)
        else:
            text = convert_fn(child, indent_level)
            if text and i == 0:
                lines.append(f"{indent}{bullet} {text}")
            elif text:
                lines.append(f"{indent}  {text}")

    return "\n".join(lines)


def convert_code_block(node: dict[str, Any]) -> str:
    language = node.get("attrs", {}).get("language", "")
    content = node.get("content", [])
    code_text = "".join(c.get("text", "") for c in content if c.get("type") == "text")
    return f"```{language}\n{code_text}\n```"


def convert_table(node: dict[str, Any], convert_fn: ConvertFn) -> str:
    rows = [r for r in node.get("content", []) if r.get("type") == "tableRow"]
    if not rows:
        return ""

    md_rows: list[list[str]] = []
    header_row_index = -1

    for ri, row in enumerate(rows):
        cells: list[str] = []
        for cell in row.get("content", []):
            cell_type = cell.get("type", "")
            bg = cell.get("attrs", {}).get("background", "")
            cell_parts: list[str] = []
            for child in cell.get("content", []):
                text = convert_fn(child)
                if text:
                    safe_text = text.replace("|", "\\|").replace("\n", "<br>")
                    cell_parts.append(safe_text)
            cell_md = "<br>".join(cell_parts)
            if bg:
                cell_md = (
                    f"<!-- adf-cell-bg: {bg} --> {cell_md}"
                    if cell_md
                    else f"<!-- adf-cell-bg: {bg} -->"
                )
            cells.append(cell_md)
            if cell_type == "tableHeader" and header_row_index == -1:
                header_row_index = ri
        md_rows.append(cells)

    if not md_rows:
        return ""

    col_count = max(len(r) for r in md_rows)
    for row in md_rows:
        while len(row) < col_count:
            row.append("")

    header_idx = header_row_index if header_row_index >= 0 else 0
    lines: list[str] = []
    lines.append("| " + " | ".join(md_rows[header_idx]) + " |")
    lines.append("| " + " | ".join(["---"] * col_count) + " |")
    for ri, row in enumerate(md_rows):
        if ri != header_idx:
            lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def convert_blockquote(node: dict[str, Any], convert_fn: ConvertFn) -> str:
    content = node.get("content", [])
    lines: list[str] = []
    for child in content:
        text = convert_fn(child)
        if text:
            for line in text.split("\n"):
                lines.append(f"> {line}")
    return "\n".join(lines)


def convert_inline_content(content: list[dict[str, Any]]) -> str:
    """Convert inline content (text nodes with marks)."""
    parts: list[str] = []
    for node in content:
        ntype = node.get("type", "")
        if ntype == "text":
            parts.append(convert_text(node))
        elif ntype == "hardBreak":
            parts.append("\n")
        elif ntype == "status":
            parts.append(convert_status(node))
        elif ntype == "date":
            parts.append(convert_date(node))
        elif ntype == "mention":
            parts.append(convert_mention(node))
        elif ntype == "inlineCard":
            parts.append(convert_inline_card(node))
        else:
            nested = node.get("content", [])
            if nested:
                parts.append(convert_inline_content(nested))
    return "".join(parts)


def convert_text(node: dict[str, Any]) -> str:
    """Convert text node with marks (bold, italic, code, link, strike).

    Marks with no Markdown syntax (``annotation`` inline comments,
    ``textColor``, ``backgroundColor``, ``underline``, ...) are wrapped in
    ``<!-- adf-mark: {...} -->`` ... ``<!-- /adf-mark -->`` comment tokens so
    they survive the roundtrip instead of being silently dropped.
    """
    text = node.get("text", "")
    marks = node.get("marks", [])
    if not marks:
        return text

    spans: list[dict[str, Any]] = []
    for mark in marks:
        mark_type = mark.get("type", "")
        if mark_type == "strong":
            text = f"**{text}**"
        elif mark_type == "em":
            text = f"*{text}*"
        elif mark_type == "code":
            text = f"`{text}`"
        elif mark_type == "link":
            href = mark.get("attrs", {}).get("href", "")
            text = f"[{text}]({href})"
        elif mark_type == "strike":
            text = f"~~{text}~~"
        else:
            spans.append(mark)

    for mark in spans:
        payload = json.dumps(mark, ensure_ascii=False, sort_keys=True)
        text = f"<!-- adf-mark: {payload} -->{text}<!-- /adf-mark -->"
    return text


# --- Native ADF types (verified against live Confluence/Jira) -------------


def convert_status(node: dict[str, Any]) -> str:
    attrs = node.get("attrs", {})
    text = attrs.get("text", "")
    color = attrs.get("color", "")
    return f'<!-- adf-status: "{text}" {color} -->'


def convert_date(node: dict[str, Any]) -> str:
    ts = node.get("attrs", {}).get("timestamp", "")
    return f"<!-- adf-date: {ts} -->"


def convert_mention(node: dict[str, Any]) -> str:
    """Convert a user mention node to an ADF comment token.

    The emitted comment is round-trippable by ``parse_inline``::

        <!-- adf-mention: id="<accountId>" text="@Display Name" -->
    """
    attrs = node.get("attrs", {})
    account_id = attrs.get("id", "")
    text = attrs.get("text", "")
    local_id = attrs.get("localId", "")
    text = text.replace('"', '\\"')
    if local_id:
        return (
            f'<!-- adf-mention: id="{account_id}" text="{text}" '
            f'localId="{local_id}" -->'
        )
    return f'<!-- adf-mention: id="{account_id}" text="{text}" -->'


def convert_expand(node: dict[str, Any], convert_fn: ConvertFn) -> str:
    title = node.get("attrs", {}).get("title", "")
    content = node.get("content", [])
    inner_parts: list[str] = []
    for child in content:
        md = convert_fn(child)
        if md:
            inner_parts.append(md)
    inner = "\n\n".join(inner_parts)
    return f"<details>\n<summary>{title}</summary>\n\n{inner}\n\n</details>"


def convert_inline_card(node: dict[str, Any]) -> str:
    """Convert an ``inlineCard`` (smart link) to a readable link + marker.

    Emitted format::

        [label](url)<!-- adf-card -->

    The trailing marker lets ``parse_inline`` rebuild the ``inlineCard`` node
    instead of downgrading it to a plain link mark, while the link itself keeps
    the markdown human-readable. The label prefers the resolved Confluence page
    title, then a Jira issue key, then the raw URL.
    """
    attrs = node.get("attrs", {})
    url = attrs.get("url", "")
    metadata = attrs.get("__confluenceMetadata") or {}
    label = metadata.get("contentTitle") or ""
    if not label:
        # Try to extract a short label from Jira-style URLs
        jira_match = re.search(r"/browse/([A-Z]+-\d+)", url)
        label = jira_match.group(1) if jira_match else url
    return f"[{label}]({url})<!-- adf-card -->"
