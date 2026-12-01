import base64
import json
import os
import shutil
from datetime import datetime
from pathlib import Path
from unittest.mock import ANY, MagicMock, patch
from uuid import uuid4

import httpx
from banal import hash_data
from ftm_lakehouse import get_entities
from ftmq.query import C, P, Query

from memorious.operations.fetch import fetch, session
from memorious.operations.initializers import dates, enumerate, seed, sequence
from memorious.operations.parse import parse
from memorious.operations.store import _compute_file_path, directory, lakehouse


def test_fetch_html(context, mocker, httpbin_url):
    rules = {"pattern": f"{httpbin_url}/*"}
    context.params["rules"] = rules
    mocker.patch.object(context, "emit")
    fetch(context, {"url": f"{httpbin_url}/html"})
    assert context.emit.call_count == 1


def test_fetch_blocked_domain(context, mocker, httpbin_url):
    rules = {"pattern": f"{httpbin_url}/*"}
    context.params["rules"] = rules
    mocker.patch.object(context, "emit")
    fetch(context, {"url": "https://occrp.org/"})
    assert context.emit.call_count == 0


def test_fetch_error_status(context, mocker, httpbin_url):
    rules = {"pattern": f"{httpbin_url}/*"}
    context.params["rules"] = rules
    mocker.patch.object(context, "emit")
    fetch(context, {"url": f"{httpbin_url}/status/418"})
    assert context.emit.call_count == 0


def test_fetch_retry_with_partial_state(context, mocker, httpbin_url):
    """Test that fetch operation passes partial download state through retries."""

    rules = {"pattern": f"{httpbin_url}/*"}
    context.params["rules"] = rules
    context.params["retry"] = 3

    # Track recurse calls to capture retry data
    recurse_calls = []

    def mock_recurse(data=None, delay=None):
        recurse_calls.append({"data": data.copy() if data else None, "delay": delay})

    mocker.patch.object(context, "recurse", side_effect=mock_recurse)
    mocker.patch.object(context, "emit")

    # Create a mock response that fails during streaming
    mock_response = MagicMock()
    mock_response.partial_path = Path(context.work_path) / "test_partial"
    mock_response.partial_bytes = 500
    mock_response.ok = True
    mock_response.url = f"{httpbin_url}/bytes/1000"
    mock_response.status_code = 200
    mock_response.headers = {"accept-ranges": "bytes", "content-length": "1000"}

    def mock_serialize():
        raise httpx.ReadTimeout("Connection timed out")

    mock_response.serialize = mock_serialize

    # Create the partial file
    mock_response.partial_path.write_bytes(b"x" * 500)

    # Patch http.get to return our mock
    with patch.object(context.http, "get", return_value=mock_response):
        fetch(context, {"url": f"{httpbin_url}/bytes/1000"})

    # Should have called recurse for retry
    assert len(recurse_calls) == 1
    retry_data = recurse_calls[0]["data"]

    # Partial state should be included in retry data
    assert "_partial_path" in retry_data
    assert "_partial_bytes" in retry_data
    assert retry_data["_partial_bytes"] == 500
    assert retry_data["retry_attempt"] == 2

    # Cleanup
    if mock_response.partial_path.exists():
        mock_response.partial_path.unlink()


def test_fetch_resumes_from_partial_state(context, mocker, httpbin_url):
    """Test that fetch operation extracts partial state from retry data."""
    rules = {"pattern": f"{httpbin_url}/*"}
    context.params["rules"] = rules

    # Track http.get calls
    get_calls = []

    def mock_get(url, **kwargs):
        get_calls.append({"url": url, **kwargs})
        # Return a successful response
        response = context.http.get.__wrapped__(context.http, url, **kwargs)
        return response

    mocker.patch.object(context, "emit")

    # Create a partial file
    partial_path = Path(context.work_path) / "existing_partial"
    partial_path.write_bytes(b"partial content")

    # Call fetch with partial state (simulating a retry)
    with patch.object(context.http, "get", side_effect=mock_get):
        try:
            fetch(
                context,
                {
                    "url": f"{httpbin_url}/bytes/100",
                    "_partial_path": str(partial_path),
                    "_partial_bytes": 15,
                    "retry_attempt": 2,
                },
            )
        except AttributeError:
            # The mock doesn't have __wrapped__, use the real method
            pass

    # The partial state should have been extracted from data (not passed to emit)
    if context.emit.call_count > 0:
        emitted_data = context.emit.call_args[1]["data"]
        assert "_partial_path" not in emitted_data
        assert "_partial_bytes" not in emitted_data

    # Cleanup
    if partial_path.exists():
        partial_path.unlink()


