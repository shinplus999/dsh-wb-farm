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

    find_js = """() => {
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
    loop = asyncio.get_running_loop()
    box = None
    deadline = loop.time() + 5.0
    while loop.time() < deadline:
        box = await page.evaluate(find_js)
        if box:
            break
        await asyncio.sleep(0.15)
    if not box:
        try:
            await page.keyboard.press("Escape")
        except Exception:  # noqa: BLE001
            pass
        return False, "mở menu nhưng không thấy option Max"

    await page.mouse.click(box["x"], box["y"])
    now = ""
    deadline = loop.time() + 4.0
    while loop.time() < deadline:
        try:
            now = (await trig.inner_text()).strip()
        except Exception:  # noqa: BLE001
            now = ""
        if now.lower().startswith("max"):
            break
        await asyncio.sleep(0.15)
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
        await asyncio.sleep(0.3)

    # 1) gõ message + xác nhận text đã vào composer (tránh gõ lạc chỗ sau khi đổi model)
    typed = False
    for _ in range(2):
        try:
            await box.click()
            await asyncio.sleep(0.1)
            await page.keyboard.type(msg, delay=10)
        except Exception as exc:  # noqa: BLE001
            return False, f"không gõ được: {type(exc).__name__}"
        await asyncio.sleep(0.15)
        try:
            cur = (await box.inner_text()) or ""
        except Exception:  # noqa: BLE001
            cur = ""
        if msg[:12].lower() in cur.lower():
            typed = True
            break
    if not typed:
        return False, "không gõ được vào ô chat"

    async def _composer_empty() -> bool:
        try:
            cur = (await box.inner_text()) or ""
        except Exception:  # noqa: BLE001
            return False
        return msg[:12].lower() not in cur.lower()

    # 2) gửi + xác nhận composer đã xoá text (message đã đi)
    sent = False
    for attempt in range(3):
        if attempt == 0:
            await dom.click_any(page, SEND, timeout_ms=5000)
        elif attempt == 1:
            try:
                await box.press("Enter")
            except Exception:  # noqa: BLE001
                pass
        else:
            await dom.click_any(page, SEND, timeout_ms=3000)
        for _ in range(10):
            await asyncio.sleep(0.2)
            if await _composer_empty():
                sent = True
                break
        if sent:
            break
    if not sent:
        return False, "không gửi được message (composer vẫn còn text)"
    log.info(f"[chat] đã gửi: {msg[:60]}")

    # 3) chờ phản hồi: body phải dài ra so với ngay sau khi gửi
    #    (không so với trước khi gửi vì trang New task có thể dài hơn hội thoại)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + float(act.get("response_timeout_s", 150))
    base_len = await _body_len(page)
    grew = False
    done_fast = False
    low_credit = False
    while loop.time() < deadline:
        await asyncio.sleep(0.4)
        if await dom.has_any_text(page, ["insufficient", "quota", "hết lượt", "not available"]):
            return False, "chat báo hết lượt/quota"
        if await dom.has_any_text(page, ["credits used", "credit used", "credits đã dùng"]):
            grew = True
            break
        # Model báo "Completed in Xs" là xong — kể cả khi nội dung rỗng (acc gần hết
        # trial credit). Trước đây chỉ so độ dài body nên chờ oan hết 150s.
        if await dom.has_any_text(page, ["completed in", "hoàn thành trong", "đã hoàn thành", "已完成"]):
            grew = True
            done_fast = True
            low_credit = bool(await dom.has_any_text(
                page, ["less than 5% of your trial credits", "trial credits left",
                       "dưới 5%", "dùng thử còn"]))
            break
        if await _body_len(page) > base_len + 15:
            grew = True
            break

    if not grew:
        return False, "không thấy phản hồi từ model"
    if done_fast:
        extra = ", acc <5% trial credit" if low_credit else ""
        return True, f"đã chat 1 câu ({model_detail}{extra})"

    stable, last = 0, await _body_len(page)
    for _ in range(60):
        await asyncio.sleep(0.5)
        cur = await _body_len(page)
        if cur == last:
            stable += 1
        else:
            stable = 0
        last = cur
        if stable >= 3:
            break

    return True, f"đã chat 1 câu ({model_detail})"
