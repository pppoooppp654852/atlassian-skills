import base64

import pytest
from atlassian_tools.confluence_cli import extract_page_id
from atlassian_tools.confluence_client.url_resolver import resolve_tiny_url


def _tiny(page_id: int) -> str:
    raw = page_id.to_bytes((page_id.bit_length() + 7) // 8, byteorder="big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


@pytest.mark.parametrize("page_id", [1, 12345, 0x123456, 1234567890])
@pytest.mark.parametrize(
    "form",
    ["https://example.atlassian.net/wiki/x/{}", "/wiki/x/{}", "https://example.atlassian.net/wiki/x/{}?foo=bar"],
)
def test_tiny_url_decodes_to_page_id(form: str, page_id: int) -> None:
    assert resolve_tiny_url(form.format(_tiny(page_id))) == str(page_id)


@pytest.mark.parametrize("url", ["", "https://example.com/page/123", "/wiki/x/", "/wiki/x/A"])
def test_not_a_tiny_url(url: str) -> None:
    assert resolve_tiny_url(url) is None


def test_extract_page_id_resolves_tinyui() -> None:
    assert extract_page_id(f"https://example.atlassian.net/wiki/x/{_tiny(1234567890)}") == "1234567890"


def test_extract_page_id_standard_url_still_works() -> None:
    assert extract_page_id("12345") == "12345"
    assert (
        extract_page_id("https://x.atlassian.net/wiki/spaces/S/pages/12345/Title")
        == "12345"
    )
    assert extract_page_id("https://x.atlassian.net/wiki?pageId=67890") == "67890"
