from __future__ import annotations

import asyncio
from typing import Optional

import httpx

CAPSOLVER_CREATE = "https://api.capsolver.com/createTask"
CAPSOLVER_RESULT = "https://api.capsolver.com/getTaskResult"
TWOCAPTCHA_IN = "https://2captcha.com/in.php"
TWOCAPTCHA_RES = "https://2captcha.com/res.php"

# kind -> capsolver task type
_CAPSOLVER_TYPES = {
    "recaptcha_v2": "ReCaptchaV2TaskProxyLess",
    "recaptcha_v3": "ReCaptchaV3TaskProxyLess",
    "hcaptcha": "HCaptchaTaskProxyLess",
    "turnstile": "AntiTurnstileTaskProxyLess",
}

# kind -> 2captcha method
_TWOCAPTCHA_METHODS = {
    "recaptcha_v2": "userrecaptcha",
    "recaptcha_v3": "userrecaptcha",
    "hcaptcha": "hcaptcha",
    "turnstile": "turnstile",
}


class CaptchaError(RuntimeError):
    pass


class CaptchaSolver:
    def __init__(self, provider: str, api_key: str, poll_interval_s: float = 3, timeout_s: float = 180):
        self.provider = (provider or "capsolver").lower()
        self.api_key = api_key
        self.poll = poll_interval_s
        self.timeout = timeout_s

    async def solve(self, kind: str, page_url: str, sitekey: str,
                    action: Optional[str] = None, extra: Optional[dict] = None) -> str:
        if self.provider == "capsolver":
            return await self._capsolver(kind, page_url, sitekey, action, extra or {})
        if self.provider == "2captcha":
            return await self._twocaptcha(kind, page_url, sitekey, action, extra or {})
        raise CaptchaError(f"provider không hỗ trợ: {self.provider}")

    # ------------------------------------------------------------------
    async def _capsolver(self, kind: str, page_url: str, sitekey: str,
                         action: Optional[str], extra: dict) -> str:
        task_type = _CAPSOLVER_TYPES.get(kind)
        if not task_type:
            raise CaptchaError(f"kind captcha không hỗ trợ: {kind}")
        task: dict = {"type": task_type, "websiteURL": page_url, "websiteKey": sitekey}
        if action:
            task["pageAction"] = action
        if extra.get("user_agent"):
            task["userAgent"] = extra["user_agent"]
        if extra.get("proxy"):
            task["proxy"] = extra["proxy"]
        payload = {"clientKey": self.api_key, "task": task}

        async with httpx.AsyncClient(timeout=40) as client:
            r = await client.post(CAPSOLVER_CREATE, json=payload)
            data = r.json()
            if data.get("errorId"):
                raise CaptchaError(f"capsolver create: {data.get('errorCode')} {data.get('errorDescription')}")
            task_id = data.get("taskId")
            if not task_id:
                raise CaptchaError(f"capsolver không trả taskId: {data}")

            loop = asyncio.get_running_loop()
            deadline = loop.time() + self.timeout
            while loop.time() < deadline:
                await asyncio.sleep(self.poll)
                r = await client.post(CAPSOLVER_RESULT, json={"clientKey": self.api_key, "taskId": task_id})
                d = r.json()
                if d.get("errorId"):
                    raise CaptchaError(f"capsolver result: {d.get('errorCode')} {d.get('errorDescription')}")
                if d.get("status") == "ready":
                    sol = d.get("solution") or {}
                    token = (sol.get("gRecaptchaResponse") or sol.get("token")
                             or sol.get("captchaToken") or sol.get("hcaptchaResponse"))
                    if not token:
                        raise CaptchaError(f"capsolver không có token: {sol}")
                    return token
        raise CaptchaError("capsolver timeout")

    # ------------------------------------------------------------------
    async def _twocaptcha(self, kind: str, page_url: str, sitekey: str,
                          action: Optional[str], extra: dict) -> str:
        method = _TWOCAPTCHA_METHODS.get(kind)
        if not method:
            raise CaptchaError(f"kind captcha không hỗ trợ: {kind}")
        data = {
            "key": self.api_key,
            "method": method,
            "googlekey": sitekey,
            "sitekey": sitekey,
            "pageurl": page_url,
            "json": 1,
        }
        if action:
            data["action"] = action
            data["version"] = "v3"
        if extra.get("user_agent"):
            data["userAgent"] = extra["user_agent"]
        if extra.get("proxy"):
            data["proxy"] = extra["proxy"]
            data["proxytype"] = "HTTP"

        async with httpx.AsyncClient(timeout=40) as client:
            r = await client.post(TWOCAPTCHA_IN, data=data)
            d = r.json()
            if d.get("status") != 1:
                raise CaptchaError(f"2captcha in: {d.get('request')}")
            task_id = d.get("request")

            loop = asyncio.get_running_loop()
            deadline = loop.time() + self.timeout
            while loop.time() < deadline:
                await asyncio.sleep(max(self.poll, 5))
                r = await client.get(TWOCAPTCHA_RES, params={
                    "key": self.api_key, "action": "get", "id": task_id, "json": 1})
                d = r.json()
                if d.get("status") == 1:
                    return d["request"]
                if d.get("request") != "CAPCHA_NOT_READY":
                    raise CaptchaError(f"2captcha res: {d.get('request')}")
        raise CaptchaError("2captcha timeout")


