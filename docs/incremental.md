# Incremental Crawling

Memorious supports incremental crawling, which allows crawlers to skip previously processed items on subsequent runs. This significantly reduces redundant work and speeds up regular crawl updates.

## How It Works

Incremental crawling uses a tag-based system to track which items have been successfully processed. When enabled, memorious:

1. **On emit**: Checks if a cache key exists for the data being emitted
2. **If cached**: Skips the emit entirely (item was already processed)
3. **If not cached**: Proceeds with the emit and stores a cache key in the data
4. **On store**: Marks the cache key as complete after successful storage

This means items are only marked as "processed" after they reach a storage operation, ensuring that failed or incomplete processing doesn't prevent retries.

## Tag System Overview

The tag system is the backbone of memorious's incremental crawling. Tags are key-value pairs stored in a shared backend (S3, PostgreSQL, SQLite, Redis) that enable **coordination between distributed workers**.

### Tag Categories

| Category | Scope | Purpose |
|----------|-------|---------|
| **URL Deduplication** | Per-run | Prevent fetching the same URL twice within a crawl |
| **HTTP Response Cache** | Per-crawler | Enable conditional requests (304 Not Modified) |
| **Emit Deduplication** | Per-crawler | Skip already-processed items across runs |

### How Tags Flow Through a Crawl

```mermaid
flowchart TD
    subgraph "context.emit - called after every stage"
        E1[emit called] --> E2{Incremental mode?}
        E2 -->|No| E5[Queue next job]
        E2 -->|Yes| E3{Emit tag exists?}
        E3 -->|Yes| E4[Skip - already processed]
        E3 -->|No| E5
    end

    subgraph "Fetch Stage"
        F1[Receive URL] --> F2{HTTP cache tag?}
        F2 -->|Yes| F3[Conditional request]
        F2 -->|No| F4[Normal request]
        F3 --> F5{304?}
        F5 -->|Yes| F6[Use cached]
        F5 -->|No| F7[New response]
        F4 --> F7
        F7 --> F8[Set HTTP cache tag]
        F6 --> F9{Redirected?}
        F8 --> F9
        F9 -->|Yes| F10[Set URL tag for original]
        F9 --> F11[context.emit]
    end

    subgraph "Parse Stage"
        P1[Find URLs] --> P2{URL tag exists?}
        P2 -->|Yes| P3[Skip URL]
        P2 -->|No| P4[Set URL tag]
        P4 --> P5[context.emit per URL]
    end

    subgraph "Store Stage"
        S1[Store data] --> S2[mark_emit_complete]
        S2 --> S3[Set emit tag]
    end

    F11 --> E1
    P5 --> E1
    E5 -.-> S1

    classDef urlTag fill:#4a9eff,stroke:#2171c7,color:#fff
    classDef httpTag fill:#22c55e,stroke:#16a34a,color:#fff
    classDef emitTag fill:#f97316,stroke:#ea580c,color:#fff

    class P2,P4,F10 urlTag
    class F2,F8 httpTag
    class E3,S3 emitTag

    subgraph Legend
        L1[URL dedup tag]:::urlTag
        L2[HTTP cache tag]:::httpTag
        L3[Emit dedup tag]:::emitTag
    end
```

### Tag Key Formats

```
# URL deduplication (per-run)
{crawler}/{run_id}/GET/example.com/path/to/page/a1b2c3d4...

# HTTP response cache (per-crawler): the latest capture of a request
{crawler}/GET/example.com/path/to/page/a1b2c3d4...

# CDX capture index (`cdx` tag tenant, one entry per capture)
GET/example.com/path/to/page/a1b2c3d4.../20261201173112

# Emit deduplication (per-crawler)
{crawler}/emit/GET/example.com/path/to/page/a1b2c3d4...
```

## Enabling Incremental Mode

Incremental mode is **enabled by default**. You can control it via:

### Environment Variable

```bash
# Disable incremental mode
export MEMORIOUS_INCREMENTAL=false

# Enable (default)
export MEMORIOUS_INCREMENTAL=true
```

Incremental mode is controlled by this setting only – there is no CLI flag:

```bash
# Run with incremental mode (default)
memorious run -c my_crawler.yml

# Run without incremental mode (reprocess everything)
MEMORIOUS_INCREMENTAL=false memorious run -c my_crawler.yml
```

## Cache Key Generation