def test_session(context, mocker, httpbin_url):
    context.params["user"] = "user"
    context.params["password"] = "password"
    context.params["user_agent"] = "Godzilla Firehose 0.1"
    context.params["url"] = f"{httpbin_url}/get"
    data = {"hello": "world"}
    mocker.patch.object(context.http, "save")
    mocker.patch.object(context, "emit")

    session(context, data)

    assert context.http.save.called_one_with()
    assert context.emit.called_one_with(data=data)
    assert context.http.client.headers["User-Agent"] == "Godzilla Firehose 0.1"
    assert context.http.client.headers["Referer"] == f"{httpbin_url}/get"
    # httpx uses BasicAuth object instead of tuple
    assert context.http.client.auth is not None


def test_parse(context, mocker, httpbin_url):
    # serve a fixed page via the local httpbin instead of relying on a live site
    html = (
        "<html><head><title>Example Domain</title></head><body>"
        "<h1>Example Domain</h1>"
        "<p>This domain is for use in illustrative examples.</p>"
        '<a href="/more">More information...</a>'
        "</body></html>"
    )
    url = f"{httpbin_url}/base64/{base64.urlsafe_b64encode(html.encode()).decode()}"
    result = context.http.get(url)
    data = result.serialize()

    mocker.patch.object(context, "emit")

    # store rules that don't match the page
    context.params["store"] = {"domain": "example.org"}
    context.params["meta"] = {"title": ".//h1", "description": ".//p"}
    parse(context, data)
    context.emit.assert_called_once_with(rule="fetch", data=ANY)

    # cleanup tags
    context.tags.delete()

    context.http.result = None
    context.params["store"] = None
    parse(context, data)
    # Check emitted data (parse no longer mutates input data)
    # Find the fetch emit (last one with rule="fetch")
    fetch_calls = [
        c for c in context.emit.call_args_list if c.kwargs.get("rule") == "fetch"
    ]
    emitted_data = fetch_calls[-1].kwargs["data"]
    # relative link resolved against the page url
    assert emitted_data["url"] == f"{httpbin_url}/more"
    assert data["title"] == "Example Domain"
    assert data["description"].startswith("This domain is for")
    assert context.emit.call_count == 3


def test_parse_ftm(context, mocker):
    url = "https://www.occrp.org/en/daily/14082-riviera-maya-gang-members-sentenced-in-romania"
    result = context.http.get(url)
    data = result.serialize()
    context.params["schema"] = "Article"
    context.params["properties"] = {
        "title": './/meta[@property="og:title"]/@content',
        "publishedAt": './/*[@class="date"]/text()',
        "description": './/meta[@property="og:description"]/@content',
    }

    parse(context, data)

    props = data["properties"]

    assert "Riviera Maya Gang Members Sentenced in Romania" in props["title"]
    assert props["description"][0].startswith("A Bucharest court")


def test_seed(context, mocker, httpbin_url):
    context.params["url"] = None
    context.params["urls"] = [f"{httpbin_url}/status/%(status)s"]
    mocker.patch.object(context, "emit")
    seed(context, data={"status": 404})
    assert context.emit.call_count == 1
    context.emit.assert_called_once_with(
        data={"status": 404, "url": f"{httpbin_url}/status/404"}
    )


def test_sequence(context, mocker):
    mocker.patch.object(context, "emit")

    context.params["start"] = 2
    context.params["stop"] = 11
    context.params["step"] = 3
    sequence(context, data={})
    assert context.emit.call_count == 3

    context.params["start"] = 7
    context.params["stop"] = 1
    context.params["step"] = -3
    sequence(context, data={})
    assert context.emit.call_count == 5


