from __future__ import annotations

import asyncio
import random
import re
from typing import Optional
from urllib.parse import urlparse

from playwright.async_api import BrowserContext, Frame, Page

from . import captcha as captcha_mod
from . import dom

_FIRST = ["Nguyen", "Tran", "Le", "Pham", "Hoang", "Vu", "Dang", "Bui", "Do", "Ngo"]
_MID = ["Van", "Thi", "Minh", "Quang", "Huu", "Duc", "Thanh", "Ngoc"]
_LAST = ["An", "Binh", "Cuong", "Dung", "Hai", "Hieu", "Khanh", "Linh", "Long", "Nam",
         "Phuc", "Quan", "Son", "Tam", "Trung", "Tuan", "Vy", "Yen"]
_COMPANY = ["An Phat Digital", "Viet Solutions", "TechViet JSC", "Sao Mai Media",
            "Dong Duong Labs", "Hanoi Cloud", "Mekong Studio", "Lac Hong Tech"]

RISK_BLOCK_MARKERS = [
    "account access restricted",
    "temporarily unavailable due to security policy",
    "tài khoản bị hạn chế",
    "security policy restrictions",
]


def fake_identity(email: str) -> dict:
    rnd = random.Random(hash(email.strip().lower()) & 0xFFFFFFFF)
    full = " ".join([rnd.choice(_FIRST), rnd.choice(_MID), rnd.choice(_LAST)])
    local = email.split("@")[0]
    handle = re.sub(r"[^a-z0-9]", "", local.lower())[:20] or "user"
    return {
        "full_name": full,
        "company": rnd.choice(_COMPANY),
        "handle": handle,
        "phone": f"09{rnd.randrange(10000000, 99999999)}",
    }


