"""Mua mail tự động từ Gmailvip.vn (product 4165) và nạp vào pool của tool.

Tài liệu: https://gmailvip.vn/document-api
  GET  /api/profile.php?api_key=..            -> số dư
  GET  /api/products.php?api_key=..           -> danh mục + sản phẩm
  GET  /api/product.php?api_key=..&product=ID -> chi tiết + giá
  POST /api/buy_product  (form-data)          -> action=buyProduct&id=&amount=&api_key=
  GET  /api/order.php?api_key=..&order=TRANS  -> chi tiết đơn

Sản phẩm 4165 trả về mỗi dòng dạng:
    Gmail|Pass|Cookie|Recover-Email|2FA|link
Tool chỉ dùng Gmail|Pass|2FA cho OAuth; cookie/link bỏ qua (đã kiểm chứng là
không dùng được cho OAuth của app bên thứ ba).
"""

from __future__ import annotations

import json
import os
import pathlib
import time
import urllib.parse
import urllib.request

BASE = "https://gmailvip.vn/api"
DEFAULT_KEY = "YOUR_GMAILVIP_API_KEY"
DEFAULT_PRODUCT = "4165"


class MailBuyError(RuntimeError):
    pass


def api_key() -> str:
    return os.environ.get("GMAILVIP_API_KEY") or DEFAULT_KEY


def _get(path: str, params: dict | None = None, timeout: int = 40) -> dict:
    q = {"api_key": api_key()}
    q.update(params or {})
    url = f"{BASE}/{path}?{urllib.parse.urlencode(q)}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        raise MailBuyError(f"GET {path} lỗi: {type(exc).__name__}: {exc}") from exc
    try:
        return json.loads(body)
    except ValueError as exc:
        raise MailBuyError(f"GET {path} trả về không phải JSON: {body[:200]}") from exc


