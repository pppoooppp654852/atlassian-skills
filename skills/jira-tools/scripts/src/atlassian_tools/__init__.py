"""Atlassian Tools - Confluence wiki and Jira issue management."""

from importlib.metadata import PackageNotFoundError, version as _dist_version

try:
    # ``pyproject.toml`` is the single source of truth. Deriving it here keeps
    # the reported version from drifting behind what uvx/uv actually installed.
    __version__ = _dist_version("atlassian-tools")
except PackageNotFoundError:  # bare source checkout, package not installed
    __version__ = "0.0.0"
