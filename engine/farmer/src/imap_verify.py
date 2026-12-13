from __future__ import annotations

import email
import imaplib
import re
import time
from typing import Optional


def wait_for_activation_link(
    user: str,
    app_password: str,
    pattern: str,
    host: str = "imap.gmail.com",
    port: int = 993,
    from_filter: str = "",
    timeout_s: int = 180,
    poll_s: int = 8,
    since_minutes: int = 15,
) -> Optional[str]:
    """Blocking. Gọi qua asyncio.to_thread."""
    rx = re.compile(pattern, re.IGNORECASE)
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            m = imaplib.IMAP4_SSL(host, port)
            m.login(user, app_password)
            m.select("INBOX")
            criteria = ["(UNSEEN)"]
            if from_filter:
                criteria.append(f'(FROM "{from_filter}")')
            typ, data = m.search(None, *criteria)
            ids = (data[0] or b"").split()
            for mid in reversed(ids[-40:]):
                typ, msg_data = m.fetch(mid, "(RFC822)")
                if typ != "OK" or not msg_data or not msg_data[0]:
                    continue
                msg = email.message_from_bytes(msg_data[0][1])
                body = _body(msg)
                hit = rx.search(body)
                if hit:
                    m.logout()
                    return hit.group(0)
            m.logout()
        except Exception:  # noqa: BLE001
            pass
        time.sleep(poll_s)
    return None


def _body(msg) -> str:
    if msg.is_multipart():
        chunks = []
        for part in msg.walk():
            if part.get_content_type() in ("text/plain", "text/html"):
                try:
                    chunks.append(part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "ignore"))
                except Exception:  # noqa: BLE001
                    continue
        return "\n".join(chunks)
    try:
        return msg.get_payload(decode=True).decode(msg.get_content_charset() or "utf-8", "ignore")
    except Exception:  # noqa: BLE001
        return ""
