from __future__ import annotations

import json
from typing import Any


def emit_json(type_: str, data: Any) -> None:
    print(json.dumps({"type": type_, "data": data}, ensure_ascii=False))


def emit_error(kind: str, **extra: Any) -> None:
    emit_json("error", {"kind": kind, **extra})
