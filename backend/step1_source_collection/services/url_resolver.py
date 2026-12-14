"""URL resolver service to un-shorten Google News redirects into real publisher URLs."""
import base64
import json
import logging
import re
from typing import Dict, Optional
from urllib.parse import quote, urlparse
import httpx
from bs4 import BeautifulSoup

logger = logging.getLogger("estd.step1.url_resolver")

# In-memory cache for resolved URLs during pipeline execution
_RESOLVED_URL_CACHE: Dict[str, str] = {}


def is_google_news_redirect(url: str) -> bool:
    """Check if URL is a Google News tracking or redirect link."""
    if not url:
        return False
    lower = url.lower()
    return "news.google.com" in lower or "google.com/news" in lower


def _decode_legacy_google_news_base64(url: str) -> Optional[str]:
    """Decode legacy Google News CBMi... base64 article tokens directly to publisher URLs."""
    try:
        path_parts = urlparse(url).path.strip("/").split("/")
        if not path_parts:
            return None
        token = path_parts[-1]
        if not token.startswith(("CBM", "CAIi")):
            return None
        padded = token + "=" * (-len(token) % 4)
        decoded = base64.urlsafe_b64decode(padded)
        match = re.search(rb"https?://[^\x00-\x1f\x7f-\xff\s\"'<>]+", decoded)
        if match:
            candidate = match.group(0).decode("utf-8", errors="ignore").strip()
            if candidate.startswith("http") and not is_google_news_redirect(candidate):
                return candidate
    except Exception:
        pass
    return None


def _decode_google_news_batchexecute(client: httpx.Client, article_html: str, original_url: str) -> Optional[str]:
    """Resolve modern Google News JS-encoded links using DotsSplashUi batchexecute."""
    try:
        ts_m = re.search(r'data-n-a-ts="(\d+)"', article_html)
        sg_m = re.search(r'data-n-a-sg="([^"]+)"', article_html)
        if not (ts_m and sg_m):
            return None
        ts = ts_m.group(1)
        sig = sg_m.group(1)
        article_id = urlparse(original_url).path.rstrip("/").split("/")[-1]
        if not article_id:
            return None
        inner = [
            "garturlreq",
            [["X", "X", ["X", "X"], None, None, 1, 1, "US:en", None, 1, None, None, None, None, None, 0, 1], "X", "X", 1, [1, 1, 1], 1, 1, None, 0, 0, None, 0],
            article_id,
            int(ts),
            sig,
        ]
        f_req = json.dumps([[["Fbv4je", json.dumps(inner), "null", "generic"]]])
        resp = client.post(
            "https://news.google.com/_/DotsSplashUi/data/batchexecute",
            headers={"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"},
            content=f"f.req={quote(f_req)}",
        )
        if resp.status_code == 200 and "garturlres" in resp.text:
            url_match = re.search(r'(?:\\"|")(https?://[^"\\]+)(?:\\"|")', resp.text.split("garturlres", 1)[1])
            if url_match:
                cand = url_match.group(1).replace("\\u003d", "=").replace("\\u0026", "&")
                if not is_google_news_redirect(cand):
                    return cand
    except Exception:
        pass
    return None


def resolve_real_publisher_url(url: str, timeout: float = 6.0) -> str:
    """Resolve a Google News redirect URL to the genuine publisher website URL.

    Args:
        url: The candidate URL (e.g. from Google News RSS).
        timeout: Network timeout in seconds.

    Returns:
        The canonical publisher destination URL, or the original URL on failure.
    """
    if not url or not is_google_news_redirect(url):
        return url

    # Check cache
    if url in _RESOLVED_URL_CACHE:
        return _RESOLVED_URL_CACHE[url]

    # 1. Try instant offline base64 decoding for legacy CBMi tokens
    legacy_url = _decode_legacy_google_news_base64(url)
    if legacy_url:
        _RESOLVED_URL_CACHE[url] = legacy_url
        return legacy_url

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }

    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            resp = client.get(url, headers=headers)
            final_url = str(resp.url)

            # If redirected away from google.com, we found the real publisher URL
            if not is_google_news_redirect(final_url):
                _RESOLVED_URL_CACHE[url] = final_url
                logger.debug(f"Resolved Google News link to real publisher: {final_url}")
                return final_url

            # If still on google.com, check response HTML for canonical, meta refresh, or batchexecute
            if resp.status_code == 200 and resp.text:
                soup = BeautifulSoup(resp.text[:25000], "html.parser")
                canonical = soup.find("link", rel="canonical")
                if canonical and canonical.get("href"):
                    cand = canonical["href"].strip()
                    if not is_google_news_redirect(cand):
                        _RESOLVED_URL_CACHE[url] = cand
                        return cand

                meta_refresh = soup.find("meta", attrs={"http-equiv": re.compile(r"refresh", re.I)})
                if meta_refresh and meta_refresh.get("content"):
                    match = re.search(r"url=['\"]?([^'\"]+)['\"]?", meta_refresh["content"], re.I)
                    if match:
                        cand = match.group(1).strip()
                        if not is_google_news_redirect(cand):
                            _RESOLVED_URL_CACHE[url] = cand
                            return cand

                batch_url = _decode_google_news_batchexecute(client, resp.text, final_url)
                if batch_url:
                    _RESOLVED_URL_CACHE[url] = batch_url
                    return batch_url

    except Exception as exc:
        logger.debug(f"Could not resolve Google News URL '{url}': {exc}")

    # Fallback to original URL
    _RESOLVED_URL_CACHE[url] = url
    return url

