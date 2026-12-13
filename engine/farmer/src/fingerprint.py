from __future__ import annotations

import hashlib
import random

_CHROME_VERSIONS = ["131.0.0.0", "130.0.0.0", "129.0.0.0", "128.0.0.0"]

_GL_WIN = [
    ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce GTX 1650 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 580 Series Direct3D11 vs_5_0 ps_5_0, D3D11)"),
]

_GL_MAC = [
    ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M1, Unspecified Version)"),
    ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M2, Unspecified Version)"),
    ("Google Inc. (Intel)", "ANGLE (Intel, ANGLE Metal Renderer: Intel(R) Iris(TM) Plus Graphics, Unspecified Version)"),
]

_RES = [
    (1366, 768), (1440, 900), (1536, 864), (1600, 900), (1920, 1080), (1280, 800),
]


def profile_for(seed: str) -> dict:
    """Sinh fingerprint ổn định theo seed (thường là email) -> cùng account = cùng máy."""
    rnd = random.Random(int(hashlib.sha256(seed.strip().lower().encode()).hexdigest()[:16], 16))
    os_choice = rnd.choices(["win", "mac"], weights=[86, 14])[0]
    ver = rnd.choice(_CHROME_VERSIONS)
    if os_choice == "win":
        ua = (
            f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            f"(KHTML, like Gecko) Chrome/{ver} Safari/537.36"
        )
        platform = "Win32"
        max_touch = 0
        gl_pool = _GL_WIN
        ch_platform = "Windows"
    else:
        ua = (
            f"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
            f"(KHTML, like Gecko) Chrome/{ver} Safari/537.36"
        )
        platform = "MacIntel"
        max_touch = 0
        gl_pool = _GL_MAC
        ch_platform = "macOS"

    w, h = rnd.choice(_RES)
    vendor, renderer = rnd.choice(gl_pool)
    return {
        "seed": seed,
        "user_agent": ua,
        "platform": platform,
        "ch_platform": ch_platform,
        "viewport": {"width": w, "height": h - rnd.choice([0, 0, 0, 40, 72])},
        "screen": {"width": w, "height": h},
        "device_scale_factor": 1,
        "hardware_concurrency": rnd.choice([4, 6, 8, 12, 16]),
        "device_memory": rnd.choice([4, 8, 8, 16]),
        "max_touch_points": max_touch,
        "languages": ["vi-VN", "vi", "en-US", "en"],
        "webgl_vendor": vendor,
        "webgl_renderer": renderer,
        "canvas_seed": rnd.randrange(1, 1 << 30),
        "audio_seed": round(rnd.random(), 8),
        "has_touch": False,
    }
