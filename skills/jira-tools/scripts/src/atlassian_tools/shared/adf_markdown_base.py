"""Generic Markdown-to-ADF parsers.

Extracted from ``jira_client/adf_converter.py``.  Every function is pure
(no I/O, no external deps beyond stdlib).
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any

# ADF nodes with no native Markdown syntax are serialized as HTML comments.
# These must be matched *before* the standard markdown tokens so the comment
# body (which may contain ``*``, ``|``, etc.) is never treated as text.
_ADF_COMMENT_RE = re.compile(
    r"<!--\s*adf-mention:\s*(?P<mention>.*?)\s*-->"
    r'|<!--\s*adf-status:\s*"(?P<status_text>[^"]*)"\s+(?P<status_color>\w+)\s*-->'
    r"|<!--\s*adf-date:\s*(?P<date>\S+)\s*-->"
)

# ``key="quoted value"`` or ``key=unquoted`` attribute pairs.
_ATTR_RE = re.compile(r"""([\w-]+)\s*=\s*(?:"((?:[^"\\]|\\.)*)"|([^\s"']+))""")

# Inline tokenizer. The smart-link alternative must come first so that
# ``[label](url)<!-- adf-card -->`` is rebuilt as an ``inlineCard`` node
# instead of a plain link mark; the bare link alternative comes last so it
# never shadows the more specific forms.
_MARKDOWN_INLINE_RE = re.compile(
    r"\[(?P<card_label>[^\]]*)\]\((?P<card_url>[^)]+)\)<!--\s*adf-card\s*-->"
    r"|\*\*(?P<strong>.+?)\*\*"
    r"|\*(?P<em>.+?)\*"
    r"|`(?P<code>[^`]+)`"
    r"|~~(?P<strike>.+?)~~"
    r"|\[(?P<link_text>[^\]]+)\]\((?P<link_href>[^)]+)\)"
)

# Table cell markers: optional leading background color, and the ``<br>``
# separator the ADF->Markdown converter uses between block-level children.
_CELL_BG_RE = re.compile(r"^<!--\s*adf-cell-bg:\s*([^\s>]+)\s*-->\s*")
_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)

# Text marks with no Markdown syntax (``annotation`` inline comments,
# ``textColor``, ``backgroundColor``, ``underline``, ...) are serialized as a
# pair of comment tokens wrapping the marked text::
#
#     <!-- adf-mark: {"type": "underline"} -->text<!-- /adf-mark -->
_MARK_TOKEN_RE = re.compile(
    r"<!--\s*adf-mark:\s*(?P<mark>.*?)\s*-->|<!--\s*/adf-mark\s*-->"
)


def parse_inline(text: str) -> list[dict[str, Any]]:
    """Parse inline formatting plus ADF comment tokens.

    Handles standard markdown (bold, italic, code, strikethrough, links), the
    ``adf-mark`` spans, and the comment tokens emitted by the ADF->Markdown
    converters for nodes that have no markdown syntax: ``mention``,
    ``status``, and ``date``.
    """
    if not text:
        return []

    result: list[dict[str, Any]] = []
    active_marks: list[dict[str, Any]] = []
    pos = 0

    for match in _MARK_TOKEN_RE.finditer(text):
        if match.start() > pos:
            result.extend(
                _apply_marks(
                    _parse_inline_tokens(text[pos : match.start()]), active_marks
                )
            )

        if match.group("mark") is not None:
            mark = _parse_mark_token(match.group("mark"))
            if mark is not None:
                active_marks.append(mark)
        elif active_marks:
            active_marks.pop()

        pos = match.end()

    if pos < len(text):
        result.extend(_apply_marks(_parse_inline_tokens(text[pos:]), active_marks))

    if not result and text:
        result.append({"type": "text", "text": text})

    return result


def _parse_mark_token(raw: str) -> dict[str, Any] | None:
    """Parse the JSON body of an ``adf-mark`` token into a mark dict."""
    try:
        mark = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(mark, dict) or not mark.get("type"):
        return None
    return mark


