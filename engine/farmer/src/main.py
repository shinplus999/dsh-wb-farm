from __future__ import annotations

import argparse
import asyncio
import json
import pathlib
import sys
from typing import Optional

from . import config as cfgmod
from . import logging_util
from . import store as store_mod
from .proxy_pool import ProxyPool
from .runner import Runner


def build_pool(cfg: dict) -> Optional[ProxyPool]:
    p = cfg.get("proxy", {})
    if not p.get("enabled", True):
        return None
    f = pathlib.Path(cfg["_root"]) / p.get("file", "data/proxies.txt")
    if not f.exists():
        raise SystemExit(f"không thấy file proxy: {f}")
    try:
        return ProxyPool.from_file(f, p.get("strategy", "round_robin"), int(p.get("max_failures", 2)))
    except ValueError as exc:
        raise SystemExit(f"proxy pool lỗi: {exc}") from exc


async def cmd_run(args, cfg, log) -> int:
    pool = build_pool(cfg)
    if getattr(args, "no_proxy", False):
        log.info("[proxy] --no-proxy: dùng IP thật của máy")
        pool = None
    accounts = store_mod.load_accounts(pathlib.Path(cfg["_root"]) / args.accounts)
    if not accounts:
        raise SystemExit("accounts.txt rỗng")
    ref_link = args.ref or cfg["workbuddy"].get("ref_link", "")
    if not ref_link or "REFCODE" in ref_link:
        raise SystemExit("chưa có ref link: dùng --ref hoặc sửa workbuddy.ref_link trong config.yaml")

    if pool and cfg["proxy"].get("health_check_before_run", True):
        log.info("[proxy] health check...")
        await pool.check_all(cfg["proxy"].get("health_check_url", "https://ipinfo.io/json"),
                             cfg["proxy"].get("require_country", ""), log=log)
        if not pool.alive():
            raise SystemExit("không có proxy sống — kiểm tra data/proxies.txt")

    st = store_mod.Store(pathlib.Path(cfg["_root"]) / cfg["run"].get("results_csv", "out/results.csv"))
    headless = False if args.headful else (True if args.headless else None)
    runner = Runner(cfg, pool, st, log, headless=headless)
    rows = await runner.run_all(accounts, ref_link, limit=args.limit)

    ok = sum(1 for r in rows if r["status"].startswith("OK"))
    log.info(f"[done] {ok}/{len(rows)} thành công")
    print_summary(rows)
    from . import browser as browser_mod
    await browser_mod.stop()
    return 0 if ok else 2


async def cmd_login(args, cfg, log) -> int:
    from . import google_auth
    pool = build_pool(cfg)
    if getattr(args, 'no_proxy', False):
        log.info('[proxy] --no-proxy: dung IP that')
        pool = None
    accounts = store_mod.load_accounts(pathlib.Path(cfg["_root"]) / args.accounts)
    targets = [a for a in accounts if not args.email or a.email.lower() == args.email.lower()]
    if not targets:
        raise SystemExit("không tìm thấy account")
    rc = 0
    for acc in targets:
        proxy = await pool.next(acc.key) if pool else None
        if proxy:
            log.info(f"[login] proxy={proxy.label()}")
        try:
            ok = await google_auth.warmup(cfg, acc, proxy, log, headless=args.headless)
        except google_auth.GoogleBlocked as exc:
            log.warning(f"[login] {acc.email}: Google TỪ CHỐI ({exc}) -> acc bị chặn, bỏ qua")
            ok = False
        except google_auth.GoogleCaptcha as exc:
            log.warning(f"[login] {acc.email}: Google chèn captcha ảnh ({exc}) -> cần captcha.api_key")
            ok = False
        except google_auth.GoogleChallenge as exc:
            log.warning(f"[login] {acc.email}: Google đòi xác minh ({exc})")
            ok = False
        except google_auth.GoogleAuthFailed as exc:
            log.warning(f"[login] {acc.email}: lỗi flow ({exc})")
            ok = False
        rc = 0 if ok else 1
    return rc