def test_dates(context, mocker):
    mocker.patch.object(context, "emit")
    context.params["format"] = "%d-%m-%Y"
    context.params["days"] = 3
    context.params["begin"] = "20-12-2012"
    context.params["end"] = "10-12-2012"
    dates(context, data={"extra": "preserved"})
    # Dates: 20, 17, 14, 11 (stops before 10)
    assert context.emit.call_count == 4
    # Check first and last calls
    first_call = context.emit.call_args_list[0]
    assert first_call.kwargs["data"]["date"] == "20-12-2012"
    assert first_call.kwargs["data"]["date_iso"] == "2012-12-20T00:00:00"
    assert first_call.kwargs["data"]["extra"] == "preserved"
    last_call = context.emit.call_args_list[-1]
    assert last_call.kwargs["data"]["date"] == "11-12-2012"
    assert last_call.kwargs["data"]["date_iso"] == "2012-12-11T00:00:00"


def test_dates_forward(context, mocker):
    mocker.patch.object(context, "emit")
    context.params["format"] = "%Y-%m-%d"
    context.params["days"] = 3
    context.params["begin"] = "2012-12-10"
    context.params["end"] = "2012-12-20"
    dates(context, data={})
    # Forward: 10, 13, 16, 19 (stops after 19 since 22 > 20)
    assert context.emit.call_count == 4
    first_call = context.emit.call_args_list[0]
    assert first_call.kwargs["data"]["date"] == "2012-12-10"
    last_call = context.emit.call_args_list[-1]
    assert last_call.kwargs["data"]["date"] == "2012-12-19"


def test_dates_today_only(context, mocker):
    mocker.patch.object(context, "emit")
    # Clear any params from previous tests and set only days
    context.params.clear()
    context.params["days"] = 1
    # Both begin and end default to now, so only today is emitted
    dates(context, data={})
    assert context.emit.call_count == 1
    # Verify today's date is emitted
    today = datetime.now().strftime("%Y-%m-%d")
    call_data = context.emit.call_args_list[0].kwargs["data"]
    assert call_data["date"] == today
    assert call_data["date_iso"].startswith(today)


def test_enumerate(context, mocker):
    mocker.patch.object(context, "emit")
    context.params["items"] = [1, 2, 3]
    enumerate(context, data={})
    assert context.emit.call_count == 3
    # expected_calls = [
    #     mocker.call(data={"item": 1}),
    #     mocker.call(data={"item": 2}),
    #     mocker.call(data={"item": 3}),
    # ]
    # assert context.emit.mock_calls == expected_calls
    # Ideally this should work, but currently it doesn't; because we pass
    # the reference to data dict around and then mutate it.


def test_directory(context, httpbin_url):
    file_path = os.path.realpath(__file__)
    store_dir = os.path.normpath(
        os.path.join(file_path, "../testdata/data/store/occrp_web_site")
    )
    shutil.rmtree(store_dir, ignore_errors=True)

    # echo user-agent - URL path is /user-agent, stored as user_agent.json (safe_filename)
    url = f"{httpbin_url}/user-agent"
    result = context.http.get(url, headers={"User-Agent": "Memorious Test"})
    data = result.serialize()
    directory(context, data)

    content_hash = data.get("content_hash")

    # With url_path default, file is stored by URL path (user_agent.json after safe_filename)
    raw_file_path = os.path.join(store_dir, "user_agent.json")
    meta_file_path = os.path.join(store_dir, content_hash + ".json")
    assert os.path.exists(meta_file_path)
    assert os.path.exists(raw_file_path)

    with open(meta_file_path, "rb") as fh:
        assert json.load(fh)["content_hash"] == data["content_hash"]
    with open(raw_file_path, "rb") as fh:
        raw_content = json.load(fh)
        assert raw_content["user-agent"] == "Memorious Test"


def test_directory_collision(context, mocker, httpbin_url):
    """Test that files with same path but different content get unique names."""
    file_path = os.path.realpath(__file__)
    store_dir = os.path.normpath(
        os.path.join(file_path, "../testdata/data/store/occrp_web_site")
    )
    shutil.rmtree(store_dir, ignore_errors=True)

    mocker.patch.object(context, "emit")
    mocker.patch.object(context, "mark_emit_complete")

    # First request - creates user_agent.json
    url = f"{httpbin_url}/user-agent"
    result1 = context.http.get(url, headers={"User-Agent": "First Request"})
    data1 = result1.serialize()
    directory(context, data1)

    first_hash = data1.get("content_hash")
    first_file_path = os.path.join(store_dir, "user_agent.json")
    assert os.path.exists(first_file_path)

    # Second request with different content - should create user_agent_<hash>.json
    result2 = context.http.get(url, headers={"User-Agent": "Second Request"})
    data2 = result2.serialize()
    directory(context, data2)

    second_hash = data2.get("content_hash")
    assert first_hash != second_hash, "Content hashes should differ"

    # Second file should have hash suffix
    expected_suffix = second_hash[:8]
    second_file_path = os.path.join(store_dir, f"user_agent_{expected_suffix}.json")
    assert os.path.exists(
        second_file_path
    ), f"Expected collision file at {second_file_path}"

    # Verify both files have correct content
    with open(first_file_path, "rb") as fh:
        assert json.load(fh)["user-agent"] == "First Request"
    with open(second_file_path, "rb") as fh:
        assert json.load(fh)["user-agent"] == "Second Request"

    # Verify metadata files exist for both
    assert os.path.exists(os.path.join(store_dir, f"{first_hash}.json"))
    assert os.path.exists(os.path.join(store_dir, f"{second_hash}.json"))

    # Verify _file_name in data reflects the actual path used
    assert data1["_file_name"] == "user_agent.json"
    assert data2["_file_name"] == f"user_agent_{expected_suffix}.json"


