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
import hashlib
import json
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
ACCOUNTS_DIR = os.path.join(HERE, "accounts")
SETTINGS = os.path.join(ACCOUNTS_DIR, "autorenew.json")
HUB = os.environ.get("WB_HUB_URL") or "http://127.0.0.1:8788"
LOCK_FILE = os.path.join(ACCOUNTS_DIR, ".autorenew.lock")
META = {"settings.json", "model.json", "active_realm.json", "model_windows.json",
        "autorenew.json", "ref_usage.json"}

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
    "poll_interval_s": 1,
    "retry_cooldown_s": 30,
    "fail_cooldown_s": 30,
    "ref_max_uses": 5,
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


def total_credit(rows: list[dict]) -> float:
    """Tổng credit của tất cả acc đang bật (không bị ban)."""
    u = usable(rows)
    return sum(r["remain"] for r in u)


def below_threshold(cfg: dict) -> tuple[bool, float]:
    rows = account_rows()
    total = total_credit(rows)
    return total < float(cfg.get("min_credits") or 0), total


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


# ------------------------------------------------------- ref code rotation
# Mỗi acc cũ status ON có 1 invite code riêng (WorkBuddy invitation v2).
# Dùng code của acc hiện tại tối đa `ref_max_uses` lần (mặc định 5), hết thì
# chuyển sang acc kế tiếp. Lượt chỉ được tính khi signup OK và ref gắn thành công.
REF_API_PATH = "/activity/workbuddy/invitation/v2/my-code"
DEFAULT_REF_MAX_USES = 5


def _ref_usage_path() -> str:
    return os.path.join(ACCOUNTS_DIR, "ref_usage.json")


def _load_ref_state() -> dict:
    path = _ref_usage_path()
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            if not isinstance(data.get("accounts"), dict):
                data["accounts"] = {}
            return data
    except Exception:
        pass
    return {"accounts": {}}


def _save_ref_state(state: dict) -> None:
    path = _ref_usage_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except Exception as exc:  # noqa: BLE001
        print(f"[ref] không ghi được {path}: {exc}", flush=True)


def _ref_accounts() -> list[dict]:
    """Acc cũ status ON (enabled, không bị ban/revoke) để lấy invite code."""
    out = []
    for path in sorted(glob.glob(os.path.join(ACCOUNTS_DIR, "*.json"))):
        name = os.path.basename(path)
        if name in META or name.startswith("_"):
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                d = json.load(fh)
        except Exception:
            continue
        if not isinstance(d, dict) or not d.get("uid"):
            continue
        if not d.get("enabled", True):
            continue
        if d.get("accountBanned") or d.get("refreshRevoked"):
            continue
        if d.get("apiKey") or d.get("source") == "api-key":
            continue
        if not (d.get("accessToken") or d.get("refreshToken")):
            continue
        d["_path"] = path
        out.append(d)
    out.sort(key=lambda d: (float(d.get("addedAt") or 0), str(d.get("uid"))))
    return out


def _realm_origin(acc: dict) -> str:
    return "https://www.workbuddy.cn" if acc.get("realm") == "cn" else "https://www.workbuddy.ai"