def _apply_marks(
    nodes: list[dict[str, Any]], marks: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Append the currently open ``adf-mark`` spans to every text node."""
    if not marks or not nodes:
        return nodes
    result: list[dict[str, Any]] = []
    for node in nodes:
        if node.get("type") == "text":
            node = {
                **node,
                "marks": [*node.get("marks", []), *(copy.deepcopy(m) for m in marks)],
            }
        result.append(node)
    return result


def _parse_inline_tokens(text: str) -> list[dict[str, Any]]:
    """Parse markdown inline formatting plus single-token ADF comments."""
    result: list[dict[str, Any]] = []
    last_end = 0

    for match in _ADF_COMMENT_RE.finditer(text):
        if match.start() > last_end:
            result.extend(_parse_markdown_inline(text[last_end : match.start()]))

        node = _parse_adf_comment(match)
        if node is not None:
            result.append(node)
        else:
            result.extend(_parse_markdown_inline(match.group(0)))

        last_end = match.end()

    if last_end < len(text):
        result.extend(_parse_markdown_inline(text[last_end:]))

    if not result and text:
        result.append({"type": "text", "text": text})

    return result


def _parse_adf_comment(match: re.Match[str]) -> dict[str, Any] | None:
    """Turn an ADF comment token match into its ADF node (or ``None``)."""
    if match.group("mention") is not None:
        parsed = _parse_comment_attrs(match.group("mention"))
        attrs: dict[str, Any] = {
            "id": parsed.get("id", ""),
            "text": parsed.get("text", ""),
        }
        if "localId" in parsed:
            attrs["localId"] = parsed["localId"]
        return {"type": "mention", "attrs": attrs}

    if match.group("status_text") is not None:
        return {
            "type": "status",
            "attrs": {
                "text": match.group("status_text"),
                "color": match.group("status_color"),
                "style": "bold",
            },
        }

    if match.group("date") is not None:
        return {"type": "date", "attrs": {"timestamp": match.group("date")}}

    return None


def _parse_comment_attrs(raw: str) -> dict[str, str]:
    """Parse ``key="value"`` / ``key=value`` pairs out of a comment body."""
    attrs: dict[str, str] = {}
    for match in _ATTR_RE.finditer(raw):
        key = match.group(1)
        quoted = match.group(2)
        if quoted is None:
            value = match.group(3)
        else:
            value = re.sub(r'\\(["\\])', r"\1", quoted)
        attrs[key] = value
    return attrs


def _parse_markdown_inline(text: str) -> list[dict[str, Any]]:
    """Parse standard markdown inline formatting (no ADF comment tokens)."""
    result: list[dict[str, Any]] = []

    last_end = 0
    for match in _MARKDOWN_INLINE_RE.finditer(text):
        if match.start() > last_end:
            plain = text[last_end : match.start()]
            if plain:
                result.append({"type": "text", "text": plain})

        card_url = match.group("card_url")
        if card_url is not None:
            # Smart link: rebuild the card node, not a link mark.
            result.append({"type": "inlineCard", "attrs": {"url": card_url}})
        elif match.group("strong") is not None:
            result.append(
                {
                    "type": "text",
                    "text": match.group("strong"),
                    "marks": [{"type": "strong"}],
                }
            )
        elif match.group("strike") is not None:
            result.append(
                {
                    "type": "text",
                    "text": match.group("strike"),
                    "marks": [{"type": "strike"}],
                }
            )
        elif match.group("code") is not None:
            result.append(
                {
                    "type": "text",
                    "text": match.group("code"),
                    "marks": [{"type": "code"}],
                }
            )
        elif match.group("link_text") is not None:
            result.append(
                {
                    "type": "text",
                    "text": match.group("link_text"),
                    "marks": [
                        {
                            "type": "link",
                            "attrs": {"href": match.group("link_href")},
                        }
                    ],
                }
            )
        elif match.group("em") is not None:
            result.append(
                {"type": "text", "text": match.group("em"), "marks": [{"type": "em"}]}
            )

        last_end = match.end()

    if last_end < len(text):
        remaining = text[last_end:]
        if remaining:
            result.append({"type": "text", "text": remaining})

    if not result and text:
        result.append({"type": "text", "text": text})

    return result


def parse_heading(line: str) -> dict[str, Any] | None:
    """Parse ``# heading`` line to ADF heading node.

    A bare ``##`` is an empty heading, which is what an empty ADF heading
    converts to, so it must come back as one.
    """
    match = re.match(r"^(#{1,6})(?:\s+(.*))?$", line)
    if not match:
        return None
    level = len(match.group(1))
    text = (match.group(2) or "").strip()
    node: dict[str, Any] = {"type": "heading", "attrs": {"level": level}}
    if text:
        node["content"] = parse_inline(text)
    return node


def parse_code_block(lines: list[str], start: int) -> tuple[dict[str, Any] | None, int]:
    """Parse fenced code block starting at *start*."""
    first_line = lines[start]
    match = re.match(r"^```(\w*)$", first_line)
    if not match:
        return None, 1

    language = match.group(1) or None
    code_lines: list[str] = []
    i = start + 1
    while i < len(lines):
        if lines[i].startswith("```"):
            i += 1
            break
        code_lines.append(lines[i])
        i += 1

    code_text = "\n".join(code_lines)
    block: dict[str, Any] = {
        "type": "codeBlock",
        "content": [{"type": "text", "text": code_text}],
    }
    if language:
        block["attrs"] = {"language": language}
    return block, i - start


def parse_table(lines: list[str], start: int) -> tuple[dict[str, Any] | None, int]:
    """Parse GFM-style table starting at *start*."""
    table_lines: list[str] = []
    i = start
    while i < len(lines) and re.match(r"^\|", lines[i]):
        table_lines.append(lines[i])
        i += 1

    if len(table_lines) < 2:
        return None, i - start

    rows: list[dict[str, Any]] = []
    for ri, tl in enumerate(table_lines):
        if re.match(r"^[\|\s\-:]+$", tl):
            continue
        tl_stripped = tl.strip().strip("|")
        raw_cells = re.split(r"(?<!\\)\|", tl_stripped)
        cells = [c.replace(r"\|", "|").strip() for c in raw_cells]
        is_header = ri == 0
        cell_type = "tableHeader" if is_header else "tableCell"
        row_cells = [_parse_table_cell(cell, cell_type) for cell in cells]
        rows.append({"type": "tableRow", "content": row_cells})

    if not rows:
        return None, i - start

    return {
        "type": "table",
        "attrs": {"isNumberColumnEnabled": False, "layout": "default"},
        "content": rows,
    }, i - start


def parse_blockquote(lines: list[str], start: int) -> tuple[dict[str, Any] | None, int]:
    """Parse blockquote lines starting with ``>``."""
    quote_lines: list[str] = []
    i = start

    while i < len(lines):
        line = lines[i]
        if line.startswith(">"):
            content = line[1:].lstrip(" ") if len(line) > 1 else ""
            quote_lines.append(content)
            i += 1
        elif line.strip() == "" and quote_lines:
            if i + 1 < len(lines) and lines[i + 1].startswith(">"):
                quote_lines.append("")
                i += 1
            else:
                break
        else:
            break

    if not quote_lines:
        return None, 0

    paragraphs: list[str] = []
    current_para: list[str] = []
    for line in quote_lines:
        if line == "":
            if current_para:
                paragraphs.append(" ".join(current_para))
                current_para = []
        else:
            current_para.append(line)
    if current_para:
        paragraphs.append(" ".join(current_para))

    return {
        "type": "blockquote",
        "content": [_create_paragraph(p) for p in paragraphs if p],
    }, i - start


def get_indent_level(line: str) -> int:
    """Get indentation level (each 2 spaces = 1 level)."""
    spaces = len(line) - len(line.lstrip())
    return spaces // 2


def parse_nested_bullet_list(
    lines: list[str], start: int, indent: int
) -> tuple[dict[str, Any] | None, int]:
    """Parse bullet list with nested items."""
    items: list[dict[str, Any]] = []
    i = start

    while i < len(lines):
        line = lines[i]
        line_indent = get_indent_level(line)
        stripped = line.lstrip()

        bullet_match = re.match(r"^[-*+]\s+(.+)$", stripped)
        if bullet_match and line_indent == indent:
            item_text = bullet_match.group(1)
            item_content: list[dict[str, Any]] = [_create_paragraph(item_text)]

            i += 1
            if i < len(lines):
                next_line = lines[i]
                next_indent = get_indent_level(next_line)
                next_stripped = next_line.lstrip()

                if next_indent > indent and re.match(r"^[-*+]\s", next_stripped):
                    nested, consumed = parse_nested_bullet_list(lines, i, next_indent)
                    if nested:
                        item_content.append(nested)
                    i += consumed
                elif next_indent > indent and re.match(r"^\d+\.\s", next_stripped):
                    nested, consumed = parse_nested_ordered_list(lines, i, next_indent)
                    if nested:
                        item_content.append(nested)
                    i += consumed

            items.append({"type": "listItem", "content": item_content})

        elif line.strip() == "":
            if i + 1 < len(lines):
                next_line = lines[i + 1]
                next_indent = get_indent_level(next_line)
                if next_indent >= indent and re.match(r"^[-*+]\s", next_line.lstrip()):
                    i += 1
                    continue
            break
        elif line_indent < indent:
            break
        else:
            break

    if not items:
        return None, 0
    return {"type": "bulletList", "content": items}, i - start


def parse_nested_ordered_list(
    lines: list[str], start: int, indent: int
) -> tuple[dict[str, Any] | None, int]:
    """Parse ordered list with nested items."""
    items: list[dict[str, Any]] = []
    i = start

    while i < len(lines):
        line = lines[i]
        line_indent = get_indent_level(line)
        stripped = line.lstrip()

        num_match = re.match(r"^\d+\.\s+(.+)$", stripped)
        if num_match and line_indent == indent:
            item_text = num_match.group(1)
            item_content: list[dict[str, Any]] = [_create_paragraph(item_text)]

            i += 1
            if i < len(lines):
                next_line = lines[i]
                next_indent = get_indent_level(next_line)
                next_stripped = next_line.lstrip()

                if next_indent > indent and re.match(r"^[-*+]\s", next_stripped):
                    nested, consumed = parse_nested_bullet_list(lines, i, next_indent)
                    if nested:
                        item_content.append(nested)
                    i += consumed
                elif next_indent > indent and re.match(r"^\d+\.\s", next_stripped):
                    nested, consumed = parse_nested_ordered_list(lines, i, next_indent)
                    if nested:
                        item_content.append(nested)
                    i += consumed

            items.append({"type": "listItem", "content": item_content})

        elif line.strip() == "":
            if i + 1 < len(lines):
                next_line = lines[i + 1]
                next_indent = get_indent_level(next_line)
                if next_indent >= indent and re.match(r"^\d+\.\s", next_line.lstrip()):
                    i += 1
                    continue
            break
        elif line_indent < indent:
            break
        else:
            break

    if not items:
        return None, 0
    return {"type": "orderedList", "content": items}, i - start


def collect_paragraph_lines(lines: list[str], start: int) -> tuple[list[str], int]:
    """Collect lines until blank line or special block.

    The first line is always taken: callers reach here only after every block
    parser declined it (e.g. ``#hashtag``), and consuming nothing would loop
    forever.
    """
    para_lines: list[str] = []
    i = start

    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            break

        next_line = lines[i + 1] if i + 1 < len(lines) else ""
        if i > start and (
            line.startswith("#")
            or line.startswith("```")
            or re.match(r"^[-*+]\s", line)
            or re.match(r"^\d+\.\s", line)
            or (line.startswith("|") and re.match(r"^[\|\s\-:]+$", next_line))
        ):
            break

        para_lines.append(line.strip())
        i += 1

    return para_lines, i - start


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _parse_table_cell(cell_str: str, cell_type: str) -> dict[str, Any]:
    """Parse one serialized GFM table cell into a ``tableCell``/``tableHeader``.

    Cells may carry an optional leading background-color comment and may hold
    multiple block children (paragraphs, lists, code blocks) separated by
    ``<br>`` by the ADF->Markdown converter.
    """
    remainder = cell_str
    attrs: dict[str, Any] = {}
    bg_match = _CELL_BG_RE.match(remainder)
    if bg_match:
        attrs["background"] = bg_match.group(1)
        remainder = remainder[bg_match.end() :]

    cell_lines = _BR_RE.split(remainder)
    blocks: list[dict[str, Any]] = []
    idx = 0

    while idx < len(cell_lines):
        line = cell_lines[idx]
        stripped = line.strip()
        if not stripped:
            idx += 1
            continue

        if stripped.startswith("```"):
            end = idx + 1
            while end < len(cell_lines) and not cell_lines[end].strip().startswith(
                "```"
            ):
                end += 1
            segment = list(cell_lines[idx : end + 1])
            segment[0] = segment[0].strip()
            if len(segment) > 1:
                segment[-1] = segment[-1].strip()
            block, consumed = parse_code_block(segment, 0)
            if block is None:
                blocks.append(_create_paragraph(stripped))
                idx += 1
            else:
                blocks.append(block)
                idx += max(consumed, 1)
            continue

        if re.match(r"^[-*+]\s+", line.lstrip()):
            nested, consumed = parse_nested_bullet_list(
                cell_lines, idx, get_indent_level(line)
            )
            if nested is None:
                blocks.append(_create_paragraph(stripped))
                idx += 1
            else:
                blocks.append(nested)
                idx += max(consumed, 1)
            continue

        if re.match(r"^\d+\.\s+", line.lstrip()):
            nested, consumed = parse_nested_ordered_list(
                cell_lines, idx, get_indent_level(line)
            )
            if nested is None:
                blocks.append(_create_paragraph(stripped))
                idx += 1
            else:
                blocks.append(nested)
                idx += max(consumed, 1)
            continue

        blocks.append(_create_paragraph(stripped))
        idx += 1

    if not blocks:
        blocks = [{"type": "paragraph", "content": []}]

    return {"type": cell_type, "attrs": attrs, "content": blocks}


def _create_paragraph(text: str) -> dict[str, Any]:
    """Create ADF paragraph with inline formatting."""
    return {"type": "paragraph", "content": parse_inline(text)}