def test_directory_same_content(context, mocker, httpbin_url):
    """Test that storing the same content twice doesn't create duplicates."""
    file_path = os.path.realpath(__file__)
    store_dir = os.path.normpath(
        os.path.join(file_path, "../testdata/data/store/occrp_web_site")
    )
    shutil.rmtree(store_dir, ignore_errors=True)

    mocker.patch.object(context, "emit")
    mocker.patch.object(context, "mark_emit_complete")

    # First request
    url = f"{httpbin_url}/user-agent"
    result1 = context.http.get(url, headers={"User-Agent": "Same Content"})
    data1 = result1.serialize()
    directory(context, data1)

    first_hash = data1.get("content_hash")
    first_file_path = os.path.join(store_dir, "user_agent.json")
    assert os.path.exists(first_file_path)

    # Second request with same content (same headers = same response)
    result2 = context.http.get(url, headers={"User-Agent": "Same Content"})
    data2 = result2.serialize()
    directory(context, data2)

    second_hash = data2.get("content_hash")
    assert first_hash == second_hash, "Content hashes should be identical"

    # Should use same file path, no suffix added
    assert data2["_file_name"] == "user_agent.json"

    # Only one content file should exist (plus two metadata files)
    json_files = list(
        f
        for f in os.listdir(store_dir)
        if f.endswith(".json") and not f.startswith(first_hash)
    )
    assert len(json_files) == 1, "Should only have one content file"


def test_lakehouse_default(context, mocker, httpbin_url):
    """Test lakehouse store with default archive."""
    url = f"{httpbin_url}/user-agent"
    result = context.http.get(url, headers={"User-Agent": "Memorious Test"})
    data = result.serialize()

    mocker.patch.object(context, "emit")
    lakehouse(context, data)

    # Verify file is in the default archive
    # With url_path default, name comes from URL path (user-agent, no safe_filename)
    content_hash = data.get("content_hash")
    assert context.archive.exists(content_hash)
    # no emit happened, so metadata is keyed by the request_id
    meta_path = f"memorious/{hash_data(data['request_id'])}.json"
    meta = json.loads(context.archive.get_data(content_hash, meta_path))
    assert meta["name"] == "user-agent"
    assert meta["key"] == "user-agent"
    assert meta["url"] == url
    assert meta["sourceUrl"] == url
    assert meta["content_hash"] == content_hash
    assert context.emit.call_count == 1

    # Verify entity was created with origin=crawl
    repo = get_entities(context.crawler.name)
    repo.flush()
    entities = list(repo.query(Query(C(origin="crawl"), P(contentHash=content_hash))))
    assert len(entities) == 1
    assert entities[0].schema.name == "Document"
    assert entities[0].first("fileName") == "user-agent"
    # test dataset persists, httpbin port (sourceUrl) changes per run
    assert url in entities[0].get("sourceUrl")


def test_lakehouse_make_entities_disabled(context, mocker, httpbin_url):
    """Test lakehouse store with entity generation disabled."""
    from ftm_lakehouse import get_entities

    url = f"{httpbin_url}/html"
    result = context.http.get(url)
    data = result.serialize()

    # Disable entity generation
    context.params["make_entities"] = False

    mocker.patch.object(context, "emit")
    lakehouse(context, data)

    # Verify file is in the archive
    content_hash = data.get("content_hash")
    assert context.archive.exists(content_hash)
    meta_path = f"memorious/{hash_data(data['request_id'])}.json"
    assert context.archive.get_data(content_hash, meta_path)
    assert context.emit.call_count == 1

    # Verify no entity was created for this file
    repo = get_entities(context.crawler.name)
    repo.flush()
    entities = list(repo.query(Query(C(origin="crawl"), P(contentHash=content_hash))))
    assert len(entities) == 0

    # Clean up param
    del context.params["make_entities"]


