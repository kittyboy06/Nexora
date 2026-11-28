"""DuckDuckGo Search Provider (Zero-config, free web search)."""

import logging
from urllib.parse import parse_qs, unquote, urlparse
from bs4 import BeautifulSoup
import httpx

from backend.app.research.models import SearchResult
from backend.app.research.search.base import SearchProvider

logger = logging.getLogger(__name__)

DDG_HTML_URL = "https://html.duckduckgo.com/html/"
DDG_LITE_URL = "https://lite.duckduckgo.com/lite/"
DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def _unwrap_ddg_url(raw_href: str) -> str:
    """Extract actual destination URL from DuckDuckGo redirect link."""
    if not raw_href:
        return ""
    if raw_href.startswith("//"):
        raw_href = "https:" + raw_href
    if "/l/?uddg=" in raw_href or "uddg=" in raw_href:
        parsed = urlparse(raw_href)
        qs = parse_qs(parsed.query)
        if "uddg" in qs and qs["uddg"]:
            return unquote(qs["uddg"][0])
    return raw_href


def _parse_ddg_html(html_text: str, max_results: int) -> list[SearchResult]:
    soup = BeautifulSoup(html_text, "html.parser")
    results: list[SearchResult] = []
    rank = 1
    for el in soup.select(".result"):
        a_elem = el.select_one(".result__a")
        if not a_elem:
            continue
        clean_url = _unwrap_ddg_url(a_elem.get("href", ""))
        if not clean_url or not clean_url.startswith(("http://", "https://")):
            continue
        title = a_elem.get_text(strip=True)
        snippet_elem = el.select_one(".result__snippet")
        snippet = snippet_elem.get_text(strip=True) if snippet_elem else ""
        results.append(SearchResult(title=title or clean_url, url=clean_url, snippet=snippet, rank=rank))
        rank += 1
        if len(results) >= max_results:
            break
    return results


def _parse_ddg_lite(html_text: str, max_results: int) -> list[SearchResult]:
    soup = BeautifulSoup(html_text, "html.parser")
    links = soup.select("a.result-link")
    snippets = soup.select(".result-snippet")
    results: list[SearchResult] = []
    rank = 1
    for idx, a_elem in enumerate(links):
        clean_url = _unwrap_ddg_url(a_elem.get("href", ""))
        if not clean_url or not clean_url.startswith(("http://", "https://")):
            continue
        title = a_elem.get_text(strip=True)
        snippet = snippets[idx].get_text(strip=True) if idx < len(snippets) else ""
        results.append(SearchResult(title=title or clean_url, url=clean_url, snippet=snippet, rank=rank))
        rank += 1
        if len(results) >= max_results:
            break
    return results


class DuckDuckGoSearchProvider(SearchProvider):
    """Fetches and parses public search results from DuckDuckGo HTML with Lite fallback."""

    def __init__(self, timeout: float = 15.0):
        self.timeout = timeout

    async def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        if not query or not query.strip():
            return []

        clean_query = query.strip()

        try:
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
                resp = await client.post(DDG_HTML_URL, data={"q": clean_query}, headers=DEFAULT_HEADERS)
                if resp.status_code == 200:
                    results = _parse_ddg_html(resp.text, max_results)
                    if results:
                        return results
                else:
                    logger.warning("DuckDuckGo HTML search returned HTTP %d", resp.status_code)

                # Fallback 1: DuckDuckGo Lite HTML endpoint
                lite_resp = await client.post(DDG_LITE_URL, data={"q": clean_query}, headers=DEFAULT_HEADERS)
                if lite_resp.status_code == 200:
                    lite_results = _parse_ddg_lite(lite_resp.text, max_results)
                    if lite_results:
                        return lite_results

                # Fallback 2: GET HTML endpoint
                get_resp = await client.get(DDG_HTML_URL, params={"q": clean_query}, headers=DEFAULT_HEADERS)
                if get_resp.status_code == 200:
                    return _parse_ddg_html(get_resp.text, max_results)
        except Exception as e:
            logger.warning("DuckDuckGo search error for query '%s': %s", clean_query, e)
            return []

        return []
