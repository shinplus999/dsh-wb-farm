from __future__ import annotations

import pathlib
import re
from typing import Optional

from playwright.async_api import BrowserContext, Playwright, async_playwright

from . import stealth
from .proxy_pool import Proxy

_PW: Optional[Playwright] = None
_VER_CACHE: Optional[str] = None
_ENGINE: str = "playwright"

_HEAVY = ("image", "media", "font")


async def start(engine: Optional[str] = None) -> Playwright:
    """engine: 'playwright' (mặc định) hoặc 'patchright' (đã vá leak CDP).

    Google chặn đăng nhập từ Playwright thuần ("Trình duyệt hoặc ứng dụng này có thể
    không an toàn") kể cả khi không dùng stealth script. patchright vá đúng chỗ đó.
    """
    global _PW, _ENGINE
    want = (engine or _ENGINE or "playwright").lower()
    if _PW is not None and want != _ENGINE:
        try:
            await _PW.stop()
        except Exception:  # noqa: BLE001
            pass
        _PW = None
        global _VER_CACHE
        _VER_CACHE = None
    _ENGINE = want
    if _PW is None:
        if want == "patchright":
            from patchright.async_api import async_playwright as _ap
        else:
            from playwright.async_api import async_playwright as _ap
        _PW = await _ap().start()
    return _PW


async def stop() -> None:
    global _PW
    if _PW is not None:
        try:
            await _PW.stop()
        finally:
            _PW = None


async def engine_version(pw: Playwright, channel: Optional[str]) -> str:
    """Version thật của Chrome/Chromium đang dùng -> đồng bộ UA để không lộ mismatch."""
    global _VER_CACHE
    if _VER_CACHE:
        return _VER_CACHE
    for ch in ([channel] if channel else []) + [None]:
        try:
            kwargs = {"headless": True}
            if ch:
                kwargs["channel"] = ch
            b = await pw.chromium.launch(**kwargs)
            ver = b.version or ""
            await b.close()
            if ver:
                _VER_CACHE = ver
                return ver
        except Exception:  # noqa: BLE001
            continue
    return ""


async def launch_context(
    cfg: dict,
    profile_dir: pathlib.Path,
    fp: dict,
    proxy: Optional[Proxy] = None,
    headless: Optional[bool] = None,
) -> BrowserContext:
    b = cfg.get("browser", {})
    pw = await start(b.get("engine"))
    use_headless = b.get("headless", True) if headless is None else headless
    profile_dir.mkdir(parents=True, exist_ok=True)

    channel = b.get("channel")
    fp = dict(fp)
    real_ver = await engine_version(pw, channel)
    if real_ver:
        fp["user_agent"] = re.sub(r"Chrome/[\d.]+", f"Chrome/{real_ver}", fp["user_agent"])

    kwargs: dict = {
        "user_data_dir": str(profile_dir),
        "headless": use_headless,
        "args": stealth.launch_args(headless=use_headless),
        "locale": b.get("locale", "vi-VN"),
        "timezone_id": b.get("timezone", "Asia/Ho_Chi_Minh"),
        "viewport": fp["viewport"],
        "screen": fp["screen"],
        "user_agent": fp["user_agent"],
        "device_scale_factor": fp["device_scale_factor"],
        "is_mobile": False,
        "has_touch": fp["has_touch"],
        "color_scheme": "light",
        "ignore_https_errors": True,
        "accept_downloads": False,
        "slow_mo": b.get("slow_mo_ms", 0),
    }
    if proxy is not None:
        pd = proxy.pw()
        bypass = (cfg.get("proxy") or {}).get("bypass")
        if bypass:
            pd["bypass"] = bypass
        kwargs["proxy"] = pd
    if channel:
        kwargs["channel"] = channel

    try:
        ctx = await pw.chromium.launch_persistent_context(**kwargs)
    except Exception as exc:  # noqa: BLE001
        if channel:
            # fallback: chromium bundled nếu máy chưa cài Chrome
            kwargs.pop("channel", None)
            ctx = await pw.chromium.launch_persistent_context(**kwargs)
        else:
            raise exc

    if b.get("stealth", True):
        await ctx.add_init_script(stealth.init_script(fp))
    await ctx.set_extra_http_headers({
        "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
        "sec-ch-ua-platform": f'"{fp.get("ch_platform", "Windows")}"',
    })
    if b.get("block_heavy_assets") or b.get("block_hosts") or b.get("direct_hosts"):
        heavy = _HEAVY if b.get("block_heavy_assets") else ()
        blocked = tuple(h.lower() for h in (b.get("block_hosts") or []))
        cache = None
        if b.get("direct_hosts"):
            from .asset_cache import AssetCache
            cache = AssetCache(
                pathlib.Path(cfg["_root"]) / "out" / "cache" / "cdn",
                list(b["direct_hosts"]),
                fp["user_agent"],
                log=cfg.get("_log"),
            )
            ctx._wb_cache = cache  # type: ignore[attr-defined]

        async def _route(route):
            req = route.request
            url = req.url.lower()
            if blocked and any(h in url for h in blocked):
                await route.abort()
                return
            if heavy and req.resource_type in heavy:
                await route.abort()
                return
            if cache is not None and await cache.handle(route):
                return
            await route.continue_()

        await ctx.route("**/*", _route)
    return ctx


async def first_page(ctx: BrowserContext):
    if ctx.pages:
        return ctx.pages[0]
    return await ctx.new_page()