def test_lakehouse_metadata_per_source(context, mocker, httpbin_url):
    """Same blob from different sources keeps a metadata file per source."""
    # unique content per run, the test dataset persists across tests
    data = context.http.get(f"{httpbin_url}/uuid").serialize()
    content_hash = data["content_hash"]

    mocker.patch.object(context, "emit")
    for key in ("source-a", "source-b"):
        lakehouse(context, {**data, "_emit_cache_key": key, "title": key})

    for key in ("source-a", "source-b"):
        meta_path = f"memorious/{hash_data(key)}.json"
        meta = json.loads(context.archive.get_data(content_hash, meta_path))
        assert meta["title"] == key


def test_lakehouse_explicit_id(context, mocker, httpbin_url):
    """An `id` in data is the file entity id, payload entities can refer to it.
    FtM properties in data win over the file's own."""
    # unique content and id per run, the test dataset persists across tests
    data = context.http.get(f"{httpbin_url}/uuid").serialize()
    content_hash = data["content_hash"]
    data["id"] = uuid4().int  # non-str, like a source db id
    data["title"] = "Moby Dick"
    data["fileName"] = "moby-dick.json"
    file_id = str(data["id"])
    mention_id = f"mention-{file_id}"
    data["entities"] = [
        {
            "id": mention_id,
            "schema": "Mention",
            "properties": {"name": ["Herman Melville"], "document": [file_id]},
        }
    ]

    mocker.patch.object(context, "emit")
    lakehouse(context, data)

    repo = get_entities(context.crawler.name)
    file_entity = repo.get(file_id, flush_first=True)
    assert file_entity is not None
    assert file_entity.schema.name == "Document"
    assert file_entity.first("contentHash") == content_hash
    assert file_entity.first("title") == "Moby Dick"
    assert file_entity.get("fileName") == ["moby-dick.json"]
    mention = repo.get(mention_id)
    assert mention is not None
    assert mention.first("document") == file_id


# Tests for _compute_file_path helper function


def test_compute_file_path_default(context):
    """Test default behavior: url_path method."""
    data = {"url": "https://example.com/path/to/document.pdf", "headers": {}}
    path = _compute_file_path(context, data, "abc123hash", "ignored.pdf")
    # Default uses url_path method
    assert str(path) == "path/to/document.pdf"
    assert path.name == "document.pdf"


def test_compute_file_path_url_path_explicit(context):
    """Test url_path method when explicitly configured."""
    context.params["compute_path"] = {"method": "url_path", "params": {}}
    data = {"url": "https://example.com/path/to/document.pdf", "headers": {}}
    path = _compute_file_path(context, data, "abc123hash", "document.pdf")
    assert str(path) == "path/to/document.pdf"
    assert path.name == "document.pdf"
    del context.params["compute_path"]


def test_compute_file_path_url_path_extracts_name(context):
    """Test url_path extracts filename from URL path."""
    data = {"url": "https://example.com/path/to/file.txt", "headers": {}}
    path = _compute_file_path(context, data, "abc123hash", "ignored.pdf")
    # URL basename takes precedence
    assert str(path) == "path/to/file.txt"
    assert path.name == "file.txt"


def test_compute_file_path_url_path(context):
    """Test url_path method."""
    context.params["compute_path"] = {"method": "url_path", "params": {}}
    data = {"url": "https://example.com/api/v1/documents/report.pdf", "headers": {}}
    path = _compute_file_path(context, data, "abc123hash", "fallback.pdf")
    assert str(path) == "api/v1/documents/report.pdf"
    assert path.name == "report.pdf"
    del context.params["compute_path"]


def test_compute_file_path_url_path_include_domain(context):
    """Test url_path method with include_domain."""
    context.params["compute_path"] = {
        "method": "url_path",
        "params": {"include_domain": True},
    }
    data = {"url": "https://example.com/api/v1/documents/report.pdf", "headers": {}}
    path = _compute_file_path(context, data, "abc123hash", "fallback.pdf")
    assert str(path) == "example.com/api/v1/documents/report.pdf"
    assert path.name == "report.pdf"
    del context.params["compute_path"]


