from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .models import (
    BASE_QUOTE_DEFS,
    COLOR_KEYS,
    CONFIG_VERSION,
    CUSTOM_KEY_PREFIX,
    NO_COLOR_VALUES,
    build_quote_defs,
    custom_quote_key,
    custom_symbol_from_key,
)
from .sina_api import normalize_sina_code, normalize_sina_codes


CONFIG_PATH = Path(os.getenv("APPDATA", str(Path.home()))) / "DesktopMarketTicker" / "settings.json"

DEFAULT_SETTINGS: dict = {
    "config_version": CONFIG_VERSION,
    "width": 282,
    "height": 260,
    "window_x": 80,
    "window_y": 80,
    "background": "#202328",
    "border": "#30343a",
    "text": "#a1a8b1",
    "muted": "#666d76",
    "button": "#68717a",
    "accent": "#7f8790",
    "price": "#b6bdc6",
    "up": "#ff6464",
    "down": "#29d391",
    "flat": "#aab1ba",
    "background_opacity": 0.62,
    "trend_opacity": 0.38,
    "text_opacity": 0.82,
    "font_size": 8,
    "price_font_size": 10,
    "price_decimals": 2,
    "fx_decimals": 4,
    "refresh_seconds": 30,
    "always_on_top": True,
    "sina_codes": [],
    "removed_preset_keys": [],
    "quote_order": ["xau", "cn", "nq", "sh", "star", "oil", "usd", "jpy"],
    "quote_visible": ["xau", "cn", "nq", "sh", "star", "oil", "usd", "jpy"],
}


def clamp_int(value, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, parsed))


def clamp_float(value, default: float, minimum: float, maximum: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, parsed))


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def blend_hex(foreground: str, background: str, opacity: float) -> str:
    opacity = clamp_float(opacity, 1.0, 0.0, 1.0)
    fg = hex_to_rgb(foreground)
    bg = hex_to_rgb(background)
    mixed = [round(fg[index] * opacity + bg[index] * (1 - opacity)) for index in range(3)]
    return "#{:02x}{:02x}{:02x}".format(*mixed)


def is_no_color(value) -> bool:
    return str(value or "").strip().lower() in NO_COLOR_VALUES


def normalize_color(value, default: str) -> str:
    if is_no_color(value):
        return ""
    value = str(value or "").strip()
    return value.lower() if re.fullmatch(r"#[0-9a-fA-F]{6}", value) else default


def normalize_removed_preset_keys(value) -> list[str]:
    if not isinstance(value, list):
        return []
    return [key for key in BASE_QUOTE_DEFS if key in value]


def normalize_quote_order(
    value,
    quote_defs: dict[str, dict[str, str]],
    first_custom_key: str = "",
    removed_preset_keys: list[str] | None = None,
) -> list[str]:
    removed = set(removed_preset_keys or [])
    known = [key for key in quote_defs if key not in removed]
    if not isinstance(value, list):
        value = []
    ordered: list[str] = []
    for item in value:
        if isinstance(item, str) and item.startswith("a_stock:"):
            item = custom_quote_key(item.removeprefix("a_stock:"))
        if isinstance(item, str) and item.startswith(CUSTOM_KEY_PREFIX):
            item = custom_quote_key(normalize_sina_code(custom_symbol_from_key(item)))
        key = first_custom_key if item == "a_stock" and first_custom_key else item
        if key in quote_defs and key not in removed and key not in ordered:
            ordered.append(key)
    return ordered + [item for item in known if item not in ordered]


def normalize_quote_visible(
    value,
    quote_defs: dict[str, dict[str, str]],
    first_custom_key: str = "",
    removed_preset_keys: list[str] | None = None,
) -> list[str]:
    removed = set(removed_preset_keys or [])
    if not isinstance(value, list):
        return [key for key in quote_defs if key not in removed]
    visible: list[str] = []
    for item in value:
        if isinstance(item, str) and item.startswith("a_stock:"):
            item = custom_quote_key(item.removeprefix("a_stock:"))
        if isinstance(item, str) and item.startswith(CUSTOM_KEY_PREFIX):
            item = custom_quote_key(normalize_sina_code(custom_symbol_from_key(item)))
        key = first_custom_key if item == "a_stock" and first_custom_key else item
        if key in quote_defs and key not in removed and key not in visible:
            visible.append(key)
    return visible


