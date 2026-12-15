from __future__ import annotations

import asyncio
import time
from typing import Optional
from urllib.parse import urlparse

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
    'button:has-text("继续")',
    'button:has-text("繼續")',
    'button:has-text("Allow")',
    'button:has-text("Cho phép")',
    'button:has-text("允许")',
    'button:has-text("允許")',
    'button:has-text("I understand")',
    'button:has-text("Tôi hiểu")',
    'button:has-text("我了解")',
    'button:has-text("Accept")',
    'button:has-text("Chấp nhận")',
    'button:has-text("同意")',
    'input[type="submit"][value*="understand" i]',
    'input[type="submit"][value*="hiểu" i]',
    'div[role="button"]:has-text("Continue")',
    'div[role="button"]:has-text("Tiếp tục")',
    'div[role="button"]:has-text("继续")',
    'span:has-text("Continue")',
    'span:has-text("继续")',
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
WRONG_TOTP_MARKERS = [
    "wrong code",
    "sai mã",
    "invalid code",
    "mã không hợp lệ",
    "that code didn't work",
    "code has expired",
    "mã đã hết hạn",
]
WRONG_CRED_MARKERS = [
    "wrong password",
    "sai mật khẩu",
    "couldn't find your google account",
    "không tìm thấy tài khoản google",
    "that password is incorrect",
    "mật khẩu không đúng",
    "enter a valid email",
    "nhập một email hợp lệ",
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


class GoogleInvalidCreds(GoogleAuthFailed):
    """Email, mật khẩu hoặc mã TOTP bị Google từ chối vĩnh viễn."""


async def on_google(page: Page) -> bool:
    return "accounts.google.com" in (page.url or "")


async def _quick(page: Page, selectors, timeout_ms: int = 2000):
    return await dom.first_visible(page, selectors, timeout_ms=timeout_ms)


def _marker_in(txt: str, markers) -> Optional[str]:
    low = (txt or "").lower()
    for m in markers:
        if m in low:
            return m
    return None


async def _saw_marker(page: Page, markers) -> Optional[str]:
    return _marker_in(await dom.body_text(page, 20000), markers)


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
    say(f"[google] bắt đầu login (url={(page.url or '')[:80]})")
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_ms / 1000

    email_done = False
    pass_done = False
    totp_attempts = 0
    totp_retry_ready = True
    last_totp_window: Optional[int] = None
    captcha_tries = 0
    twofa_clicks = 0
    chooser_attempts = 0
    last_chooser_url = ""
    consent_clicks = 0
    last_consent_url = ""
    last_stage = ""
    stuck = 0
    stage_since = loop.time()

    while loop.time() < deadline:
        if not await on_google(page):
            # rời accounts.google.com = đã xong (hoặc popup tự đóng)
            await asyncio.sleep(0.15)
            if not await on_google(page):
                say("[google] rời accounts.google.com -> hoàn tất")
                return

        body_txt = await dom.body_text(page, 20000)
        blocked = _marker_in(body_txt, BLOCK_MARKERS)
        if blocked:
            raise GoogleBlocked(blocked)

        wrong_cred = _marker_in(body_txt, WRONG_CRED_MARKERS)
        if wrong_cred:
            raise GoogleInvalidCreds(f"Google từ chối thông tin đăng nhập: {wrong_cred}")

        url_lower = (page.url or "").lower()
        totp_loc = await _quick(page, TOTP_SELECTORS, 120) if totp_attempts < 2 else None
        on_totp_challenge = "/challenge/totp" in url_lower or (
            totp_attempts > 0 and totp_loc is not None
        )
        wrong_totp = _marker_in(body_txt, WRONG_TOTP_MARKERS)
        if not wrong_totp and on_totp_challenge and totp_attempts > 0:
            wrong_totp = _marker_in(body_txt, ("try again", "hãy thử lại"))
        if wrong_totp and (on_totp_challenge or totp_attempts > 0):
            if totp_attempts >= 2:
                raise GoogleInvalidCreds(
                    f"Google từ chối mã TOTP sau {totp_attempts} lần thử: {wrong_totp}"
                )
            if totp_attempts == 1 and not totp_retry_ready:
                now = time.time()
                cur_win = int(now) // 30
                if last_totp_window is not None and cur_win <= last_totp_window:
                    wait_s = min(
                        max((last_totp_window + 1) * 30 - now + 0.5, 0.5),
                        max(0.5, deadline - loop.time()),
                    )
                    say(f"[google] TOTP bị từ chối ({wrong_totp}), chờ cửa sổ 30s mới ({wait_s:.1f}s) để thử lại")
                    await asyncio.sleep(wait_s)
                totp_retry_ready = True
                stuck = 0
                stage_since = loop.time()
                continue

        # 0a) account chooser (chỉ chạy khi thật sự ở màn chọn tài khoản, tránh bấm nhầm email badge ở màn consent/challenge)
        is_chooser_url = (
            "accountchooser" in url_lower
            or "signinchooser" in url_lower
            or "oauthchooseaccount" in url_lower
        )
        is_non_chooser = (not is_chooser_url) and (
            "/challenge/" in url_lower
            or "/oauth" in url_lower
            or "consent" in url_lower
            or "speedbump" in url_lower
        )
        url_path = urlparse(page.url or "").path.lower()
        on_consent_like = (
            "consent" in url_path
            or "speedbump" in url_path
            or url_path.startswith("/signin/oauth")
            or "/oauth/" in url_path
        )
        if chooser_attempts < 3 and (
            is_chooser_url
            or (
                not is_non_chooser
                and await _quick(page, ['div[role="link"][data-identifier]', 'div[data-authuser]'], 150)
            )
        ):
            picked = False
            target_email = (email or "").strip().lower()
            if target_email:
                exact_sels = [
                    f'div[role="link"][data-identifier="{email}"]',
                    f'div[role="link"][data-identifier="{target_email}"]',
                ]
                if is_chooser_url:
                    exact_sels.extend([
                        f'div[data-identifier="{email}"]',
                        f'div[data-email="{email}"]',
                        f'div[data-identifier="{target_email}"]',
                        f'div[data-email="{target_email}"]',
                    ])
                # Chờ tile của đúng email hiện ra (trang accountchooser render bất đồng bộ;
                # trước đây count()/is_visible() chạy 1 lần lúc DOM chưa xong -> trượt tile
                # rồi bấm nhầm "Use another account" -> Google đòi mật khẩu).
                try:
                    loc = await dom.first_visible(page, exact_sels, timeout_ms=2500)
                    if loc is not None:
                        say(f"[google] chooser -> chọn {email}")
                        await loc.click(timeout=8000)
                        picked = True
                except Exception:  # noqa: BLE001
                    picked = False
            if not picked and await dom.click_any(page, CHOOSER_OTHER, timeout_ms=2500):
                say("[google] chooser -> dùng tài khoản khác")
                picked = True
            if not picked:
                fallback_sels = ['div[role="link"][data-identifier]', 'div[data-authuser]']
                if is_chooser_url:
                    fallback_sels.append('div[data-email]')
                for sel in fallback_sels:
                    try:
                        loc = page.locator(sel).first
                        if await loc.count() and await loc.is_visible():
                            ident = ""
                            try:
                                ident = (
                                    (await loc.get_attribute("data-identifier"))
                                    or (await loc.get_attribute("data-email"))
                                    or ""
                                ).strip().lower()
                            except Exception:  # noqa: BLE001
                                ident = ""
                            if target_email and ident and ident != target_email:
                                continue
                            say(f"[google] chooser -> chọn tile đầu ({sel})")
                            await loc.click(timeout=8000)
                            picked = True
                            break
                    except Exception:  # noqa: BLE001
                        continue
            if picked:
                if url_lower == last_chooser_url:
                    chooser_attempts += 1
                else:
                    chooser_attempts = 1
                    last_chooser_url = url_lower
                # chờ trang điều hướng (tối đa 2s) để không bấm lặp tile khi đang chuyển trang
                wait_until = loop.time() + 2.0
                while loop.time() < wait_until and (page.url or "").lower() == url_lower:
                    await asyncio.sleep(0.1)
                if (page.url or "").lower() == url_lower:
                    await asyncio.sleep(0.2)
                continue

        # 0) captcha ảnh (thường xuất hiện ngay sau bước email hoặc mật khẩu)
        img_captcha = _marker_in(body_txt, IMAGE_CAPTCHA_MARKERS)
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
                        await loc.fill("")
                        await loc.type(text, delay=20)
                        if not await dom.click_any(page, CAPTCHA_NEXT, timeout_ms=6000):
                            await page.keyboard.press("Enter")
                        await asyncio.sleep(0.8)
                        continue
            raise GoogleCaptcha(img_captcha)

        # 1) account chooser fallback (nếu nút "Use another account" hiện riêng)
        if not email_done and not is_non_chooser and await _quick(page, CHOOSER_OTHER, 250):
            say("[google] account chooser -> dùng tài khoản khác")
            if await dom.click_any(page, CHOOSER_OTHER, timeout_ms=4000):
                await asyncio.sleep(0.4)
                continue
            try:
                loc = page.locator(f'div[data-identifier="{email}"]').first
                if await loc.count() and await loc.is_visible():
                    await loc.click()
                    await asyncio.sleep(0.4)
                    continue
            except Exception:  # noqa: BLE001
                pass

        # 2) email
        if not email_done and "/challenge/" not in url_lower and not on_consent_like:
            loc = await _quick(page, EMAIL_SELECTORS, 600)
            if loc is not None:
                say(f"[google] nhập email {email}")
                await loc.click()
                await loc.fill("")
                await loc.type(email, delay=15)
                await asyncio.sleep(0.12)
                if not await dom.click_any(page, EMAIL_NEXT, timeout_ms=6000):
                    try:
                        await page.keyboard.press("Enter")
                    except Exception:  # noqa: BLE001
                        pass
                email_done = True
                await asyncio.sleep(0.4)
                continue

        # 3) password (không phụ thuộc email_done để hỗ trợ vào thẳng /challenge/pwd)
        if not pass_done and not on_consent_like:
            loc = await _quick(page, PASS_SELECTORS, 500)
            if loc is not None:
                if not password:
                    raise GoogleAuthFailed("Google đòi mật khẩu nhưng acc không có password "
                                           "(link/cookie chỉ cho phiên một phần)")
                say("[google] nhập password")
                await loc.click()
                await loc.fill("")
                await loc.type(password, delay=15)
                await asyncio.sleep(0.12)
                if not await dom.click_any(page, PASS_NEXT, timeout_ms=6000):
                    try:
                        await page.keyboard.press("Enter")
                    except Exception:  # noqa: BLE001
                        pass
                pass_done = True
                email_done = True
                await asyncio.sleep(0.5)
                continue

        # 4) 2FA: TOTP trực tiếp, hoặc "Thử cách khác" -> Ứng dụng xác thực
        if totp_attempts < 2:
            loc = totp_loc
            if loc is not None:
                if not totp_secret:
                    raise GoogleChallenge("cần TOTP nhưng accounts.txt không có totp_secret")
                if totp_retry_ready:
                    import pyotp
                    now = time.time()
                    rem = 30 - (int(now) % 30)
                    if rem < 3:
                        wait_b = min(rem + 0.5, max(0.5, deadline - loop.time()))
                        say(f"[google] TOTP gần cuối chu kỳ ({rem}s), chờ {wait_b:.1f}s lấy mã mới")
                        await asyncio.sleep(wait_b)
                        now = time.time()
                    if last_totp_window is not None and int(now) // 30 <= last_totp_window:
                        wait_n = min((last_totp_window + 1) * 30 - now + 0.5, max(0.5, deadline - loop.time()))
                        say(f"[google] chờ cửa sổ TOTP mới ({wait_n:.1f}s)")
                        await asyncio.sleep(wait_n)
                        now = time.time()
                    code = pyotp.TOTP(totp_secret.replace(" ", "")).at(int(now))
                    totp_attempts += 1
                    last_totp_window = int(now) // 30
                    totp_retry_ready = False
                    say(f"[google] nhập TOTP {code} (lần {totp_attempts}/2)")
                    await loc.click()
                    await loc.fill("")
                    await loc.type(code, delay=20)
                    if not await dom.click_any(page, TOTP_NEXT, timeout_ms=6000):
                        await page.keyboard.press("Enter")
                    await asyncio.sleep(0.5)
                    continue

            if totp_secret and (pass_done or "/challenge/" in url_lower) and totp_loc is None:
                # a) trang "kiểm tra điện thoại" -> Thử cách khác
                if await dom.click_any(page, TRY_ANOTHER, timeout_ms=1200):
                    say("[google] 2FA: bấm 'Thử cách khác'")
                    twofa_clicks += 1
                    await asyncio.sleep(0.4)
                    continue
                # b) danh sách phương thức -> chọn Ứng dụng xác thực
                if await dom.click_any(page, AUTH_OPTION, timeout_ms=1200):
                    say("[google] 2FA: chọn 'Ứng dụng xác thực'")
                    twofa_clicks += 1
                    await asyncio.sleep(0.4)
                    continue

        # 5) consent / oauth grant / speedbump (bỏ qua nếu đang ở màn nhập TOTP)
        if (pass_done or "oauth" in url_lower or "consent" in url_lower or "speedbump" in url_lower) and not on_totp_challenge:
            if await dom.click_any(page, CONSENT_BUTTONS, timeout_ms=1200):
                # Chống loop: Google consent URL đổi token mỗi lần render nên so theo path
                consent_key = urlparse(page.url or "").path.lower()
                if consent_key == last_consent_url:
                    consent_clicks += 1
                else:
                    consent_clicks = 1
                    last_consent_url = consent_key
                say("[google] bấm consent")
                if consent_clicks > 6:
                    raise GoogleAuthFailed(
                        f"kẹt ở màn consent (bấm Continue {consent_clicks} lần không đi, url={(page.url or '')[:110]})")
                # chờ trang điều hướng thật (tối đa 2s) thay vì bấm lại ngay
                wait_until = loop.time() + 2.0
                while loop.time() < wait_until and (page.url or "").lower() == url_lower:
                    await asyncio.sleep(0.1)
                continue

        # 6) challenge: xử lý cả trường hợp không có totp_secret, kẹt 2FA hoặc TOTP đã thử hết lượt
        challenge = _marker_in(body_txt, CHALLENGE_MARKERS)
        if challenge:
            if not totp_secret or twofa_clicks >= 8:
                raise GoogleChallenge(f"Google yêu cầu xác minh: {challenge}")
            if totp_attempts >= 2 and stuck >= 3:
                raise GoogleInvalidCreds(
                    f"Google từ chối mã TOTP hoặc kẹt xác minh sau {totp_attempts} lần thử: {challenge}"
                )
            if totp_loc is None and totp_attempts == 0 and stuck >= 5:
                raise GoogleChallenge(f"Google yêu cầu xác minh: {challenge}")

        stage = f"email={email_done} pass={pass_done} totp={totp_attempts} url={page.url}"
        now_loop = loop.time()
        if stage == last_stage:
            stuck += 1
        else:
            stuck = 0
            last_stage = stage
            stage_since = now_loop
        stuck_s = now_loop - stage_since
        # Chặn theo thời gian thực: nếu body_text timeout 4s/lần thì đếm 25 vòng
        # sẽ mất ~100s; 15s là đủ để kết luận kẹt và nhường cho attempt sau.
        if stuck >= 25 or stuck_s >= 15.0 or (totp_attempts >= 2 and (stuck >= 5 or stuck_s >= 3.0)):
            raise GoogleAuthFailed(f"kẹt ở bước {stuck_s:.0f}s: {stage}")
        await asyncio.sleep(0.25)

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
