"""Nhập cookie Google vào profile (dùng cho acc bán dạng cookie thay vì tk|mk).

Vì sao cần: link "fast-login" chỉ set OSID/ACCOUNT_CHOOSER (phiên xem myaccount),
KHÔNG có SID/HSID/SSID nên Google từ chối OAuth (`/v3/signin/rejected`). Muốn dùng
được phải có bộ cookie đăng nhập thật.

Hỗ trợ 3 định dạng:
  1. Playwright storage_state : {"cookies": [...], "origins": [...]}
  2. list cookie thô           : [{"name": "SID", "value": "...", "domain": ".google.com"}, ...]
  3. header string             : "SID=...; HSID=...; SSID=...; APISID=...; SAPISID=..."
"""

from __future__ import annotations

import hashlib
import json
import pathlib
from typing import Any, Iterable

# Bộ cookie tối thiểu để Google coi là "đã đăng nhập" và cho OAuth
OAUTH_REQUIRED = ("SID", "HSID", "SSID", "APISID", "SAPISID")
OAUTH_EXTRA = ("__Secure-1PSID", "__Secure-3PSID", "__Secure-1PAPISID", "__Secure-3PAPISID")


def cookie_path(cfg: dict, email: str) -> pathlib.Path:
    from .store import norm_email
    h = hashlib.sha1(norm_email(email).encode()).hexdigest()[:16]
    return pathlib.Path(cfg["_root"]) / "data" / "cookies" / f"{h}.json"


def _norm_one(c: dict, default_domain: str = ".google.com") -> dict | None:
    name = c.get("name")
    value = c.get("value")
    if not name or value is None:
        return None
    domain = c.get("domain") or default_domain
    secure = bool(c.get("secure", True))
    ss = c.get("sameSite")
    if ss in ("Strict", "Lax", "None"):
        same_site = ss
    elif ss in ("no_restriction", "none", "None"):
        same_site = "None"
    elif ss in ("lax",):
        same_site = "Lax"
    elif ss in ("strict",):
        same_site = "Strict"
    else:
        # Chrome từ chối SameSite=None nếu secure=False
        same_site = "None" if secure else "Lax"
    out = {
        "name": str(name),
        "value": str(value),
        "domain": domain,
        "path": c.get("path") or "/",
        "httpOnly": bool(c.get("httpOnly", False)),
        "secure": secure,
        "sameSite": same_site,
    }
    exp = c.get("expires") or c.get("expirationDate")
    if isinstance(exp, (int, float)) and exp > 0:
        out["expires"] = float(exp)
    return out


def parse_cookie_payload(raw: str | bytes | dict | list) -> list[dict]:
    """Chuẩn hoá mọi định dạng về list cookie Playwright."""
    data: Any = raw
    if isinstance(raw, (str, bytes)):
        text = raw.decode("utf-8", "ignore") if isinstance(raw, bytes) else raw
        # Cookie dán tay / seller có thể bị HTML-escape: &quot; thay cho "
        if "&quot;" in text or "&#34;" in text:
            import html as _html
            text = _html.unescape(text)
        text = text.strip()
        # Có seller bọc thêm 1 lớp JSON-string: "[{\"name\": ...}]"
        if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
            try:
                inner = json.loads(text)
                if isinstance(inner, str):
                    text = inner.strip()
            except Exception:  # noqa: BLE001
                pass
        if text.startswith("{") or text.startswith("["):
            data = json.loads(text)
        else:
            # header string: a=1; b=2
            out = []
            for part in text.split(";"):
                if "=" not in part:
                    continue
                k, v = part.split("=", 1)
                c = _norm_one({"name": k.strip(), "value": v.strip()})
                if c:
                    out.append(c)
            return out

    if isinstance(data, dict) and isinstance(data.get("cookies"), list):
        data = data["cookies"]
    if not isinstance(data, list):
        return []

    out = []
    for c in data:
        if not isinstance(c, dict):
            continue
        n = _norm_one(c)
        if n:
            out.append(n)
    return out


def check_oauth_ready(cookies: Iterable[dict]) -> tuple[bool, list[str], list[str]]:
    names = {c["name"] for c in cookies}
    missing = [n for n in OAUTH_REQUIRED if n not in names]
    have_extra = [n for n in OAUTH_EXTRA if n in names]
    return (not missing), missing, have_extra


def save(cfg: dict, email: str, cookies: list[dict]) -> pathlib.Path:
    p = cookie_path(cfg, email)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"email": email, "cookies": cookies}, ensure_ascii=False, indent=1),
                 encoding="utf-8")
    return p


def load(cfg: dict, email: str) -> list[dict]:
    p = cookie_path(cfg, email)
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return list(data.get("cookies") or [])
    except Exception:  # noqa: BLE001
        return []


async def apply(ctx, cookies: list[dict], log=None) -> int:
    if not cookies:
        return 0
    try:
        await ctx.add_cookies(cookies)
    except Exception as exc:  # noqa: BLE001
        if log:
            log.warning(f"[cookie] add_cookies lỗi: {type(exc).__name__}: {exc}")
        # thử từng cái để bỏ qua cookie hỏng
        n = 0
        for c in cookies:
            try:
                await ctx.add_cookies([c])
                n += 1
            except Exception:  # noqa: BLE001
                continue
        return n
    if log:
        log.info(f"[cookie] nạp {len(cookies)} cookie vào profile")
    return len(cookies)
