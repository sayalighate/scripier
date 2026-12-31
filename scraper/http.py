"""Tiny stdlib HTTP client with retries. No third-party dependencies."""
from __future__ import annotations

import gzip
import json
import random
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 job-scraper/1.0"
)
_CTX = ssl.create_default_context()


class HTTPError(Exception):
    def __init__(self, status: int, url: str):
        super().__init__(f"HTTP {status} for {url}")
        self.status = status


def request_text(
    url: str,
    method: str = "GET",
    body: Any | None = None,
    timeout: float = 25,
    retries: int = 2,
    headers: dict | None = None,
    form: dict | None = None,
    accept: str = "application/json",
    wait_on_429: bool = True,
) -> str:
    """Return the decoded response body. `body` is sent as JSON, `form` as
    x-www-form-urlencoded; extra `headers` override the defaults."""
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        ctype = "application/x-www-form-urlencoded"
    elif body is not None:
        data = json.dumps(body).encode() if not isinstance(body, (bytes, str)) else (
            body.encode() if isinstance(body, str) else body)
        ctype = "application/json"
    else:
        data, ctype = None, None
    hdrs = {
        "User-Agent": UA,
        "Accept": accept,
        "Accept-Encoding": "gzip",
        "Accept-Language": "en-US,en;q=0.9",
    }
    if ctype:
        hdrs["Content-Type"] = ctype
    hdrs.update(headers or {})
    headers = hdrs
    last: Exception | None = None
    attempt = -1
    while attempt < retries:
        attempt += 1
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=_CTX) as resp:
                raw = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                charset = resp.headers.get_content_charset() or "utf-8"
                return raw.decode(charset, errors="replace")
        except urllib.error.HTTPError as e:
            # 4xx (except 429) is final: wrong slug, gone, forbidden.
            if e.code != 429 and 400 <= e.code < 500:
                raise HTTPError(e.code, url) from None
            last = HTTPError(e.code, url)
            if e.code == 429 and not wait_on_429:
                raise last from None
            if e.code == 429:
                # rate limited: honour Retry-After, and allow a few extra attempts
                try:
                    wait = float(e.headers.get("Retry-After") or 0)
                except ValueError:
                    wait = 0
                time.sleep(min(max(wait, 10.0 * (attempt + 1)), 90) + random.random() * 3)
                if attempt == retries and retries < 6:
                    retries += 1  # extend the loop for 429s only
                continue
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last = e
        except Exception as e:  # noqa: BLE001 - network stacks raise odd things
            last = e
        if attempt < retries:
            time.sleep(1.5 * (attempt + 1) + random.random())
    assert last is not None
    raise last


def request_json(url: str, method: str = "GET", body: Any | None = None, **kw: Any) -> Any:
    text = request_text(url, method, body, **kw)
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"non-JSON response from {url}: {text[:120]!r}") from e


def get_text(url: str, **kw: Any) -> str:
    """GET an HTML/XML page as text."""
    kw.setdefault("accept", "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8")
    return request_text(url, "GET", **kw)


def get_json(url: str, **kw: Any) -> Any:
    return request_json(url, "GET", **kw)


def post_json(url: str, body: Any, **kw: Any) -> Any:
    return request_json(url, "POST", body=body, **kw)
