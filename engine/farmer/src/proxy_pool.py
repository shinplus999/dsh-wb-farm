from __future__ import annotations

import asyncio
import itertools
import pathlib
import random
import secrets
from dataclasses import dataclass
from typing import Iterable, Optional
from urllib.parse import quote, urlparse


@dataclass
class Proxy:
    raw: str
    server: str
    username: Optional[str] = None
    password: Optional[str] = None
    template: bool = False
    country: Optional[str] = None
    ok: bool = True
    failures: int = 0
    last_error: str = ""

    # --- Playwright -------------------------------------------------
    def pw(self) -> dict:
        d: dict = {"server": self.server}
        if self.username:
            d["username"] = self.username
            d["password"] = self.password or ""
        return d

    # --- httpx ------------------------------------------------------
    def url(self) -> str:
        if self.username:
            cred = f"{quote(self.username, safe='')}:{quote(self.password or '', safe='')}@"
            return self.server.replace("://", f"://{cred}", 1)
        return self.server

    def label(self) -> str:
        host = self.server.split("://", 1)[-1]
        return f"{host}" + (f" (u={self.username[:12]}...)" if self.username else "")

    # --- sticky session --------------------------------------------
    def materialize(self, session_id: str) -> "Proxy":
        if not self.template:
            return self
        return Proxy(
            raw=self.raw,
            server=self.server.replace("{session}", session_id),
            username=(self.username or "").replace("{session}", session_id) or None,
            password=(self.password or "").replace("{session}", session_id) or None,
            template=False,
        )


def parse_proxy(line: str) -> Optional[Proxy]:
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    if "://" in line:
        u = urlparse(line)
        if not u.hostname or not u.port:
            raise ValueError(f"proxy thiếu host/port: {line}")
        server = f"{u.scheme}://{u.hostname}:{u.port}"
        return Proxy(
            raw=line,
            server=server,
            username=u.username,
            password=u.password,
            template="{session}" in line,
        )
    parts = line.split(":")
    if len(parts) == 4:
        host, port, user, pwd = parts
        return Proxy(
            raw=line,
            server=f"http://{host}:{port}",
            username=user,
            password=pwd,
            template="{session}" in line,
        )
    if len(parts) == 2:
        host, port = parts
        return Proxy(raw=line, server=f"http://{host}:{port}", template="{session}" in line)
    raise ValueError(f"proxy không đúng định dạng: {line}")


def _country_code(data: dict) -> str:
    """Rút mã quốc gia 2 ký tự từ JSON geo (ipinfo/ipwho.is/ip-api/ifconfig.co...)."""
    for k in ("country_code", "countryCode", "country_iso", "countryCodeISO", "cc"):
        v = data.get(k)
        if v:
            return str(v).strip().upper()
    v = data.get("country")
    if not v:
        return ""
    s = str(v).strip()
    if len(s) == 2:
        return s.upper()
    return _COUNTRY_NAMES.get(s.lower(), s)


_COUNTRY_NAMES = {
    "vietnam": "VN", "viet nam": "VN", "việt nam": "VN",
    "singapore": "SG", "thailand": "TH", "malaysia": "MY", "indonesia": "ID",
    "philippines": "PH", "united states": "US", "united kingdom": "GB",
    "japan": "JP", "south korea": "KR", "china": "CN", "hong kong": "HK",
    "taiwan": "TW", "india": "IN", "australia": "AU", "germany": "DE",
    "france": "FR", "netherlands": "NL", "canada": "CA",
}


def _apply_geo(p: "Proxy", r, country: str) -> None:
    try:
        data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    except Exception:  # noqa: BLE001
        data = {}
    if not isinstance(data, dict):
        data = {}
    code = _country_code(data)
    p.country = code or (str(data.get("country") or "") if isinstance(data, dict) else "")
    want = (country or "").strip().upper()
    p.ok = r.status_code == 200 and (not want or code.upper() == want)
    p.last_error = "" if p.ok else f"country={p.country or '?'} status={r.status_code}"


