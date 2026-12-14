from __future__ import annotations

import json

_INIT_JS = r"""
(() => {
  const FP = __FP_JSON__;
  const marked = new WeakSet();
  const nativeToString = Function.prototype.toString;
  const mark = (fn) => { try { marked.add(fn); } catch (e) {} return fn; };
  Function.prototype.toString = mark(function toString() {
    if (marked.has(this)) return 'function ' + (this.name || '') + '() { [native code] }';
    return nativeToString.call(this);
  });

  const defGetter = (obj, prop, value) => {
    try {
      Object.defineProperty(obj, prop, { get: mark(function () { return value; }), configurable: true });
    } catch (e) {}
  };

  try { delete Object.getPrototypeOf(navigator).webdriver; } catch (e) {}
  defGetter(Navigator.prototype, 'webdriver', undefined);
  defGetter(Navigator.prototype, 'language', FP.languages[0]);
  defGetter(Navigator.prototype, 'languages', FP.languages);
  defGetter(Navigator.prototype, 'platform', FP.platform);
  defGetter(Navigator.prototype, 'hardwareConcurrency', FP.hardware_concurrency);
  defGetter(Navigator.prototype, 'deviceMemory', FP.device_memory);
  defGetter(Navigator.prototype, 'maxTouchPoints', FP.max_touch_points);

  try {
    if (navigator.userAgentData) {
      Object.defineProperty(navigator.userAgentData, 'platform', {
        get: mark(function () { return FP.ch_platform; }), configurable: true
      });
    }
  } catch (e) {}

  if (!window.chrome) window.chrome = {};
  window.chrome.runtime = window.chrome.runtime || {};
  window.chrome.app = window.chrome.app || {
    isInstalled: false,
    InstallState: { DISABLED: 'disabled', INSTALLED: 'installed', NOT_INSTALLED: 'not_installed' },
    RunningState: { CANNOT_RUN: 'cannot_run', READY_TO_RUN: 'ready_to_run', RUNNING: 'running' }
  };
  window.chrome.csi = window.chrome.csi || mark(function () {
    return { onloadT: Date.now(), startE: Date.now(), pageT: 1, tran: 15 };
  });
  window.chrome.loadTimes = window.chrome.loadTimes || mark(function () { return {}; });

  const pluginNames = ['PDF Viewer', 'Chrome PDF Viewer', 'Chromium PDF Viewer', 'Microsoft Edge PDF Viewer', 'WebKit built-in PDF'];
  const fakePlugins = pluginNames.map((n) => ({
    name: n, filename: 'internal-pdf-viewer', description: 'Portable Document Format',
    length: 1, item: mark(function () { return null; }), namedItem: mark(function () { return null; })
  }));
  try {
    Object.defineProperty(Navigator.prototype, 'plugins', { get: mark(function () { return fakePlugins; }), configurable: true });
  } catch (e) {}

  const glPatch = (proto) => {
    if (!proto) return;
    const orig = proto.getParameter;
    proto.getParameter = mark(function (p) {
      if (p === 37445) return FP.webgl_vendor;
      if (p === 37446) return FP.webgl_renderer;
      return orig.apply(this, arguments);
    });
  };
  try { glPatch(window.WebGLRenderingContext && WebGLRenderingContext.prototype); } catch (e) {}
  try { glPatch(window.WebGL2RenderingContext && WebGL2RenderingContext.prototype); } catch (e) {}

  const seed = FP.canvas_seed;
  const origGetImageData = CanvasRenderingContext2D.prototype.getImageData;
  CanvasRenderingContext2D.prototype.getImageData = mark(function () {
    const res = origGetImageData.apply(this, arguments);
    const d = res.data;
    for (let i = 0; i < d.length; i += 4) {
      if (((seed + i) >> 4) % 23 === 0) {
        const delta = ((seed + i) % 3) - 1;
        d[i] = Math.max(0, Math.min(255, d[i] + delta));
      }
    }
    return res;
  });

  const origToDataURL = HTMLCanvasElement.prototype.toDataURL;
  HTMLCanvasElement.prototype.toDataURL = mark(function () {
    try {
      const ctx = this.getContext('2d');
      if (ctx && this.width > 0 && this.height > 0) {
        const img = origGetImageData.call(ctx, 0, 0, Math.min(this.width, 16), Math.min(this.height, 16));
        img.data[0] = (img.data[0] + (seed % 5)) & 0xff;
        ctx.putImageData(img, 0, 0);
      }
    } catch (e) {}
    return origToDataURL.apply(this, arguments);
  });

  try {
    const origFloat = AnalyserNode.prototype.getFloatFrequencyData;
    if (origFloat) {
      AnalyserNode.prototype.getFloatFrequencyData = mark(function (arr) {
        origFloat.call(this, arr);
        const eps = (seed % 7) * 1e-6;
        for (let i = 0; i < arr.length; i++) arr[i] += eps;
      });
    }
  } catch (e) {}

  try {
    if (window.Permissions && Permissions.prototype.query) {
      const origQuery = Permissions.prototype.query;
      Permissions.prototype.query = mark(function (params) {
        try {
          if (params && params.name === 'notifications') {
            const st = (typeof Notification !== 'undefined' && Notification.permission !== 'default')
              ? Notification.permission : 'prompt';
            return Promise.resolve({ state: st, onchange: null });
          }
        } catch (e) {}
        return origQuery.apply(this, arguments);
      });
    }
  } catch (e) {}

  try {
    Object.defineProperty(navigator, 'connection', {
      get: mark(function () {
        return { downlink: 10, effectiveType: '4g', rtt: 50, saveData: false, onchange: null };
      }),
      configurable: true
    });
  } catch (e) {}

  try {
    if (navigator.mediaDevices && navigator.mediaDevices.enumerateDevices) {
      const origEnum = navigator.mediaDevices.enumerateDevices.bind(navigator.mediaDevices);
      navigator.mediaDevices.enumerateDevices = mark(async function () {
        const list = await origEnum();
        if (list && list.length) return list;
        return [
          { deviceId: 'default', kind: 'audioinput', label: '', groupId: 'default' },
          { deviceId: 'default', kind: 'audiooutput', label: '', groupId: 'default' },
          { deviceId: 'default', kind: 'videoinput', label: '', groupId: 'default' }
        ];
      });
    }
  } catch (e) {}
})();
"""


def init_script(fp: dict) -> str:
    return _INIT_JS.replace("__FP_JSON__", json.dumps(fp, ensure_ascii=False))


def launch_args(headless: bool = True, stealth: bool = False) -> list[str]:
    if not stealth:
        # Chrome thật qua patchright: giữ tham số tối thiểu như trình duyệt thường,
        # không tắt DPAPI (--password-store=basic) và không gắn flag bất thường.
        args = [
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-popup-blocking",
        ]
        if not headless:
            args += ["--window-size=1280,860"]
        return args
    args = [
        "--disable-blink-features=AutomationControlled",
        "--disable-features=AutomationControlled,InterestFeedContentSuggestions",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-infobars",
        "--disable-dev-shm-usage",
        "--disable-popup-blocking",
        "--lang=vi-VN",
        "--no-service-autorun",
        "--password-store=basic",
        "--use-mock-keychain",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
    ]
    if not headless:
        args += ["--start-maximized"]
    return args
