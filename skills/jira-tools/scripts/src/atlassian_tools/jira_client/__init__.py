"""
Jira API Client

A Python utility module for accessing Jira Cloud REST API v3.
Provides simple methods for creating, updating, and managing issues.

Documentation: https://developer.atlassian.com/cloud/jira/platform/rest/v3/intro/
"""

from .client import JiraClient
from .commands import JiraCommands
from .exceptions import (
    AuthenticationError,
    ConflictError,
    JiraAPIError,
    NotFoundError,
    PermissionError,
    ValidationError,
)
from .storage import IssueStorage

__version__ = "0.1.0"

__all__ = [
    "JiraClient",
    "JiraCommands",
    "IssueStorage",
    "JiraAPIError",
    "AuthenticationError",
    "PermissionError",
    "NotFoundError",
    "ValidationError",
    "ConflictError",
]
