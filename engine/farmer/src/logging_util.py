from __future__ import annotations

import logging

from rich.logging import RichHandler


def setup(level: str = "INFO") -> logging.Logger:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(message)s",
        datefmt="%H:%M:%S",
        handlers=[RichHandler(rich_tracebacks=False, show_path=False, markup=False)],
    )
    return logging.getLogger("wb")


def get(name: str) -> logging.Logger:
    return logging.getLogger(f"wb.{name}")
