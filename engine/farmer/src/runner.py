from __future__ import annotations

import asyncio
import pathlib
import random
import time
from typing import Optional

from . import browser as browser_mod
from . import chat as chat_mod
from . import google_auth, imap_verify
from . import store as store_mod
from .store import norm_email
from .fingerprint import profile_for
from .proxy_pool import Proxy, ProxyPool
from .workbuddy import WorkBuddy


NON_RETRYABLE_STATUSES = (
    "FAIL_RISK_RESTRICTED",
    "FAIL_GOOGLE_CAPTCHA",
    "FAIL_GOOGLE_CHALLENGE",
    "FAIL_GOOGLE_BLOCKED",
    "FAIL_NEED_PASSWORD",
    "FAIL_LINK_DEAD",
)

_PERMANENT_AUTH_HINTS = (
    "permanent:",
    "wrong_totp",
    "wrong_cred",
    "wrong code",
    "sai mã",
    "invalid code",
    "mã không hợp lệ",
    "wrong password",
    "sai mật khẩu",
    "couldn't find your google account",
    "không tìm thấy tài khoản google",
    "từ chối mã totp",
    "từ chối thông tin đăng nhập",
    "không có password",
)


def _is_permanent_auth_error(detail: str) -> bool:
    low = (detail or "").lower()
    return any(h in low for h in _PERMANENT_AUTH_HINTS)


