import os
from pathlib import Path


def resolve_storage_path(args_output_dir: str | None, content_type: str) -> str:
    if args_output_dir:
        base = Path(args_output_dir).resolve()
    elif os.getenv("ATLASSIAN_STORAGE_ROOT"):
        base = Path(os.getenv("ATLASSIAN_STORAGE_ROOT")).resolve()
    else:
        base = Path("./.atlassian").resolve()

    return str(base / content_type)