async def cmd_warmup(args, cfg, log) -> int:
    from . import warmup as warm_mod
    pool = build_pool(cfg)
    accounts = store_mod.load_accounts(pathlib.Path(cfg["_root"]) / args.accounts)
    targets = [a for a in accounts if not args.email or a.email.lower() == args.email.lower()]
    if not targets:
        raise SystemExit("không tìm thấy account")
    ok_n = 0
    for acc in targets:
        proxy = await pool.next(acc.key) if pool else None
        prof = pathlib.Path(cfg["_root"]) / cfg["run"].get("profiles_dir", "profiles") / warm_mod._pname(acc.email)
        before = warm_mod.warm_days(prof)
        ok, detail = await warm_mod.warm_account(cfg, acc, proxy, log,
                                                minutes=args.minutes, headless=not args.headful)
        after = warm_mod.warm_days(prof)
        log.info(f"[warm] {acc.email}: {'OK' if ok else 'FAIL'} | {detail} | ngày nuôi {before}->{after}")
        ok_n += 1 if ok else 0
    from . import browser as browser_mod
    await browser_mod.stop()
    log.info(f"[warm] {ok_n}/{len(targets)} account nuôi xong")
    return 0 if ok_n else 2


async def cmd_import_cookies(args, cfg, log) -> int:
    from . import cookies as cookie_mod
    src = pathlib.Path(args.file)
    if not src.exists():
        raise SystemExit(f"không thấy file: {src}")
    parsed = cookie_mod.parse_cookie_payload(src.read_bytes())
    if not parsed:
        raise SystemExit("không parse được cookie (hỗ trợ storage_state JSON / list JSON / 'a=1; b=2')")
    ready, missing, extra = cookie_mod.check_oauth_ready(parsed)
    p = cookie_mod.save(cfg, args.email, parsed)
    log.info(f"[cookie] đã lưu {len(parsed)} cookie -> {p}")
    if ready:
        log.info(f"[cookie] ĐỦ bộ OAuth (SID/HSID/SSID/APISID/SAPISID) + {len(extra)} cookie __Secure-*")
        log.info(f"[cookie] chạy: python -m src.main run --limit 1")
        return 0
    log.warning(f"[cookie] THIẾU {missing} -> Google sẽ trả /v3/signin/rejected, "
                f"không dùng được cho OAuth")
    log.warning("[cookie] đây là dạng link fast-login/OSID: chỉ xem được myaccount, không phải đăng nhập thật")
    return 2


async def cmd_screen(args, cfg, log) -> int:
    from . import screen as screen_mod
    pool = build_pool(cfg)
    accounts = store_mod.load_accounts(pathlib.Path(cfg["_root"]) / args.accounts)
    targets = [a for a in accounts if not args.email or a.email.lower() == args.email.lower()]
    if not targets:
        raise SystemExit("không tìm thấy account")
    results = []
    for acc in targets:
        proxy = await pool.next(acc.key) if pool else None
        status, detail = await screen_mod.screen_account(
            cfg, acc, proxy, log, headless=not args.headful, fresh=args.fresh)
        log.info(f"[screen] {acc.email:<34} {status:<14} {detail}")
        results.append((acc.email, status, detail))
    from . import browser as browser_mod
    await browser_mod.stop()

    good = [r for r in results if r[1] in ("GOOD", "SESSION")]
    print("\n=== KẾT QUẢ SCREEN ===")
    for e, s, d in results:
        print(f"  {e:<36} {s:<14} {d[:60]}")
    print(f"\n{len(good)}/{len(results)} acc dùng được")
    return 0 if good else 2