class ProxyPool:
    def __init__(self, items: Iterable[Proxy], strategy: str = "round_robin", max_failures: int = 2):
        self.items: list[Proxy] = list(items)
        if not self.items:
            raise ValueError("proxy pool rỗng")
        self.strategy = strategy
        self.max_failures = max_failures
        self._cycle = itertools.cycle(range(len(self.items)))
        self._lock = asyncio.Lock()

    @classmethod
    def from_file(cls, path: pathlib.Path, strategy: str = "round_robin", max_failures: int = 2) -> "ProxyPool":
        items = []
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            try:
                p = parse_proxy(line)
            except ValueError as exc:
                raise ValueError(f"{path.name}:{i}: {exc}") from exc
            if p:
                items.append(p)
        return cls(items, strategy, max_failures)

    def alive(self) -> list[Proxy]:
        return [p for p in self.items if p.ok and p.failures < self.max_failures]

    async def next(self, account_key: str = "") -> Proxy:
        async with self._lock:
            pool = self.alive() or self.items
            if self.strategy == "random":
                p = random.choice(pool)
            else:
                idx = next(self._cycle) % len(self.items)
                p = self.items[idx]
                if p.failures >= self.max_failures:
                    p = random.choice(pool)
            session_id = secrets.token_hex(5)
            return p.materialize(session_id)

    def mark_failure(self, p: Proxy, err: str = "") -> None:
        # template gốc giữ nguyên trạng thái; chỉ tăng khi proxy cứng lỗi
        if p.template:
            return
        for base in self.items:
            if base.server == p.server and base.username == p.username:
                base.failures += 1
                base.last_error = err
                return

    def mark_ok(self, p: Proxy) -> None:
        for base in self.items:
            if base.server == p.server:
                base.failures = 0
                base.ok = True
                return

    async def check_all(self, url: str, country: str = "", concurrency: int = 10, log=None,
                        require_ipv4: bool = True) -> list[Proxy]:
        import httpx

        sem = asyncio.Semaphore(concurrency)

        async def _check_ipv4(client, p: "Proxy") -> None:
            """workbuddy.ai chỉ có bản ghi A (IPv4). Proxy exit IPv6-only sẽ trả
            502 khi CONNECT tới workbuddy.ai -> Chrome báo ERR_TUNNEL_CONNECTION_FAILED."""
            try:
                r4 = await client.get("https://ipv4.icanhazip.com")
                if r4.status_code != 200 or not (r4.text or "").strip():
                    p.ok = False
                    p.last_error = ("proxy không ra IPv4 (exit chỉ IPv6?) -> "
                                    "workbuddy.ai không vào được (ERR_TUNNEL_CONNECTION_FAILED)")
            except Exception as exc:  # noqa: BLE001
                p.ok = False
                p.last_error = (f"IPv4 check lỗi: {type(exc).__name__} -> "
                                "workbuddy.ai (IPv4-only) không vào được")

        async def one(p: Proxy) -> Proxy:
            async with sem:
                # proxy VN thỉnh thoảng chèn cert tự ký / chập chờn -> thử lại rồi hạ verify
                attempts = [(True, 25), (True, 25), (False, 25)]
                for verify, timeout in attempts:
                    try:
                        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True,
                                                     verify=verify, proxy=p.url()) as client:
                            r = await client.get(url)
                            _apply_geo(p, r, country)
                            if p.ok and require_ipv4:
                                await _check_ipv4(client, p)
                            if p.ok and not verify:
                                p.last_error = "ok (tls verify tắt)"
                        break
                    except TypeError:
                        # httpx cũ dùng proxies=
                        try:
                            async with httpx.AsyncClient(timeout=timeout, follow_redirects=True,
                                                         proxies=p.url()) as client:
                                r = await client.get(url)
                                _apply_geo(p, r, country)
                                if p.ok and require_ipv4:
                                    await _check_ipv4(client, p)
                            break
                        except Exception as exc:  # noqa: BLE001
                            p.ok = False
                            p.last_error = f"{type(exc).__name__}: {exc}"
                    except Exception as exc:  # noqa: BLE001
                        p.ok = False
                        p.last_error = f"{type(exc).__name__}: {exc}"
                if log:
                    mark = "OK " if p.ok else "BAD"
                    log.info(f"[proxy {mark}] {p.label()} {p.country or ''} {p.last_error}")
                return p

        return list(await asyncio.gather(*(one(p) for p in self.items)))
