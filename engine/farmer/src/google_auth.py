from __future__ import annotations

import asyncio
from typing import Optional

from playwright.async_api import Page

from . import dom

EMAIL_SELECTORS = [
    'input[type="email"]',
    'input[name="identifier"]',
    '#identifierId',
]
EMAIL_NEXT = [
    '#identifierNext button',
    '#identifierNext',
    'button:has-text("Next")',
    'button:has-text("Tiếp theo")',
]
PASS_SELECTORS = [
    'input[type="password"][name="passwd"]',
    'input[name="Passwd"]',
    'input[type="password"]',
]
PASS_NEXT = [
    '#passwordNext button',
    '#passwordNext',
    'button:has-text("Next")',
    'button:has-text("Tiếp theo")',
]
TOTP_SELECTORS = [
    'input[name="totpPin"]',
    'input[id="totpPin"]',
    'input[type="tel"][name="totpPin"]',
    'input[autocomplete="one-time-code"]',
]
TOTP_NEXT = [
    'button:has-text("Next")',
    'button:has-text("Tiếp theo")',
    'button:has-text("Verify")',
    'button:has-text("Xác minh")',
]
CHOOSER_OTHER = [
    'div[data-identifier] >> text=Use another account',
    'li:has-text("Use another account")',
    'div:has-text("Use another account")',
    'text=Use another account',
    'text=Dùng tài khoản khác',
]
CONSENT_BUTTONS = [
    'button:has-text("Continue")',
    'button:has-text("Tiếp tục")',
    'button:has-text("Allow")',
    'button:has-text("Cho phép")',
    'div[role="button"]:has-text("Continue")',
    'div[role="button"]:has-text("Tiếp tục")',
    'span:has-text("Continue")',
]
BLOCK_MARKERS = [
    "this browser or app may not be secure",
    "couldn't sign you in",
    "trình duyệt hoặc ứng dụng này có thể không bảo mật",
    "không thể đăng nhập",
    "your browser or app may not be secure",
]
CHALLENGE_MARKERS = [
    "verify it's you",
    "xác minh",
    "2-step verification",
    "xác minh 2 bước",
    "confirm your recovery",
    "unusual activity",
    "hoạt động bất thường",
]

IMAGE_CAPTCHA_MARKERS = [
    "type the text you hear or see",
    "hãy nhập văn bản bạn nghe hoặc nhìn thấy",
    "enter the characters you see",
    "type the characters you see",
    "nhập các ký tự bạn nhìn thấy",
]

CAPTCHA_INPUT = [
    'input[name="ca"]',
    'input#ca',
    'input[type="text"][id*="captcha" i]',
    'input[aria-label*="captcha" i]',
]
CAPTCHA_NEXT = [
    'button:has-text("Next")',
    'button:has-text("Tiếp theo")',
    'input[type="submit"]',
]

# 2FA: đổi sang phương thức nhập mã
TRY_ANOTHER = [
    'button:has-text("Thử cách khác")',
    'button:has-text("Try another way")',
    'div[role="button"]:has-text("Thử cách khác")',
    'div[role="button"]:has-text("Try another way")',
]
AUTH_OPTION = [
    'li:has-text("Ứng dụng xác thực")',
    'div[role="link"]:has-text("Ứng dụng xác thực")',
    'li:has-text("Authenticator")',
    'div[role="link"]:has-text("Authenticator")',
    'text=Ứng dụng xác thực',
]


class GoogleBlocked(RuntimeError):
    """Google từ chối phiên tự động (browser not secure / unusual traffic)."""


class GoogleChallenge(RuntimeError):
    """Google đòi captcha / xác minh thiết bị — cần warm-up headful."""


class GoogleCaptcha(RuntimeError):
    """Google chèn captcha ảnh ở bước mật khẩu (cần OCR hoặc xử lý tay)."""


class GoogleAuthFailed(RuntimeError):
    pass


async def on_google(page: Page) -> bool:
    return "accounts.google.com" in (page.url or "")


async def _quick(page: Page, selectors, timeout_ms: int = 2000):
    return await dom.first_visible(page, selectors, timeout_ms=timeout_ms)


async def _saw_marker(page: Page, markers) -> Optional[str]:
    txt = (await dom.body_text(page, 20000)).lower()
    for m in markers:
        if m in txt:
            return m
    return None


