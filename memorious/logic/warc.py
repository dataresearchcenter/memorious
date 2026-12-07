"""WARC sidecars for archived HTTP responses.

The decoded body is an archive blob under its sha256 (`content_hash`). Each
capture adds a WARC file next to it (see `warc_path`) with a headers-only
`revisit` record, whose `WARC-Payload-Digest: sha256:<content_hash>` references
the body blob, and the `request` record.
"""

from __future__ import annotations

import io
from datetime import datetime
from typing import Any

import httpx
from banal import hash_data
from warcio.archiveiterator import ArchiveIterator
from warcio.statusandheaders import StatusAndHeaders
from warcio.warcwriter import WARCWriter

WARC_PREFIX = "warc"
"""Sidecar path prefix relative to the blob's archive directory"""

TS_FORMAT = "%Y%m%d%H%M%S"
"""14-digit capture timestamp (as in CDX)"""

# the body is stored decoded, `Content-Length` is set to its length
DROP_RESPONSE_HEADERS = {"content-encoding", "transfer-encoding", "content-length"}
# no credentials in the archive
DROP_REQUEST_HEADERS = {"authorization", "proxy-authorization", "cookie"}


def warc_path(request_id: str, ts: datetime) -> str:
    """Get the sidecar path (relative to the body blob) of a capture."""
    return f"{WARC_PREFIX}/{hash_data(request_id)}/{ts.strftime(TS_FORMAT)}.warc.gz"


def build_warc(
    response: httpx.Response, content_hash: str, length: int, ts: datetime
) -> bytes:
    """Build the sidecar WARC of a response whose body (`length` bytes) is
    archived under `content_hash`, captured at `ts` (UTC)."""
    url = str(response.url)
    date = ts.strftime("%Y-%m-%dT%H:%M:%SZ")
    out = io.BytesIO()
    writer = WARCWriter(out, gzip=True, warc_version="1.1")

    resp_headers = [
        (k, v)
        for k, v in response.headers.items()
        if k.lower() not in DROP_RESPONSE_HEADERS
    ]
    resp_headers.append(("Content-Length", str(length)))
    revisit = writer.create_warc_record(
        url,
        "revisit",
        http_headers=StatusAndHeaders(
            f"{response.status_code} {response.reason_phrase}",
            resp_headers,
            protocol="HTTP/1.1",
        ),
        warc_headers_dict={"WARC-Date": date},
    )
    revisit.rec_headers.add_header("WARC-Profile", writer.REVISIT_PROFILE_1_1)
    revisit.rec_headers.add_header("WARC-Payload-Digest", f"sha256:{content_hash}")
    writer.write_record(revisit)

    # the request that was actually sent (after redirects, with client headers)
    request = response.request
    req_headers = [
        (k, v)
        for k, v in request.headers.items()
        if k.lower() not in DROP_REQUEST_HEADERS
    ]
    request_record = writer.create_warc_record(
        str(request.url),
        "request",
        payload=io.BytesIO(request.read()),  # redirected requests are streams
        http_headers=StatusAndHeaders(
            f"{request.method} {request.url.raw_path.decode('ascii')} HTTP/1.1",
            req_headers,
            is_http_request=True,
        ),
        warc_headers_dict={
            "WARC-Date": date,
            "WARC-Concurrent-To": revisit.rec_headers.get_header("WARC-Record-ID"),
        },
    )
    writer.write_record(request_record)
    return out.getvalue()


def read_warc(data: bytes) -> dict[str, Any]:
    """Read the response state (as `ContextHttpResponse.serialize()`, without
    `content_hash`) from a sidecar WARC."""
    for record in ArchiveIterator(io.BytesIO(data)):
        if record.rec_type in ("revisit", "response"):
            http = record.http_headers
            return {
                "status_code": int(http.get_statuscode()),
                "url": record.rec_headers.get_header("WARC-Target-URI"),
                "headers": {k.lower(): v for k, v in http.headers},
                "retrieved_at": record.rec_headers.get_header("WARC-Date"),
            }
    raise ValueError("No response record in WARC")