class WorkBuddy:
    """Flow thật của workbuddy.ai (Keycloak realm 'copilot' nhúng trong iframe)."""

    def __init__(self, cfg: dict, page: Page, log):
        self.cfg = cfg
        self.page = page
        self.ctx: BrowserContext = page.context
        self.log = log
        self.sel: dict = cfg.get("selectors", {})
        self.wb: dict = cfg.get("workbuddy", {})
        self.base = self.wb.get("base_url", "")

    def _s(self, key: str) -> list[str]:
        return list(self.sel.get(key) or [])

    # ------------------------------------------------------------- ref / entry
    async def clear_keycloak_session(self) -> int:
        """Xoá cookie phiên Keycloak cũ để mỗi lần chạy là 1 auth session mới.

        Giữ nguyên cookie của Google (accounts.google.com) và cookie ref của site.
        """
        pats = ("auth_session", "keycloak", "kc_", "kc-", "identity", "idp")
        try:
            cookies = await self.ctx.cookies()
        except Exception:  # noqa: BLE001
            return 0
        killed = 0
        for c in cookies:
            name = (c.get("name") or "").lower()
            domain = (c.get("domain") or "").lower()
            if "workbuddy.ai" not in domain:
                continue
            if any(p in name for p in pats):
                try:
                    await self.ctx.clear_cookies(domain=c["domain"], name=c["name"])
                    killed += 1
                except Exception:  # noqa: BLE001
                    pass
        if killed:
            self.log.info(f"[wb] xoá {killed} cookie phiên Keycloak cũ")
        return killed

    @staticmethod
    def ref_code(ref_link: str) -> str:
        u = urlparse(ref_link)
        m = re.search(r"/(?:r|ref|invite|i)/([A-Za-z0-9_-]+)", u.path)
        if m:
            return m.group(1)
        q = dict(p.split("=", 1) for p in u.query.split("&") if "=" in p)
        for k in ("code", "ref", "invite", "referral"):
            if k in q:
                return q[k]
        return u.path.strip("/").split("/")[-1] or ""

    async def open_ref(self, ref_link: str) -> None:
        nav_to = int(self.cfg["browser"].get("navigation_timeout_ms", 45000))
        self.log.info(f"[wb] mở ref link: {ref_link}")
        last = None
        for attempt in range(3):
            try:
                await self.page.goto(ref_link, wait_until="commit", timeout=nav_to)
                return
            except Exception as exc:  # noqa: BLE001
                last = exc
                self.log.warning(f"[wb] goto lần {attempt + 1} lỗi: {type(exc).__name__}")
                await asyncio.sleep(3)
        if last:
            raise last

    async def check_ref_attached(self, ref_link: str) -> tuple[bool, str]:
        code = self.ref_code(ref_link)
        if not code:
            return False, "không parse được mã ref"
        try:
            cookies = await self.ctx.cookies()
        except Exception:  # noqa: BLE001
            cookies = []
        blob = " ".join(f"{c.get('name')}={c.get('value')}" for c in cookies)
        try:
            storage = await self.page.evaluate(
                "() => { try { return JSON.stringify({ls: {...localStorage}, ss: {...sessionStorage}}); }"
                " catch (e) { return '{}'; } }")
        except Exception:  # noqa: BLE001
            storage = "{}"
        url = self.page.url
        hit = code.lower() in blob.lower() or code.lower() in (storage or "").lower() \
            or code.lower() in url.lower()
        return hit, ("ref gắn OK" if hit else "không thấy mã ref trong cookie/storage/url")

    # ---------------------------------------------------------- keycloak frame
    async def wait_keycloak(self, timeout_s: int = 120) -> Optional[Frame]:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_s
        while loop.time() < deadline:
            # ưu tiên phát hiện chặn: nếu Keycloak session cũ resume thẳng vào
            # first-broker-login thì không có form đăng nhập nào để bấm
            if await self.detect_risk_block():
                return None
            for fr in self.page.frames:
                if fr.is_detached():
                    continue
                u = fr.url or ""
                if "openid-connect/auth" in u and "login-actions" not in u:
                    return fr
            await asyncio.sleep(1)
        return None

    async def detect_risk_block(self) -> bool:
        if "first-broker-login" in (self.page.url or ""):
            return True
        txt = (await dom.body_text(self.page, 20000)).lower()
        return any(m in txt for m in RISK_BLOCK_MARKERS)

    # ------------------------------------------------------- google signup entry
    async def start_google_signup(self, kc: Frame) -> bool:
        """Tick consent trong Keycloak rồi bấm Google. Keycloak sẽ đẩy top-level sang Google."""
        for sel in ("#agree-policy-account-service", "#agree-policy-account-privacy"):
            try:
                await kc.evaluate(
                    """(s) => { const el = document.querySelector(s);
                         if (!el) return;
                         el.checked = true;
                         el.dispatchEvent(new Event('change', {bubbles: true}));
                         el.dispatchEvent(new Event('input', {bubbles: true})); }""", sel)
            except Exception:  # noqa: BLE001
                pass

        clicked = False
        # chờ nút Google render xong trong iframe (Keycloak load chậm qua proxy)
        for _ in range(40):
            for sel in self._s("google_signup_button"):
                try:
                    loc = kc.locator(sel).first
                    if await loc.count() and await loc.is_visible():
                        await loc.click(timeout=10000)
                        clicked = True
                        break
                except Exception:  # noqa: BLE001
                    continue
            if clicked:
                break
            await asyncio.sleep(1)
        if not clicked:
            self.log.warning("[wb] không bấm được nút Google trong Keycloak")
            return False

        for _ in range(90):
            if "accounts.google.com" in (self.page.url or ""):
                return True
            await asyncio.sleep(1)
        self.log.warning(f"[wb] không sang Google, url={self.page.url[:90]}")
        return False

    async def wait_app_return(self, timeout_s: int = 120) -> bool:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_s
        while loop.time() < deadline:
            url = self.page.url or ""
            if "first-broker-login" in url:
                return False
            if "accounts.google.com" not in url and (
                "/login/select" in url or "/invite" in url or "/dashboard" in url
                or (self.base and self.base in url)
            ):
                return True
            await asyncio.sleep(1)
        return False

    # ------------------------------------------------------------- signup form
    async def _solve_captcha(self) -> bool:
        cap_cfg = self.cfg.get("captcha", {})
        if not cap_cfg.get("enabled"):
            return False
        found = await captcha_mod.detect_captcha(self.page)
        if not found:
            return False
        kind, sitekey = found
        key = cap_cfg.get("api_key") or ""
        if not key or key in ("CAPSOLVER_KEY", ""):
            self.log.warning("[wb] có captcha nhưng chưa cấu hình api_key")
            return False
        solver = captcha_mod.CaptchaSolver(
            cap_cfg.get("provider", "capsolver"), key,
            poll_interval_s=cap_cfg.get("poll_interval_s", 3),
            timeout_s=cap_cfg.get("timeout_s", 180))
        try:
            token = await solver.solve(kind, self.page.url, sitekey, extra={
                "user_agent": await self.page.evaluate("() => navigator.userAgent")})
        except Exception as exc:  # noqa: BLE001
            self.log.warning(f"[wb] giải captcha lỗi: {exc}")
            return False
        await captcha_mod.inject_token(self.page, token)
        return True

    async def complete_signup_form(self, account) -> tuple[bool, str]:
        ident = fake_identity(account.email)
        for step in range(6):
            filled = False
            if await dom.fill_any(self.page, self._s("fullname_input"), ident["full_name"], timeout_ms=2000):
                filled = True
            if await dom.fill_any(self.page, self._s("company_input"), ident["company"], timeout_ms=1200):
                filled = True
            if await dom.fill_any(self.page, self._s("signup_email_input"), account.email, timeout_ms=1000):
                filled = True
            if account.password and await dom.fill_any(self.page, self._s("signup_password_input"),
                                                       account.password, timeout_ms=1000):
                filled = True
            try:
                boxes = self.page.locator(", ".join(self._s("tos_checkbox")))
                for i in range(min(await boxes.count(), 3)):
                    b = boxes.nth(i)
                    if await b.is_visible() and not await b.is_checked():
                        await b.check(force=True)
            except Exception:  # noqa: BLE001
                pass
            await self._solve_captcha()
            if await dom.click_any(self.page, self._s("submit_button"), timeout_ms=4000):
                filled = True
                await asyncio.sleep(random.uniform(2.5, 4.5))
            else:
                await asyncio.sleep(1.5)
            if await self.is_activated():
                return True, "activated"
            if await self.detect_risk_block():
                return False, "risk restricted"
            if not filled and step >= 2:
                break
        if await self.is_activated():
            return True, "activated"
        return False, "không xác định được trạng thái active"

    # ---------------------------------------------------------------- app
    APP_PATH = "/app"

    async def handle_invite_applied(self) -> bool:
        """Trang xác nhận 'Invite code applied successfully' -> bấm Back to Home."""
        txt = (await dom.body_text(self.page, 4000)).lower()
        if "invite code applied" in txt or "mã mời" in txt and "thành công" in txt:
            self.log.info("[wb] invite code đã áp dụng")
            if await dom.click_text(self.page, ["Back to Home", "Về trang chủ"], 5000):
                await asyncio.sleep(4)
            return True
        return False

    async def open_app(self, timeout_s: int = 90) -> bool:
        """Mở /app và chờ ô chat của app."""
        base = (self.base or "https://www.workbuddy.ai").rstrip("/")
        url = base + self.APP_PATH
        try:
            await self.page.goto(url, wait_until="domcontentloaded",
                                 timeout=int(self.cfg["browser"].get("navigation_timeout_ms", 45000)))
        except Exception as exc:  # noqa: BLE001
            self.log.warning(f"[wb] mở {url} lỗi: {type(exc).__name__}")
            return False
        loc = await dom.first_visible(
            self.page, ['div[contenteditable="true"]', 'button.cr-model-selector__trigger'],
            timeout_ms=timeout_s * 1000)
        if loc is None:
            self.log.warning(f"[wb] /app không có ô chat, url={self.page.url[:90]}")
            return False
        self.log.info(f"[wb] vào app OK: {self.page.url[:80]}")
        return True

    # ---------------------------------------------------------------- statuses
    async def is_activated(self) -> bool:
        url = (self.page.url or "").lower()
        for p in self.wb.get("activated_paths", []):
            if p.lower() in url:
                return True
        return await dom.first_visible(self.page, self._s("dashboard_markers"), timeout_ms=1200) is not None
