import base64
import re


def resolve_tiny_url(url: str) -> str | None:
    match = re.search(r"/wiki/x/([A-Za-z0-9_-]+)", url)
    if not match:
        return None
    encoded = match.group(1)
    try:
        raw = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
    except ValueError:
        return None
    return str(int.from_bytes(raw, byteorder="big"))
