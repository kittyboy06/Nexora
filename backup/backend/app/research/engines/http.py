"""Fast Asynchronous HTTP Fetch Engine with Pre-Flight Anti-SSRF."""

import hashlib
import logging
import re
from typing import Optional

from bs4 import BeautifulSoup
import httpx

from backend.app.core.http_client import DEFAULT_WEB_HEADERS, safe_ssrf_fetch_stream
from backend.app.research.engines.base import FetchEngine
from backend.app.research.models import CitationItem, FetchResult
from backend.app.research.policy import DomainPolicy, SsrfSecurityError, validate_url_against_ssrf

logger = logging.getLogger(__name__)

DEFAULT_HEADERS = DEFAULT_WEB_HEADERS
DISCARD_TAGS = {"script", "style", "noscript", "svg", "header", "footer", "nav", "aside", "form"}


def extract_clean_text_from_html(html: str) -> tuple[str, str, list[str]]:
    """
    Parse HTML and extract page title, cleaned article/body text, and outbound links.
    Returns: (title, cleaned_text, links)
    """
    if not html:
        return "", "", []

    soup = BeautifulSoup(html, "html.parser")
    title_elem = soup.find("title")
    title = title_elem.get_text(strip=True) if title_elem else ""

    for tag in soup.find_all(DISCARD_TAGS):
        tag.decompose()

    links: list[str] = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith(("http://", "https://")) and href not in links:
            links.append(href)
        if len(links) >= 20:
            break

    raw_text = soup.get_text(separator="\n", strip=True)
    cleaned_text = re.sub(r"\n{3,}", "\n\n", raw_text)
    return title, cleaned_text, links


def extract_top_citations(content: str, source_url: str, limit: int = 3) -> list[CitationItem]:
    """Extract initial sentence-level citations from cleaned webpage text."""
    sentences = [s.strip() for s in re.split(r"[.!?]\s+", content) if len(s.strip()) > 30]
    return [
        CitationItem(quote=s, source_url=source_url, char_offset=content.find(s))
        for s in sentences[:limit]
    ]


class HttpFetchEngine(FetchEngine):
    """Retrieves web pages over HTTP with Anti-SSRF validation and clean text extraction."""

    async def fetch(
        self,
        url: str,
        policy: Optional[DomainPolicy] = None,
        take_screenshot: bool = False,
    ) -> FetchResult:
        pol = policy or DomainPolicy()
        stream_result = await safe_ssrf_fetch_stream(
            url,
            policy=pol,
            validate_fn=validate_url_against_ssrf,
            security_exc_cls=SsrfSecurityError,
            headers=DEFAULT_HEADERS,
            async_client_cls=httpx.AsyncClient,
        )

        try:
            html_text = stream_result.body.decode("utf-8", errors="replace")
        except Exception:
            html_text = stream_result.body.decode("latin-1", errors="replace")

        title, content, _ = extract_clean_text_from_html(html_text)
        content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
        citations = extract_top_citations(content, stream_result.final_url)

        return FetchResult(
            url=stream_result.final_url,
            title=title or stream_result.final_url,
            content=content,
            citations=citations,
            content_hash=content_hash,
            http_status=stream_result.status_code,
            engine="http",
            screenshot_path=None,
        )