class LoginCallbackWatcher:
    """Theo dõi các request bind state CLI của WorkBuddy.

    Có 2 đường bind state:
      - ``POST /console/login/enterprise?state=...`` — trang /login hoặc /login/select
        tự chọn account đang đăng nhập (SelectAccount) rồi bind state.
      - ``GET /console/auth/login?platform=...&state=...`` — trang /login/started gọi.
        Nếu trả 200 + code 0 là đã bind; nếu trả 3xx về /login?... thì phải mở đúng
        Location đó để trang login chạy SelectAccount -> enterprise.
    """

    def __init__(self, page):
        self.page = page
        self.enterprise: Optional[dict] = None
        self.auth_login: Optional[dict] = None
        try:
            page.on("response", self._on_response)
        except Exception:  # noqa: BLE001
            pass

    @property
    def enterprise_ok(self) -> bool:
        return bool(self.enterprise and self.enterprise.get("ok"))

    @property
    def auth_login_ok(self) -> bool:
        """True khi request bind state (/console/auth/login) đã chạy xong.

        Server trả 200 + code 0 (bình thường) hoặc 302 về /login?...&state=...
        (đã bind state rồi mới redirect UI). Cả hai đều là hoàn tất.
        """
        al = self.auth_login
        if not al:
            return False
        if al.get("ok"):
            return True
        status = int(al.get("status") or 0)
        loc = str(al.get("location") or "")
        return 300 <= status < 400 and "/login" in loc and "state=" in loc

    @property
    def auth_login_failed(self) -> bool:
        al = self.auth_login
        if not al:
            return False
        if self.auth_login_ok:
            return False
        status = int(al.get("status") or 0)
        loc = str(al.get("location") or "")
        if 300 <= status < 400 and not ("/login" in loc and "state=" in loc):
            return False  # redirect lạ -> để vòng lặp mở Location đó
        return True

    @property
    def auth_login_redirect(self) -> str:
        al = self.auth_login
        if not al:
            return ""
        status = int(al.get("status") or 0)
        loc = str(al.get("location") or "")
        if 300 <= status < 400 and loc and not ("/login" in loc and "state=" in loc):
            return loc
        return ""

    def reset(self) -> None:
        self.enterprise = None
        self.auth_login = None

    def _on_response(self, resp) -> None:
        try:
            url = resp.url or ""
        except Exception:  # noqa: BLE001
            return
        kind = ""
        if "/console/login/enterprise" in url:
            kind = "enterprise"
        elif "/console/auth/login" in url:
            kind = "auth_login"
        if not kind:
            return
        try:
            asyncio.get_running_loop().create_task(self._capture(resp, kind))
        except Exception:  # noqa: BLE001
            pass

    async def _capture(self, resp, kind: str) -> None:
        info = {"url": "", "status": 0, "ok": False, "detail": "", "location": ""}
        try:
            info["url"] = resp.url
            info["status"] = int(resp.status)
            info["location"] = resp.headers.get("location", "") or ""
        except Exception:  # noqa: BLE001
            pass
        if 300 <= info["status"] < 400:
            info["detail"] = f"HTTP {info['status']} -> {info['location'][:120]}"
        else:
            body = ""
            try:
                body = await resp.text()
            except Exception:  # noqa: BLE001
                pass
            try:
                data = json.loads(body or "{}")
                code = data.get("code") if isinstance(data, dict) else None
                if info["status"] == 200 and (not isinstance(code, int) or code == 0):
                    info["ok"] = True
                else:
                    msg = data.get("msg") if isinstance(data, dict) else ""
                    info["detail"] = f"HTTP {info['status']} code={code} msg={msg or ''}".strip()
            except Exception:  # noqa: BLE001
                info["ok"] = info["status"] == 200
                if not info["ok"]:
                    info["detail"] = f"HTTP {info['status']}"
        if kind == "enterprise":
            if self.enterprise is None or info["ok"]:
                self.enterprise = info
        else:
            if self.auth_login is None or info["ok"]:
                self.auth_login = info


def _abs_url(base: str, target: str) -> str:
    if target.startswith(("http://", "https://")):
        return target
    try:
        from urllib.parse import urljoin
        return urljoin(base, target)
    except Exception:  # noqa: BLE001
        return target


