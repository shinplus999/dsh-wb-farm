"""Tiêu thụ link "fast-login" (bấm là đăng nhập thẳng) trong đúng browser của tool.

Cơ chế thật của link: `api.../fast-login/?uid=...` -> 302 -> `accounts.google.com/MergeSession?uberauth=<token>`.
Token uberauth là **dùng một lần** và gắn với lần mở đầu tiên. Nếu:
  - người bán/người mua đã bấm link để kiểm tra, hoặc
  - quá hạn vài phút, hoặc
  - mở từ IP khác IP phát token,
thì Google chỉ set bộ cookie "xem myaccount" (OSID/ACCOUNT_CHOOSER) và **không** set SID — nhìn như
đã đăng nhập nhưng OAuth sẽ bị từ chối.

Module này bấm link rồi kiểm tra đúng thứ quyết định: có `SID` hay không.
"""

from __future__ import annotations

import asyncio
import re
from typing import Optional

SID_FAMILY = ("SID", "HSID", "SSID", "APISID", "SAPISID")
EMAIL_RX = re.compile(r"[\w.+-]+@(?:gmail|googlemail)\.[\w.]+", re.I)
ANY_EMAIL_RX = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+", re.I)


async def consume(ctx, url: str, log=None, timeout_s: int = 90) -> tuple[bool, Optional[str], str]:
    """Mở link, chờ redirect xong. Trả (có_SID, email, chi tiết)."""
    page = ctx.pages[0] if ctx.pages else await ctx.new_page()
    try:
        await page.goto(url, wait_until="commit", timeout=90000)
    except Exception as exc:  # noqa: BLE001
        return False, None, f"goto lỗi: {type(exc).__name__}"

    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while loop.time() < deadline:
        u = page.url or ""
        if "fast-login" not in u and "mergesession" not in u.lower() and (
            "myaccount.google.com" in u or "accounts.google.com" in u
            or u.rstrip("/").endswith("google.com")
        ):
            break
        await asyncio.sleep(0.2)
    try:
        await page.wait_for_load_state("domcontentloaded", timeout=8000)
    except Exception:  # noqa: BLE001
        pass
    await asyncio.sleep(0.6)

    try:
        cookies = await ctx.cookies()
    except Exception:  # noqa: BLE001
        cookies = []
    names = {c["name"] for c in cookies if "google" in (c.get("domain") or "")}
    have = [n for n in SID_FAMILY if n in names]

    email = None
    try:
        txt = await page.evaluate("() => document.body ? document.body.innerText.slice(0,4000) : ''")
        m = EMAIL_RX.search(txt or "") or ANY_EMAIL_RX.search(txt or "")
        email = m.group(0) if m else None
    except Exception:  # noqa: BLE001
        pass

    # kiểm tra chéo: sang accounts.google.com xem có phải đăng nhập thật không
    logged_in_core = None
    try:
        await page.goto("https://accounts.google.com/", wait_until="domcontentloaded", timeout=60000)
        await asyncio.sleep(0.8)
        txt2 = (await page.evaluate("() => document.body ? document.body.innerText : ''")) or ""
        asks_login = (
            "Email hoặc số điện thoại" in txt2
            or "Email or phone" in txt2
            or "Nhập mật khẩu" in txt2
            or "Enter your password" in txt2
            or "Đã đăng xuất" in txt2
            or "Signed out" in txt2
        )
        logged_in_core = not asks_login
        if not email:
            m2 = EMAIL_RX.search(txt2) or ANY_EMAIL_RX.search(txt2)
            if m2:
                email = m2.group(0)
        cookies2 = await ctx.cookies()
        names2 = {c["name"] for c in cookies2 if "google" in (c.get("domain") or "")}
        have = [n for n in SID_FAMILY if n in names2]
        if log and have:
            log.info(f"[link] cookie sau kiểm tra accounts.google.com: {have}")
    except Exception:  # noqa: BLE001
        pass

    ok = ("SID" in have) and (logged_in_core is not False)
    resolved = bool(email) or "google.com" in (page.url or "")
    if log:
        log.info(f"[link] url đích: {page.url[:90]}")
        log.info(f"[link] cookie đăng nhập: {have or 'KHÔNG CÓ'}")
        if email:
            log.info(f"[link] account: {email}")
        if logged_in_core is not None:
            log.info(f"[link] accounts.google.com coi là đã đăng nhập: {logged_in_core}")

    if ok:
        return True, email, f"có SID ({len(have)}/{len(SID_FAMILY)} cookie auth)"
    if resolved:
        return False, email, (f"link chỉ mở được myaccount (account {email or '?'}), thiếu SID để OAuth "
                              f"[{have or 'none'}] -> link đã hết hiệu lực dùng lại hoặc Google/proxy chặn MergeSession")
    return False, email, "link không mở được / không resolve ra account"
