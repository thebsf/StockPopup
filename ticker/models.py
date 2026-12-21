from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


CONFIG_VERSION = 2
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
TRANSPARENT_COLOR = "#010203"
COLOR_KEYS = [
    "background",
    "border",
    "text",
    "muted",
    "button",
    "accent",
    "price",
    "up",
    "down",
    "flat",
]
NO_COLOR_VALUES = {"", "none", "transparent", "null", "无", "无颜色"}
CUSTOM_KEY_PREFIX = "custom:"

BASE_QUOTE_DEFS: dict[str, dict[str, str]] = {
    "xau": {"name": "纽约金", "symbol": "hf_GC"},
    "cn": {"name": "沪金99", "symbol": "SGE_AU9999"},
    "nq": {"name": "纳指期货", "symbol": "hf_NQ"},
    "sh": {"name": "上证指数", "symbol": "sh000001"},
    "star": {"name": "科创50", "symbol": "sh000688"},
    "oil": {"name": "纽约原油", "symbol": "hf_CL"},
    "usd": {"name": "美元汇率", "symbol": "fx_susdcny"},
    "jpy": {"name": "日元汇率", "symbol": "fx_sjpycny"},
}

GLOBAL_TREND_SYMBOLS: dict[str, str] = {
    "xau": "GC",
    "nq": "NQ",
    "oil": "CL",
}


def custom_quote_key(symbol: str) -> str:
    return f"{CUSTOM_KEY_PREFIX}{symbol}"


def custom_symbol_from_key(key: str) -> str:
    return key.removeprefix(CUSTOM_KEY_PREFIX)


def build_quote_defs(sina_codes: list[str] | None = None) -> dict[str, dict[str, str]]:
    """Build a fresh quote definition mapping without mutating global state."""
    defs: dict[str, dict[str, str]] = {}
    for code in sina_codes or []:
        defs[custom_quote_key(code)] = {"name": "自选行情", "symbol": code}
    defs.update(BASE_QUOTE_DEFS)
    return defs


@dataclass
class Quote:
    name: str
    symbol: str
    price: float | None = None
    change: float | None = None
    percent: float | None = None
    unit: str = ""
    source: str = ""
    error: str | None = None
    decimals: int = 2
    trend: list[float] = field(default_factory=list)
    trend_progress: float = 1.0
    observed_at: datetime | None = None

    @property
    def direction(self) -> str:
        # Match UI display priority: prefer percent when available, then change.
        value = self.percent if self.percent is not None else self.change
        if value is None or value == 0:
            return "flat"
        return "up" if value > 0 else "down"