async def inject_token(page, token: str) -> None:
    """Nhét token vào các field ẩn phổ biến + gọi callback của widget."""
    js = """
    (token) => {
      const names = ['g-recaptcha-response', 'h-captcha-response', 'cf-turnstile-response'];
      for (const n of names) {
        let el = document.querySelector('textarea[name="' + n + '"]');
        if (!el) {
          el = document.createElement('textarea');
          el.name = n;
          el.style.display = 'none';
          document.body.appendChild(el);
        }
        el.value = token;
        el.innerHTML = token;
      }
      try { if (window.___grecaptcha_cfg) { /* noop */ } } catch (e) {}
      const cbs = [];
      try { cbs.push(window.onCaptchaSuccess); } catch (e) {}
      try {
        document.querySelectorAll('[data-callback]').forEach((n) => {
          const fn = n.getAttribute('data-callback');
          if (fn && typeof window[fn] === 'function') cbs.push(window[fn]);
        });
      } catch (e) {}
      for (const cb of cbs) { try { cb(token); } catch (e) {} }
      return true;
    }
    """
    await page.evaluate(js, token)


async def detect_captcha(page) -> Optional[tuple[str, str]]:
    """Trả (kind, sitekey) nếu trang có captcha."""
    js = """
    () => {
      const pick = (sel) => document.querySelector(sel);
      const el = pick('[data-sitekey]');
      if (el) {
        const key = el.getAttribute('data-sitekey');
        if (el.classList.contains('cf-turnstile')) return ['turnstile', key];
        if (el.classList.contains('h-captcha')) return ['hcaptcha', key];
        return ['recaptcha_v2', key];
      }
      const iframe = pick('iframe[src*="recaptcha"]');
      if (iframe) {
        const m = iframe.src.match(/[?&]k=([^&]+)/);
        if (m) {
          const v = iframe.src.includes('/v3/') || iframe.src.includes('anchor') ? 'recaptcha_v3' : 'recaptcha_v2';
          return [v, decodeURIComponent(m[1])];
        }
      }
      const iframeH = pick('iframe[src*="hcaptcha"]');
      if (iframeH) {
        const m = iframeH.src.match(/[?&]sitekey=([^&]+)/);
        if (m) return ['hcaptcha', decodeURIComponent(m[1])];
      }
      const ts = pick('iframe[src*="challenges.cloudflare.com"]');
      if (ts) {
        const m = ts.src.match(/[?&]sitekey=([^&]+)/);
        if (m) return ['turnstile', decodeURIComponent(m[1])];
      }
      return null;
    }
    """
    try:
        res = await page.evaluate(js)
    except Exception:  # noqa: BLE001
        return None
    if not res:
        return None
    return res[0], res[1]

# ---------------------------------------------------------------------------
# Captcha ảnh kiểu Google "type the text you hear or see" (ImageToTextTask)
# ---------------------------------------------------------------------------
_IMG_SELECTORS = [
    "img#captchaimg",
    'img[src*="captcha"]',
    'img[alt*="captcha" i]',
    'img[id*="captcha" i]',
]


async def solve_image_captcha(page, api_key: str, provider: str = "capsolver",
                              timeout_s: float = 120) -> Optional[str]:
    """OCR captcha ảnh. Trả text để điền vào ô, None nếu không làm được."""
    if not api_key:
        return None
    src = None
    for sel in _IMG_SELECTORS:
        try:
            loc = page.locator(sel).first
            if await loc.count() and await loc.is_visible():
                src = await loc.get_attribute("src")
                if src:
                    break
        except Exception:  # noqa: BLE001
            continue
    if not src:
        return None

    if src.startswith("data:"):
        b64 = src.split(",", 1)[1]
    else:
        try:
            resp = await page.request.get(src)
            raw = await resp.body()
            import base64 as _b64
            b64 = _b64.b64encode(raw).decode()
        except Exception:  # noqa: BLE001
            return None

    if provider == "capsolver":
        payload = {"clientKey": api_key,
                   "task": {"type": "ImageToTextTask", "body": b64, "module": "common"}}
        async with httpx.AsyncClient(timeout=60) as client:
            r = await client.post(CAPSOLVER_CREATE, json=payload)
            d = r.json()
            if d.get("errorId"):
                raise CaptchaError(f"capsolver image: {d.get('errorCode')}")
            tid = d.get("taskId")
            deadline = asyncio.get_running_loop().time() + timeout_s
            while asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(2)
                r = await client.post(CAPSOLVER_RESULT, json={"clientKey": api_key, "taskId": tid})
                dd = r.json()
                if dd.get("errorId"):
                    raise CaptchaError(f"capsolver image result: {dd.get('errorCode')}")
                if dd.get("status") == "ready":
                    return ((dd.get("solution") or {}).get("text") or "").strip() or None
    elif provider == "2captcha":
        async with httpx.AsyncClient(timeout=60) as client:
            r = await client.post(TWOCAPTCHA_IN, data={
                "key": api_key, "method": "base64", "body": b64, "json": 1})
            d = r.json()
            if d.get("status") != 1:
                raise CaptchaError(f"2captcha image: {d.get('request')}")
            tid = d["request"]
            deadline = asyncio.get_running_loop().time() + timeout_s
            while asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(5)
                r = await client.get(TWOCAPTCHA_RES, params={
                    "key": api_key, "action": "get", "id": tid, "json": 1})
                dd = r.json()
                if dd.get("status") == 1:
                    return (dd.get("request") or "").strip() or None
                if dd.get("request") != "CAPCHA_NOT_READY":
                    raise CaptchaError(f"2captcha image res: {dd.get('request')}")
    return None
