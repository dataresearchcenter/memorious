import io
import uuid
from datetime import datetime, timezone
from hashlib import sha256

from warcio.archiveiterator import ArchiveIterator

from memorious.logic import cdx
from memorious.logic.warc import read_warc
from memorious.util import make_url_key


def _records(data: bytes) -> list:
    records = []
    for record in ArchiveIterator(io.BytesIO(data)):
        records.append((record.rec_type, record.rec_headers, record.http_headers))
    return records


def test_fetch_stores_body_and_warc(http, httpbin_url):
    http.client.headers["Cookie"] = "secret=1"
    response = http.get(f"{httpbin_url}/gzip", auth=("user", "pass"))
    content_hash = response.content_hash

    # the body blob is the decoded content, keyed by its sha256
    assert response.json["gzipped"] is True
    assert content_hash == sha256(response.raw).hexdigest()

    # the CDX capture and the HTTP cache tag reference the WARC sidecar
    captures = list(cdx.iterate(http.context.cdx, f"{response.request_id}/"))
    assert len(captures) == 1
    _, capture = captures[0]
    assert capture["digest"] == f"sha256:{content_hash}"
    assert capture["status"] == 200
    assert capture["mime"] == "application/json"
    pointer = http.context.get_tag(response.request_id)
    assert pointer["filename"] == capture["filename"]
    assert pointer["content_hash"] == content_hash

    warc = http.context.archive.get_data(content_hash, capture["filename"])
    assert len(warc) == capture["length"]
    (rtype, rheaders, rhttp), (qtype, qheaders, qhttp) = _records(warc)
    assert rtype == "revisit"
    assert rheaders.get_header("WARC-Payload-Digest") == f"sha256:{content_hash}"
    assert rheaders.get_header("WARC-Profile").endswith("identical-payload-digest")
    assert rhttp.get_header("Content-Encoding") is None
    assert rhttp.get_header("Content-Length") == str(len(response.raw))
    assert qtype == "request"
    assert qheaders.get_header("WARC-Concurrent-To") == rheaders.get_header(
        "WARC-Record-ID"
    )
    assert qhttp.get_header("Authorization") is None
    assert qhttp.get_header("Cookie") is None

    state = read_warc(warc)
    assert state["status_code"] == 200
    assert state["url"] == f"{httpbin_url}/gzip"
    assert state["headers"]["content-type"] == "application/json"


def test_conditional_request_from_warc(http, httpbin_url):
    url = f"{httpbin_url}/etag/{uuid.uuid4().hex}"
    first = http.get(url)
    assert first.status_code == 200

    second = http.get(url)
    # 304: response state restored from the WARC sidecar
    assert second._response is None
    assert second.status_code == 200
    assert second.content_hash == first.content_hash
    assert second.headers["etag"] == first.headers["etag"]
    assert second.raw == first.raw
    # a 304 is not a new capture
    assert len(list(cdx.iterate(http.context.cdx, f"{first.request_id}/"))) == 1


