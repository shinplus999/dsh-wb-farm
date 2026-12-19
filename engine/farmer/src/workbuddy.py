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

AGREEMENT_MODAL_MARKERS = (
    "service agreement and privacy terms",
    "acceptable use policy",
    "thỏa thuận dịch vụ",
    "chính sách quyền riêng tư",
    "服务协议",
    "隐私政策",
)

AGREEMENT_DIALOG_CONFIRM_SELECTORS = (
    '[role="dialog"] button:has-text("Confirm")',
    '.ant-modal button:has-text("Confirm")',
    '[role="dialog"] button:has-text("Agree")',
    '.ant-modal button:has-text("Agree")',
    '[role="dialog"] button:has-text("Xác nhận")',
    '.ant-modal button:has-text("Xác nhận")',
    '[role="dialog"] button:has-text("Đồng ý")',
    '.ant-modal button:has-text("Đồng ý")',
    '[role="dialog"] button:has-text("确认")',
    '.ant-modal button:has-text("确认")',
    '[role="dialog"] button:has-text("同意")',
    '.ant-modal button:has-text("同意")',
)

AGREEMENT_FALLBACK_BUTTONS = (
    'button:has-text("Confirm")',
    'button:has-text("Xác nhận")',
    'button:has-text("确认")',
)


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


