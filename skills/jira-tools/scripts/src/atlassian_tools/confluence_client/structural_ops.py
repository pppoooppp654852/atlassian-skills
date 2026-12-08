from typing import Any

from .converter_adf import markdown_to_adf


def _find_by_type(node: dict[str, Any], ntype: str) -> list[dict[str, Any]]:
    found = [node] if node.get("type") == ntype else []
    for child in node.get("content") or []:
        found.extend(_find_by_type(child, ntype))
    return found


def _paragraph(text: str) -> dict[str, Any]:
    blocks = markdown_to_adf(text)["content"]
    if len(blocks) == 1 and blocks[0]["type"] == "paragraph":
        return blocks[0]
    return {"type": "paragraph", "content": [{"type": "text", "text": text}] if text else []}


def add_table_row(
    adf: dict[str, Any],
    values: list[str],
    table_index: int = 0,
    row_index: int = -1,
) -> dict[str, Any]:
    tables = _find_by_type(adf, "table")
    if table_index >= len(tables):
        raise IndexError(
            f"Table index {table_index} out of range ({len(tables)} tables)"
        )

    table = tables[table_index]
    rows = table.get("content", [])

    new_row = {
        "type": "tableRow",
        "content": [
            {"type": "tableCell", "content": [_paragraph(v)]} for v in values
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
    lists = _find_by_type(adf, list_type)
    if list_index >= len(lists):
        raise IndexError(
            f"List index {list_index} out of range ({len(lists)} {list_type}s)"
        )

    target_list = lists[list_index]
    content = target_list.get("content", [])

    for item_text in items:
        content.append({"type": "listItem", "content": [_paragraph(item_text)]})

    return adf


def _heading_plain_text(node: dict[str, Any]) -> str:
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
    try:
        return int(node.get("attrs", {}).get("level", 1))
    except (TypeError, ValueError):
        return 1


def _find_heading_index(
    doc_content: list[dict[str, Any]], heading_text: str
) -> int:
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
    doc_content = adf.setdefault("content", [])
    insert_idx = _find_heading_index(doc_content, heading_text)
    insert_pos = insert_idx + 1 if after else insert_idx

    new_nodes = markdown_to_adf(content_markdown)["content"]
    doc_content[insert_pos:insert_pos] = new_nodes
    return adf


def replace_section(
    adf: dict[str, Any],
    heading_text: str,
    content_markdown: str,
    keep_heading: bool = True,
    full_width_tables: bool = True,
) -> dict[str, Any]:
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
    valid_types = ("info", "warning", "note", "tip")
    if panel_type not in valid_types:
        raise ValueError(f"Panel type must be one of {valid_types}, got '{panel_type}'")

    panel_node = {
        "type": "bodiedExtension",
        "attrs": {
            "extensionKey": panel_type,
            "extensionType": "com.atlassian.confluence.macro.core",
        },
        "content": [_paragraph(text)],
    }

    adf.get("content", []).append(panel_node)
    return adf


def append_to_code(
    adf: dict[str, Any],
    lines: str,
    code_index: int = 0,
) -> dict[str, Any]:
    code_blocks = _find_by_type(adf, "codeBlock")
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
    expand_node = {"type": "expand", "attrs": {"title": title}, "content": [_paragraph(body_text)]}
    adf.get("content", []).append(expand_node)
    return adf


def add_rule(adf: dict[str, Any]) -> dict[str, Any]:
    adf.get("content", []).append({"type": "rule"})
    return adf


