"""Cache + bypass proxy cho static asset (CDN).

Vì sao cần: proxy VN dạng 1 port thường chỉ ~25-30KB/s, trong khi bundle SPA
là 1.4-1.6MB -> trang trắng vì JS load không kịp. Ở đây mọi request tới
`direct_hosts` được tải TRỰC TIẾP (không qua proxy) bằng httpx, cache xuống
disk, rồi `route.fulfill()` trả cho Chrome. Nhờ vậy:
  - HTML/API/OAuth vẫn đi qua proxy VN (giữ IP VN cho anti-fraud),
  - JS/CSS/font tải trực tiếp -> nhanh, không tốn băng thông proxy.
"""

from __future__ import annotations

import asyncio
import hashlib
import pathlib
from typing import Optional

import httpx

_SKIP_HEADERS = {"content-encoding", "transfer-encoding", "connection", "content-length"}


class AssetCache:
    def __init__(self, cache_dir: pathlib.Path, hosts: list[str], user_agent: str, log=None):
        self.cache_dir = pathlib.Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.hosts = [h.lower() for h in hosts]
        self.ua = user_agent
        self.log = log
        self._locks: dict[str, asyncio.Lock] = {}
        self._client: Optional[httpx.AsyncClient] = None
        self.hits = 0
        self.misses = 0
        self.errors = 0

    # ------------------------------------------------------------------
    def matches(self, url: str) -> bool:
        low = url.lower()
        return any(h in low for h in self.hosts)

    async def _client_get(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(60.0, connect=20.0),
                follow_redirects=True,
                headers={"user-agent": self.ua, "accept": "*/*"},
            )
        return self._client

    def _paths(self, url: str) -> tuple[pathlib.Path, pathlib.Path]:
        h = hashlib.sha256(url.encode()).hexdigest()[:24]
        return self.cache_dir / f"{h}.bin", self.cache_dir / f"{h}.json"

    async def handle(self, route) -> bool:
        """Trả True nếu đã xử lý (fulfill/abort) request này."""
        req = route.request
        if req.method != "GET" or not self.matches(req.url):
            return False

        body_file, meta_file = self._paths(req.url)
        if body_file.exists() and meta_file.exists():
            self.hits += 1
            meta = _load_meta(meta_file)
            await route.fulfill(status=meta.get("status", 200),
                                headers=meta.get("headers", {}),
                                body=body_file.read_bytes())
            return True

        lock = self._locks.setdefault(req.url, asyncio.Lock())
        async with lock:
            if body_file.exists() and meta_file.exists():  # request song song đã tải xong
                meta = _load_meta(meta_file)
                await route.fulfill(status=meta.get("status", 200),
                                    headers=meta.get("headers", {}),
                                    body=body_file.read_bytes())
                return True
            try:
                client = await self._client_get()
                r = await client.get(req.url)
                headers = {k: v for k, v in r.headers.items() if k.lower() not in _SKIP_HEADERS}
                body_file.write_bytes(r.content)
                _save_meta(meta_file, {"status": r.status_code, "headers": headers})
                self.misses += 1
                if self.log:
                    self.log.info(f"[cdn] {r.status_code} {len(r.content) // 1024}KB direct {req.url.split('/')[-1]}")
                await route.fulfill(status=r.status_code, headers=headers, body=r.content)
                return True
            except Exception as exc:  # noqa: BLE001
                self.errors += 1
                if self.log:
                    self.log.warning(f"[cdn] direct fail {type(exc).__name__}: {req.url[:90]} -> thử qua proxy")
                await route.continue_()  # fallback: đi proxy
                return True

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None


def _load_meta(p: pathlib.Path) -> dict:
    import json
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _save_meta(p: pathlib.Path, data: dict) -> None:
    import json
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