def normalize_settings(settings: dict) -> dict:
    source = settings if isinstance(settings, dict) else {}
    normalized = {**DEFAULT_SETTINGS, **source}

    # Detect legacy unversioned config files so one-time migrations never override
    # explicit user preferences in v2+.
    if not source:
        source_version = CONFIG_VERSION
    else:
        source_version = clamp_int(source.get("config_version"), 1, 1, CONFIG_VERSION)

    if source_version < 2:
        if "quote_order" not in source and "quote_visible" not in source:
            normalized["height"] = max(
                clamp_int(normalized.get("height"), DEFAULT_SETTINGS["height"], 90, 500),
                260,
            )
        if normalized.get("up") == "#93b7a2" and normalized.get("down") == "#b99a9a":
            normalized["up"] = DEFAULT_SETTINGS["up"]
            normalized["down"] = DEFAULT_SETTINGS["down"]
        if "background_opacity" not in source and "opacity" in source:
            normalized["background_opacity"] = source["opacity"]
        if "text_opacity" not in source or normalized.get("text_opacity") == 0.68:
            normalized["text_opacity"] = DEFAULT_SETTINGS["text_opacity"]

    normalized["config_version"] = CONFIG_VERSION
    normalized.pop("opacity", None)
    normalized["width"] = clamp_int(normalized.get("width"), DEFAULT_SETTINGS["width"], 220, 800)
    normalized["height"] = clamp_int(normalized.get("height"), DEFAULT_SETTINGS["height"], 90, 1000)
    normalized["window_x"] = clamp_int(normalized.get("window_x"), DEFAULT_SETTINGS["window_x"], -10000, 10000)
    normalized["window_y"] = clamp_int(normalized.get("window_y"), DEFAULT_SETTINGS["window_y"], -10000, 10000)
    normalized["background_opacity"] = clamp_float(
        normalized.get("background_opacity"),
        DEFAULT_SETTINGS["background_opacity"],
        0.0,
        1.0,
    )
    normalized["trend_opacity"] = clamp_float(
        normalized.get("trend_opacity"),
        DEFAULT_SETTINGS["trend_opacity"],
        0.0,
        1.0,
    )
    normalized["text_opacity"] = clamp_float(
        normalized.get("text_opacity"),
        DEFAULT_SETTINGS["text_opacity"],
        0.0,
        1.0,
    )
    normalized["font_size"] = clamp_int(normalized.get("font_size"), DEFAULT_SETTINGS["font_size"], 6, 20)
    normalized["price_font_size"] = clamp_int(
        normalized.get("price_font_size"),
        DEFAULT_SETTINGS["price_font_size"],
        8,
        32,
    )
    normalized["price_decimals"] = clamp_int(
        normalized.get("price_decimals"),
        DEFAULT_SETTINGS["price_decimals"],
        0,
        6,
    )
    normalized["fx_decimals"] = clamp_int(
        normalized.get("fx_decimals"),
        DEFAULT_SETTINGS["fx_decimals"],
        0,
        6,
    )
    normalized["refresh_seconds"] = clamp_int(
        normalized.get("refresh_seconds"),
        DEFAULT_SETTINGS["refresh_seconds"],
        5,
        600,
    )
    normalized["always_on_top"] = bool(normalized.get("always_on_top"))
    normalized["removed_preset_keys"] = normalize_removed_preset_keys(normalized.get("removed_preset_keys"))
    sina_codes = normalize_sina_codes(
        normalized.get("sina_codes") or normalized.get("a_stock_codes") or normalized.get("a_stock_code")
    )
    normalized["sina_codes"] = sina_codes
    normalized.pop("a_stock_codes", None)
    normalized.pop("a_stock_code", None)

    quote_defs = build_quote_defs(sina_codes)
    first_custom_key = custom_quote_key(sina_codes[0]) if sina_codes else ""
    normalized["quote_order"] = normalize_quote_order(
        normalized.get("quote_order"),
        quote_defs,
        first_custom_key,
        normalized["removed_preset_keys"],
    )
    normalized["quote_visible"] = normalize_quote_visible(
        normalized.get("quote_visible"),
        quote_defs,
        first_custom_key,
        normalized["removed_preset_keys"],
    )
    for key in COLOR_KEYS:
        normalized[key] = normalize_color(normalized.get(key, DEFAULT_SETTINGS[key]), DEFAULT_SETTINGS[key])
    return normalized


def load_settings(path: Path = CONFIG_PATH) -> dict:
    try:
        with path.open("r", encoding="utf-8") as file:
            return normalize_settings(json.load(file))
    except (OSError, json.JSONDecodeError):
        return normalize_settings({})


def save_settings(settings: dict, path: Path = CONFIG_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = normalize_settings(settings)
    tmp_path = path.with_suffix(f"{path.suffix}.tmp")
    with tmp_path.open("w", encoding="utf-8") as file:
        json.dump(payload, file, ensure_ascii=False, indent=2)
        file.flush()
    os.replace(tmp_path, path)
