"""Shared output formatters for CLI commands.

The `{type, data}` JSON envelope is documented in SKILL.md under
"JSON output schemas". Keeping the two helper functions here (instead
of duplicating them in confluence_cli.py and jira_cli.py) makes the
envelope shape one source of truth.

Envelope `type` and error `kind` values live as inline strings at the
CLI call sites and in SKILL.md. They are not re-exported as module
constants: without `typing.Literal[...]` enforcement, a TYPE_*
constant only masquerades as a typed string. The canonical list is
SKILL.md; anyone adding a new value updates both the emit call and
the doc table.
"""

from __future__ import annotations

import json
from typing import Any


def emit_json(type_: str, data: Any) -> None:
    """Print a `{type, data}` envelope on stdout.

    Emits exactly one line so agents can take ``.splitlines()[-1]`` and
    call ``json.loads``. UTF-8 content is preserved verbatim
    (``ensure_ascii=False``); escaping would defeat the point for
    Chinese / Japanese / emoji content stored in Confluence pages.
    """
    print(json.dumps({"type": type_, "data": data}, ensure_ascii=False))


def emit_error(kind: str, **extra: Any) -> None:
    """Print an error envelope.

    `kind` is required; additional fields (page_id, issue_key, message,
    ...) are merged into `data`. Callers do not need to spell out the
    `{"kind": ..., "message": ...}` dict shape at every error site.
    """
    emit_json("error", {"kind": kind, **extra})
