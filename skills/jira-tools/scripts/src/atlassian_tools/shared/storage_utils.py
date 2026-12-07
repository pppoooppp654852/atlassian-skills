"""
Storage path resolution utilities

Provides consistent path resolution for CLI tools with configurable storage locations.
"""

import os
from pathlib import Path


def resolve_storage_path(args_output_dir: str | None, content_type: str) -> str:
    """
    Resolve storage path with precedence: CLI arg > env var > default

    Args:
        args_output_dir: --output-dir CLI argument (or None)
        content_type: Subdirectory for content type (e.g., "confluence/pages", "jira/issues")

    Returns:
        Absolute path to storage directory as string
    """
    if args_output_dir:
        base = Path(args_output_dir).resolve()
    elif os.getenv("ATLASSIAN_STORAGE_ROOT"):
        base = Path(os.getenv("ATLASSIAN_STORAGE_ROOT")).resolve()
    else:
        base = Path("./.atlassian").resolve()

    return str(base / content_type)
