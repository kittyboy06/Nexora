"""Wave 1 Stateful Interactive Browser Tools (Playwright on ProactorEventLoop)."""

from __future__ import annotations

import asyncio
from concurrent.futures import Future
import logging
import sys
import threading
from typing import Any, Optional
from pydantic import BaseModel, Field

from backend.app.models.agent import RiskLevel
from backend.app.research.engines.http import DEFAULT_HEADERS, extract_clean_text_from_html
from backend.app.research.policy import DomainPolicy, validate_url_against_ssrf
from backend.app.research.sanitizer import wrap_untrusted_evidence
from backend.app.tools.base import BaseTool
from backend.app.tools.registry import ToolRegistry

logger = logging.getLogger("nexora.research.browser_tools")


class InteractiveBrowserSession:
    """Thread-isolated Playwright session running on ProactorEventLoop for Windows compatibility."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._pw_ctx: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None

    def _ensure_loop_thread(self) -> asyncio.AbstractEventLoop:
        with self._lock:
            if self._loop is not None and not self._loop.is_closed():
                return self._loop
            ready = threading.Event()

            def _runner() -> None:
                if sys.platform == "win32":
                    loop = asyncio.ProactorEventLoop()  # type: ignore[attr-defined]
                else:
                    loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                self._loop = loop
                ready.set()
                loop.run_forever()

            self._thread = threading.Thread(target=_runner, daemon=True, name="nexora-browser-session")
            self._thread.start()
            ready.wait(timeout=5.0)
            if self._loop is None:
                raise RuntimeError("Failed to start browser session event loop.")
            return self._loop

    async def _run_coro(self, coro: Any) -> Any:
        loop = self._ensure_loop_thread()
        fut: Future[Any] = asyncio.run_coroutine_threadsafe(coro, loop)
        return await asyncio.wrap_future(fut)

    async def _ensure_page(self) -> Any:
        if self._page is not None and not self._page.is_closed():
            return self._page
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise RuntimeError("Playwright is not installed. Run 'pip install playwright'.") from exc

        self._pw_ctx = async_playwright()
        pw = await self._pw_ctx.start()
        self._browser = await pw.chromium.launch(
            headless=True,
            args=["--disable-gpu", "--disable-dev-shm-usage", "--no-first-run"],
        )
        self._context = await self._browser.new_context(
            user_agent=DEFAULT_HEADERS["User-Agent"],
            java_script_enabled=True,
            viewport={"width": 1280, "height": 800},
        )
        self._page = await self._context.new_page()

        async def _route_guard(route: Any) -> None:
            try:
                validate_url_against_ssrf(route.request.url, DomainPolicy())
                await route.continue_()
            except Exception:
                await route.abort("blockedbyclient")

        await self._page.route("**/*", _route_guard)
        return self._page

    async def navigate(self, url: str) -> dict[str, Any]:
        validated = validate_url_against_ssrf(url, DomainPolicy())

        async def _op() -> dict[str, Any]:
            page = await self._ensure_page()
            resp = await page.goto(validated, timeout=20000, wait_until="domcontentloaded")
            title = await page.title()
            return {"url": page.url, "title": title, "status": resp.status if resp else 200}

        return await self._run_coro(_op())

    async def click(self, selector: str) -> dict[str, Any]:
        async def _op() -> dict[str, Any]:
            page = await self._ensure_page()
            await page.locator(selector).first.click(timeout=10000)
            await page.wait_for_load_state("domcontentloaded", timeout=5000)
            return {"clicked": selector, "url": page.url, "title": await page.title()}

        return await self._run_coro(_op())

    async def type_text(self, selector: str, text: str, submit: bool = False) -> dict[str, Any]:
        async def _op() -> dict[str, Any]:
            page = await self._ensure_page()
            loc = page.locator(selector).first
            await loc.fill(text, timeout=10000)
            if submit:
                await loc.press("Enter")
                await page.wait_for_load_state("domcontentloaded", timeout=5000)
            return {"typed_into": selector, "submitted": submit, "url": page.url}

        return await self._run_coro(_op())

    async def snapshot(self, max_chars: int = 4000) -> dict[str, Any]:
        async def _op() -> dict[str, Any]:
            page = await self._ensure_page()
            html = await page.content()
            title = await page.title()
            _, text, _ = extract_clean_text_from_html(html)
            fenced = wrap_untrusted_evidence(text[:max_chars], source_url=page.url)
            return {"url": page.url, "title": title, "snapshot": fenced}

        return await self._run_coro(_op())

    async def close(self) -> None:
        if self._loop is None or self._loop.is_closed():
            return

        async def _shutdown() -> None:
            for obj in (self._page, self._context, self._browser):
                if obj is not None:
                    try:
                        await obj.close()
                    except Exception:
                        pass
            if self._pw_ctx is not None:
                try:
                    await self._pw_ctx.__aexit__(None, None, None)
                except Exception:
                    pass
            self._page = self._context = self._browser = self._pw_ctx = None

        try:
            await self._run_coro(_shutdown())
        except Exception:
            pass
        self._loop.call_soon_threadsafe(self._loop.stop)


class BrowserNavigateArgs(BaseModel):
    url: str = Field(..., min_length=8, description="Target https:// or http:// URL")


class BrowserNavigateTool(BaseTool):
    name = "browser_navigate"
    description = "Navigate the interactive headless browser to a URL."
    risk_level = RiskLevel.CONTROLLED
    category = "02 Browser & Internet"
    args_schema = BrowserNavigateArgs

    def __init__(self, session: InteractiveBrowserSession):
        self.session = session

    async def execute(self, url: str, **kwargs: Any) -> dict[str, Any]:
        return await self.session.navigate(url)


class BrowserClickArgs(BaseModel):
    selector: str = Field(..., min_length=1, description="CSS or text selector to click")


class BrowserClickTool(BaseTool):
    name = "browser_click"
    description = "Click an element on the current interactive browser page."
    risk_level = RiskLevel.CONTROLLED
    category = "02 Browser & Internet"
    args_schema = BrowserClickArgs

    def __init__(self, session: InteractiveBrowserSession):
        self.session = session

    async def execute(self, selector: str, **kwargs: Any) -> dict[str, Any]:
        return await self.session.click(selector)


class BrowserTypeArgs(BaseModel):
    selector: str = Field(..., min_length=1, description="CSS selector of input field")
    text: str = Field(..., description="Text to enter")
    submit: bool = Field(default=False, description="Press Enter after filling")


class BrowserTypeTool(BaseTool):
    name = "browser_type"
    description = "Fill text into an input element on the current browser page."
    risk_level = RiskLevel.CONTROLLED
    category = "02 Browser & Internet"
    args_schema = BrowserTypeArgs

    def __init__(self, session: InteractiveBrowserSession):
        self.session = session

    async def execute(self, selector: str, text: str, submit: bool = False, **kwargs: Any) -> dict[str, Any]:
        return await self.session.type_text(selector, text, submit=submit)


class BrowserSnapshotArgs(BaseModel):
    max_chars: int = Field(default=4000, ge=200, le=12000)


class BrowserDomSnapshotTool(BaseTool):
    name = "browser_dom_snapshot"
    description = "Capture XML-fenced readable content from the current interactive browser page."
    risk_level = RiskLevel.CONTROLLED
    category = "02 Browser & Internet"
    args_schema = BrowserSnapshotArgs

    def __init__(self, session: InteractiveBrowserSession):
        self.session = session

    async def execute(self, max_chars: int = 4000, **kwargs: Any) -> dict[str, Any]:
        return await self.session.snapshot(max_chars=max_chars)


def register_browser_tools(
    registry: ToolRegistry,
    session: Optional[InteractiveBrowserSession] = None,
) -> tuple[list[str], InteractiveBrowserSession]:
    sess = session or InteractiveBrowserSession()
    tools = [
        BrowserNavigateTool(sess),
        BrowserClickTool(sess),
        BrowserTypeTool(sess),
        BrowserDomSnapshotTool(sess),
    ]
    for t in tools:
        registry.register(t)
    return [t.name for t in tools], sess