def test_legacy_tag_migrates_on_304(http, httpbin_url):
    """A revalidated memorious <= 4.2 HTTP cache tag gets a WARC sidecar and a
    CDX capture, and is replaced by the new tag."""
    etag = uuid.uuid4().hex
    url = f"{httpbin_url}/etag/{etag}"
    request_id = make_url_key(url)
    body = b'{"legacy": true}'
    content_hash = http.context.store_data(body)
    # as stored by `ContextHttpResponse.serialize()` before the WARC sidecars
    legacy = {
        "request_id": request_id,
        "status_code": 200,
        "url": url,
        "content_hash": content_hash,
        "encoding": None,
        "headers": {"content-type": "application/json", "etag": f'"{etag}"'},
        "retrieved_at": None,
    }
    http.context.set_tag(request_id, legacy)

    response = http.get(url)
    # 304 against the legacy tag's validators, served from the archive
    assert response._response is None
    assert response.status_code == 200
    assert response.content_hash == content_hash
    assert response.raw == body
    assert response.retrieved_at is not None

    captures = list(cdx.iterate(http.context.cdx, f"{request_id}/"))
    assert len(captures) == 1
    _, capture = captures[0]
    assert capture["url"] == url
    assert capture["mime"] == "application/json"
    tag = http.context.get_tag(request_id)
    assert tag["filename"] == capture["filename"]
    assert tag["etag"] == f'"{etag}"'
    warc = http.context.archive.get_data(content_hash, capture["filename"])
    (rtype, rheaders, rhttp), (qtype, *_) = _records(warc)
    assert rtype == "revisit"
    assert rheaders.get_header("WARC-Payload-Digest") == f"sha256:{content_hash}"
    assert rhttp.get_header("Content-Length") == str(len(body))
    assert qtype == "request"

    # from now on the new tag is used
    again = http.get(url)
    assert again._response is None
    assert again.raw == body
    assert len(list(cdx.iterate(http.context.cdx, f"{request_id}/"))) == 1


def test_legacy_tag_without_validators_refetches(http, httpbin_url):
    url = f"{httpbin_url}/etag/{uuid.uuid4().hex}"
    first = http.get(url)
    legacy = first.serialize()
    legacy["headers"] = {
        k: v for k, v in legacy["headers"].items() if k not in ("etag", "last-modified")
    }
    http.context.set_tag(first.request_id, legacy)

    second = http.get(url)
    assert second._response is not None
    assert second.status_code == 200
    assert second.content_hash == first.content_hash
    assert http.context.get_tag(first.request_id)["filename"]


def test_tag_without_archived_body_refetches(http, httpbin_url):
    url = f"{httpbin_url}/etag/{uuid.uuid4().hex}"
    first = http.get(url)
    tag = http.context.get_tag(first.request_id)
    http.context.set_tag(first.request_id, {**tag, "content_hash": "0" * 64})

    second = http.get(url)
    # no conditional request, so no 304 without a body to serve
    assert second._response is not None
    assert second.status_code == 200
    assert second.content_hash == first.content_hash
    assert http.context.get_tag(first.request_id)["content_hash"] == first.content_hash


def test_unrequested_304_is_not_cached(http, httpbin_url):
    """A 304 that memorious didn't ask for is not served from the cache tag."""
    url = f"{httpbin_url}/etag/{uuid.uuid4().hex}"
    http.cache = False
    first = http.get(url)
    second = http.get(url, headers={"If-None-Match": first.headers["etag"]})
    assert second._response is not None
    assert second.status_code == 304


def test_no_cache_tag_without_http_cache(http, httpbin_url):
    http.cache = False
    response = http.get(f"{httpbin_url}/etag/{uuid.uuid4().hex}")
    assert response.content_hash
    assert http.context.get_tag(response.request_id) is None
    # the capture is indexed regardless
    assert list(cdx.iterate(http.context.cdx, f"{response.request_id}/"))


def test_cdx_iterate(context):
    store = context.cdx
    prefix = f"GET/{uuid.uuid4().hex}.example.org"
    t1 = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    t2 = datetime(2026, 1, 3, tzinfo=timezone.utc)
    for request_id, ts in [
        (f"{prefix}/b/1", t1),
        (f"{prefix}/a/1", t2),
        (f"{prefix}/a/1", t1),
    ]:
        capture = cdx.make_capture(
            request_id, "GET", 200, None, "0" * 64, "warc/x.warc.gz", 1
        )
        cdx.put_capture(store, request_id, ts, capture)

    keys = [k for k, _ in cdx.iterate(store, prefix)]
    assert keys == [
        f"{prefix}/a/1/20260102030405",
        f"{prefix}/a/1/20260103000000",
        f"{prefix}/b/1/20260102030405",
    ]
    assert [k for k, _ in cdx.iterate(store, f"{prefix}/b/")] == keys[2:]
