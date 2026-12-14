"""Mua mail tự động từ api999api.com — Gmail V3 (thuê theo linked app).

Tài liệu: https://api999api.com/gmail_v3/docs.php
Base URL: https://api999api.com/gmail_v3/api.php

  POST  key, qty (1..100), linked_app_id | linked_app_name, format=link|acc_link
  GET   ?action=check[&linked_app_id=..]          (không cần key)
  GET   ?action=history&key=..&page=..&per_page=..

API chỉ trả fast-login link (không có pass/cookie):
  format=link      -> mỗi acc là 1 URL fast-login
  format=acc_link  -> "acc|link" (kèm email để đối chiếu / đặt tên pool)

Pool line của farmer: email|pass|totp|cookie_b64|link — nên acc_link được ghi
thành "email||||link" (các field giữa để trống).
"""

from __future__ import annotations

import json
import os
import pathlib
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://api999api.com/gmail_v3/api.php"
DEFAULT_KEY = "YOUR_API999_KEY"
DEFAULT_APP = "466"          # linked app "workbuddy.ai"
DEFAULT_FORMAT = "acc_link"  # link | acc_link
MAX_QTY = 100


class MailBuyError(RuntimeError):
    pass


def api_key() -> str:
    """Key api999api: env trước, rồi data/api999.key (engine.js ghi từ panel)."""
    for name in ("API999_KEY", "API999API_KEY", "GMAILV3_KEY"):
        v = (os.environ.get(name) or "").strip()
        if v:
            return v
    try:
        p = pathlib.Path(__file__).resolve().parent.parent / "data" / "api999.key"
        if p.exists():
            v = p.read_text(encoding="utf-8").strip()
            if v:
                return v
    except OSError:
        pass
    return DEFAULT_KEY


def _call(params: dict | None = None, form: dict | None = None, timeout: int = 60) -> dict:
    """Gọi api999api; trả JSON (kể cả JSON lỗi HTTP 400/404 để đọc 'error')."""
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
    if form is not None:
        data = urllib.parse.urlencode(dict(form, key=api_key())).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        url = BASE
        method = "POST"
    else:
        q = dict(params or {})
        q.setdefault("key", api_key())
        url = f"{BASE}?{urllib.parse.urlencode(q)}"
        data = None
        method = "GET"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    body = ""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        raise MailBuyError(f"api999api lỗi mạng: {type(exc).__name__}: {exc}") from exc
    try:
        d = json.loads(body)
    except ValueError as exc:
        raise MailBuyError(f"api999api trả về không phải JSON: {body[:200]}") from exc
    if not isinstance(d, dict):
        raise MailBuyError(f"api999api trả về lạ: {str(d)[:200]}")
    return d


def _need_ok(d: dict, action: str) -> dict:
    if not d.get("success"):
        err = d.get("error") or d.get("msg") or "unknown error"
        extra = {k: v for k, v in d.items() if k not in ("success", "error", "msg")}
        tail = f" ({json.dumps(extra, ensure_ascii=False)[:160]})" if extra else ""
        raise MailBuyError(f"{action}: {err}{tail}")
    return d


def check_apps() -> list[dict]:
    """Danh sách linked app đang mở (id/name/price/available/status)."""
    d = _need_ok(_call({"action": "check"}), "check")
    return list(d.get("linked_apps") or [])


def app_info(app: str = DEFAULT_APP) -> dict:
    """Thông tin 1 linked app theo id hoặc tên."""
    app = str(app or DEFAULT_APP).strip()
    params: dict = {"action": "check"}
    if app.isdigit():
        params["linked_app_id"] = app
    else:
        params["linked_app_name"] = app
    d = _need_ok(_call(params), "check")
    return {
        "id": d.get("linked_app_id"),
        "name": d.get("linked_app") or app,
        "price": float(d.get("price") or 0),
        "available": int(d.get("available") or 0),
        "status": str(d.get("status") or ""),
        "is_special": bool(d.get("is_special")),
    }


def rent(app: str = DEFAULT_APP, amount: int = 1, fmt: str = DEFAULT_FORMAT) -> dict:
    """Thuê `amount` acc của linked app; trả nguyên JSON của API."""
    app = str(app or DEFAULT_APP).strip()
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        raise MailBuyError("amount không hợp lệ") from None
    if amount < 1:
        raise MailBuyError("amount phải >= 1")
    if amount > MAX_QTY:
        raise MailBuyError(f"amount tối đa {MAX_QTY} (giới hạn mỗi đơn của api999api)")
    if fmt not in ("link", "acc_link"):
        raise MailBuyError("format chỉ nhận 'link' hoặc 'acc_link'")
    form = {"qty": str(amount), "format": fmt}
    if app.isdigit():
        form["linked_app_id"] = app
    else:
        form["linked_app_name"] = app
    return _need_ok(_call(form=form), "rent")


