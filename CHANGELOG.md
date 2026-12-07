## Unreleased

### Feat

- **ci**: switch to commitizen, release workflow
- **warc**: migrate existing archive lazily
- **op/store**: build file entities from lakehouse make_file_entities

### Fix

- **util**: make_url_key

### Refactor

- **op/store**: share lakehouse storing

## v4.2.0 (2026-11-04)

### Feat

- **deps**: ftm-lakehouse 0.8.4
- **make**: publish documentation

### Fix

- adapt ftm-lakehouse 0.10.0
- **tests/documentcloud**: mark flaky
- **tests**: fix changed upstream url

## v4.1.0 (2026-08-25)

### Feat

- **cli**: remove custom worker command
- **cli**: use -c option for config.yml
- **logic/fetch**: add incremental skipping for downstreamers
- **operations/parse**: restrict to fetchable schemes

### Fix

- **logic/http**: chunk size
- **tests**: adapt ftmq Query dsl
- **tests**: apply lakehouse repo shorthand
- **tests**: obey dataset name validation
- **tests**: new lakehouse signature

## v4.0.1 (2026-05-13)

### Feat

- **cli**: Add status command for crawler
- **operations/seed**: Seed urls from external list
- **operations/session**: Set manual cookies

### Fix

- **op/seed**: Pass through initial data dict

### Refactor

- **docs**: mkdocs -> zensical

### Perf

- weakref_cache -> cache
- **logic/context**: Skip emit cached also on execute
- **cli**: Lazy load procrastinate thing

## v4.0.0 (2026-02-02)

### Feat

- Add runtime env
- Add a bit entity logic
- Add idle timeout for concurrent crawling to stop procrastinate when done
- **logic**: Create standalone fetch function
- **logic/http**: Implement resumable fetch
- Apply random proxies for each request
- Automatically stop after MAX_RUNTIME
- **operations/store**: Inline compute file path logic
- **registry**: Reference methods by relpath
- Inline dokukratie operations

### Fix

- **logic/http**: Properly close httpx client
- **context**: Don't use content_hash for emit dedupe
- **context**: Outer wrap emit cache key regardless of incremental
- **helpers/jinja2**: Be strict but allow defaults
- Fix correct incremental setting pass through
- **helpers/xpath**: Tweak extract edge case
- Fix unserializable httpx header handling
- **client**: Handle duplicate cookies

### Refactor

- Streamline tag keys
- Adapt to latest ftm-lakehouse backend
- Use module registry instead of entrypoints
- Refactor crawler invocation by using just config uri
- Use pydantic for rule validation
- click -> typer
- Adjust make_key to use relpaths format
- **logic/http**: requests -> httpx
- Use ftm-lakehouse as archive backend
- servicelayer.Tags -> anystore.Tags
- Use openaleph-procrastinate for queue & worker logic
- Use pydantic for crawler config and stage model
- Use pydantic-settings
- **tests**: Use pytest-httpbin to avoid docker dependency

### Perf

- **store/lakehouse**: Store file directly from memorious archive

## v3.0.1 (2025-11-06)

## v3.0.0 (2025-06-05)

## 2.6.4 (2023-08-29)

## 2.6.2 (2023-05-04)

## 2.6.1 (2023-05-04)

## 2.6.0 (2023-05-04)

## 2.5.0 (2022-02-28)

## 2.4.5 (2021-10-27)

## 2.4.4 (2021-10-22)

## 2.4.3 (2021-10-21)

## 2.4.2 (2021-09-22)

## 2.4.1 (2021-09-02)

## 2.4.0 (2021-09-02)

## 2.3.4 (2021-07-02)

## 2.3.3 (2021-07-01)

## 2.3.2 (2021-07-01)

## 2.3.1 (2021-07-01)

## 2.3.0 (2021-06-22)

## 2.2.0 (2021-05-04)

## 2.1.1 (2021-04-08)

## 2.1.0 (2021-04-08)

## 2.0.0 (2021-03-30)

## 1.9.0 (2021-01-20)

## 1.8.4 (2020-12-08)

## 1.8.3 (2020-10-27)

## 1.8.2 (2020-09-27)

## 1.8.1 (2020-09-27)

## 1.8.0 (2020-07-10)

## 1.7.4 (2020-07-01)

## 1.7.3 (2020-07-01)

## 1.7.2 (2020-06-30)

## 1.7.1 (2020-06-30)

## 1.7.0 (2020-06-24)

### Fix

- rate limit api calls
- unicode in ftp_fetch
- link in ui
- up docker config
- up tests
- crawler cleanup
- up the tests.
- up documentcloud date handling
- travis build
- tests
- trailing slash issue upstream
- up documentcloud
- small issues in memorious, up some requirements
- up aleph uploader
- aleph bugs
- up dockerfile
- dockerfile.
- weird bugs resulting from lazy loaded requests. they are now eager by default

### Refactor

- Add example config path for Docker