async def login(
    page: Page,
    email: str,
    password: str,
    totp_secret: str = "",
    log=None,
    timeout_ms: int = 300000,
    captcha_key: str = "",
    captcha_provider: str = "capsolver",
) -> None:
    """Điền toàn bộ flow đăng nhập Google trên page đang mở."""
    say = log.info if log else (lambda *a, **k: None)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_ms / 1000

    email_done = False
    pass_done = False
    totp_done = False
    captcha_tries = 0
    twofa_clicks = 0
    last_stage = ""
    stuck = 0

    while loop.time() < deadline:
        if not await on_google(page):
            # rời accounts.google.com = đã xong (hoặc popup tự đóng)
            await asyncio.sleep(0.5)
            if not await on_google(page):
                say("[google] rời accounts.google.com -> hoàn tất")
                return

        blocked = await _saw_marker(page, BLOCK_MARKERS)
        if blocked:
            raise GoogleBlocked(blocked)

        # 0a) account chooser (khi cookie đã có session) -> chọn đúng account
        if "accountchooser" in (page.url or "") or await _quick(
                page, ['div[role="link"][data-identifier]'], 800):
            picked = False
            if email:
                try:
                    loc = page.locator(f'div[role="link"][data-identifier="{email}"]').first
                    if await loc.count() and await loc.is_visible():
                        say(f"[google] chooser -> chọn {email}")
                        await loc.click(timeout=8000)
                        picked = True
                except Exception:  # noqa: BLE001
                    picked = False
            if not picked:
                for sel in ('div[role="link"][data-identifier]', 'div[data-email]',
                            'div[data-authuser]'):
                    try:
                        loc = page.locator(sel).first
                        if await loc.count() and await loc.is_visible():
                            say(f"[google] chooser -> chọn tile đầu ({sel})")
                            await loc.click(timeout=8000)
                            picked = True
                            break
                    except Exception:  # noqa: BLE001
                        continue
            if picked:
                await asyncio.sleep(3)
                continue

        # 0) captcha ảnh (thường xuất hiện ngay sau bước email hoặc mật khẩu)
        img_captcha = await _saw_marker(page, IMAGE_CAPTCHA_MARKERS)
        if img_captcha:
            if captcha_key and captcha_tries < 2:
                from .captcha import solve_image_captcha
                captcha_tries += 1
                say(f"[google] captcha ảnh, thử OCR lần {captcha_tries}")
                try:
                    text = await solve_image_captcha(page, captcha_key, captcha_provider)
                except Exception as exc:  # noqa: BLE001
                    text = None
                    say(f"[google] OCR lỗi: {exc}")
                if text:
                    loc = await _quick(page, CAPTCHA_INPUT, 3000)
                    if loc is not None:
                        await loc.click()
                        await loc.type(text, delay=90)
                        if not await dom.click_any(page, CAPTCHA_NEXT, timeout_ms=6000):
                            await page.keyboard.press("Enter")
                        await asyncio.sleep(3)
                        continue
            raise GoogleCaptcha(img_captcha)

        # 1) account chooser
        if not email_done and await _quick(page, CHOOSER_OTHER, 1200):
            say("[google] account chooser -> dùng tài khoản khác")
            if await dom.click_any(page, CHOOSER_OTHER, timeout_ms=4000):
                await asyncio.sleep(1.5)
                continue
            # thử chọn đúng account trong danh sách
            try:
                loc = page.locator(f'div[data-identifier="{email}"]').first
                if await loc.count() and await loc.is_visible():
                    await loc.click()
                    await asyncio.sleep(2)
                    continue
            except Exception:  # noqa: BLE001
                pass

        # 2) email
        if not email_done:
            loc = await _quick(page, EMAIL_SELECTORS, 2500)
            if loc is not None:
                say(f"[google] nhập email {email}")
                await loc.click()
                await loc.fill("")
                await loc.type(email, delay=70)
                await asyncio.sleep(0.4)
                if not await dom.click_any(page, EMAIL_NEXT, timeout_ms=6000):
                    try:
                        await page.keyboard.press("Enter")
                    except Exception:  # noqa: BLE001
                        pass
                email_done = True
                await asyncio.sleep(2.0)
                continue

        # 3) password
        if email_done and not pass_done:
            loc = await _quick(page, PASS_SELECTORS, 3000)
            if loc is not None:
                if not password:
                    raise GoogleAuthFailed("Google đòi mật khẩu nhưng acc không có password "
                                           "(link/cookie chỉ cho phiên một phần)")
                say("[google] nhập password")
                await loc.click()
                await loc.type(password, delay=70)
                await asyncio.sleep(0.4)
                if not await dom.click_any(page, PASS_NEXT, timeout_ms=6000):
                    try:
                        await page.keyboard.press("Enter")
                    except Exception:  # noqa: BLE001
                        pass
                pass_done = True
                await asyncio.sleep(3.0)
                continue

        # 4) 2FA: TOTP trực tiếp, hoặc "Thử cách khác" -> Ứng dụng xác thực
        if pass_done and not totp_done:
            loc = await _quick(page, TOTP_SELECTORS, 1500)
            if loc is not None:
                if not totp_secret:
                    raise GoogleChallenge("cần TOTP nhưng accounts.txt không có totp_secret")
                import pyotp
                code = pyotp.TOTP(totp_secret.replace(" ", "")).now()
                say(f"[google] nhập TOTP {code}")
                await loc.click()
                await loc.type(code, delay=90)
                if not await dom.click_any(page, TOTP_NEXT, timeout_ms=6000):
                    await page.keyboard.press("Enter")
                totp_done = True
                await asyncio.sleep(3.0)
                continue

            if totp_secret:
                # a) trang "kiểm tra điện thoại" -> Thử cách khác
                if await dom.click_any(page, TRY_ANOTHER, timeout_ms=1500):
                    say("[google] 2FA: bấm 'Thử cách khác'")
                    twofa_clicks += 1
                    await asyncio.sleep(2.5)
                    continue
                # b) danh sách phương thức -> chọn Ứng dụng xác thực
                if await dom.click_any(page, AUTH_OPTION, timeout_ms=1500):
                    say("[google] 2FA: chọn 'Ứng dụng xác thực'")
                    twofa_clicks += 1
                    await asyncio.sleep(2.5)
                    continue

        # 5) consent / oauth grant
        if pass_done:
            if await dom.click_any(page, CONSENT_BUTTONS, timeout_ms=1500):
                say("[google] bấm consent")
                await asyncio.sleep(2.0)
                continue

        # 6) challenge: chỉ báo lỗi khi đã thử đổi phương thức 2FA mà không được
        challenge = await _saw_marker(page, CHALLENGE_MARKERS)
        if challenge and (not totp_secret or twofa_clicks >= 8):
            raise GoogleChallenge(f"Google yêu cầu xác minh: {challenge}")

        stage = f"email={email_done} pass={pass_done} totp={totp_done} url={page.url}"
        if stage == last_stage:
            stuck += 1
        else:
            stuck = 0
            last_stage = stage
        if stuck >= 25:
            raise GoogleAuthFailed(f"kẹt ở bước: {stage}")
        await asyncio.sleep(1.0)

    raise GoogleAuthFailed(f"timeout đăng nhập Google (url={page.url})")


