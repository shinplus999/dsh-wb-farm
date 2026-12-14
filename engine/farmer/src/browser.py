from __future__ import annotations

import json
import os
import pathlib
import re
import sys
from typing import Optional

from playwright.async_api import BrowserContext, Playwright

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


def _ensure_chrome_signin_disabled(profile_dir: pathlib.Path) -> None:
    """Tắt Chrome browser sign-in (DICE AccountReconcilor) trên profile.

    Khi `signin.allowed` bật (mặc định của Chrome), mỗi lần MergeSession hoặc nạp
    cookie tạo phiên web mà không có DICE refresh token trong Chrome, tiến trình
    AccountReconcilor tự gọi /Logout?source=ChromiumAccountReconcilorDice sau ~1.5s
    và xoá sạch toàn bộ cookie SID/HSID/SSID.
    """
    default_dir = profile_dir / "Default"
    default_dir.mkdir(parents=True, exist_ok=True)
    prefs_path = default_dir / "Preferences"
    data: dict = {}
    if prefs_path.exists():
        try:
            loaded = json.loads(prefs_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:  # noqa: BLE001
            data = {}
    signin = data.get("signin")
    if not isinstance(signin, dict):
        signin = {}
    if signin.get("allowed") is False and signin.get("allowed_on_next_startup") is False:
        return
    signin["allowed"] = False
    signin["allowed_on_next_startup"] = False
    data["signin"] = signin
    prefs_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _installed_chrome_major() -> str:
    """Major version của Chrome đang cài (đọc thư mục cài đặt, không launch browser)."""
    bases: list[pathlib.Path] = []
    if sys.platform == "win32":
        for env in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            root = os.environ.get(env)
            if root:
                bases.append(pathlib.Path(root) / "Google" / "Chrome" / "Application")
    elif sys.platform == "darwin":
        bases.append(pathlib.Path(
            "/Applications/Google Chrome.app/Contents/Frameworks/"
            "Google Chrome Framework.framework/Versions"))
    else:
        bases.append(pathlib.Path("/opt/google/chrome"))
    for base in bases:
        try:
            names = [p.name for p in base.iterdir() if p.is_dir()]
        except OSError:
            continue
        vers = [n for n in names if re.match(r"^\d+(?:\.\d+)*$", n)]
        if vers:
            vers.sort(key=lambda v: [int(x) for x in v.split(".")], reverse=True)
            return vers[0].split(".")[0]
    return ""


def _clean_headless_ua() -> str:
    """UA Chrome thường (không có chữ HeadlessChrome) để Google không đánh dấu bot.

    Chrome headless tự gắn ``HeadlessChrome/<ver>`` vào User-Agent; ghi đè bằng
    UA reduced-format giống hệt Chrome có cửa sổ cùng major version đang cài.
    """
    major = _installed_chrome_major() or "158"
    if sys.platform == "win32":
        plat = "Windows NT 10.0; Win64; x64"
    elif sys.platform == "darwin":
        plat = "Macintosh; Intel Mac OS X 10_15_7"
    else:
        plat = "X11; Linux x86_64"
    return (f"Mozilla/5.0 ({plat}) AppleWebKit/537.36 "
            f"(KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36")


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
    use_stealth = bool(b.get("stealth", False))
    profile_dir.mkdir(parents=True, exist_ok=True)
    _ensure_chrome_signin_disabled(profile_dir)

    channel = b.get("channel")
    fp = dict(fp)

    kwargs: dict = {
        "user_data_dir": str(profile_dir),
        "headless": use_headless,
        "args": stealth.launch_args(headless=use_headless, stealth=use_stealth),
        "ignore_https_errors": bool(b.get("ignore_https_errors", False)),
        "accept_downloads": False,
        "slow_mo": b.get("slow_mo_ms", 0),
    }
    if use_stealth:
        real_ver = await engine_version(pw, channel)
        if real_ver:
            fp["user_agent"] = re.sub(r"Chrome/[\d.]+", f"Chrome/{real_ver}", fp["user_agent"])
        kwargs.update({
            "locale": b.get("locale", "vi-VN"),
            "timezone_id": b.get("timezone", "Asia/Ho_Chi_Minh"),
            "viewport": fp["viewport"],
            "screen": fp["screen"],
            "user_agent": fp["user_agent"],
            "device_scale_factor": fp["device_scale_factor"],
            "is_mobile": False,
            "has_touch": fp["has_touch"],
            "color_scheme": "light",
        })
    elif use_headless:
        kwargs["viewport"] = {"width": 1366, "height": 768}
        kwargs["user_agent"] = _clean_headless_ua()
    else:
        # Non-headless với Chrome thật: giữ viewport tự nhiên để outerHeight > innerHeight
        # và giữ nguyên UA reduced + Accept-Language chuẩn của Chrome.
        kwargs["no_viewport"] = True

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

    if use_stealth:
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
