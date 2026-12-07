"""
TinyUI URL resolver for Confluence.

Decodes /wiki/x/{base64_id} short URLs to numeric page IDs.
"""

import base64
import re


def resolve_tiny_url(url: str) -> str | None:
    """Decode a Confluence TinyUI URL to a page ID.

    Handles URLs like:
        https://domain.atlassian.net/wiki/x/Fc1bBw
        /wiki/x/Fc1bBw

    Args:
        url: Full or relative TinyUI URL

    Returns:
        Page ID string, or None if not a valid TinyUI URL
    """
    match = re.search(r"/wiki/x/([A-Za-z0-9_-]+)", url)
    if not match:
        return None

    encoded = match.group(1)
    return _decode_tiny_id(encoded)


def _decode_tiny_id(encoded: str) -> str | None:
    """Decode a TinyUI base64 ID to numeric page ID.

    Confluence TinyUI uses a modified base64 encoding where the
    bytes represent a big-endian integer (the page ID).
    """
    # Add padding if needed
    padded = encoded + "=" * (4 - len(encoded) % 4) if len(encoded) % 4 else encoded

    try:
        decoded_bytes = base64.urlsafe_b64decode(padded)
    except Exception:
        return None

    if not decoded_bytes:
        return None

    # Convert bytes to integer (big-endian)
    page_id = int.from_bytes(decoded_bytes, byteorder="big")
    return str(page_id)
