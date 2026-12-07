"""
Confluence Wiki API Client

A Python utility module for accessing Confluence Cloud REST API v2.
Provides simple methods for retrieving and updating wiki pages.

Documentation: https://developer.atlassian.com/cloud/confluence/rest/v2/intro/
"""

from .client import ConfluenceClient
from .commands import ConfluenceCommands, ContentReductionError
from .converter_adf import adf_to_markdown, markdown_to_adf
from .exceptions import (
    AuthenticationError,
    ConfluenceAPIError,
    ConversionError,
    NotFoundError,
    PermissionError,
    VersionConflictError,
)
from .storage import PageStorage

__version__ = "0.4.0"

__all__ = [
    "ConfluenceClient",
    "PageStorage",
    "ConfluenceCommands",
    "ContentReductionError",
    "ConfluenceAPIError",
    "AuthenticationError",
    "PermissionError",
    "NotFoundError",
    "VersionConflictError",
    "ConversionError",
    "adf_to_markdown",
    "markdown_to_adf",
]