async def cmd_login_url(args, cfg, log) -> int:
    """Mở URL đăng nhập do hub sinh ra, hoàn tất Google login + bind state vào account."""
    from . import browser as browser_mod, google_auth
    from .fingerprint import profile_for
    from .workbuddy import WorkBuddy, frame_visible

    accounts = store_mod.load_accounts(pathlib.Path(cfg["_root"]) / args.accounts)
    targets = [a for a in accounts if a.login_url]
    if args.email:
        targets = [a for a in targets if a.email.lower() == args.email.lower()]
    if not targets:
        raise SystemExit("không có account nào kèm login_url trong file")
    acc = targets[0]
    url = acc.login_url
    log.info(f"[login-url] {acc.email} -> {url[:80]}")

    pool = build_pool(cfg)
    proxy = await pool.next(acc.key) if pool else None
    import hashlib
    ph = hashlib.sha1(store_mod.norm_email(acc.email).encode()).hexdigest()[:16]
    prof = pathlib.Path(cfg["_root"]) / cfg["run"].get("profiles_dir", "profiles") / ph
    headless = False if getattr(args, "headful", False) else (True if getattr(args, "headless", False) else None)
    ctx = await browser_mod.launch_context(cfg, prof, profile_for(acc.email), proxy, headless=headless)
    page = await browser_mod.first_page(ctx)
    watcher = LoginCallbackWatcher(page)
    rc = 1
    try:
        for _ in range(3):
            try:
                await page.goto(url, wait_until="commit", timeout=120000)
                break
            except Exception:  # noqa: BLE001
                await asyncio.sleep(1)

        wb = WorkBuddy(cfg, page, log)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 300
        google_failed = False
        google_attempts = 0
        last_click = (0.0, "")

        while loop.time() < deadline:
            cur = page.url or ""

            if watcher.auth_login_ok:
                st = int((watcher.auth_login or {}).get("status") or 0)
                log.info(f"[login-url] /console/auth/login xong (HTTP {st}) -> state đã gắn account")
                rc = 0
                break
            if watcher.auth_login_failed:
                al = watcher.auth_login or {}
                log.warning(f"[login-url] /console/auth/login thất bại: {al.get('detail') or al}")
                break

            redirect = watcher.auth_login_redirect
            if redirect:
                target = _abs_url(cur, redirect)
                watcher.reset()
                log.info(f"[login-url] /console/auth/login -> mở {target[:110]}")
                try:
                    await page.goto(target, wait_until="commit", timeout=60000)
                except Exception as exc:  # noqa: BLE001
                    log.warning(f"[login-url] mở redirect lỗi: {type(exc).__name__}")
                    break
                continue

            if "first-broker-login" in cur:
                log.warning(f"[login-url] bị chặn first-broker-login, url={cur[:110]}")
                break

            if "accounts.google.com" in cur:
                if not google_failed and google_attempts < 2:
                    google_attempts += 1
                    log.info("[login-url] đăng nhập Google")
                    auth_email = "" if store_mod.is_synthetic_email(acc.email) else acc.email
                    try:
                        await google_auth.login(
                            page, auth_email, acc.password, acc.totp_secret, log=log,
                            timeout_ms=300000,
                            captcha_key=(cfg.get("captcha", {}).get("api_key") or ""),
                            captcha_provider=cfg.get("captcha", {}).get("provider", "capsolver"),
                        )
                    except (
                        google_auth.GoogleBlocked,
                        google_auth.GoogleCaptcha,
                        google_auth.GoogleChallenge,
                        google_auth.GoogleAuthFailed,
                    ) as exc:
                        log.warning(f"[login-url] Google login thất bại: {exc}")
                        google_failed = True
                if google_failed:
                    break
                await asyncio.sleep(0.2)
                continue

            if "/login/started" in cur:
                # trang SPA đang gọi /console/validate/refresh-token -> /console/auth/login
                await asyncio.sleep(0.15)
                continue

            if "openid-connect/auth" in cur or "/login-actions/" in cur or "/auth/realms/" in cur:
                await asyncio.sleep(0.2)
                continue

            if "workbuddy.ai" in cur and "/login" in cur:
                if await wb.detect_risk_block():
                    log.warning(f"[login-url] bị chặn risk, url={cur[:110]}")
                    break
                kc = None
                for fr in page.frames:
                    try:
                        if fr.is_detached():
                            continue
                        fu = fr.url or ""
                        if "openid-connect/auth" in fu and "login-actions" not in fu:
                            if await frame_visible(fr):
                                kc = fr
                                break
                    except Exception:  # noqa: BLE001
                        continue
                if kc is not None:
                    now = loop.time()
                    if last_click[1] != cur or now - last_click[0] > 8:
                        last_click = (now, cur)
                        log.info("[login-url] bấm Sign up with Google")
                        await wb.start_google_signup(kc)
                await asyncio.sleep(0.2)
                continue

            if "workbuddy.ai" in cur and "/login" not in cur:
                # không còn ở trang login: chờ ngắn xem watcher có bắt được bind không
                wait_until = loop.time() + 2.0
                while loop.time() < wait_until and not watcher.auth_login_ok:
                    await asyncio.sleep(0.1)
                if watcher.auth_login_ok:
                    rc = 0
                    log.info(f"[login-url] xong: {cur[:110]}")
                else:
                    log.warning(f"[login-url] tới {cur[:90]} nhưng không thấy /console/auth/login bind state")
                break

            await asyncio.sleep(0.2)

        if rc != 0:
            log.warning(f"[login-url] chưa hoàn tất, url={(page.url or '')[:110]}")
    finally:
        try:
            await ctx.close()
        except Exception:  # noqa: BLE001
            pass
        await browser_mod.stop()
    return rc