class Runner:
    def __init__(self, cfg: dict, pool: Optional[ProxyPool], store: store_mod.Store, log, headless=None):
        self.cfg = cfg
        self.pool = pool
        self.store = store
        self.log = log
        self.headless = headless
        self.out_dir = pathlib.Path(cfg["_root"]) / cfg["run"].get("output_dir", "out")
        self.shots_dir = self.out_dir / "shots"
        self.shots_dir.mkdir(parents=True, exist_ok=True)
        self.profiles_dir = pathlib.Path(cfg["_root"]) / cfg["run"].get("profiles_dir", "profiles")
        self.profiles_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ public
    async def run_all(self, accounts: list[store_mod.Account], ref_link: str,
                      limit: Optional[int] = None) -> list[dict]:
        todo = [a for a in accounts if not self.store.is_done(a.email)]
        if limit:
            todo = todo[:limit]
        self.log.info(f"[run] {len(todo)}/{len(accounts)} account cần chạy "
                      f"(concurrency={self.cfg['run'].get('concurrency', 2)})")
        sem = asyncio.Semaphore(int(self.cfg["run"].get("concurrency", 2)))
        rows = await asyncio.gather(*[self._guarded(a, ref_link, sem) for a in todo],
                                    return_exceptions=True)
        out = []
        for r in rows:
            if isinstance(r, Exception):
                self.log.error(f"[run] task lỗi: {r!r}")
            else:
                out.append(r)
        return out

    async def _guarded(self, acc, ref_link, sem) -> dict:
        async with sem:
            lo, hi = (self.cfg["run"].get("delay_between_accounts") or [0, 0])[:2]
            await asyncio.sleep(random.uniform(float(lo), float(hi)))
            return await self.run_one(acc, ref_link)

    # -------------------------------------------------------------------- core
    async def run_one(self, acc: store_mod.Account, ref_link: str) -> dict:
        attempts = int(self.cfg["run"].get("max_attempts", 3))
        attempt_timeout_s = float(self.cfg.get("run", {}).get("attempt_timeout_s", 360) or 360)
        status, detail, shot = "FAIL_UNKNOWN", "", None
        proxy_used = "-"

        for attempt in range(1, attempts + 1):
            proxy: Optional[Proxy] = None
            if self.pool is not None and self.cfg.get("proxy", {}).get("enabled", True):
                proxy = await self.pool.next(acc.key)
                proxy_used = proxy.label()

            self.log.info(f"[{acc.email}] attempt {attempt}/{attempts} proxy={proxy_used}")
            try:
                status, detail, shot = await asyncio.wait_for(
                    self._attempt(acc, ref_link, proxy),
                    timeout=attempt_timeout_s,
                )
            except asyncio.TimeoutError:
                status = "FAIL_TIMEOUT"
                detail = f"quá thời gian attempt ({attempt_timeout_s:.0f}s)"
                self.log.warning(f"[{acc.email}] {detail}")
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                status, detail, shot = "FAIL_EXCEPTION", f"{type(exc).__name__}: {exc}", shot
                self.log.exception(f"[{acc.email}] exception: {exc}")

            if status.startswith("OK"):
                break
            # lỗi do chính sách/identity/credential sai thì retry vô nghĩa
            if status in NON_RETRYABLE_STATUSES or (
                status == "FAIL_GOOGLE_AUTH" and _is_permanent_auth_error(detail)
            ):
                break
            if proxy is not None and self.pool is not None:
                self.pool.mark_failure(proxy, detail)
            if attempt < attempts:
                backoff = random.uniform(1.5, 3.5) * attempt
                self.log.warning(f"[{acc.email}] {status} -> thử lại sau {backoff:.1f}s")
                await asyncio.sleep(backoff)

        await self.store.record(acc.email, ref_link, proxy_used, status, detail, shot,
                                str(self.profiles_dir / _pname(acc.email)))
        self.log.info(f"[{acc.email}] => {status} | {detail}")
        return {"email": acc.email, "status": status, "detail": detail, "proxy": proxy_used}

    async def _attempt(self, acc: store_mod.Account, ref_link: str, proxy: Optional[Proxy]):
        fp = profile_for(acc.email)
        profile_dir = self.profiles_dir / _pname(acc.email)
        ctx = await browser_mod.launch_context(self.cfg, profile_dir, fp, proxy, headless=self.headless)
        # nạp cookie nếu account dùng dạng cookie thay vì mật khẩu
        from . import cookies as cookie_mod
        ck = cookie_mod.load(self.cfg, acc.email)
        if ck:
            ready, missing, extra = cookie_mod.check_oauth_ready(ck)
            await cookie_mod.apply(ctx, ck, self.log)
            if not ready:
                self.log.warning(f"[{acc.email}] cookie thiếu {missing} -> Google sẽ từ chối OAuth "
                                 f"(cần cookie có SID/HSID/SSID/APISID/SAPISID)")
            else:
                self.log.info(f"[{acc.email}] cookie đủ bộ OAuth ({len(extra)} cookie __Secure-*)")
        page = await browser_mod.first_page(ctx)
        page.set_default_timeout(int(self.cfg["browser"].get("action_timeout_ms", 20000)))
        wb = WorkBuddy(self.cfg, page, self.log)
        shot = None

        try:
            auth_email = "" if store_mod.is_synthetic_email(acc.email) else acc.email
            # 0) nếu acc mua dạng "link bấm là đăng nhập" -> tiêu thụ link trước
            if acc.login_url:
                from . import fastlogin
                try:
                    existing_cookies = await ctx.cookies()
                except Exception:  # noqa: BLE001
                    existing_cookies = []
                has_sid = any(
                    c.get("name") == "SID" and "google" in (c.get("domain") or "")
                    for c in existing_cookies
                )
                if has_sid:
                    self.log.info(f"[{acc.email}] profile đã có SID Google -> bỏ qua mở lại fast-login")
                else:
                    self.log.info(f"[{acc.email}] tiêu thụ fast-login link...")
                    ok, link_email, detail = await fastlogin.consume(ctx, acc.login_url, self.log)
                    if link_email:
                        if store_mod.is_synthetic_email(acc.email):
                            auth_email = link_email
                            self.log.info(f"[{acc.email}] email thật từ link: {auth_email}")
                        elif norm_email(link_email) != acc.key:
                            self.log.warning(f"[{acc.email}] link trả acc {link_email} != email khai báo")
                    if not ok:
                        if acc.password:
                            self.log.warning(f"[{acc.email}] {detail} -> chuyển sang đăng nhập bằng mật khẩu")
                        else:
                            shot = await self._shot(page, acc.email, "link-dead")
                            return "FAIL_LINK_DEAD", detail, shot
                    else:
                        self.log.info(f"[{acc.email}] link OK: {detail}")

            # 0b) làm sạch phiên Keycloak cũ (nếu lần trước đã dính 403)
            await wb.clear_keycloak_session()

            # 1) mở ref link
            await wb.open_ref(ref_link)
            attached, ref_detail = await wb.check_ref_attached(ref_link)
            self.log.info(f"[{acc.email}] ref: {ref_detail}")
            await wb.handle_invite_applied()

            # 2) nếu đã đăng nhập sẵn -> vào app luôn
            kc = await wb.wait_keycloak(30)
            if kc is None:
                if await wb.detect_risk_block():
                    shot = await self._shot(page, acc.email, "risk-before-google")
                    return "FAIL_RISK_RESTRICTED", "WorkBuddy chặn ngay từ trang login", shot
                self.log.info("[wb] không có Keycloak -> thử vào app trực tiếp (đã đăng nhập)")

            # 3) nếu chưa đăng nhập: bấm Sign up with Google
            if kc is not None:
                if not await wb.start_google_signup(kc):
                    shot = await self._shot(page, acc.email, "no-google-button")
                    if await wb.detect_risk_block():
                        return ("FAIL_RISK_RESTRICTED",
                                "Keycloak first-broker-login trả 403 Account Access Restricted", shot)
                    return "FAIL_SELECTOR", "không bấm được #social-google", shot

                # 4) đăng nhập Google
                try:
                    await google_auth.login(
                        page, auth_email, acc.password, acc.totp_secret, log=self.log,
                        timeout_ms=300000,
                        captcha_key=(self.cfg.get("captcha", {}).get("api_key") or ""),
                        captcha_provider=self.cfg.get("captcha", {}).get("provider", "capsolver"),
                    )
                except google_auth.GoogleBlocked as exc:
                    shot = await self._shot(page, acc.email, "google-blocked")
                    return "FAIL_GOOGLE_BLOCKED", f"Google chặn phiên tự động: {exc}", shot
                except google_auth.GoogleCaptcha as exc:
                    shot = await self._shot(page, acc.email, "google-captcha")
                    return "FAIL_GOOGLE_CAPTCHA", f"Google chèn captcha ảnh: {exc}", shot
                except google_auth.GoogleChallenge as exc:
                    shot = await self._shot(page, acc.email, "google-challenge")
                    return "FAIL_GOOGLE_CHALLENGE", f"{exc} -> cần totp_secret hoặc warm profile", shot
                except google_auth.GoogleInvalidCreds as exc:
                    shot = await self._shot(page, acc.email, "google-auth-failed")
                    if not acc.password and (
                        "challenge/pwd" in (page.url or "") or "không có password" in str(exc)
                    ):
                        return ("FAIL_NEED_PASSWORD",
                                "link/cookie chỉ tạo phiên một phần, Google đòi mật khẩu "
                                "-> cần email|password", shot)
                    return "FAIL_GOOGLE_AUTH", f"permanent: {exc}"[:200], shot
                except google_auth.GoogleAuthFailed as exc:
                    shot = await self._shot(page, acc.email, "google-auth-failed")
                    if not acc.password and (
                        "challenge/pwd" in (page.url or "")
                        or "mật khẩu" in str(exc)
                        or "không có password" in str(exc)
                    ):
                        return ("FAIL_NEED_PASSWORD",
                                "link/cookie chỉ tạo phiên một phần, Google đòi mật khẩu "
                                "-> cần email|password", shot)
                    return "FAIL_GOOGLE_AUTH", str(exc)[:200], shot

                # 5) quay lại app
                returned = await wb.wait_app_return(60)
                if not returned:
                    shot = await self._shot(page, acc.email, "no-app-return")
                    if await wb.detect_risk_block():
                        return ("FAIL_RISK_RESTRICTED",
                                "Keycloak first-broker-login trả 403 Account Access Restricted", shot)
                    return "FAIL_OAUTH_RETURN", f"không quay lại app, url={page.url[:110]}", shot

                await asyncio.sleep(random.uniform(0.4, 0.8))
                await wb.handle_invite_applied()

                # 6) form bổ sung (nếu có)
                signup_acc = acc if (auth_email == acc.email or not auth_email) else store_mod.Account(
                    email=auth_email, password=acc.password, totp_secret=acc.totp_secret,
                    imap_app_password=acc.imap_app_password, login_url=acc.login_url,
                )
                ok, detail = await wb.complete_signup_form(signup_acc)
                if not ok and "không xác định" not in detail:
                    shot = await self._shot(page, acc.email, "signup-failed")
                    if "risk" in detail:
                        return "FAIL_RISK_RESTRICTED", detail, shot
                    return "FAIL_SIGNUP", detail, shot

            # 6b) chọn khu vực đăng ký nếu chưa (areaInfoComplete) — thiếu bước
            # này backend không cấp welcome 250 + Free Plan 100 credit.
            try:
                await wb.ensure_region_complete()
            except Exception as exc:  # noqa: BLE001
                self.log.warning(f"[{acc.email}] region: {type(exc).__name__}: {exc}")

            # 7) vào app
            if not await wb.open_app(45):
                shot = await self._shot(page, acc.email, "no-app")
                return "FAIL_SELECTOR", f"không vào được /app, url={page.url[:90]}", shot

            # 8) BẮT BUỘC: chat 1 câu với model Max mới tính là active
            if self.cfg.get("activation", {}).get("enabled", True):
                ok_chat, chat_detail = await chat_mod.activate_with_chat(self.cfg, page, self.log)
                shot = await self._shot(page, acc.email, "after-chat") if not ok_chat else None
                if not ok_chat:
                    return "FAIL_ACTIVATION_CHAT", chat_detail, shot
                return "OK_ACTIVATED", chat_detail, None

            return "OK_ACTIVATED", "vào được app (chưa chat)", None

        finally:
            try:
                await asyncio.wait_for(ctx.close(), timeout=10)
            except Exception:  # noqa: BLE001
                pass

    # ---------------------------------------------------------------- helpers
    async def _wait_email_link(self, acc: store_mod.Account) -> Optional[str]:
        imap = self.cfg.get("imap", {})
        self.log.info(f"[{acc.email}] chờ mail kích hoạt...")
        return await asyncio.to_thread(
            imap_verify.wait_for_activation_link,
            acc.email, acc.imap_app_password,
            imap.get("link_regex", r"https?://\S*(verify|confirm|activate)\S*"),
            imap.get("host", "imap.gmail.com"),
            int(imap.get("port", 993)),
            imap.get("search_from", ""),
            int(imap.get("timeout_s", 180)),
        )

    async def _shot(self, page, email: str, tag: str) -> Optional[str]:
        if not self.cfg["run"].get("screenshot_on_error", True):
            return None
        path = self.shots_dir / f"{int(time.time())}_{_pname(email)[:10]}_{tag}.png"
        try:
            await page.screenshot(path=str(path), full_page=True)
            return str(path)
        except Exception:  # noqa: BLE001
            return None


def _pname(email: str) -> str:
    import hashlib
    from .store import norm_email
    return hashlib.sha1(norm_email(email).encode()).hexdigest()[:16]