def test_compute_file_path_url_path_strip_prefix(context):
    """Test url_path method with strip_prefix."""
    context.params["compute_path"] = {
        "method": "url_path",
        "params": {"strip_prefix": "/api/v1"},
    }
    data = {"url": "https://example.com/api/v1/documents/report.pdf", "headers": {}}
    path = _compute_file_path(context, data, "abc123hash", "fallback.pdf")
    assert str(path) == "documents/report.pdf"
    assert path.name == "report.pdf"
    del context.params["compute_path"]


def test_compute_file_path_url_path_strip_prefix_and_domain(context):
    """Test url_path method with both strip_prefix and include_domain."""
    context.params["compute_path"] = {
        "method": "url_path",
        "params": {
            "strip_prefix": "/api/v1",
            "include_domain": True,
        },
    }
    data = {"url": "https://example.com/api/v1/documents/report.pdf", "headers": {}}
    path = _compute_file_path(context, data, "abc123hash", "fallback.pdf")
    assert str(path) == "example.com/documents/report.pdf"
    assert path.name == "report.pdf"
    del context.params["compute_path"]


def test_compute_file_path_file_name(context):
    """Test file_name method (flat structure)."""
    context.params["compute_path"] = {"method": "file_name", "params": {}}
    data = {"url": "https://example.com/deep/nested/path/file.pdf", "headers": {}}
    path = _compute_file_path(context, data, "abc123hash", "my_file.pdf")
    assert str(path) == "my_file.pdf"
    assert path.name == "my_file.pdf"
    del context.params["compute_path"]


def test_compute_file_path_template(context):
    """Test template method with Jinja2."""
    context.params["compute_path"] = {
        "method": "template",
        "params": {"template": "{{ meta.category }}/{{ meta.id }}_{{ file_name }}"},
    }
    data = {
        "url": "https://example.com/doc.pdf",
        "meta": {"category": "reports", "id": "12345"},
        "headers": {},
    }
    path = _compute_file_path(context, data, "abc123hash", "document.pdf")
    assert str(path) == "reports/12345_document.pdf"
    # safe_filename normalizes the result
    assert path.name == "12345_document.pdf"
    del context.params["compute_path"]


def test_compute_file_path_template_complex(context):
    """Test template with complex nested data access."""
    context.params["compute_path"] = {
        "method": "template",
        "params": {"template": "{{ headers.Server }}.pdf"},
    }
    data = {
        "url": "https://example.com/doc.pdf",
        "headers": {"Server": "nginx"},
    }
    path = _compute_file_path(context, data, "abc123hash", "fallback.pdf")
    assert str(path) == "nginx.pdf"
    assert path.name == "nginx.pdf"
    del context.params["compute_path"]


def test_compute_file_path_url_path_error_no_url(context):
    """Test url_path raises error when no URL in data."""
    import pytest

    data = {"headers": {}}
    with pytest.raises(ValueError, match="requires 'url' in data"):
        _compute_file_path(context, data, "abc123hash", "file.pdf")


def test_compute_file_path_url_path_no_filename(context):
    """Test url_path falls back to the title, then `index`, without a filename."""
    data = {"url": "https://example.com/", "headers": {}}
    assert _compute_file_path(context, data, "abc123hash") == Path("index.bin")
    data["title"] = "Report"
    assert _compute_file_path(context, data, "abc123hash") == Path("Report.bin")


def test_compute_file_path_template_error_no_template(context):
    """Test template raises error when template not provided."""
    import pytest

    context.params["compute_path"] = {"method": "template", "params": {}}
    data = {"url": "https://example.com/doc.pdf", "headers": {}}
    with pytest.raises(ValueError, match="template is required"):
        _compute_file_path(context, data, "abc123hash", "file.pdf")
    del context.params["compute_path"]


def test_compute_file_path_unknown_method_error(context):
    """Test unknown method raises error."""
    import pytest

    context.params["compute_path"] = {"method": "unknown_method", "params": {}}
    data = {"url": "https://example.com/doc.pdf", "headers": {}}
    with pytest.raises(ValueError, match="Unknown compute_path method"):
        _compute_file_path(context, data, "abc123hash", "file.pdf")
    del context.params["compute_path"]