When `context.emit()` is called, memorious automatically generates a cache key from the data in this priority order:

1. **`emit_cache_key`**: If present in data, use this value directly
2. **`content_hash`**: If present (from fetched responses), use the content hash
3. **`url`**: If present, use a normalized hash of the URL

If none of these are available, no caching is performed for that emit.

### Custom Cache Keys

You can set a custom cache key by adding `emit_cache_key` to your data before emitting:

```python
def my_operation(context, data):
    # Use a custom identifier for caching
    data["emit_cache_key"] = f"document:{data['document_id']}:{data['version']}"
    context.emit(data=data)
```

This is useful when:

- The default keys (content_hash, url) don't uniquely identify your items
- You want to include version information in the cache key
- You're processing data that doesn't come from HTTP requests

## Tag Expiration

Incremental tags can expire after a configured period, forcing items to be reprocessed. Configure the expiration in days:

```bash
# Tags expire after 7 days (items will be reprocessed)
export MEMORIOUS_EXPIRE=7

# Default is 1 day
export MEMORIOUS_EXPIRE=1
```

## Storage and Completion

The incremental system uses a two-phase approach:

1. **Emit phase**: Cache key is generated and checked, but not yet marked complete
2. **Store phase**: After successful storage, `context.mark_emit_complete(data)` marks the key as complete

This ensures that if processing fails between emit and store, the item will be retried on the next run.

### Built-in Store Operations

The built-in storage operations (`directory`, `lakehouse`, `store`) automatically call `mark_emit_complete()`:

```yaml
pipeline:
  store:
    method: directory  # Automatically marks items complete
```

### Custom Operations

If you write a custom storage operation, call `mark_emit_complete()` after successful storage:

```python
def my_custom_store(context, data):
    # ... perform storage ...

    # Mark as complete for incremental skipping
    context.mark_emit_complete(data)
```

## Manual Incremental Checks

For more complex scenarios, you can use `context.skip_incremental()` to perform manual checks:

```python
def my_operation(context, data):
    # Check if this combination was already processed
    if context.skip_incremental(data["source"], data["document_id"]):
        context.log.info("Skipping already processed item")
        return

    # Process the item...
    process_document(data)
```

The `skip_incremental()` method:

- Returns `True` if the criteria combination was already processed (skip)
- Returns `False` if it's new (process it)
- Automatically marks the criteria as processed when returning `False`

Note that `skip_incremental()` marks eagerly, before the operation actually runs. For a two-phase check/mark (mark only after processing succeeded), use `context.check_incremental(*criteria)` and `context.mark_incremental(*criteria)` directly.

## Standalone Fetch API

The standalone fetch API (`fetch()`, `FetchClient`) supports incremental skipping via a manually specified cache key:

```python
from memorious import fetch, create_fetch_client

# Skipped (returns None) if "report-2024" was already fetched successfully
response = fetch("https://example.com/report.pdf", cache_key="report-2024")
if response is None:
    print("Already fetched in a previous run")

# Same for reusable clients
with create_fetch_client(dataset="my-scraper") as client:
    response = client.get("https://example.com/report.pdf", cache_key="report-2024")
```

Semantics:

- The cache key is stored as `{dataset}/inc/{cache_key}` – the same tag namespace `skip_incremental()` uses, scoped per dataset.
- Skipping requires `incremental=True` (the default). With `incremental=False`, requests are never skipped, but successful ones are still marked – useful for backfill runs feeding later incremental runs.
- The key is marked **after** a successful response (`response.ok`), so failed requests and HTTP errors (4xx/5xx) are retried on the next run.
- `cache_key` forces eager execution (`lazy` is ignored) so the outcome is known before marking.

To defer marking until your own processing succeeded, check and mark explicitly instead of passing `cache_key` to the request:

```python
with create_fetch_client(dataset="my-scraper") as client:
    if not client.context.check_incremental("report-2024"):
        response = client.get("https://example.com/report.pdf")
        process(response)
        client.mark_complete("report-2024")
```

## Tags Storage

By default, tags are stored alongside the archive. You can configure a separate storage location:

```bash
# Store tags in Redis
export MEMORIOUS_TAGS_URI=redis://localhost:6379/0

# Store tags in a specific directory
export MEMORIOUS_TAGS_URI=file:///data/memorious/tags

# Default: stored in the archive
```

