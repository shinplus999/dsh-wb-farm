# -*- coding: utf-8 -*-
"""wb_autorenew.py — tự đăng ký account WorkBuddy mới khi credit xuống dưới ngưỡng.

Nguyên lý
---------
Hub đã có sẵn flow login OAuth: ``POST /accounts/login/start`` trả về ``{state, url}``,
người dùng mở ``url`` đăng nhập, hub tự lấy token qua ``/accounts/login/poll``.
Module này chỉ thay phần "người dùng mở url" bằng tool farm (patchright + gmail),
rồi chờ hub nuốt account mới. Không sửa gì trong wb_proxy.py.

Vì các route ``/accounts/*`` yêu cầu đăng nhập panel, mật khẩu panel lấy từ:
  1. ``--panel-password``
  2. env ``WB_PANEL_PASSWORD``
  3. file ``accounts/autorenew.json`` -> ``panel_password``

Lệnh
----
    python wb_autorenew.py status                 # bảng credit từng acc
    python wb_autorenew.py check                  # exit 0 = còn tiền, 10 = dưới ngưỡng
    python wb_autorenew.py renew [--dry]          # đăng ký acc mới + nạp vào hub
    python wb_autorenew.py watch [--interval 300] # lặp kiểm tra + tự renew
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
ACCOUNTS_DIR = os.path.join(HERE, "accounts")
SETTINGS = os.path.join(ACCOUNTS_DIR, "autorenew.json")
HUB = "http://127.0.0.1:8788"
META = {"settings.json", "model.json", "active_realm.json", "model_windows.json",
        "autorenew.json"}

DEFAULTS = {
    "enabled": True,
    "min_credits": 10.0,
    "panel_password": "",
    "farmer_dir": r"D:\Project\workbuddy-farmer",
    "farmer_python": "python",
    "farmer_accounts": "data/accounts_auto.txt",
    "farmer_signup_accounts": "data/accounts_auto.txt",
    "farmer_link_accounts": "data/accounts_link.txt",
    "signup_timeout_s": 900,
    "max_attempts": 3,
    "login_timeout_s": 300,
    "poll_interval_s": 5,
}


# ---------------------------------------------------------------- cấu hình
def load_settings() -> dict:
    cfg = dict(DEFAULTS)
    if os.path.exists(SETTINGS):
        try:
            with open(SETTINGS, encoding="utf-8") as fh:
                cfg.update(json.load(fh) or {})
        except Exception as exc:
            print(f"[warn] đọc {SETTINGS} lỗi: {exc}")
    return cfg


def save_settings(cfg: dict) -> None:
    os.makedirs(ACCOUNTS_DIR, exist_ok=True)
    with open(SETTINGS, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=1)


def panel_password(cfg: dict, cli_value: str = "") -> str:
    return (cli_value or os.environ.get("WB_PANEL_PASSWORD") or cfg.get("panel_password") or "").strip()


# ------------------------------------------------------------------ credit
def account_rows() -> list[dict]:
    rows = []
    for path in sorted(glob.glob(os.path.join(ACCOUNTS_DIR, "*.json"))):
        name = os.path.basename(path)
        if name in META or name.startswith("_"):
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                d = json.load(fh)
        except Exception:
            continue
        if not isinstance(d, dict) or "uid" not in d:
            continue
        c = d.get("credits") or {}
        rows.append({
            "file": os.path.basename(path),
            "uid": d.get("uid"),
            "nickname": d.get("nickname") or "",
            "remain": float(c.get("remain") or 0.0),
            "size": float(c.get("size") or 0.0),
            "enabled": bool(d.get("enabled", True)),
            "banned": bool(d.get("accountBanned")),
            "restricted_until": float(d.get("restrictedUntil") or 0),
        })
    return rows


def usable(rows: list[dict]) -> list[dict]:
    now = time.time()
    return [r for r in rows if r["enabled"] and not r["banned"]
            and r["restricted_until"] <= now]


def best_credit(rows: list[dict]) -> float:
    u = usable(rows)
    return max((r["remain"] for r in u), default=0.0)


def below_threshold(cfg: dict) -> tuple[bool, float]:
    rows = account_rows()
    top = best_credit(rows)
    return top < float(cfg.get("min_credits") or 0), top


# -------------------------------------------------------------------- HTTP
def _request(path: str, data: bytes | None = None, method: str = "GET",
             headers: dict | None = None, token: str = "") -> tuple[int, str]:
    h = {"Content-Type": "application/json"}
    if token:
        # panel auth là header-only: X-Panel-Token (không dùng cookie/query)
        h["X-Panel-Token"] = token
    if headers:
        h.update(headers)
    req = urllib.request.Request(HUB + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")[:400]


def panel_login(password: str) -> str:
    """Đăng nhập panel, trả X-Panel-Token để dùng cho các route /accounts/*."""
    body = json.dumps({"password": password}).encode()
    req = urllib.request.Request(HUB + "/panel/login", data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            payload = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"panel login HTTP {exc.code}: {exc.read().decode('utf-8','replace')[:200]}")
    try:
        data = json.loads(payload)
    except ValueError:
        raise RuntimeError(f"panel login trả về không phải JSON: {payload[:200]}")
    token = data.get("token") or ""
    if not token:
        raise RuntimeError(f"panel login không trả token: {payload[:200]}")
    return token


def live_credits(token: str) -> list[dict]:
    """Đọc credit tươi từ hub (cần panel token)."""
    st, body = _request("/accounts/credits", token=token)
    if st != 200:
        return []
    try:
        rows = json.loads(body).get("accounts") or []
    except ValueError:
        return []
    out = []
    for a in rows:
        c = a.get("credits") or {}
        out.append({
            "uid": a.get("uid"),
            "nickname": a.get("nickname") or "",
            "remain": float(c.get("remain") or 0.0),
            "size": float(c.get("size") or 0.0),
            "enabled": bool(a.get("enabled", True)),
            "banned": bool(a.get("accountBanned")),
            "restricted_until": float(a.get("restrictedUntil") or 0),
        })
    return out


# --------------------------------------------------------------- đăng ký acc
def write_account_file(path: str, email: str, password: str, totp: str, link: str = "") -> str:
    """Ghi file account cho tool farm. Có link -> dùng cho login-url."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    line = "|".join([email, password, totp, "", link]) + "\n"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(line)
    return path


def farmer_command(cfg: dict, login_url: str, email: str, password: str, totp: str) -> list[str]:
    """Chỉ còn phần login-url: mở authUrl của hub, session WorkBuddy đã có sẵn."""
    acc_file = os.path.join(cfg["farmer_dir"], cfg.get("farmer_link_accounts") or "data/accounts_link.txt")
    write_account_file(acc_file, email, password, totp, login_url)
    return [cfg["farmer_python"], "-m", "src.main", "login-url",
            "--accounts", cfg.get("farmer_link_accounts") or "data/accounts_link.txt",
            "--email", email]


def ref_signup(cfg: dict, email: str, password: str, totp: str, cookie_b64: str = "") -> tuple[bool, str]:
    """Bước 1: tạo account qua LINK REF + active bằng chat model Max.

    Dùng chính lệnh `run` của tool farm (đã có ref link trong config.yaml).
    """
    acc_file = os.path.join(cfg["farmer_dir"], cfg.get("farmer_signup_accounts") or "data/accounts_auto.txt")
    write_account_file(acc_file, email, password, totp)

    # Có cookie đăng nhập Google -> nạp vào profile trước, để bước login không
    # bị challenge (đây là lý do FAIL_GOOGLE_CHALLENGE với mail không 2FA).
    if cookie_b64:
        try:
            import base64
            import json as _json
            cookie_txt = base64.b64decode(cookie_b64).decode("utf-8", "replace")
            # kiểm tra hợp lệ TRƯỚC khi gọi farmer: cookie hỏng/không phải JSON thì
            # bỏ qua luôn, không để farmer in traceback rác vào nhật ký
            ok_json = True
            try:
                _json.loads(cookie_txt)
            except Exception:  # noqa: BLE001
                ok_json = False
            if not ok_json:
                print("[renew] cookie trong pool không phải JSON hợp lệ -> bỏ qua", flush=True)
            else:
                ck_file = os.path.join(cfg["farmer_dir"], "data", "cookie_import.json")
                with open(ck_file, "w", encoding="utf-8") as fh:
                    fh.write(cookie_txt)
                print("[renew] nạp cookie Google cho " + email, flush=True)
                rc = _run_stream([cfg["farmer_python"], "-m", "src.main", "import-cookies",
                                  "--email", email, "--file", "data/cookie_import.json"],
                                 cfg["farmer_dir"], 120)
                if rc.returncode != 0:
                    print("[renew] cookie KHÔNG đủ bộ OAuth (seller thường trả cookie fast-login)", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[renew] bỏ qua cookie: {type(exc).__name__}: {exc}", flush=True)
    cmd = [cfg["farmer_python"], "-m", "src.main", "run",
           "--accounts", cfg.get("farmer_signup_accounts") or "data/accounts_auto.txt",
           "--limit", "1"]
    print("[renew] bước 1: ref signup + chat Max ...")
    proc = _run_stream(cmd, cfg["farmer_dir"], int(cfg.get("signup_timeout_s") or 420))
    out = ((proc.stdout or "") + (proc.stderr or "")).strip()
    tail = "\n".join(out.splitlines()[-8:])
    ok = proc.returncode == 0 and "OK_ACTIVATED" in out
    return ok, tail


def _used_emails(cfg: dict) -> set[str]:
    """Email đã từng đăng ký (accounts_link.txt) — phải bỏ qua, nếu không sẽ
    đăng ký lại đúng gmail người dùng vừa xoá acc."""
    out: set[str] = set()
    path = os.path.join(cfg["farmer_dir"], "data", "accounts_link.txt")
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8-sig") as fh:
        for line in fh:
            s = line.replace("\ufeff", "").strip()
            if not s or s.startswith("#"):
                continue
            email = s.split("|")[0].strip().lower()
            if email:
                out.add(email)
    return out


def consume_pool_line(cfg: dict, email: str) -> None:
    """Xoá dòng của gmail vừa đăng ký khỏi pool -> không bao giờ dùng lại.

    Trước đây pool giữ nguyên, nên acc đã xoá lại được đăng ký lại từ đúng gmail
    đó và hiện ra như "acc sống lại".
    """
    path = os.path.join(cfg["farmer_dir"], "data", "gmail_pool.txt")
    if not os.path.exists(path):
        return
    keep: list[str] = []
    with open(path, encoding="utf-8-sig") as fh:
        for line in fh:
            s = line.rstrip("\r\n")
            first = s.replace("\ufeff", "").strip().split("|")[0].strip().lower()
            if first and first == email.strip().lower():
                continue
            keep.append(s)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(keep) + "\n")


def next_account(cfg: dict, skip: set[str] | None = None) -> tuple[str, str, str, str]:
    """Lấy account kế tiếp từ pool gmail của tool farm, bỏ qua acc đã dùng.

    File ``data/gmail_pool.txt`` mỗi dòng: email|password|totp
    Pool rỗng -> tự mua thêm bằng API Gmailvip (product 4165).
    """
    skip = {s.strip().lower() for s in (skip or set())}
    skip |= _used_emails(cfg)
    pool_file = os.path.join(cfg["farmer_dir"], "data", "gmail_pool.txt")

    def _pick() -> tuple[str, str, str, str] | None:
        if not os.path.exists(pool_file):
            return None
        with open(pool_file, encoding="utf-8-sig") as fh:
            for line in fh:
                s = line.replace("\ufeff", "").strip()
                if not s or s.startswith("#"):
                    continue
                parts = [p.strip() for p in s.split("|")]
                while len(parts) < 3:
                    parts.append("")
                if parts[0].lower() in skip:
                    continue
                cookie = parts[3] if len(parts) > 3 else ""
                return parts[0], parts[1], parts[2], cookie
        return None

    got = _pick()
    if got:
        return got

    # pool cạn -> mua thêm
    print("[renew] pool gmail cạn, mua thêm qua Gmailvip...")
    cmd = [cfg["farmer_python"], "-m", "src.main", "buy-mail",
           "--product", str(cfg.get("mail_product") or 4165),
           "--amount", str(int(cfg.get("mail_amount") or 1))]
    proc = _run(cmd, cfg["farmer_dir"], 180)
    out = ((proc.stdout or "") + (proc.stderr or "")).strip()
    print("\n".join(out.splitlines()[-6:]))
    got = _pick()
    if got:
        return got
    raise RuntimeError(f"không mua được mail (rc={proc.returncode})")


def _run_stream(cmd: list[str], cwd: str, timeout: int) -> subprocess.CompletedProcess:
    """Chạy subprocess và CHUYỂN TIẾP từng dòng ra ngoài.

    Trước đây bước 1 gom toàn bộ output của farmer rồi mới in -> panel im lặng
    vài phút, nhìn như treo. Giờ mỗi dòng farmer in ra là panel thấy ngay.
    """
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", PYTHONUNBUFFERED="1")
    proc = subprocess.Popen(
        cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", bufsize=1, env=env,
    )
    lines: list[str] = []
    started = time.time()
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.append(line)
            print(line, end="", flush=True)
            if time.time() - started > timeout:
                proc.kill()
                print("[renew] quá thời gian, đã dừng farmer", flush=True)
                break
        proc.wait(timeout=30)
    except Exception as exc:  # noqa: BLE001
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass
        lines.append(f"[renew] lỗi chạy farmer: {type(exc).__name__}: {exc}\n")
    return subprocess.CompletedProcess(cmd, proc.returncode or 0, "".join(lines), "")


def _run(cmd: list[str], cwd: str, timeout: int) -> subprocess.CompletedProcess:
    """subprocess với UTF-8 (Windows mặc định cp1252 -> chết khi log tiếng Việt)."""
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", PYTHONUNBUFFERED="1")
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout, env=env)


def run_farmer(cfg: dict, login_url: str, email: str, password: str, totp: str) -> tuple[bool, str]:
    cmd = farmer_command(cfg, login_url, email, password, totp)
    print("[renew] chạy:", " ".join(cmd[:4]), "...")
    proc = _run_stream(cmd, cfg["farmer_dir"], int(cfg.get("login_timeout_s") or 300) + 120)
    out = (proc.stdout or "") + (proc.stderr or "")
    tail = out.strip().splitlines()[-6:]
    ok = proc.returncode == 0
    return ok, "\n".join(tail)


def renew(cfg: dict, password: str, dry: bool = False, force: bool = False) -> int:
    # force = người dùng bấm nút "Đăng ký acc mới": bỏ qua mọi guard về credit
    if not force and not cfg.get("enabled", True):
        print("[renew] đang tắt (autorenew.json: enabled=false)")
        return 0
    under, top = below_threshold(cfg)
    print(f"[renew] credit cao nhất: {top:.2f} | ngưỡng: {cfg['min_credits']}"
          + (" | FORCE" if force else ""))
    if not force and not under:
        print("[renew] còn tiền, không cần đăng ký")
        return 0
    if not password:
        print("[renew] thiếu mật khẩu panel (--panel-password / WB_PANEL_PASSWORD / autorenew.json)")
        return 2

    email, gmail_pass, totp, cookie_b64 = next_account(cfg, skip={r["nickname"] for r in account_rows()})
    print(f"[renew] dùng gmail: {email}")
    if dry:
        print("[renew] --dry: dừng trước khi gọi hub")
        return 0

    token = panel_login(password)
    # đọc credit tươi từ hub trước khi quyết định
    live = live_credits(token)
    if live and not force:
        top_live = max((r["remain"] for r in live if r["enabled"] and not r["banned"]), default=0.0)
        print(f"[renew] credit live từ hub: {top_live:.2f}")
        if top_live >= float(cfg.get("min_credits") or 0):
            print("[renew] hub báo vẫn còn tiền, huỷ renew")
            return 0

    # BƯỚC 1: tạo account qua link ref + active bằng chat Max (trên web)
    ok_signup, signup_tail = ref_signup(cfg, email, gmail_pass, totp, cookie_b64)
    if ok_signup:
        consume_pool_line(cfg, email)
        print(f"[renew] đã bỏ {email} khỏi pool (không dùng lại)")
    print(f"[renew] ref signup {'OK' if ok_signup else 'FAIL'}:\n{signup_tail}")
    if not ok_signup:
        print("[renew] dừng: không tạo/active được account qua ref")
        return 4

    # BƯỚC 2: để hub bắt token của chính account vừa tạo (CLI login)
    status, body = _request("/accounts/login/start",
                            json.dumps({"platform": "CLI", "realm": "intl"}).encode(),
                            "POST", token=token)
    if status != 200:
        print(f"[renew] login/start lỗi {status}: {body[:200]}")
        return 3
    started = json.loads(body)
    state = started.get("state")
    url = started.get("authUrl") or started.get("url") or started.get("loginUrl")
    print(f"[renew] state={str(state)[:8]} authUrl={str(url)[:100]}")
    if not url:
        print("[renew] hub không trả authUrl đăng nhập")
        return 3

    ok, tail = run_farmer(cfg, url, email, gmail_pass, totp)
    print(f"[renew] farm {'OK' if ok else 'FAIL'}:\n{tail}")
    if not ok:
        return 4

    deadline = time.time() + float(cfg.get("login_timeout_s") or 300)
    while time.time() < deadline:
        st, bd = _request(f"/accounts/login/poll?state={state}", token=token)
        if st == 200:
            data = json.loads(bd)
            if data.get("ok") or data.get("account") or data.get("nickname"):
                print(f"[renew] hub đã nhận account: {json.dumps(data, ensure_ascii=False)[:200]}")
                return 0
        time.sleep(float(cfg.get("poll_interval_s") or 5))
    print("[renew] hết thời gian chờ hub nhận account")
    return 5


# -------------------------------------------------------------------- lệnh
def cmd_status(_a, cfg) -> int:
    rows = account_rows()
    if not rows:
        print("không có account nào trong", ACCOUNTS_DIR)
        return 1
    print(f"{'acc':<34}{'remain':>9}{'size':>9}  {'enabled':<8}{'banned':<7}file")
    for r in rows:
        print(f"{r['nickname'][:33]:<34}{r['remain']:>9.2f}{r['size']:>9.2f}  "
              f"{str(r['enabled']):<8}{str(r['banned']):<7}{r['file'][:8]}")
    under, top = below_threshold(cfg)
    print(f"\ncao nhất: {top:.2f} credit | ngưỡng: {cfg['min_credits']} | "
          f"{'DƯỚI NGƯỠNG' if under else 'ok'}")
    return 0


def cmd_check(_a, cfg) -> int:
    under, top = below_threshold(cfg)
    print(f"{top:.2f} < {cfg['min_credits']} -> {'cần renew' if under else 'ok'}")
    return 10 if under else 0


def cmd_renew(a, cfg) -> int:
    return renew(cfg, panel_password(cfg, a.panel_password), dry=a.dry,
                 force=bool(getattr(a, "force", False)))


def cmd_watch(a, cfg) -> int:
    interval = max(30, int(a.interval))
    print(f"[watch] mỗi {interval}s kiểm tra credit (Ctrl+C để dừng)")
    while True:
        under, top = below_threshold(cfg)
        print(f"[watch] {time.strftime('%H:%M:%S')} cao nhất {top:.2f} / {cfg['min_credits']}")
        if under:
            rc = renew(cfg, panel_password(cfg, a.panel_password), dry=a.dry)
            print(f"[watch] renew rc={rc}")
        time.sleep(interval)


def main() -> int:
    ap = argparse.ArgumentParser("wb_autorenew")
    ap.add_argument("--panel-password", default="")
    ap.add_argument("--init", action="store_true", help="ghi file cấu hình mặc định")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("status")
    sub.add_parser("check")
    r = sub.add_parser("renew")
    r.add_argument("--dry", action="store_true")
    r.add_argument("--force", action="store_true", help="đăng ký dù còn credit")
    w = sub.add_parser("watch")
    w.add_argument("--interval", type=int, default=300)
    w.add_argument("--dry", action="store_true")
    a = ap.parse_args()

    cfg = load_settings()
    if a.init:
        save_settings(cfg)
        print("đã ghi", SETTINGS)
        return 0
    if not a.cmd:
        ap.print_help()
        return 1

    handler = {"status": cmd_status, "check": cmd_check,
               "renew": cmd_renew, "watch": cmd_watch}[a.cmd]
    return handler(a, cfg)


if __name__ == "__main__":
    sys.exit(main())
