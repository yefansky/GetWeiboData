# CLAUDE.md

This file provides guidance to Kscc (claudexxxxxx.ai/code) when working with code in this repository.

## Project Overview

**weboGet** — A Python toolset with two main components:
1. **Cookie extractor** (`weibo_cookie_qr_server.py`): Flask web app that displays a Weibo QR code in-browser, polls scan status via JSONP endpoints, and saves the extracted cookie to `weibo_cookie.txt`.
2. **Comment scraper** (`fetch_weibo_comments.py`): CLI tool that reads the saved cookie, converts a Weibo post URL's BID to MID (base62 decoding), and fetches first-level + child comments from `m.weibo.cn` mobile API with pagination and retry/backoff.

Both scripts are standalone (no shared library module). The cookie file `weibo_cookie.txt` is the bridge between them.

## Commands

```bash
# Install dependencies
pip install -r requirements.txt

# Run the cookie extractor (Flask on port 5000)
python weibo_cookie_qr_server.py

# Run the comment scraper (example)
python fetch_weibo_comments.py --url "https://weibo.com/7572025559/QzQQxqYrh" --max-pages 3

# Full scraper options
python fetch_weibo_comments.py --url <URL> --cookie-file weibo_cookie.txt --max-pages <N> --output weibo_comments.json --output-md weibo_comments.md

# Windows one-click setup + run
get-weibo-cookie.bat
```

## Docker

```bash
docker build -t weibo-cookie-app .
docker run --rm -p 5000:5000 -v "$(pwd)/data:/app/data" -w /app/data weibo-cookie-app
```

## Key Architecture Details

- **JSONP parsing**: Weibo login API returns JSONP. `parse_jsonp()` extracts the JSON body via regex.
- **BID-to-MID conversion**: Weibo uses base62-encoded IDs in URLs (`bid_to_mid()` splits the BID into 4-char chunks, decodes each via `base62_to_int()`, and pads with zeros).
- **Cookie domain duplication**: `build_session()` sets each cookie on both `.weibo.com` and `.m.weibo.cn` domains to cover desktop and mobile API calls.
- **State management**: The Flask server uses a module-level `state` dict with `set_state()` for thread-safe-ish status tracking across QR generation and polling.
- **Rate limiting**: Both the scraper and the server use `time.sleep()` with random jitter between requests. The scraper uses exponential backoff via `request_json_with_retry()`.
- **Comment scraping strategies**: The scraper tries 3 API endpoints in order, falling back if one fails:
  1. **Desktop API** (`weibo.com/ajax/statuses/buildComments`): Primary. Requires visiting `weibo.com` first to load CSRF/WBPSESS cookies. 20 per page with `max_id` cursor. Passes `X-XSRF-TOKEN` header.
  2. **Mobile show** (`m.weibo.cn/api/comments/show`): Fallback. Uses `page` parameter for pagination, ~10 per page. Gets blocked after ~2 pages (`ok=-100`).
  3. **Mobile hotflow** (`m.weibo.cn/comments/hotflow`): Last resort. Uses `max_id` cursor, ~20 per page. Prone to anti-crawling.
- **Child comment fetching**: `fetch_child_comments()` hits `m.weibo.cn/comments/hotFlowChild` separately for each root comment that has `total_number > 0`.

## Dependencies

Only `Flask` and `requests` (see `requirements.txt`). No test framework or linter is configured.
