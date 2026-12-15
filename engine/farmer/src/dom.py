from __future__ import annotations

import asyncio
from typing import Iterable, Optional

from playwright.async_api import Locator, Page


async def first_visible(page: Page, selectors: Iterable[str], timeout_ms: int = 8000) -> Optional[Locator]:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_ms / 1000
    selectors = list(selectors)
    while loop.time() < deadline:
        for sel in selectors:
            try:
                loc = page.locator(sel).first
                if await loc.count() and await loc.is_visible():
                    return loc
            except Exception:  # noqa: BLE001
                continue
        await asyncio.sleep(0.1)
    return None


async def click_any(page: Page, selectors: Iterable[str], timeout_ms: int = 10000) -> bool:
    loc = await first_visible(page, selectors, timeout_ms)
    if loc is None:
        return False
    try:
        await loc.scroll_into_view_if_needed(timeout=3000)
    except Exception:  # noqa: BLE001
        pass
    try:
        await loc.click(timeout=8000)
    except Exception:  # noqa: BLE001
        try:
            await loc.click(timeout=5000, force=True)
        except Exception:  # noqa: BLE001
            return False
    return True


async def click_text(page: Page, texts: Iterable[str], timeout_ms: int = 8000,
                     tags: tuple[str, ...] = ("button", "a", "div[role=button]", "span[role=button]")) -> bool:
    for text in texts:
        sel = [f'{tag}:has-text("{text}")' for tag in tags]
        if await click_any(page, sel, timeout_ms=2500):
            return True
        try:
            loc = page.get_by_role("button", name=text, exact=False).first
            if await loc.count() and await loc.is_visible():
                await loc.click(timeout=5000)
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


async def fill_any(page: Page, selectors: Iterable[str], value: str, timeout_ms: int = 8000) -> bool:
    loc = await first_visible(page, selectors, timeout_ms)
    if loc is None:
        return False
    try:
        await loc.click(timeout=5000)
        await loc.fill("")
        await loc.type(value, delay=60)
        return True
    except Exception:  # noqa: BLE001
        return False


async def body_text(page: Page, limit: int = 4000, timeout: float = 4.0) -> str:
    try:
        txt = await asyncio.wait_for(
            page.evaluate("() => document.body ? document.body.innerText : ''"),
            timeout=timeout,
        )
        return (txt or "")[:limit]
    except Exception:  # noqa: BLE001
        return ""


async def has_any_text(page: Page, needles: Iterable[str]) -> Optional[str]:
    txt = (await body_text(page, 20000)).lower()
    for n in needles:
        if n.lower() in txt:
            return n
    return None


async def wait_url_contains(page: Page, parts: Iterable[str], timeout_ms: int = 60000) -> Optional[str]:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_ms / 1000
    parts = [p.lower() for p in parts]
    while loop.time() < deadline:
        url = page.url.lower()
        for p in parts:
            if p in url:
                return p
        await asyncio.sleep(0.15)
    return None
