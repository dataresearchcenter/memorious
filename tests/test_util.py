import pytest
from anystore.util import validate_relative_uri

from memorious.util import make_url_key


@pytest.mark.parametrize(
    "url",
    [
        "https://web.archive.org/web/20261007183542/https://www.epa.gov/a.pdf",
        "https://example.org/a%2F..%2Fb.pdf",
        "https://example.org/./a//b/",
    ],
)
def test_make_url_key_valid(url):
    """A nested url or dot segments in the path still make a valid key."""
    key = make_url_key(url)
    assert validate_relative_uri(key) == key


def test_make_url_key():
    key = make_url_key("https://example.org/a/b.pdf?page=2")
    assert key.startswith("GET/example.org/a/b.pdf/")
    assert key != make_url_key("https://example.org/a/b.pdf?page=3")
    assert make_url_key("https://example.org/a//b") != make_url_key(
        "https://example.org/a/b"
    )