## HTTP Archive: Body Blobs, WARC and CDX

Each fetched response is stored in two parts:

- **Body**: the decoded body as a blob under its sha256 (`content_hash`), stored once per content.
- **WARC sidecar**: the HTTP exchange of one capture, next to the body blob at `warc/{hash(request_id)}/{timestamp}.warc.gz` – a headers-only `revisit` record whose `WARC-Payload-Digest: sha256:{content_hash}` references the body blob, and the `request` record. `Content-Encoding` / `Transfer-Encoding` are dropped from the response headers (the body is decoded), `Authorization`, `Proxy-Authorization` and `Cookie` from the request headers. A request body is kept.

Each capture is indexed in the `cdx` tag tenant under `{request_id}/{timestamp}` with a CDXJ-style value (`url`, `method`, `status`, `mime`, `digest`, `filename`, `offset`, `length`, `etag`, `last_modified`). List captures by key prefix:

```python
from memorious.logic import cdx

cdx.iterate(context.cdx, "GET/example.com/")  # all captures on a host
cdx.iterate(context.cdx, f"{request_id}/")  # captures of one request
```

The HTTP cache tag holds the latest capture. Its `etag` / `last_modified` are sent as conditional request headers, and on `304 Not Modified` the response is restored from the WARC sidecar. Tags from memorious 4.2 and earlier have no validators: the next request is a full fetch that rewrites the tag, the body blob is not stored again.

## Example: Full Incremental Pipeline

```yaml
name: news_crawler
description: Crawl news articles incrementally

pipeline:
  init:
    method: seed
    params:
      url: https://example.com/news
    handle:
      pass: fetch

  fetch:
    method: fetch
    handle:
      pass: parse

  parse:
    method: parse
    params:
      store:
        mime_group: documents
    handle:
      fetch: fetch    # New URLs will be fetched
      store: store    # Documents will be stored

  store:
    method: directory
    # Items reaching here are marked complete
    # On next run, they'll be skipped at the emit stage
```

## Debugging Incremental Behavior

Enable debug logging to see incremental skip decisions:

```bash
export MEMORIOUS_DEBUG=true
memorious run -c my_crawler.yml
```

You'll see log messages like:

```
Skipping emit (incremental) cache_key=my_crawler/emit/abc123...
```

To force a full reprocessing, run without incremental mode:

```bash
MEMORIOUS_INCREMENTAL=false memorious run -c my_crawler.yml
```

## Tag Scopes Explained

Understanding tag scopes is crucial for advanced usage:

### Per-Run Tags (URL Deduplication)

**Key format**: `{crawler}/{run_id}/...`

These tags prevent duplicate fetches **within a single crawl run**:

- When parse finds a link, it checks if any worker already queued it
- When fetch handles a redirect, it marks the original URL
- **Resets on each run** - URLs can be re-fetched in subsequent runs

This is intentional: the HTTP cache handles cross-run efficiency through conditional requests (304 Not Modified), while URL dedup handles within-run coordination.

### Per-Crawler Tags (HTTP Cache & Emit Dedup)

**Key format**: `{crawler}/...` (no run_id)

These tags persist across runs:

- **HTTP cache**: Stores response metadata (ETag, Last-Modified) for conditional requests
- **Emit dedup**: Tracks successfully processed items to skip on future runs

### Why URL Dedup is Per-Run

The current design separates concerns:

| Layer | Scope | Handles |
|-------|-------|---------|
| URL Dedup | Per-run | Multiple workers finding same link |
| HTTP Cache | Per-crawler | Avoiding re-download of unchanged content |
| Emit Dedup | Per-crawler | Avoiding re-processing of same documents |

**Benefits of per-run URL dedup:**

1. **Fresh discovery**: Each run can re-discover the site structure
2. **Error recovery**: Failed fetches in run 1 are retried in run 2
3. **Change detection**: Redirects and link changes are noticed
4. **HTTP cache handles efficiency**: Conditional requests return 304 for unchanged content

**Trade-off**: More requests per run, but most return 304 (fast, no body transfer).

## Flushing Tags

To completely reset incremental state:

```bash
# Via CLI
memorious run -c my_crawler.yml --flush

# Programmatically
crawler.flush_tags()
```

This deletes all tags for the crawler, forcing a complete re-crawl and re-processing. The CDX index (like the archive) is kept.
