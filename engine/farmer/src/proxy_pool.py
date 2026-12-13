from __future__ import annotations

import asyncio
import itertools
import pathlib
import random
import secrets
from dataclasses import dataclass, field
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

    async def check_all(self, url: str, country: str = "", concurrency: int = 10, log=None) -> list[Proxy]:
        import httpx

        sem = asyncio.Semaphore(concurrency)

        async def one(p: Proxy) -> Proxy:
            async with sem:
                # proxy VN thỉnh thoảng chèn cert tự ký / chập chờn -> thử lại rồi hạ verify
                attempts = [(True, 25), (True, 25), (False, 25)]
                for verify, timeout in attempts:
                    try:
                        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True,
                                                     verify=verify, proxy=p.url()) as client:
                            r = await client.get(url)
                            data = (r.json()
                                    if r.headers.get("content-type", "").startswith("application/json")
                                    else {})
                            p.country = data.get("country")
                            p.ok = r.status_code == 200 and (not country or p.country == country)
                            p.last_error = "" if p.ok else f"country={p.country} status={r.status_code}"
                            if p.ok and not verify:
                                p.last_error = "ok (tls verify tắt)"
                        break
                    except TypeError:
                        # httpx cũ dùng proxies=
                        try:
                            async with httpx.AsyncClient(timeout=timeout, follow_redirects=True,
                                                         proxies=p.url()) as client:
                                r = await client.get(url)
                                data = (r.json()
                                        if r.headers.get("content-type", "").startswith("application/json")
                                        else {})
                                p.country = data.get("country")
                                p.ok = r.status_code == 200 and (not country or p.country == country)
                                p.last_error = "" if p.ok else f"country={p.country} status={r.status_code}"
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
