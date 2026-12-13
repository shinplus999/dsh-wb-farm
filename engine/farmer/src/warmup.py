"""Nuôi account Google để tăng trust trước khi đem đi farm ref.

Acc mới reg (dù mua hay tự tạo) có trust ~0: Google chưa có lịch sử thiết bị,
WorkBuddy/Tencent thấy "tài khoản lạ" là chặn. Module này mô phỏng sử dụng thật
trong vài phút/ngày, nhiều ngày liên tiếp:

    search Google -> xem YouTube -> Drive -> Gmail -> myaccount

Lịch sử nuôi lưu ở profiles/<hash>/warmup.json, runner có thể yêu cầu tối thiểu
`run.min_warmup_days` ngày trước khi cho account vào hàng farm.
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import json
import pathlib
import random
from typing import Optional

from playwright.async_api import Page

from . import browser as browser_mod
from . import google_auth
from .fingerprint import profile_for

QUERIES = [
    "thời tiết hà nội hôm nay", "cách học tiếng anh hiệu quả", "giá vàng sjc",
    "du lịch đà lạt tháng 12", "python async await ví dụ", "tin tức công nghệ",
    "quán cà phê gần đây", "hướng dẫn nấu phở", "review laptop văn phòng",
    "lịch thi đấu bóng đá", "mẹo tiết kiệm điện", "học guitar cơ bản",
]

STEPS = [
    ("search", "https://www.google.com/search?q={q}&hl=vi", 25, 55),
    ("youtube", "https://www.youtube.com/results?search_query={q}", 25, 60),
    ("drive", "https://drive.google.com/drive/my-drive", 15, 30),
    ("gmail", "https://mail.google.com/mail/u/0/", 20, 45),
    ("account", "https://myaccount.google.com/", 15, 35),
]

CHALLENGE_MARKERS = [
    "verify it's you", "xác minh", "unusual activity", "hoạt động bất thường",
    "couldn't sign you in", "không thể đăng nhập",
]


def _meta_path(profile_dir: pathlib.Path) -> pathlib.Path:
    return profile_dir / "warmup.json"


def load_history(profile_dir: pathlib.Path) -> list[str]:
    p = _meta_path(profile_dir)
    if not p.exists():
        return []
    try:
        return list(json.loads(p.read_text(encoding="utf-8")).get("days", []))
    except Exception:  # noqa: BLE001
        return []


def record_day(profile_dir: pathlib.Path) -> int:
    days = load_history(profile_dir)
    today = _dt.date.today().isoformat()
    if today not in days:
        days.append(today)
    _meta_path(profile_dir).write_text(
        json.dumps({"days": days, "updated": _dt.datetime.now().isoformat()}, ensure_ascii=False),
        encoding="utf-8")
    return len(days)


def warm_days(profile_dir: pathlib.Path) -> int:
    return len(load_history(profile_dir))


async def _scroll(page: Page, rounds: int = 3) -> None:
    for _ in range(rounds):
        try:
            await page.mouse.wheel(0, random.randint(300, 900))
        except Exception:  # noqa: BLE001
            pass
        await asyncio.sleep(random.uniform(1.5, 4.0))


async def _challenged(page: Page) -> Optional[str]:
    try:
        txt = (await page.evaluate("() => document.body ? document.body.innerText.toLowerCase() : ''"))[:20000]
    except Exception:  # noqa: BLE001
        return None
    for m in CHALLENGE_MARKERS:
        if m in txt:
            return m
    return None


async def warm_account(cfg: dict, account, proxy, log,
                       minutes: float = 6.0, headless: bool = True) -> tuple[bool, str]:
    profile_dir = pathlib.Path(cfg["_root"]) / cfg["run"].get("profiles_dir", "profiles") / _pname(account.email)
    fp = profile_for(account.email)
    ctx = await browser_mod.launch_context(cfg, profile_dir, fp, proxy, headless=headless)
    page = await browser_mod.first_page(ctx)
    try:
        await page.goto("https://www.google.com/", wait_until="domcontentloaded", timeout=90000)
        await asyncio.sleep(random.uniform(2, 4))

        # đảm bảo đã đăng nhập
        if "myaccount.google.com" not in page.url:
            logged_in = False
            try:
                await page.goto("https://myaccount.google.com/", wait_until="domcontentloaded", timeout=90000)
                await asyncio.sleep(3)
                logged_in = "myaccount.google.com" in page.url and "signin" not in page.url
            except Exception:  # noqa: BLE001
                pass
            if not logged_in:
                log.info(f"[warm] {account.email}: chưa có session, đăng nhập")
                await page.goto("https://accounts.google.com/", wait_until="domcontentloaded", timeout=90000)
                await asyncio.sleep(2)
                await google_auth.login(page, account.email, account.password, account.totp_secret,
                                        log=log, timeout_ms=240000,
                                        captcha_key=(cfg.get("captcha", {}).get("api_key") or ""))

        deadline = asyncio.get_running_loop().time() + minutes * 60
        steps_done = 0
        for name, url_tpl, lo, hi in STEPS:
            if asyncio.get_running_loop().time() >= deadline:
                break
            q = random.choice(QUERIES).replace(" ", "+")
            url = url_tpl.format(q=q)
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=90000)
            except Exception as exc:  # noqa: BLE001
                log.warning(f"[warm] {name} lỗi: {type(exc).__name__}")
                continue
            await asyncio.sleep(random.uniform(2, 5))
            hit = await _challenged(page)
            if hit:
                log.warning(f"[warm] {account.email}: Google challenge '{hit}' ở bước {name}")
                return False, f"challenge: {hit}"
            await _scroll(page, rounds=random.randint(2, 4))
            await asyncio.sleep(random.uniform(lo, hi) / 4)  # chia nhỏ để không vượt deadline
            steps_done += 1
            log.info(f"[warm] {account.email}: {name} xong")

        days = record_day(profile_dir)
        return True, f"{steps_done} bước, tổng {days} ngày nuôi"
    finally:
        try:
            await ctx.close()
        except Exception:  # noqa: BLE001
            pass


def _pname(email: str) -> str:
    import hashlib
    from .store import norm_email
    return hashlib.sha1(norm_email(email).encode()).hexdigest()[:16]
