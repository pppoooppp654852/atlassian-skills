"""
Page layout and formatting control for Confluence pages.

Supports:
- Page width (full/default/narrow)
- Table layout (full-width/default)
- Column width ratios via frontmatter
"""

import contextlib
import re
from typing import Any


def parse_frontmatter(markdown: str) -> tuple[dict[str, Any], str]:
    """Extract YAML-like frontmatter from markdown (simple key: value parser).

    Supports flat and one-level nested keys. No external YAML dependency.

    Args:
        markdown: Markdown text (may start with --- frontmatter ---)

    Returns:
        (frontmatter_dict, remaining_markdown)
    """
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n", markdown, re.DOTALL)
    if not match:
        return {}, markdown

    fm: dict[str, Any] = {}
    current_section: dict[str, Any] | None = None

    for line in match.group(1).split("\n"):
        line = line.rstrip()
        if not line or line.startswith("#"):
            continue

        # Nested key (indented)
        if line.startswith("  ") and current_section is not None:
            m = re.match(r"^\s+(\w+):\s*(.*)", line)
            if m:
                key, val = m.group(1), m.group(2).strip().strip('"').strip("'")
                # Try to parse as list [a, b, c]
                list_match = re.match(r"^\[(.+)\]$", val)
                if list_match:
                    items = [
                        x.strip().strip('"').strip("'")
                        for x in list_match.group(1).split(",")
                    ]
                    # Try int conversion
                    with contextlib.suppress(ValueError):
                        items = [int(x) for x in items]
                    current_section[key] = items
                else:
                    current_section[key] = val
            continue

        # Top-level key
        m = re.match(r"^(\w+):\s*(.*)", line)
        if m:
            key, val = m.group(1), m.group(2).strip().strip('"').strip("'")
            if not val:
                # Section header (next lines are nested)
                current_section = {}
                fm[key] = current_section
            else:
                fm[key] = val
                current_section = None

    remaining = markdown[match.end() :]
    return fm, remaining


def build_page_layout_props(
    width: str = "full",
) -> dict[str, Any] | None:
    """Build the page appearance properties for Confluence v1 API.

    Note: v2 API does not support layout properties. Use v1 API endpoint:
    PUT /wiki/rest/api/content/{id}/property/content-appearance-published

    Args:
        width: "full", "default", or "fixed" (narrow)

    Returns:
        Property dict, or None if default (no change needed)
    """
    width_map = {
        "full": "full-width",
        "default": "default",
        "narrow": "fixed",
        "fixed": "fixed",
        "full-width": "full-width",
    }

    value = width_map.get(width, "default")
    if value == "default":
        return None

    return {
        "key": "content-appearance-published",
        "value": {"contentWidth": value},
    }


def apply_table_layout(
    adf: dict[str, Any],
    layout: str = "full-width",
    colwidths: list[int] | None = None,
    overwrite: bool = True,
) -> dict[str, Any]:
    """Apply table layout settings to all tables in ADF.

    Args:
        adf: ADF document
        layout: "full-width" or "default"
        colwidths: Optional column width ratios (applied to matching tables)

    Returns:
        Modified ADF document
    """
    for node in adf.get("content", []):
        if node.get("type") == "table":
            # Set layout attribute (only on new tables unless overwrite)
            if "attrs" not in node:
                node["attrs"] = {}
            if overwrite or "layout" not in node["attrs"]:
                node["attrs"]["layout"] = layout

            # Apply column widths if provided and column count matches
            if colwidths:
                rows = node.get("content", [])
                if rows:
                    first_row = rows[0]
                    col_count = len(first_row.get("content", []))
                    if col_count == len(colwidths):
                        node["attrs"]["colwidths"] = colwidths

    return adf


def extract_layout_from_frontmatter(
    frontmatter: dict[str, Any],
) -> dict[str, Any]:
    """Extract Confluence layout settings from frontmatter.

    Supports:
        confluence:
          id: "123456"
          width: full
          table:
            layout: full-width
            colwidths: [12, 10, 40, 38]

    Returns:
        Dict with width, table_layout, colwidths, page_id
    """
    conf = frontmatter.get("confluence", {})
    if not isinstance(conf, dict):
        return {}

    table = conf.get("table", {})
    if not isinstance(table, dict):
        table = {}

    return {
        "page_id": conf.get("id"),
        "width": conf.get("width", "full"),
        "table_layout": table.get("layout", "full-width"),
        "colwidths": table.get("colwidths"),
    }