def _post(path: str, form: dict, timeout: int = 90) -> dict:
    form = dict(form, api_key=api_key())
    data = urllib.parse.urlencode(form).encode()
    req = urllib.request.Request(
        f"{BASE}/{path}", data=data, method="POST",
        headers={"User-Agent": "Mozilla/5.0",
                 "Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        raise MailBuyError(f"POST {path} lỗi: {type(exc).__name__}: {exc}") from exc
    try:
        return json.loads(body)
    except ValueError as exc:
        raise MailBuyError(f"POST {path} trả về không phải JSON: {body[:200]}") from exc


# ------------------------------------------------------------------ API
def profile() -> dict:
    d = _get("profile.php")
    if d.get("status") != "success":
        raise MailBuyError(f"profile: {d.get('msg')}")
    return d.get("data") or {}


def balance() -> float:
    try:
        return float(profile().get("money") or 0)
    except (TypeError, ValueError):
        return 0.0


def product_info(product_id: str = DEFAULT_PRODUCT) -> dict:
    d = _get("product.php", {"product": product_id})
    if d.get("status") != "success":
        raise MailBuyError(f"product: {d.get('msg')}")
    rows = d.get("product") or []
    return rows[0] if rows else {}


def buy(product_id: str = DEFAULT_PRODUCT, amount: int = 1, coupon: str = "") -> dict:
    d = _post("buy_product", {"action": "buyProduct", "id": str(product_id),
                              "amount": str(int(amount)), "coupon": coupon})
    if d.get("status") != "success":
        raise MailBuyError(f"buy: {d.get('msg')}")
    return d


def order(trans_id: str) -> dict:
    d = _get("order.php", {"order": trans_id})
    if d.get("status") != "success":
        raise MailBuyError(f"order: {d.get('msg')}")
    return d


# --------------------------------------------------------------- parsing
def parse_line(raw: str) -> dict:
    """Bóc 1 dòng dữ liệu của Gmailvip thành các trường, dựa vào NỘI DUNG.

    Seller ghi "format random" và thực tế đơn 4165 trả về 11 field:
        Gmail | Pass | 2FA(32 base32) | link-fast-login | Cookie(JSON) | <mảnh cookie>
    nên không thể chia theo vị trí cố định. Ở đây nhận diện theo hình dạng:
      - có '@' + không phải URL  -> email
      - base32 16..40 ký tự      -> TOTP secret
      - bắt đầu bằng http        -> link
      - bắt đầu bằng '[' hoặc '{'-> cookie JSON (có thể bị HTML-escape)
      - field ngay sau email     -> password
    """
    parts = [p.strip() for p in str(raw).split("|")]
    acc = {"email": "", "password": "", "cookie": "", "recover": "",
           "totp": "", "link": "", "raw": raw}

    def looks_totp(s: str) -> bool:
        s = s.replace(" ", "").replace("-", "")
        return 16 <= len(s) <= 40 and s.isalnum() and s.upper() == s and "@" not in s \
            and not s.startswith("http")

    for i, p in enumerate(parts):
        if not p:
            continue
        low = p.lower()
        if not acc["email"] and "@" in p and not low.startswith("http") and " " not in p:
            acc["email"] = p
            if i + 1 < len(parts) and parts[i + 1] and not parts[i + 1].lower().startswith("http"):
                acc["password"] = parts[i + 1]
            continue
        if not acc["totp"] and looks_totp(p):
            acc["totp"] = p.replace(" ", "")
            continue
        if not acc["link"] and low.startswith("http"):
            acc["link"] = p
            continue
        if not acc["cookie"] and (p.startswith("[") or p.startswith("{")):
            acc["cookie"] = p
            continue
    if not acc["password"]:
        for p in parts[1:4]:
            if p and not p.lower().startswith("http") and not looks_totp(p) \
                    and not p.startswith("[") and not p.startswith("{"):
                acc["password"] = p
                break
    return acc


def pool_line(acc: dict) -> str:
    """Dòng cho data/gmail_pool.txt: email|password|totp."""
    return f"{acc['email']}|{acc['password']}|{acc['totp']}"


def append_pool(pool_path: pathlib.Path, accounts: list[dict]) -> int:
    pool_path.parent.mkdir(parents=True, exist_ok=True)
    existing = set()
    if pool_path.exists():
        for line in pool_path.read_text(encoding="utf-8-sig").splitlines():
            s = line.replace("\ufeff", "").strip()
            if s and not s.startswith("#"):
                existing.add(s.split("|")[0].lower())
    added = 0
    with pool_path.open("a", encoding="utf-8") as fh:
        fh.write(f"# --- mua luc {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
        for a in accounts:
            if not a.get("email") or a["email"].lower() in existing:
                continue
            fh.write(pool_line(a) + "\n")
            added += 1
    return added


def buy_to_pool(pool_path: pathlib.Path, product_id: str = DEFAULT_PRODUCT,
                amount: int = 1, log=print) -> dict:
    info = product_info(product_id)
    price = float(info.get("price") or 0)
    bal = balance()
    log(f"[mailbuy] {info.get('name','')[:60]}")
    log(f"[mailbuy] giá {price:.0f}đ x {amount} = {price * amount:.0f}đ | số dư {bal:.0f}đ")
    if price * amount > bal:
        raise MailBuyError(f"số dư không đủ ({bal:.0f} < {price * amount:.0f})")

    res = buy(product_id, amount)
    rows = [parse_line(x) for x in (res.get("data") or [])]
    rows = [r for r in rows if r["email"]]
    if not rows:
        raise MailBuyError(f"đơn {res.get('trans_id')} không có dòng dữ liệu: {res}")

    added = append_pool(pool_path, rows)
    log(f"[mailbuy] đơn {res.get('trans_id')} | nhận {len(rows)} acc | thêm vào pool {added}")
    for r in rows:
        has_pw = "có" if r["password"] else "KHÔNG"
        has_2fa = "có" if r["totp"] else "không"
        log(f"[mailbuy]   {r['email']:<38} pass={has_pw} 2fa={has_2fa} cookie={'có' if r['cookie'] else 'không'}")
    return {"trans_id": res.get("trans_id"), "accounts": rows, "added": added}
