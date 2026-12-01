"""CDX index of HTTP captures in the `cdx` tag tenant (kept on `memorious flush`).

Keys are `{request_id}/{timestamp}` (see `memorious.util.make_url_key`), sorted
by method, host, path and capture time. Values are CDXJ-style: `digest` is
`sha256:<content_hash>` of the body blob, `filename` the sidecar WARC path
relative to it (see `memorious.logic.warc`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Generator

from ftm_lakehouse.storage.tags import TagStore

from memorious.logic.warc import TS_FORMAT

DIGEST_PREFIX = "sha256:"


def cdx_key(request_id: str, ts: datetime) -> str:
    return f"{request_id}/{ts.strftime(TS_FORMAT)}"


def make_capture(
    url: str,
    method: str,
    status: int,
    mime: str | None,
    content_hash: str,
    filename: str,
    length: int,
    etag: str | None = None,
    last_modified: str | None = None,
) -> dict[str, Any]:
    return {
        "url": url,
        "method": method,
        "status": status,
        "mime": mime,
        "digest": f"{DIGEST_PREFIX}{content_hash}",
        "filename": filename,
        "offset": 0,
        "length": length,
        "etag": etag,
        "last_modified": last_modified,
    }


def put_capture(
    cdx: TagStore, request_id: str, ts: datetime, capture: dict[str, Any]
) -> None:
    cdx.put(cdx_key(request_id, ts), capture)


def iterate(
    cdx: TagStore, prefix: str | None = None
) -> Generator[tuple[str, dict[str, Any]], None, None]:
    """Iterate `(key, capture)` with the given key prefix, in key order."""
    for key in sorted(cdx.iterate_keys(prefix=prefix)):
        yield key, cdx.get(key)
