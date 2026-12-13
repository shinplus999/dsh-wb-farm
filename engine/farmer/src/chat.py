"""Bước kích hoạt cuối: chat 1 câu với model "Max" trên app WorkBuddy.

Selector lấy từ DOM thật của https://www.workbuddy.ai/app:
  - ô nhập:      div[contenteditable="true"] (class _editable_*)
  - model:       button.cr-model-selector__trigger (aria-label "Select model: Fast")
  - option Max:  item trong popover, text bắt đầu bằng "Max"
  - gửi:         button[aria-label="Send"]
"""

from __future__ import annotations

import asyncio
from typing import Optional

from . import dom

DEFAULT_MESSAGE = "Xin chào, bạn giúp được gì cho tôi?"

COMPOSER = [
    'div[contenteditable="true"]',
    '[role="textbox"]',
    'textarea[placeholder]',
    'textarea',
]
MODEL_TRIGGER = [
    'button.cr-model-selector__trigger',
    'button[aria-label*="Select model" i]',
]
SEND = [
    'button[aria-label="Send"]',
    'button[aria-label*="send" i]',
]


async def _body_len(page) -> int:
    try:
        return int(await page.evaluate("() => (document.body ? document.body.innerText.length : 0)"))
    except Exception:  # noqa: BLE001
        return 0


async def pick_model_max(page, log) -> tuple[bool, str]:
    trig = await dom.first_visible(page, MODEL_TRIGGER, timeout_ms=20000)
    if trig is None:
        return False, "không thấy model selector"
    current = ""
    try:
        current = (await trig.inner_text()).strip()
    except Exception:  # noqa: BLE001
        pass
    if current.lower().startswith("max"):
        log.info("[chat] model đã là Max")
        return True, "model đã là Max"

    try:
        await trig.scroll_into_view_if_needed(timeout=3000)
    except Exception:  # noqa: BLE001
        pass
    await trig.click(force=True)
    await asyncio.sleep(2.5)

    box = await page.evaluate(
        """() => {
          const els = [...document.querySelectorAll('div,li,button,span')].filter((e) => {
            const r = e.getBoundingClientRect();
            if (r.width < 20 || r.height < 10) return false;
            const t = (e.innerText || '').trim();
            return /^Max\\b/.test(t) && t.length < 24;
          });
          if (!els.length) return null;
          const e = els[els.length - 1];
          const r = e.getBoundingClientRect();
          return { x: r.x + r.width / 2, y: r.y + r.height / 2, text: (e.innerText || '').trim() };
        }"""
    )
    if not box:
        try:
            await page.keyboard.press("Escape")
        except Exception:  # noqa: BLE001
            pass
        return False, "mở menu nhưng không thấy option Max"

    await page.mouse.click(box["x"], box["y"])
    await asyncio.sleep(2.0)
    try:
        now = (await trig.inner_text()).strip()
    except Exception:  # noqa: BLE001
        now = ""
    log.info(f"[chat] model: {current} -> {now} (click '{box['text'][:20]}')")
    return now.lower().startswith("max"), f"model={now or box['text']}"


async def activate_with_chat(cfg: dict, page, log, message: Optional[str] = None) -> tuple[bool, str]:
    act = cfg.get("activation", {})
    msg = message or act.get("message") or DEFAULT_MESSAGE

    box = await dom.first_visible(page, COMPOSER, timeout_ms=int(act.get("chat_timeout_ms", 90000)))
    if box is None:
        return False, "không thấy ô chat của app"

    model_ok, model_detail = True, "bỏ qua model"
    if act.get("require_model_max", True):
        model_ok, model_detail = await pick_model_max(page, log)
        if not model_ok:
            log.warning(f"[chat] {model_detail}")

    before = await _body_len(page)
    try:
        await box.click()
        await asyncio.sleep(0.3)
        await page.keyboard.type(msg, delay=45)
    except Exception as exc:  # noqa: BLE001
        return False, f"không gõ được: {type(exc).__name__}"
    await asyncio.sleep(0.8)

    sent = await dom.click_any(page, SEND, timeout_ms=5000)
    if not sent:
        try:
            await box.press("Enter")
        except Exception:  # noqa: BLE001
            pass
    log.info(f"[chat] đã gửi: {msg[:60]}")

    loop = asyncio.get_running_loop()
    deadline = loop.time() + float(act.get("response_timeout_s", 150))
    grew = False
    while loop.time() < deadline:
        await asyncio.sleep(3)
        if await dom.has_any_text(page, ["insufficient", "quota", "hết lượt", "not available"]):
            return False, "chat báo hết lượt/quota"
        if await _body_len(page) > before + 30:
            grew = True
            break

    if not grew:
        return False, "không thấy phản hồi từ model"

    stable, last = 0, await _body_len(page)
    for _ in range(40):
        await asyncio.sleep(3)
        cur = await _body_len(page)
        if cur == last:
            stable += 1
        else:
            stable = 0
        last = cur
        if stable >= 2:
            break

    return True, f"đã chat 1 câu ({model_detail})"