async def frame_visible(fr) -> bool:
    """Iframe Keycloak có hiển thị thật không.

    Trang /login của WorkBuddy luôn render sẵn iframe Keycloak với opacity 0 khi
    nó đang tự chọn account có sẵn (SelectAccount). Nếu không kiểm tra opacity,
    tool sẽ bấm nhầm nút Google trong iframe ẩn và phá luồng auto-select.
    """
    try:
        el = await fr.frame_element()
        return bool(await el.evaluate(
            "e => { const s = getComputedStyle(e);"
            " return s.display !== 'none' && s.visibility !== 'hidden'"
            " && parseFloat(s.opacity || '1') > 0.05; }"
        ))
    except Exception:  # noqa: BLE001
        return True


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
        started = loop.time()
        last_risk = 0.0
        while loop.time() < deadline:
            # Profile đã đăng nhập sẵn: trang nhảy thẳng vào /app (không còn /login)
            # -> không có iframe Keycloak, khỏi chờ đủ timeout_s.
            cur = self.page.url or ""
            if "workbuddy.ai" in cur and "/login" not in cur and "/invite" not in cur:
                return None
            # Trang /invite không render iframe Keycloak sau 12s -> profile đã có
            # session WorkBuddy (lần trước vào thẳng /app được), khỏi chờ 45s.
            if "/invite" in cur and loop.time() - started >= 12.0:
                has_iframe = False
                for fr in self.page.frames:
                    try:
                        if not fr.is_detached() and "openid-connect/auth" in (fr.url or ""):
                            has_iframe = True
                            break
                    except Exception:  # noqa: BLE001
                        continue
                if not has_iframe:
                    self.log.info("[wb] /invite không có iframe Keycloak sau 12s -> coi như đã đăng nhập")
                    return None
            # ưu tiên phát hiện chặn: nếu Keycloak session cũ resume thẳng vào
            # first-broker-login thì không có form đăng nhập nào để bấm
            if loop.time() - last_risk >= 1.0:
                last_risk = loop.time()
                if await self.detect_risk_block():
                    return None
            for fr in self.page.frames:
                if fr.is_detached():
                    continue
                u = fr.url or ""
                if "openid-connect/auth" in u and "login-actions" not in u:
                    if not await frame_visible(fr):
                        continue
                    self.log.info("[wb] đã thấy iframe Keycloak")
                    return fr
            await asyncio.sleep(0.2)
        self.log.warning(f"[wb] quá {timeout_s}s chưa thấy iframe Keycloak (url={self.page.url[:90]})")
        return None

    async def detect_risk_block(self) -> bool:
        if "first-broker-login" in (self.page.url or ""):
            return True
        txt = (await dom.body_text(self.page, 20000)).lower()
        return any(m in txt for m in RISK_BLOCK_MARKERS)

    @staticmethod
    def _is_workbuddy_host(host: str) -> bool:
        h = (host or "").lower().rstrip(".")
        return h == "workbuddy.ai" or h.endswith(".workbuddy.ai")

    def _is_app_return_url(self, url: str) -> bool:
        if not url or "accounts.google.com" in url or "first-broker-login" in url:
            return False
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        path = (parsed.path or "").lower()
        if "openid-connect/auth" in url or "/login-actions/" in path:
            return False
        return_paths = (
            "/app",
            "/login/started",
            "/login/select",
            "/invite",
            "/dashboard",
            "/workspace",
            "/onboarding",
        )
        if any(p in path for p in return_paths):
            return True
        if self._is_workbuddy_host(host) and not path.startswith("/login"):
            return True
        if self.base and self.base.rstrip("/") in url and not path.startswith("/login"):
            return True
        return False

    def _is_early_auth_complete_url(self, url: str) -> bool:
        if not url or "accounts.google.com" in url or "first-broker-login" in url:
            return False
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        path = (parsed.path or "").lower()
        if "openid-connect/auth" in url or "/login-actions/" in path:
            return False
        done_paths = (
            "/app",
            "/login/started",
            "/login/select",
            "/dashboard",
            "/workspace",
            "/onboarding",
        )
        if any(p in path for p in done_paths):
            return True
        if self._is_workbuddy_host(host) and not path.startswith("/login") and not path.startswith("/invite"):
            return True
        return False

    # ------------------------------------------------------- google signup entry
    async def _tick_consent_checkboxes(self, kc: Frame) -> None:
        """Tick các checkbox đồng ý điều khoản trong iframe Keycloak (cả DOM event lẫn click thật)."""
        for sel in ("#agree-policy-account-service", "#agree-policy-account-privacy"):
            try:
                loc = kc.locator(sel).first
                if await loc.count() and await loc.is_visible() and not await loc.is_checked():
                    await loc.check(force=True, timeout=5000)
                    continue
            except Exception:  # noqa: BLE001
                pass
            try:
                await asyncio.wait_for(
                    kc.evaluate(
                        """(s) => { const el = document.querySelector(s);
                             if (!el) return;
                             el.checked = true;
                             el.dispatchEvent(new Event('change', {bubbles: true}));
                             el.dispatchEvent(new Event('input', {bubbles: true})); }""", sel),
                    timeout=5.0,
                )
            except Exception:  # noqa: BLE001
                pass

    async def _click_google_button(self, kc: Frame) -> bool:
        """Tìm và bấm nút đăng nhập Google đang hiển thị trong iframe Keycloak."""
        for sel in self._s("google_signup_button"):
            try:
                loc = kc.locator(sel).first
                if await loc.count() and await loc.is_visible():
                    await loc.click(timeout=10000)
                    return True
            except Exception:  # noqa: BLE001
                continue
        return False

    async def confirm_agreement_modal(self, kc: Optional[Frame] = None) -> bool:
        """Bấm Confirm nếu WorkBuddy bật popup 'Service Agreement and Privacy Terms'."""
        scopes = [self.page]
        if kc is not None:
            try:
                if not kc.is_detached():
                    scopes.append(kc)
            except Exception:  # noqa: BLE001
                pass

        for scope in scopes:
            if scope is None:
                continue
            txt = (await dom.body_text(scope, 8000)).lower()
            if not any(m in txt for m in AGREEMENT_MODAL_MARKERS):
                continue
            if await dom.click_any(scope, AGREEMENT_DIALOG_CONFIRM_SELECTORS, timeout_ms=250):
                self.log.info("[wb] đã bấm Confirm trên modal Service Agreement")
                return True
            if any(
                m in txt
                for m in ("service agreement and privacy terms", "acceptable use policy", "thỏa thuận dịch vụ", "服务协议")
            ):
                if await dom.click_any(scope, AGREEMENT_FALLBACK_BUTTONS, timeout_ms=250):
                    self.log.info("[wb] đã bấm Confirm trên modal Service Agreement")
                    return True
        return False

    async def start_google_signup(self, kc: Frame) -> bool:
        """Tick consent trong Keycloak rồi bấm Google. Keycloak sẽ đẩy top-level sang Google."""
        if await self.detect_risk_block():
            return False
        await self._tick_consent_checkboxes(kc)
        await self.confirm_agreement_modal(kc)

        loop = asyncio.get_running_loop()
        clicked = False
        # chờ nút Google render xong trong iframe (Keycloak load chậm qua proxy)
        find_deadline = loop.time() + 40
        while loop.time() < find_deadline:
            cur_url = self.page.url or ""
            if "accounts.google.com" in cur_url or self._is_early_auth_complete_url(cur_url):
                return True
            if "first-broker-login" in cur_url or await self.detect_risk_block():
                return False
            if kc.is_detached():
                self.log.warning("[wb] iframe Keycloak bị detach trước khi bấm nút Google")
                return False
            await self.confirm_agreement_modal(kc)
            if await self._click_google_button(kc):
                clicked = True
                self.log.info("[wb] đã bấm nút Google trong Keycloak")
                break
            await asyncio.sleep(0.25)
        if not clicked:
            self.log.warning("[wb] không bấm được nút Google trong Keycloak")
            return False

        redirect_deadline = loop.time() + 90
        while loop.time() < redirect_deadline:
            url = self.page.url or ""
            if "accounts.google.com" in url:
                return True
            if "first-broker-login" in url or await self.detect_risk_block():
                self.log.warning(f"[wb] bị risk block khi chuyển Google, url={url[:90]}")
                return False
            if self._is_early_auth_complete_url(url):
                self.log.info(f"[wb] đã chuyển thẳng về app, url={url[:90]}")
                return True
            if await self.confirm_agreement_modal(kc):
                await asyncio.sleep(0.5)
                post_url = self.page.url or ""
                if "accounts.google.com" in post_url or self._is_early_auth_complete_url(post_url):
                    return True
                try:
                    if not kc.is_detached():
                        await self._tick_consent_checkboxes(kc)
                        await self._click_google_button(kc)
                except Exception:  # noqa: BLE001
                    pass
                continue
            await asyncio.sleep(0.25)
        self.log.warning(f"[wb] không sang Google, url={self.page.url[:90]}")
        return False

    async def wait_app_return(self, timeout_s: int = 120) -> bool:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_s
        same_url = ""
        same_since = loop.time()
        last_risk = 0.0
        while loop.time() < deadline:
            url = self.page.url or ""
            if "first-broker-login" in url:
                return False
            if loop.time() - last_risk >= 1.0:
                last_risk = loop.time()
                if await self.detect_risk_block():
                    return False
            if self._is_app_return_url(url):
                return True
            # Sau Google login, Keycloak có thể trả về /login?... rồi SPA mới đổi
            # URL. Nếu đứng yên trên workbuddy.ai quá 8s thì coi như đã về app,
            # khỏi chờ oan tới hết timeout (trước đây 150s).
            try:
                host = (urlparse(url).hostname or "").lower()
            except Exception:  # noqa: BLE001
                host = ""
            if self._is_workbuddy_host(host):
                if url != same_url:
                    same_url, same_since = url, loop.time()
                elif loop.time() - same_since >= 8.0:
                    self.log.warning(f"[wb] wait_app_return: đứng ở {url[:90]} quá 8s -> coi như đã về app")
                    return True
            else:
                same_url, same_since = "", loop.time()
            await asyncio.sleep(0.25)
        self.log.warning(f"[wb] wait_app_return hết {timeout_s}s, url={(self.page.url or '')[:110]}")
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

    REGION_SUBMIT_SELECTORS = (
        '.page-region .cb-btn:has-text("Submit")',
        '.page-region .cb-btn:has-text("提交")',
        '.page-region .cb-btn',
        'div.cb-btn:has-text("Submit")',
        'div.cb-btn:has-text("提交")',
        'button:has-text("Submit")',
        'button:has-text("提交")',
    )

    async def complete_region_if_needed(self) -> bool:
        """Trang /register/user/complete: chọn region mặc định rồi bấm Submit.

        WorkBuddy không cấp gói welcome (250) + Free Plan (100) nếu tài khoản
        chưa hoàn tất bước chọn khu vực đăng ký (areaInfoComplete=false).
        Frontend mặc định chọn khu vực theo IP (thường là Singapore) và chỉ
        cần bấm nút Submit của component cb-btn.
        """
        cur = self.page.url or ""
        is_region = "/register/user/complete" in cur
        if not is_region:
            try:
                txt = (await dom.body_text(self.page, 3000)).lower()
                is_region = ("select registration region" in txt
                             or "选择注册地区" in txt
                             or "選擇註冊地區" in txt)
            except Exception:  # noqa: BLE001
                is_region = False
        if not is_region:
            return True
        self.log.info("[wb] trang chọn region -> bấm Submit khu vực mặc định")
        loc = await dom.first_visible(self.page, list(self.REGION_SUBMIT_SELECTORS), timeout_ms=5000)
        if loc is None:
            # Chưa có khu vực mặc định: mở dropdown TDesign và chọn item đầu tiên
            # (Singapore/新加坡). Popup của TDesign render ở body, không nằm trong
            # .page-region, nên tìm .t-select-option trên toàn trang.
            try:
                trig = await dom.first_visible(
                    self.page,
                    ['.page-region input', '.page-region .t-select-input',
                     '.page-region .t-select', '.page-region [class*="select"]',
                     '.page-region [role="combobox"]'],
                    timeout_ms=4000)
                if trig is not None:
                    await trig.click()
                    await asyncio.sleep(0.5)
                    # Popup là portal ngoài .page-region: <ul class="dropdown-section"><li>...
                    opts = self.page.locator('.t-popup li, ul.dropdown-section li')
                    count = await opts.count()
                    picked = False
                    for idx in range(min(count, 30)):
                        opt = opts.nth(idx)
                        try:
                            if not await opt.is_visible():
                                continue
                            txt = (await opt.inner_text()).strip()
                            if txt in ("Singapore", "新加坡"):
                                await opt.click()
                                picked = True
                                break
                        except Exception:  # noqa: BLE001
                            continue
                    if not picked:
                        for idx in range(min(count, 30)):
                            opt = opts.nth(idx)
                            try:
                                if await opt.is_visible():
                                    await opt.click()
                                    picked = True
                                    break
                            except Exception:  # noqa: BLE001
                                continue
                    if not picked:
                        await dom.click_any(self.page, [
                            '.t-popup li:has-text("Singapore")',
                            '.t-popup li:has-text("新加坡")',
                            '.t-popup li',
                        ], timeout_ms=3000)
                    await asyncio.sleep(0.5)
            except Exception:  # noqa: BLE001
                pass
            loc = await dom.first_visible(self.page, list(self.REGION_SUBMIT_SELECTORS), timeout_ms=6000)
        if loc is None:
            self.log.warning("[wb] không thấy nút Submit ở trang chọn region")
            return False
        try:
            await loc.click(timeout=8000)
        except Exception as exc:  # noqa: BLE001
            self.log.warning(f"[wb] bấm Submit region lỗi: {type(exc).__name__}")
            return False
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 20
        while loop.time() < deadline:
            await asyncio.sleep(0.3)
            if "/register/user/complete" not in (self.page.url or ""):
                self.log.info(f"[wb] đã xác nhận region -> {self.page.url[:90]}")
                await asyncio.sleep(0.6)
                return True
        self.log.warning("[wb] bấm Submit region nhưng vẫn ở trang chọn region")
        return False

    async def ensure_region_complete(self) -> bool:
        """Bảo đảm areaInfoComplete=true trước khi vào app/chat.

        Nếu tài khoản đã hoàn tất, trang /register/user/complete sẽ tự
        redirect đi nơi khác; nếu chưa, trang hiện form chọn khu vực và ta
        bấm Submit mặc định. Không có bước này backend không cấp gói
        welcome 250 + Free Plan 100 credit.
        """
        if not await self.complete_region_if_needed():
            return False
        cur = self.page.url or ""
        if "/register/user/complete" in cur:
            return True
        base = (self.base or "https://www.workbuddy.ai").rstrip("/")
        try:
            await self.page.goto(base + "/register/user/complete",
                                 wait_until="domcontentloaded", timeout=30000)
        except Exception:  # noqa: BLE001
            return True
        await asyncio.sleep(0.8)
        cur2 = self.page.url or ""
        if "/register/user/complete" not in cur2:
            try:
                txt = (await dom.body_text(self.page, 3000)).lower()
                if ("select registration region" not in txt
                        and "选择注册地区" not in txt
                        and "選擇註冊地區" not in txt):
                    return True
            except Exception:  # noqa: BLE001
                return True
        return await self.complete_region_if_needed()

    async def complete_signup_form(self, account) -> tuple[bool, str]:
        await self.complete_region_if_needed()
        # Không có form bổ sung (trang /login/started, /invite, /app...) thì
        # thoát ngay; trước đây loop 6 bước × timeout ~5s làm treo thêm ~30s.
        form_sels = (self._s("fullname_input") + self._s("company_input")
                     + self._s("signup_email_input") + self._s("signup_password_input"))
        if await dom.first_visible(self.page, form_sels, timeout_ms=800) is None:
            return True, "không có form bổ sung"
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
                await asyncio.sleep(random.uniform(0.8, 1.5))
            else:
                await asyncio.sleep(0.5)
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
                await asyncio.sleep(1.2)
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