async def warmup(cfg: dict, account, proxy, log, headless: bool = False):
    """Mở Chrome thật, đăng nhập Google 1 lần, lưu session vào profile."""
    from . import browser as browser_mod, fingerprint

    fp = fingerprint.profile_for(account.email)
    profile_dir = cfg["_root"] + f"/{cfg['run']['profiles_dir']}/{_profile_name(account.email)}"
    import pathlib
    ctx = await browser_mod.launch_context(cfg, pathlib.Path(profile_dir), fp, proxy, headless=headless)
    page = await browser_mod.first_page(ctx)
    try:
        await page.goto("https://accounts.google.com/", wait_until="domcontentloaded", timeout=60000)
        await asyncio.sleep(2)
        if "myaccount.google.com" in page.url or await _quick(page, ['a[aria-label*="Google Account"]'], 2000):
            log.info("[google] profile đã có session, không cần đăng nhập")
        else:
            await login(page, account.email, account.password, account.totp_secret, log=log)
        await page.goto("https://myaccount.google.com/", wait_until="domcontentloaded", timeout=60000)
        await asyncio.sleep(2)
        ok = "myaccount.google.com" in page.url
        log.info(f"[google] warm-up {'OK' if ok else 'THẤT BẠI'} cho {account.email}")
        return ok
    finally:
        await ctx.close()


def _profile_name(email: str) -> str:
    import hashlib
    from .store import norm_email
    return hashlib.sha1(norm_email(email).encode()).hexdigest()[:16]
