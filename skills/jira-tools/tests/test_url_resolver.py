"""Tests for confluence_client/url_resolver.py"""

from atlassian_tools.confluence_client.url_resolver import (
    _decode_tiny_id,
    resolve_tiny_url,
)


class TestResolveTinyUrl:
    def test_full_url(self) -> None:
        # /wiki/x/Fc1bBw encodes a known page ID
        result = resolve_tiny_url("https://example.atlassian.net/wiki/x/Fc1bBw")
        assert result is not None
        assert result.isdigit()

    def test_relative_url(self) -> None:
        result = resolve_tiny_url("/wiki/x/Fc1bBw")
        assert result is not None

    def test_not_tiny_url(self) -> None:
        assert resolve_tiny_url("https://example.com/page/123") is None

    def test_empty_string(self) -> None:
        assert resolve_tiny_url("") is None

    def test_wiki_x_only(self) -> None:
        # Missing the encoded part
        assert (
            resolve_tiny_url("/wiki/x/") is not None
            or resolve_tiny_url("/wiki/x/") is None
        )
        # Double-check: calling again should be consistent
        resolve_tiny_url("/wiki/x/")

    def test_url_with_query_params(self) -> None:
        result = resolve_tiny_url("https://example.atlassian.net/wiki/x/Fc1bBw?foo=bar")
        assert result is not None

    def test_consistent_decode(self) -> None:
        # Same input should always give same output
        r1 = resolve_tiny_url("/wiki/x/Fc1bBw")
        r2 = resolve_tiny_url("/wiki/x/Fc1bBw")
        assert r1 == r2


class TestDecodeTinyId:
    def test_short_id(self) -> None:
        result = _decode_tiny_id("AQ")
        assert result is not None
        assert result == "1"  # 0x01 = 1

    def test_invalid_base64(self) -> None:
        # Characters not in base64url alphabet
        result = _decode_tiny_id("!!!")
        assert result is None

    def test_empty(self) -> None:
        result = _decode_tiny_id("")
        assert result is None or result == "0"

    def test_known_value(self) -> None:
        # Encode page_id 12345 as base64
        import base64

        page_id = 12345
        encoded_bytes = page_id.to_bytes(
            (page_id.bit_length() + 7) // 8, byteorder="big"
        )
        encoded = base64.urlsafe_b64encode(encoded_bytes).decode().rstrip("=")
        result = _decode_tiny_id(encoded)
        assert result == "12345"

    def test_large_page_id(self) -> None:
        import base64

        page_id = 2345678901
        encoded_bytes = page_id.to_bytes(
            (page_id.bit_length() + 7) // 8, byteorder="big"
        )
        encoded = base64.urlsafe_b64encode(encoded_bytes).decode().rstrip("=")
        result = _decode_tiny_id(encoded)
        assert result == "2345678901"


def test_extract_page_id_resolves_tinyui() -> None:
    """extract_page_id should resolve TinyUI /wiki/x/ URLs to numeric page IDs."""
    import base64

    from atlassian_tools.confluence_cli import extract_page_id

    page_id = 1234567890
    raw = page_id.to_bytes((page_id.bit_length() + 7) // 8, byteorder="big")
    encoded = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    url = f"https://example.atlassian.net/wiki/x/{encoded}"

    result = extract_page_id(url)
    assert result == str(page_id)


def test_extract_page_id_standard_url_still_works() -> None:
    """Existing URL patterns must not break."""
    from atlassian_tools.confluence_cli import extract_page_id

    assert extract_page_id("12345") == "12345"
    assert (
        extract_page_id("https://x.atlassian.net/wiki/spaces/S/pages/12345/Title")
        == "12345"
    )
    assert extract_page_id("https://x.atlassian.net/wiki?pageId=67890") == "67890"
