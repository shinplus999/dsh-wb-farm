from __future__ import annotations

import asyncio
import csv
import datetime as _dt
import pathlib
from dataclasses import dataclass, field
from typing import Optional

FIELDS = ["ts", "email", "ref", "proxy", "status", "detail", "screenshot", "profile"]


def norm_email(email: str) -> str:
    """Chuẩn hoá email: bỏ BOM (file PowerShell utf8 hay dính), khoảng trắng, lowercase."""
    return (email or "").replace("\ufeff", "").strip().lower()


@dataclass
class Account:
    email: str
    password: str
    totp_secret: str = ""
    imap_app_password: str = ""
    login_url: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def key(self) -> str:
        return norm_email(self.email)


def load_accounts(path: pathlib.Path) -> list[Account]:
    out: list[Account] = []
    raw = path.read_text(encoding="utf-8-sig")
    for i, line in enumerate(raw.splitlines(), 1):
        s = line.replace("\ufeff", "").strip()
        if not s or s.startswith("#"):
            continue
        parts = [p.strip() for p in s.split("|")]
        if len(parts) < 2:
            raise ValueError(f"{path.name}:{i}: cần tối thiểu email|password")
        while len(parts) < 5:
            parts.append("")
        out.append(Account(email=norm_email(parts[0]), password=parts[1], totp_secret=parts[2],
                           imap_app_password=parts[3], login_url=parts[4]))
    return out


class Store:
    def __init__(self, csv_path: pathlib.Path):
        self.csv_path = pathlib.Path(csv_path)
        self.csv_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()
        self._done: set[str] = set()
        self._load()

    def _load(self) -> None:
        if not self.csv_path.exists():
            return
        with self.csv_path.open("r", encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                if (row.get("status") or "").startswith("OK"):
                    self._done.add((row.get("email") or "").lower())

    def is_done(self, email: str) -> bool:
        return email.strip().lower() in self._done

    async def record(self, email: str, ref: str, proxy: str, status: str,
                     detail: str = "", screenshot: Optional[str] = None,
                     profile: Optional[str] = None) -> None:
        row = {
            "ts": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "email": email,
            "ref": ref,
            "proxy": proxy,
            "status": status,
            "detail": (detail or "").replace("\n", " ")[:500],
            "screenshot": screenshot or "",
            "profile": profile or "",
        }
        async with self._lock:
            new = not self.csv_path.exists()
            with self.csv_path.open("a", encoding="utf-8", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=FIELDS)
                if new:
                    w.writeheader()
                w.writerow(row)
            if status.startswith("OK"):
                self._done.add(email.strip().lower())