def history(page: int = 1, per_page: int = 20, app: str = "") -> dict:
    """Lịch sử thuê của key hiện tại (mới nhất trước)."""
    params: dict = {"action": "history", "page": str(int(page)), "per_page": str(int(per_page))}
    if app:
        app = str(app).strip()
        if app.isdigit():
            params["linked_app_id"] = app
        else:
            params["linked_app_name"] = app
    return _need_ok(_call(params), "history")


def parse_accounts(d: dict) -> list[dict]:
    """accounts[] -> [{'email': str, 'link': str}]. Chấp nhận cả format=link/acc_link."""
    out: list[dict] = []
    for a in d.get("accounts") or []:
        if not isinstance(a, dict):
            continue
        link = str(a.get("link") or "").strip()
        email = str(a.get("acc") or "").strip()
        formatted = str(a.get("formatted") or "").strip()
        if "|" in formatted:
            left, right = formatted.split("|", 1)
            if not email and left.strip():
                email = left.strip()
            if not link and right.strip().startswith("http"):
                link = right.strip()
        if not link and formatted.startswith("http"):
            link = formatted
        if not link:
            continue
        out.append({"email": email, "link": link})
    return out


def pool_line(acc: dict) -> str:
    """Dòng cho data/gmail_pool.txt: email||||link (không pass/totp/cookie)."""
    link = str(acc.get("link") or "").strip()
    email = str(acc.get("email") or "").strip()
    if not email:
        return link
    return f"{email}||||{link}"


def append_pool(pool_path: pathlib.Path, accounts: list[dict]) -> int:
    pool_path.parent.mkdir(parents=True, exist_ok=True)
    existing_emails: set[str] = set()
    existing_links: set[str] = set()
    if pool_path.exists():
        for line in pool_path.read_text(encoding="utf-8-sig").splitlines():
            s = line.replace("\ufeff", "").strip()
            if not s or s.startswith("#"):
                continue
            cols = [c.strip() for c in s.split("|")]
            if cols and cols[0] and "@" in cols[0]:
                existing_emails.add(cols[0].lower())
            link = cols[4] if len(cols) >= 5 and cols[4] else ""
            if not link and cols and cols[0].lower().startswith(("http://", "https://")):
                link = cols[0]
            if link:
                existing_links.add(link)
    added = 0
    with pool_path.open("a", encoding="utf-8") as fh:
        fh.write(f"# --- mua luc {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
        for a in accounts:
            link = str(a.get("link") or "").strip()
            email = str(a.get("email") or "").strip()
            if not link:
                continue
            if (email and email.lower() in existing_emails) or link in existing_links:
                continue
            fh.write(pool_line(a) + "\n")
            if email:
                existing_emails.add(email.lower())
            existing_links.add(link)
            added += 1
    return added


def buy_to_pool(pool_path: pathlib.Path, app: str = DEFAULT_APP, amount: int = 1,
                log=print, fmt: str = DEFAULT_FORMAT) -> dict:
    info = app_info(app)
    price = float(info.get("price") or 0)
    log(f"[mailbuy] linked app {info.get('id')}: {str(info.get('name', ''))[:60]} | giá {price:.0f}đ/acc | tồn {info.get('available')}")
    res = rent(app, amount, fmt=fmt)
    rows = parse_accounts(res)
    if not rows:
        raise MailBuyError(f"đơn không có dòng dữ liệu: {str(res)[:200]}")
    added = append_pool(pool_path, rows)
    cost = float(res.get("total_cost") or 0)
    balance = res.get("remaining_balance")
    log(f"[mailbuy] thuê {res.get('quantity', len(rows))} acc | tốn {cost:.0f}đ"
        + (f" | còn {float(balance):.0f}đ" if isinstance(balance, (int, float)) else "")
        + f" | thêm vào pool {added}")
    for r in rows:
        log(f"[mailbuy]   {r['email'] or '(link)' :<40} link={'có' if r['link'] else 'KHÔNG'}")
    return {
        "quantity": int(res.get("quantity") or len(rows)),
        "cost": cost,
        "balance": float(balance) if isinstance(balance, (int, float)) else 0.0,
        "linked_app": res.get("linked_app") or info.get("name"),
        "linked_app_id": res.get("linked_app_id") or info.get("id"),
        "accounts": rows,
        "added": added,
    }
