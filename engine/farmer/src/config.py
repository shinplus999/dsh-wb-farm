from __future__ import annotations

import os
import pathlib
from typing import Any

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent


def load(path: str = "config.yaml") -> dict[str, Any]:
    p = pathlib.Path(path)
    if not p.is_absolute():
        p = ROOT / p
    with p.open("r", encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh) or {}
    env_key = os.environ.get("CAPSOLVER_KEY") or os.environ.get("CAPTCHA_KEY")
    if env_key:
        cfg.setdefault("captcha", {})["api_key"] = env_key
    cfg["_root"] = str(ROOT)
    return cfg


def get(cfg: dict, dotted: str, default: Any = None) -> Any:
    cur: Any = cfg
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def path(cfg: dict, *parts: str) -> pathlib.Path:
    return pathlib.Path(cfg["_root"]).joinpath(*parts)


def ensure_dir(p: pathlib.Path) -> pathlib.Path:
    p.mkdir(parents=True, exist_ok=True)
    return p
