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


async def cmd_login_url(args, cfg, log) -> int:
    """Mở URL đăng nhập do hub sinh ra, hoàn tất Google login, chờ hub nhận account."""
    from . import browser as browser_mod, google_auth
    from .fingerprint import profile_for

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
    ctx = await browser_mod.launch_context(cfg, prof, profile_for(acc.email), proxy, headless=True)
    page = await browser_mod.first_page(ctx)
    rc = 1
    try:
        for _ in range(3):
            try:
                await page.goto(url, wait_until="commit", timeout=120000)
                break
            except Exception:  # noqa: BLE001
                await asyncio.sleep(3)

        # trang /login của hub hiển thị Keycloak trong iframe -> bấm Google như flow thường
        from .workbuddy import WorkBuddy
        wb = WorkBuddy(cfg, page, log)
        await asyncio.sleep(5)
        kc = await wb.wait_keycloak(90)
        clicked = False
        if kc is not None:
            log.info("[login-url] bấm Sign up with Google")
            clicked = await wb.start_google_signup(kc)
        if not clicked:
            # frame có thể đã bị detach sau redirect /login -> /login/ : lấy lại frame mới
            kc2 = await wb.wait_keycloak(30)
            if kc2 is not None:
                log.info("[login-url] thử lại với frame mới")
                clicked = await wb.start_google_signup(kc2)
        if not clicked:
            log.warning("[login-url] không bấm được nút Google")

        for _ in range(40):
            if "accounts.google.com" in (page.url or ""):
                break
            await asyncio.sleep(1)

        if "accounts.google.com" in (page.url or ""):
            log.info("[login-url] đăng nhập Google")
            await google_auth.login(page, acc.email, acc.password, acc.totp_secret, log=log,
                                    timeout_ms=300000,
                                    captcha_key=(cfg.get("captcha", {}).get("api_key") or ""))

        deadline = asyncio.get_running_loop().time() + 180
        while asyncio.get_running_loop().time() < deadline:
            u = page.url or ""
            ok_url = "workbuddy.ai" in u and "accounts.google.com" not in u and (
                "/login/started" in u or "/login" not in u)
            if ok_url:
                log.info(f"[login-url] xong: {u[:110]}")
                rc = 0
                break
            await asyncio.sleep(2)
        if rc != 0:
            log.warning(f"[login-url] chưa thấy callback, url={page.url[:110]}")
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
            info = mailbuy.product_info(args.product)
            bal = mailbuy.balance()
            print(f"sản phẩm {info.get('id')}: {info.get('name')}")
            print(f"giá {info.get('price')}đ | tồn {info.get('amount')} | min {info.get('min')} max {info.get('max')}")
            print(f"số dư: {bal:.0f}đ")
            return 0
        res = mailbuy.buy_to_pool(pool_path, args.product, args.amount, log=log.info)
        log.info(f"[buy-mail] xong: đơn {res['trans_id']}, thêm {res['added']} acc vào {pool_path}")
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

    bm_ = sub.add_parser("buy-mail", help="mua mail tự động từ gmailvip (product 4165)")
    bm_.add_argument("--product", default="4165")
    bm_.add_argument("--amount", type=int, default=1)
    bm_.add_argument("--info", action="store_true", help="chỉ xem giá/số dư, không mua")

    lu = sub.add_parser("login-url", help="mở URL login của hub rồi hoàn tất Google login")
    lu.add_argument("--accounts", default="data/accounts_auto.txt")
    lu.add_argument("--email", default="")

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