async def cmd_buy_mail(args, cfg, log) -> int:
    from . import mailbuy
    pool_path = pathlib.Path(cfg["_root"]) / "data" / "gmail_pool.txt"
    try:
        if args.info:
            info = mailbuy.app_info(args.product)
            print(f"linked app {info.get('id')}: {info.get('name')}")
            print(f"giá {info.get('price'):.0f}đ/acc | tồn {info.get('available')} | status {info.get('status')}")
            return 0
        res = mailbuy.buy_to_pool(pool_path, args.product, args.amount, log=log.info)
        log.info(f"[buy-mail] xong: thuê {res['quantity']} acc ({res.get('linked_app')}), "
                 f"tốn {res['cost']:.0f}đ, còn {res['balance']:.0f}đ, thêm {res['added']} vào {pool_path}")
        return 0
    except mailbuy.MailBuyError as exc:
        log.warning(f"[buy-mail] {exc}")
        return 2


async def cmd_inspect(args, cfg, log) -> int:
    from . import browser as browser_mod
    from .fingerprint import profile_for

    fp = profile_for("inspect")
    prof = pathlib.Path(cfg["_root"]) / "profiles" / "_inspect"
    pool = build_pool(cfg)
    proxy = await pool.next("inspect") if pool else None
    ctx = await browser_mod.launch_context(cfg, prof, fp, proxy, headless=not args.headful)
    page = await browser_mod.first_page(ctx)
    try:
        await page.goto(args.url, wait_until="domcontentloaded",
                        timeout=int(cfg["browser"].get("navigation_timeout_ms", 45000)))
        await asyncio.sleep(3)
        dump = await page.evaluate(DUMP_JS)
        out_dir = pathlib.Path(cfg["_root"]) / cfg["run"].get("output_dir", "out")
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / "dom_dump.json"
        out_file.write_text(json.dumps(dump, ensure_ascii=False, indent=2), encoding="utf-8")
        log.info(f"[inspect] đã ghi {out_file}")
        print("\n=== BUTTONS ===")
        for b in dump.get("buttons", [])[:40]:
            print(f"  {b['tag']:<10} text={b['text']!r:<45} id={b['id']!r} cls={b['cls'][:40]!r}")
        print("\n=== INPUTS ===")
        for b in dump.get("inputs", [])[:40]:
            print(f"  {b['tag']:<10} type={b['type']:<10} name={b['name']!r:<20} id={b['id']!r}")
        print("\n=== IFRAMES ===")
        for f in dump.get("iframes", [])[:20]:
            print(f"  src={f['src'][:120]!r}")
        if not args.headful:
            log.info("[inspect] mở headful (--headful) để xem trực tiếp")
        return 0
    finally:
        await ctx.close()


async def cmd_check(args, cfg, log) -> int:
    pool = build_pool(cfg)
    if not pool:
        log.info("proxy.enabled = false")
        return 1
    res = await pool.check_all(cfg["proxy"].get("health_check_url", "https://ipinfo.io/json"),
                               cfg["proxy"].get("require_country", ""), log=log)
    ok = [p for p in res if p.ok]
    log.info(f"[proxy] {len(ok)}/{len(res)} sống, đúng country")
    return 0 if ok else 2


def cmd_report(args, cfg, log) -> int:
    import csv
    path = pathlib.Path(cfg["_root"]) / cfg["run"].get("results_csv", "out/results.csv")
    if not path.exists():
        print("chưa có results.csv")
        return 1
    rows = list(csv.DictReader(path.open("r", encoding="utf-8")))
    stats: dict[str, int] = {}
    for r in rows:
        stats[r["status"]] = stats.get(r["status"], 0) + 1
    print(f"tổng {len(rows)} bản ghi")
    for k, v in sorted(stats.items(), key=lambda x: -x[1]):
        print(f"  {k:<26} {v}")
    print("\n10 dòng gần nhất:")
    for r in rows[-10:]:
        print(f"  {r['ts']}  {r['email']:<28} {r['status']:<24} {r['detail'][:60]}")
    return 0


DUMP_JS = """
() => {
  const vis = (el) => { const r = el.getBoundingClientRect(); return r.width > 1 && r.height > 1; };
  const info = (el) => ({
    tag: el.tagName.toLowerCase(),
    text: (el.innerText || el.value || el.getAttribute('placeholder') || '').trim().slice(0, 80),
    type: el.getAttribute('type') || '',
    name: el.getAttribute('name') || '',
    id: el.id || '',
    href: el.getAttribute('href') || '',
    cls: (typeof el.className === 'string' ? el.className : '').slice(0, 100),
    sitekey: el.getAttribute('data-sitekey') || '',
  });
  const buttons = [...document.querySelectorAll('button,[role=button],a,input[type=submit],input[type=button]')].filter(vis).map(info);
  const inputs = [...document.querySelectorAll('input,select,textarea')].filter(vis).map(info);
  const iframes = [...document.querySelectorAll('iframe')].map((f) => ({ src: f.src || '', title: f.title || '' }));
  const forms = [...document.querySelectorAll('form')].map((f) => ({ action: f.action || '', method: f.method || '' }));
  return { url: location.href, title: document.title, buttons, inputs, iframes, forms };
}
"""


