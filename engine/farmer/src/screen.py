"""Lọc account trước khi đem đi farm: acc có bị Google chặn không.

Chỉ đi tới bước nhập email của Google rồi phân loại, KHÔNG tạo account WorkBuddy,
KHÔNG gửi ref. Dùng để loại acc bị flag trước khi mua số lượng lớn.

    python -m src.main screen --accounts data/accounts.txt
    python -m src.main screen --email a@gmail.com
"""

from __future__ import annotations

import asyncio
import pathlib
from typing import Optional

from . import browser as browser_mod
from . import dom
from .fingerprint import profile_for
from .proxy_pool import Proxy
from .workbuddy import WorkBuddy

FLAG_MARKERS = [
    "trình duyệt hoặc ứng dụng này có thể không an toàn",
    "this browser or app may not be secure",
    "không thể đăng nhập cho bạn",
    "couldn't sign you in",
]
CAPTCHA_MARKERS = [
    "hãy nhập văn bản bạn nghe hoặc nhìn thấy",
    "type the text you hear or see",
    "enter the characters you see",
]
CHALLENGE_MARKERS = [
    "verify it's you", "xác minh", "unusual activity", "hoạt động bất thường",
    "2-step verification", "xác minh 2 bước",
]
PASSWORD_SELECTORS = ['input[type="password"]', 'input[name="Passwd"]']
EMAIL_SELECTORS = ['input[type="email"]', 'input[name="identifier"]', '#identifierId']


async def screen_account(cfg: dict, account, proxy: Optional[Proxy], log,
                         headless: bool = True, fresh: bool = False) -> tuple[str, str]:
    prof = pathlib.Path(cfg["_root"]) / cfg["run"].get("profiles_dir", "profiles") / _pname(account.email)
    if fresh and prof.exists():
        import shutil
        shutil.rmtree(prof, ignore_errors=True)
    fp = profile_for(account.email)
    ctx = await browser_mod.launch_context(cfg, prof, fp, proxy, headless=headless)
    page = await browser_mod.first_page(ctx)
    wb = WorkBuddy(cfg, page, log)
    try:
        await wb.clear_keycloak_session()
        await wb.open_ref(cfg["workbuddy"]["ref_link"])
        kc = await wb.wait_keycloak(90)
        if kc is None:
            if await wb.detect_risk_block():
                return "SITE_BLOCKED", "WorkBuddy chặn ngay từ trang login"
            return "NO_KEYCLOAK", "không thấy Keycloak iframe"
        if not await wb.start_google_signup(kc):
            if await wb.detect_risk_block():
                return "SITE_BLOCKED", "WorkBuddy first-broker-login 403 (acc đã bị chặn trước đó)"
            return "NO_GOOGLE_BUTTON", "không bấm được #social-google"

        loop = asyncio.get_running_loop()
        deadline = loop.time() + 90
        entered = False
        while loop.time() < deadline:
            url = page.url or ""
            txt = (await dom.body_text(page, 20000)).lower()

            if any(m in txt for m in FLAG_MARKERS):
                return "FLAGGED", "Google: trình duyệt/phiên không an toàn (acc bị chặn)"
            if any(m in txt for m in CAPTCHA_MARKERS):
                return "CAPTCHA", "Google chèn captcha ảnh"
            if any(m in txt for m in CHALLENGE_MARKERS):
                return "CHALLENGE", "Google đòi xác minh thiết bị/2FA"
            if await dom.first_visible(page, PASSWORD_SELECTORS, timeout_ms=600):
                return "GOOD", "Google chấp nhận email, hiện ô mật khẩu"
            if "accountchooser" in url:
                return "SESSION", "đã có session (cookie) — cần kiểm tra OAuth riêng"

            if not entered:
                loc = await dom.first_visible(page, EMAIL_SELECTORS, timeout_ms=1500)
                if loc is not None:
                    await loc.click()
                    await loc.fill("")
                    await loc.type(account.email, delay=70)
                    await asyncio.sleep(0.3)
                    try:
                        await page.keyboard.press("Enter")
                    except Exception:  # noqa: BLE001
                        pass
                    entered = True
                    log.info(f"[screen] {account.email}: đã nhập email")
            await asyncio.sleep(1)
        return "TIMEOUT", f"không phân loại được, url={page.url[:80]}"
    finally:
        try:
            await ctx.close()
        except Exception:  # noqa: BLE001
            pass


def _pname(email: str) -> str:
    import hashlib
    from .store import norm_email
    return hashlib.sha1(norm_email(email).encode()).hexdigest()[:16]