def _fetch_invite_code_raw(acc: dict) -> str:
    tok = str(acc.get("accessToken") or "").strip()
    if not tok:
        return ""
    origin = _realm_origin(acc)
    req = urllib.request.Request(
        origin + REF_API_PATH,
        headers={
            "Authorization": "Bearer " + tok,
            "Accept": "application/json, text/plain, */*",
            "x-client-platform": "web",
            "Origin": origin,
            "Referer": origin + "/events/invite/",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/140.0.0.0 Safari/537.36",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            body = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise PermissionError(f"HTTP {exc.code}") from None
        return ""
    except Exception:
        return ""
    try:
        data = json.loads(body)
    except ValueError:
        return ""
    if not isinstance(data, dict) or data.get("code") != 0:
        return ""
    return str((data.get("data") or {}).get("invite_code") or "").strip()


def fetch_invite_code(acc: dict, panel_token: str = "") -> str:
    """Lấy invite code của acc; nếu token hết hạn thì nhờ hub refresh rồi thử lại."""
    try:
        code = _fetch_invite_code_raw(acc)
        if code:
            return code
    except PermissionError:
        pass
    uid = str(acc.get("uid") or "").strip()
    path = str(acc.get("_path") or "").strip()
    if panel_token and uid and path:
        try:
            _request("/accounts/refresh", json.dumps({"uid": uid}).encode(), "POST", token=panel_token)
        except Exception:
            pass
        try:
            with open(path, encoding="utf-8") as fh:
                fresh = json.load(fh)
            if isinstance(fresh, dict):
                fresh["_path"] = path
                return _fetch_invite_code_raw(fresh)
        except PermissionError:
            return ""
        except Exception:
            return ""
    return ""


def choose_ref(cfg: dict, panel_token: str = "") -> tuple[str, str, str]:
    """Chọn (uid, code, ref_link) kế tiếp theo vòng xoay acc cũ status ON.

    Giữ nguyên acc hiện tại tới khi đủ `ref_max_uses` lượt rồi mới sang acc
    kế tiếp (theo thứ tự addedAt). Trả ("", "", "") nếu không còn acc nào
    dưới hạn mức hoặc không lấy được invite code -> nơi gọi fallback ref tĩnh.
    """
    try:
        max_uses = max(1, int(cfg.get("ref_max_uses") or DEFAULT_REF_MAX_USES))
    except (TypeError, ValueError):
        max_uses = DEFAULT_REF_MAX_USES
    accs = _ref_accounts()
    if not accs:
        return "", "", ""
    by_uid = {str(a.get("uid")): a for a in accs}
    order = [str(a.get("uid")) for a in accs]
    state = _load_ref_state()
    entries = state["accounts"]
    current = str(state.get("current_uid") or "")
    candidates = []
    if current in by_uid:
        candidates.append(current)
    if current in order:
        idx = order.index(current)
        candidates += order[idx + 1:] + order[:idx]
    else:
        candidates += order
    for uid in candidates:
        ent = entries.get(uid) if isinstance(entries.get(uid), dict) else {}
        used = int(ent.get("uses") or 0)
        if used >= max_uses:
            continue
        code = str(ent.get("code") or "").strip()
        acc = by_uid[uid]
        if not code:
            code = fetch_invite_code(acc, panel_token)
            if not code:
                continue
            ent = dict(ent, code=code, nickname=acc.get("nickname") or ent.get("nickname") or "")
            entries[uid] = ent
        state["current_uid"] = uid
        _save_ref_state(state)
        return uid, code, "https://workbuddy.ai/invite?code=" + code
    return "", "", ""


def mark_ref_used(uid: str, code: str = "") -> int:
    """Tăng lượt dùng ref của uid (chỉ gọi sau khi signup OK + ref gắn)."""
    if not uid:
        return 0
    state = _load_ref_state()
    entries = state["accounts"]
    ent = entries.get(uid) if isinstance(entries.get(uid), dict) else {}
    if code and not ent.get("code"):
        ent["code"] = code
    ent["uses"] = int(ent.get("uses") or 0) + 1
    ent["last_used_at"] = time.time()
    entries[uid] = ent
    state["current_uid"] = uid
    _save_ref_state(state)
    return ent["uses"]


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


def ref_signup(cfg: dict, email: str, password: str, totp: str, cookie_b64: str = "", link: str = "",
               ref_link: str = "") -> tuple[bool, str]:
    """Bước 1: tạo account qua LINK REF + active bằng chat model Max.

    Dùng chính lệnh `run` của tool farm; ``ref_link`` (nếu có) được truyền
    bằng ``--ref`` để xoay vòng ref code của từng acc cũ.
    """
    acc_file = os.path.join(cfg["farmer_dir"], cfg.get("farmer_signup_accounts") or "data/accounts_auto.txt")
    write_account_file(acc_file, email, password, totp, link)

    # Cookie đầy đủ SID mạnh hơn fast-login link: link chỉ set OSID/ACCOUNT_CHOOSER
    # (Google từ chối OAuth), còn cookie đầy đủ có SID/HSID/SSID.
    # Nạp cookie trước; runner tự bỏ qua link nếu profile đã có SID.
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
    if ref_link:
        cmd += ["--ref", ref_link]
    print("[renew] bước 1: ref signup + chat Max ...")
    proc = _run_stream(cmd, cfg["farmer_dir"], int(cfg.get("signup_timeout_s") or 420))
    out = ((proc.stdout or "") + (proc.stderr or "")).strip()
    lines = out.splitlines()
    tail_lines = lines[-12:]
    # Giữ dòng xác nhận ref gắn OK để renew biết có tính lượt ref hay không.
    if any("ref gắn OK" in ln for ln in lines) and not any("ref gắn OK" in ln for ln in tail_lines):
        for ln in reversed(lines):
            if "ref gắn OK" in ln:
                tail_lines.insert(0, ln)
                break
    fail_code = extract_failure_status(out)
    if fail_code and not extract_failure_status("\n".join(tail_lines)):
        for ln in reversed(lines):
            if fail_code in ln:
                tail_lines.insert(0, ln)
                break
    tail = "\n".join(tail_lines)
    ok = proc.returncode == 0 and "OK_ACTIVATED" in out
    return ok, tail


PERMANENT_POOL_FAILURES = (
    "FAIL_GOOGLE_AUTH",
    "FAIL_GOOGLE_BLOCKED",
    "FAIL_GOOGLE_CHALLENGE",
    "FAIL_GOOGLE_CAPTCHA",
    "FAIL_NEED_PASSWORD",
    "FAIL_RISK_RESTRICTED",
    "FAIL_LINK_DEAD",
)


def extract_failure_status(text: str) -> str:
    for code in PERMANENT_POOL_FAILURES:
        if code in (text or ""):
            return code
    return ""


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


def _synthetic_fastlogin_email(url: str) -> str:
    h = hashlib.sha1((url or "").strip().encode("utf-8")).hexdigest()[:12]
    return f"fastlogin-{h}@fastlogin.local"


def _parse_pool_line(raw: str) -> tuple[str, str, str, str, str] | None:
    s = (raw or "").replace("\ufeff", "").strip()
    if not s or s.startswith("#"):
        return None
    if s.lower().startswith(("http://", "https://")) and "|" not in s:
        return _synthetic_fastlogin_email(s), "", "", "", s
    parts = [p.strip() for p in s.split("|")]
    while len(parts) < 5:
        parts.append("")
    email, pw, totp, cookie_b64, link = parts[:5]
    # Dán kiểu "acc|link" (api999 history) -> field 2 là link chứ không phải password
    if not link and pw.lower().startswith(("http://", "https://")):
        link, pw = pw, ""
    if cookie_b64.lower().startswith(("http://", "https://")) and not link:
        link, cookie_b64 = cookie_b64, ""
    if not email and link:
        email = _synthetic_fastlogin_email(link)
    return email, pw, totp, cookie_b64, link


def _matches_pool_entry(raw: str, want_email: str, want_link: str = "") -> bool:
    parsed = _parse_pool_line(raw)
    if not parsed:
        return False
    email, _pw, _totp, _ck, link = parsed
    if want_email and email.lower() == want_email:
        return True
    if want_link and link and link.lower() == want_link:
        return True
    return False


def consume_pool_line(cfg: dict, email: str, link: str = "") -> None:
    """Xoá dòng của gmail/link vừa đăng ký khỏi pool -> không bao giờ dùng lại.

    Trước đây pool giữ nguyên, nên acc đã xoá lại được đăng ký lại từ đúng gmail
    đó và hiện ra như "acc sống lại".
    """
    path = os.path.join(cfg["farmer_dir"], "data", "gmail_pool.txt")
    if not os.path.exists(path):
        return
    keep: list[str] = []
    want = email.strip().lower()
    want_link = link.strip().lower()
    with open(path, encoding="utf-8-sig") as fh:
        for line in fh:
            s = line.rstrip("\r\n")
            if _matches_pool_entry(s, want, want_link):
                continue
            keep.append(s)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(keep) + ("\n" if keep else ""))


def quarantine_pool_line(cfg: dict, email: str, reason: str, detail: str = "", link: str = "") -> bool:
    """Chuyển dòng Gmail/link lỗi vĩnh viễn từ gmail_pool.txt sang data/gmail_pool_failed.txt."""
    path = os.path.join(cfg["farmer_dir"], "data", "gmail_pool.txt")
    want = email.strip().lower()
    want_link = link.strip().lower()
    removed_line = ""
    if os.path.exists(path):
        with open(path, encoding="utf-8-sig") as fh:
            for line in fh:
                s = line.rstrip("\r\n")
                if _matches_pool_entry(s, want, want_link):
                    removed_line = s.replace("\ufeff", "").strip()
                    break
    consume_pool_line(cfg, email, link)
    failed_path = os.path.join(cfg["farmer_dir"], "data", "gmail_pool_failed.txt")
    os.makedirs(os.path.dirname(failed_path), exist_ok=True)
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    note = (detail or "").replace("\r", " ").replace("\n", " ").strip()[:200]
    entry = removed_line or link.strip() or email.strip()
    with open(failed_path, "a", encoding="utf-8") as fh:
        fh.write(f"{entry} | {reason} | {ts}" + (f" | {note}" if note else "") + "\n")
    return bool(removed_line)


def next_account(cfg: dict, skip: set[str] | None = None) -> tuple[str, str, str, str, str]:
    """Lấy account kế tiếp từ pool gmail của tool farm, bỏ qua acc đã dùng.

    File ``data/gmail_pool.txt`` mỗi dòng: email|password|totp[|cookie_b64|fast_login_link]
    hoặc chỉ 1 dòng URL fast-login. Pool rỗng -> tự thuê thêm qua api999api (gmail_v3).
    """
    skip = {s.strip().lower() for s in (skip or set())}
    skip |= _used_emails(cfg)
    pool_file = os.path.join(cfg["farmer_dir"], "data", "gmail_pool.txt")
    skipped: list[tuple[str, str]] = []

    def _pick() -> tuple[str, str, str, str, str] | None:
        if not os.path.exists(pool_file):
            return None
        with open(pool_file, encoding="utf-8-sig") as fh:
            for line in fh:
                parsed = _parse_pool_line(line)
                if not parsed:
                    continue
                email, pw, totp, cookie_b64, link = parsed
                if email.lower() in skip or (link and link.lower() in skip):
                    skipped.append((email, link))
                    continue
                return email, pw, totp, cookie_b64, link
        return None

    got = _pick()
    if got:
        return got
    if skipped:
        # Có link trong pool nhưng bị bỏ qua (email/link đã dùng trước đó hoặc đã có
        # trong hub) -> KHÔNG tự mua thêm acc: báo lỗi rõ để khỏi tốn tiền.
        names = ", ".join((e or l)[:40] for e, l in skipped[:3])
        raise RuntimeError(
            f"pool có {len(skipped)} dòng nhưng đều bị bỏ qua (đã dùng / đã có trong hub): "
            f"{names} -> không tự mua thêm. Xoá dòng đó khỏi pool hoặc thêm link mới.")

    # pool cạn -> thuê thêm qua api999api (gmail_v3)
    print("[renew] pool gmail cạn, thuê thêm qua api999api (gmail_v3)...")
    cmd = [cfg["farmer_python"], "-m", "src.main", "buy-mail",
           "--product", str(cfg.get("mail_product") or 466),
           "--amount", str(int(cfg.get("mail_amount") or 1))]
    proc = _run(cmd, cfg["farmer_dir"], 180)
    out = ((proc.stdout or "") + (proc.stderr or "")).strip()
    print("\n".join(out.splitlines()[-6:]))
    got = _pick()
    if got:
        return got
    raise RuntimeError(f"không mua được mail (rc={proc.returncode})")


def _kill_process_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is None and sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True, text=True, timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:  # noqa: BLE001
            pass
    try:
        if proc.poll() is None:
            proc.kill()
    except Exception:  # noqa: BLE001
        pass


def _run_stream(cmd: list[str], cwd: str, timeout: int) -> subprocess.CompletedProcess:
    """Chạy subprocess và CHUYỂN TIẾP từng dòng ra ngoài (non-blocking timeout).

    Trước đây `for line in proc.stdout:` block vô hạn khi subprocess im lặng.
    Dùng reader thread + Queue.get(timeout=0.5) để timeout luôn nổ đúng hạn và
    dọn sạch cả process tree trên Windows.
    """
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", PYTHONUNBUFFERED="1")
    proc = subprocess.Popen(
        cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", bufsize=1, env=env,
    )
    q: queue.Queue[str | None] = queue.Queue()

    def _reader() -> None:
        try:
            assert proc.stdout is not None
            for line in iter(proc.stdout.readline, ""):
                q.put(line)
        except Exception:  # noqa: BLE001
            pass
        finally:
            q.put(None)

    reader_thread = threading.Thread(target=_reader, daemon=True)
    reader_thread.start()

    lines: list[str] = []
    started = time.time()
    timed_out = False
    try:
        while True:
            if time.time() - started > timeout:
                timed_out = True
                _kill_process_tree(proc)
                print("[renew] quá thời gian, đã dừng farmer", flush=True)
                lines.append("[renew] quá thời gian, đã dừng farmer\n")
                break
            try:
                item = q.get(timeout=0.5)
            except queue.Empty:
                if proc.poll() is not None and not reader_thread.is_alive():
                    break
                continue
            if item is None:
                break
            lines.append(item)
            print(item, end="", flush=True)

        while True:
            try:
                item = q.get_nowait()
            except queue.Empty:
                break
            if item is not None:
                lines.append(item)
                print(item, end="", flush=True)

        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            _kill_process_tree(proc)
            try:
                proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                pass
    except Exception as exc:  # noqa: BLE001
        _kill_process_tree(proc)
        lines.append(f"[renew] lỗi chạy farmer: {type(exc).__name__}: {exc}\n")
    finally:
        try:
            if proc.stdout is not None:
                proc.stdout.close()
        except Exception:  # noqa: BLE001
            pass
        reader_thread.join(timeout=2)

    rc = proc.returncode
    if timed_out:
        # 124 = "timed out", giữ nguyên kể cả khi taskkill trả về mã khác 0/None.
        # Trước đây nhánh này chỉ đổi khi rc là None/0, nên một lần timeout bị
        # báo thành lỗi thường (rc=1) và không phân biệt được với farmer crash.
        rc = 124
    elif rc is None:
        rc = 1
    return subprocess.CompletedProcess(cmd, rc, "".join(lines), "")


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


def _acquire_renew_lock(max_age: float = 2400.0) -> bool:
    """One renew at a time (manual button + background thread can overlap)."""
    try:
        fd = os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        try:
            os.write(fd, str(os.getpid()).encode("ascii", "ignore"))
        finally:
            os.close(fd)
        return True
    except FileExistsError:
        try:
            if time.time() - os.path.getmtime(LOCK_FILE) > max_age:
                os.remove(LOCK_FILE)
                return _acquire_renew_lock(max_age)
        except OSError:
            pass
        return False
    except OSError:
        return True  # không tạo được lock -> không chặn renew


def _release_renew_lock() -> None:
    try:
        os.remove(LOCK_FILE)
    except OSError:
        pass


def renew(cfg: dict, password: str, dry: bool = False, force: bool = False) -> int:
    if not _acquire_renew_lock():
        print("[renew] đang có tiến trình renew khác chạy -> bỏ qua")
        return 0
    try:
        return _renew_locked(cfg, password, dry=dry, force=force)
    finally:
        _release_renew_lock()


def _renew_locked(cfg: dict, password: str, dry: bool = False, force: bool = False) -> int:
    # force = người dùng bấm nút "Đăng ký acc mới": bỏ qua mọi guard về credit
    if not force and not cfg.get("enabled", True):
        print("[renew] đang tắt (autorenew.json: enabled=false)")
        return 0
    under, top = below_threshold(cfg)
    print(f"[renew] tổng credit: {top:.2f} | ngưỡng: {cfg['min_credits']}"
          + (" | FORCE" if force else ""))
    if not force and not under:
        print("[renew] còn tiền, không cần đăng ký")
        return 0
    if not password:
        print("[renew] thiếu mật khẩu panel (--panel-password / WB_PANEL_PASSWORD / autorenew.json)")
        return 2

    email, gmail_pass, totp, cookie_b64, link = next_account(cfg, skip={r["nickname"] for r in account_rows()})
    print(f"[renew] dùng {'fast-login link: ' + link if link and email.endswith('@fastlogin.local') else 'gmail: ' + email}")
    if dry:
        print("[renew] --dry: dừng trước khi gọi hub")
        return 0

    token = panel_login(password)
    # đọc credit tươi từ hub trước khi quyết định
    live = live_credits(token)
    if live and not force:
        top_live = sum(r["remain"] for r in live if r["enabled"] and not r["banned"])
        print(f"[renew] tổng credit live từ hub: {top_live:.2f}")
        if top_live >= float(cfg.get("min_credits") or 0):
            print("[renew] hub báo vẫn còn tiền, huỷ renew")
            return 0

    # BƯỚC 1: tạo account qua link ref + active bằng chat Max (trên web)
    ref_uid, ref_code, ref_link = "", "", ""
    try:
        ref_uid, ref_code, ref_link = choose_ref(cfg, token)
    except Exception as exc:  # noqa: BLE001
        print(f"[renew] chọn ref code lỗi: {type(exc).__name__}: {exc}", flush=True)
    try:
        max_ref_uses = int(cfg.get("ref_max_uses") or DEFAULT_REF_MAX_USES)
    except (TypeError, ValueError):
        max_ref_uses = DEFAULT_REF_MAX_USES
    if ref_code:
        print(f"[renew] dùng ref code {ref_code} của acc {ref_uid[:8]} "
              f"(tối đa {max_ref_uses} lần/acc)", flush=True)
    else:
        print("[renew] không có ref code từ acc cũ status ON -> dùng ref tĩnh trong config.yaml", flush=True)
    ok_signup, signup_tail = ref_signup(cfg, email, gmail_pass, totp, cookie_b64, link, ref_link)
    if ok_signup:
        if ref_uid and "ref gắn OK" in signup_tail:
            uses = mark_ref_used(ref_uid, ref_code)
            print(f"[renew] đã tính ref {ref_code} cho acc {ref_uid[:8]}: {uses}/{max_ref_uses} lần", flush=True)
        elif ref_uid:
            print(f"[renew] signup OK nhưng ref {ref_code} không gắn -> không tính lượt", flush=True)
        consume_pool_line(cfg, email, link)
        print(f"[renew] đã bỏ {email} khỏi pool (không dùng lại)")
    else:
        fail_code = extract_failure_status(signup_tail)
        if fail_code:
            quarantine_pool_line(cfg, email, fail_code, signup_tail, link)
            print(f"[renew] đã cách ly {email} khỏi pool -> data/gmail_pool_failed.txt ({fail_code})")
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
    poll_s = min(float(cfg.get("poll_interval_s") or 1), 1.5)
    last_msg = ""
    while time.time() < deadline:
        st, bd = _request(f"/accounts/login/poll?state={state}", token=token)
        if st == 200:
            try:
                data = json.loads(bd)
            except ValueError:
                data = {}
            if data.get("ok") or data.get("account") or data.get("nickname"):
                print(f"[renew] hub đã nhận account: {json.dumps(data, ensure_ascii=False)[:200]}")
                return 0
            status = str(data.get("status") or "")
            msg = str(data.get("message") or "")
            if status in ("error", "expired", "unknown"):
                print(f"[renew] hub poll lỗi: {json.dumps(data, ensure_ascii=False)[:200]}")
                return 5
            if msg and msg != last_msg:
                print(f"[renew] chờ hub nhận account... ({msg[:120]})")
                last_msg = msg
        time.sleep(poll_s)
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
    print(f"\ntổng: {top:.2f} credit | ngưỡng: {cfg['min_credits']} | "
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
        print(f"[watch] {time.strftime('%H:%M:%S')} tổng {top:.2f} / {cfg['min_credits']}")
        if under:
            rc = renew(cfg, panel_password(cfg, a.panel_password), dry=a.dry)
            print(f"[watch] renew rc={rc}")
        time.sleep(interval)


class AutoRenewer(threading.Thread):
    """Background thread chạy trong hub: tự gọi ``renew`` khi credit dưới ngưỡng.

    Trước đây ``autorenew.json: enabled`` chỉ là cờ cấu hình — không có tiến
    trình nào gọi ``wb_autorenew.py renew`` nên tool không bao giờ tự đăng ký
    khi credit cạn. Thread này đọc lại cấu hình mỗi vòng, chỉ mua mail khi
    thực sự cần (tổng credit các acc đang bật < min_credits), và thử làm mới
    các account đang bị 余额保护 trước để không mua thừa khi credit ngày mới
    đã về.
    """

    def __init__(self, pool, realm_getter, accounts_dir, log=None, credits_refresher=None):
        super().__init__(daemon=True, name="wb-autorenew")
        self.pool = pool
        self.realm_getter = realm_getter or (lambda: "intl")
        self.accounts_dir = accounts_dir
        self.log_fn = log or (lambda msg: None)
        self.credits_refresher = credits_refresher
        self._stop_event = threading.Event()
        self._proc = None
        self._log_fh = None
        self._log_path = os.path.join(accounts_dir, "autorenew_run.log")
        self._next_allowed = 0.0
        self._last_probe = 0.0
        self._settings_path = os.path.join(accounts_dir, "autorenew.json")

    def stop(self):
        self._stop_event.set()

    def _cfg(self) -> dict:
        try:
            with open(self._settings_path, encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _stats(self):
        realm = self.realm_getter() or "intl"
        with self.pool._lock:
            accounts = [a for a in self.pool.accounts if getattr(a, "realm", "") == realm]
        enabled = [a for a in accounts if a.enabled and not a.account_banned]
        total = 0.0
        for acc in enabled:
            credits = acc.credits if isinstance(acc.credits, dict) else {}
            try:
                remain = float(credits.get("remain") or 0)
            except (TypeError, ValueError):
                remain = 0.0
            total += remain
        try:
            ready = self.pool.count_ready(realm=realm, refresh=False)
        except Exception:
            ready = 0
        return total, ready, len(enabled), realm

    def _tail_log(self, n=12) -> str:
        try:
            with open(self._log_path, encoding="utf-8", errors="replace") as fh:
                lines = fh.read().splitlines()
            return "\n".join(lines[-n:])
        except Exception:
            return ""

    def _close_log(self):
        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except Exception:
                pass
            self._log_fh = None

    def _tick(self):
        if self._proc is not None:
            rc = self._proc.poll()
            if rc is None:
                return
            self._proc = None
            self._close_log()
            cfg = self._cfg()
            tail = self._tail_log()
            self.log_fn("[autorenew] renew xong rc=%s\n%s" % (rc, tail))
            try:
                wait = float(cfg.get("retry_cooldown_s") or 30) if rc == 0 \
                    else float(cfg.get("fail_cooldown_s") or 30)
            except (TypeError, ValueError):
                wait = 30.0
            self._next_allowed = time.time() + max(30.0, wait)
            return

        cfg = self._cfg()
        if not cfg.get("enabled", True):
            return
        if time.time() < self._next_allowed:
            return

        try:
            min_credits = float(cfg.get("min_credits") or 0)
        except (TypeError, ValueError):
            min_credits = 0.0
        total, ready, enabled_n, realm = self._stats()

        # Trước khi mua acc: nếu không còn acc nào sẵn sàng (hoặc có acc bị
        # 余额保护 sắp tới 04:00), làm mới credit các acc đang park — credit
        # ngày mới có thể đã về và tự mở khoá mà không cần đăng ký thêm.
        with self.pool._lock:
            parked = [a for a in self.pool.accounts
                      if a.realm == realm and a.enabled and not a.account_banned
                      and float(getattr(a, "balance_until", 0.0) or 0.0) > 0]
        try:
            probe_interval = float(cfg.get("probe_interval_s") or 120)
        except (TypeError, ValueError):
            probe_interval = 120.0
        now = time.time()
        if (parked and self.credits_refresher is not None
                and (ready == 0 or any(float(a.balance_until) <= now + 300 for a in parked))
                and now - self._last_probe >= max(30.0, probe_interval)):
            self._last_probe = now
            self.credits_refresher.sweep(parked)
            total, ready, enabled_n, realm = self._stats()

        if enabled_n == 0:
            need = min_credits > 0
        else:
            need = total < min_credits
        if not need:
            return
        self._start_renew(total, min_credits, ready, realm)

    def _start_renew(self, total, min_credits, ready, realm):
        script = os.path.join(HERE, "wb_autorenew.py")
        if not os.path.exists(script):
            return
        cfg = self._cfg()
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1",
                   PYTHONUNBUFFERED="1")
        pwd = str(cfg.get("panel_password") or os.environ.get("WB_PANEL_PASSWORD") or "").strip()
        if pwd:
            env["WB_PANEL_PASSWORD"] = pwd
        try:
            self._log_fh = open(self._log_path, "a", encoding="utf-8")
            self._log_fh.write(
                "\n=== auto renew %s | total=%.2f < %.2f | ready=%d | realm=%s ===\n"
                % (time.strftime("%Y-%m-%d %H:%M:%S"), total, min_credits, ready, realm))
            self._log_fh.flush()
        except Exception:
            self._close_log()
        kwargs = dict(cwd=HERE, env=env, stdin=subprocess.DEVNULL)
        if self._log_fh is not None:
            kwargs.update(stdout=self._log_fh, stderr=subprocess.STDOUT)
        else:
            kwargs.update(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            self._proc = subprocess.Popen([sys.executable, script, "renew"], **kwargs)
        except Exception as exc:
            self.log_fn("[autorenew] không chạy được wb_autorenew.py: %s" % exc)
            self._close_log()
            self._next_allowed = time.time() + 300.0
            return
        self.log_fn("[autorenew] bắt đầu đăng ký acc mới (total=%.2f < %.2f, ready=%d)"
                    % (total, min_credits, ready))

    def run(self):
        if self._stop_event.wait(15.0):
            return
        while not self._stop_event.is_set():
            try:
                self._tick()
            except Exception as exc:
                self.log_fn("[autorenew] lỗi vòng lặp: %s" % exc)
            try:
                interval = float(self._cfg().get("watch_interval_s") or 30)
            except (TypeError, ValueError):
                interval = 30.0
            self._stop_event.wait(max(10.0, interval))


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