def print_summary(rows: list[dict]) -> None:
    if not rows:
        return
    print("\n=== KẾT QUẢ ===")
    for r in rows:
        print(f"  {r['email']:<30} {r['status']:<24} {r['detail'][:70]}")


def _force_utf8() -> None:
    """Windows console mặc định cp1252/cp437 -> ép UTF-8 để in tiếng Việt."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass


def main(argv=None) -> int:
    _force_utf8()
    ap = argparse.ArgumentParser("workbuddy-farmer")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--log-level", default="INFO")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="chạy farm ref")
    r.add_argument("--ref", default="")
    r.add_argument("--accounts", default="data/accounts.txt")
    r.add_argument("--limit", type=int, default=0)
    r.add_argument("--headless", action="store_true")
    r.add_argument("--headful", action="store_true")
    r.add_argument("--no-proxy", dest="no_proxy", action="store_true",
                   help="dùng IP thật của máy (test link gắn IP)")

    lg = sub.add_parser("login", help="warm-up session Google (headful)")
    lg.add_argument("--accounts", default="data/accounts.txt")
    lg.add_argument("--email", default="")
    lg.add_argument("--headless", action="store_true")
    lg.add_argument("--no-proxy", dest="no_proxy", action="store_true",
                    help="dùng IP thật của máy")

    wm = sub.add_parser("warmup", help="nuôi acc Google vài phút/ngày để tăng trust")
    wm.add_argument("--accounts", default="data/accounts.txt")
    wm.add_argument("--email", default="")
    wm.add_argument("--minutes", type=float, default=6.0)
    wm.add_argument("--headful", action="store_true")

    ins = sub.add_parser("inspect", help="dump DOM để chỉnh selectors")
    ins.add_argument("--url", required=True)
    ins.add_argument("--headful", action="store_true")

    ic = sub.add_parser("import-cookies", help="nạp cookie Google cho 1 account")
    ic.add_argument("--email", required=True)
    ic.add_argument("--file", required=True)

    bm_ = sub.add_parser("buy-mail", help="thuê Gmail qua api999api.com/gmail_v3 (theo linked app)")
    bm_.add_argument("--product", "--app", dest="product", default="466",
                     help="linked_app_id hoặc linked_app_name của api999api (mặc định 466 = workbuddy.ai)")
    bm_.add_argument("--amount", type=int, default=1)
    bm_.add_argument("--info", action="store_true", help="chỉ xem giá/tồn, không thuê")

    lu = sub.add_parser("login-url", help="mở URL login của hub rồi hoàn tất Google login")
    lu.add_argument("--accounts", default="data/accounts_auto.txt")
    lu.add_argument("--email", default="")
    lu.add_argument("--headless", action="store_true")
    lu.add_argument("--headful", action="store_true")

    sc = sub.add_parser("screen", help="lọc acc: acc có bị Google chặn không (không tạo account)")
    sc.add_argument("--accounts", default="data/accounts.txt")
    sc.add_argument("--email", default="")
    sc.add_argument("--fresh", action="store_true", help="xoá profile trước khi kiểm tra")
    sc.add_argument("--headful", action="store_true")

    sub.add_parser("check-proxies", help="health check proxy pool")
    sub.add_parser("report", help="thống kê results.csv")

    args = ap.parse_args(argv)
    log = logging_util.setup(args.log_level)
    cfg = cfgmod.load(args.config)

    handler = {
        "run": cmd_run,
        "login": cmd_login,
        "warmup": cmd_warmup,
        "inspect": cmd_inspect,
        "import-cookies": cmd_import_cookies,
        "login-url": cmd_login_url,
        "buy-mail": cmd_buy_mail,
        "screen": cmd_screen,
        "check-proxies": cmd_check,
    }.get(args.cmd)

    try:
        if handler is None:
            return cmd_report(args, cfg, log)
        return asyncio.run(handler(args, cfg, log))
    except KeyboardInterrupt:
        log.warning("dừng bởi người dùng")
        return 130


if __name__ == "__main__":
    sys.exit(main())
