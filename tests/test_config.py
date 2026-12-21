from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from ticker.config import DEFAULT_SETTINGS, blend_hex, load_settings, normalize_settings, save_settings
from ticker.models import CONFIG_VERSION


class ConfigTests(unittest.TestCase):
    def test_legacy_v1_migrates_text_opacity_and_colors(self) -> None:
        legacy = {
            "opacity": 0.55,
            "text_opacity": 0.68,
            "up": "#93b7a2",
            "down": "#b99a9a",
            "a_stock_code": "600519",
        }
        normalized = normalize_settings(legacy)
        self.assertEqual(normalized["config_version"], CONFIG_VERSION)
        self.assertAlmostEqual(normalized["background_opacity"], 0.55)
        self.assertAlmostEqual(normalized["text_opacity"], DEFAULT_SETTINGS["text_opacity"])
        self.assertEqual(normalized["up"], DEFAULT_SETTINGS["up"])
        self.assertEqual(normalized["down"], DEFAULT_SETTINGS["down"])
        self.assertEqual(normalized["sina_codes"], ["sh600519"])
        self.assertNotIn("opacity", normalized)
        self.assertNotIn("a_stock_code", normalized)

    def test_v2_preserves_explicit_68_percent_text_opacity(self) -> None:
        v2 = {
            "config_version": 2,
            "text_opacity": 0.68,
            "fx_decimals": 5,
            "price_decimals": 3,
        }
        normalized = normalize_settings(v2)
        self.assertAlmostEqual(normalized["text_opacity"], 0.68)
        self.assertEqual(normalized["fx_decimals"], 5)
        self.assertEqual(normalized["price_decimals"], 3)

    def test_removed_preset_keys_excluded_from_order_and_visible(self) -> None:
        settings = normalize_settings(
            {
                "config_version": 2,
                "removed_preset_keys": ["oil", "jpy"],
                "quote_order": ["xau", "oil", "cn", "jpy"],
                "quote_visible": ["xau", "oil", "jpy"],
            }
        )
        self.assertNotIn("oil", settings["quote_order"])
        self.assertNotIn("jpy", settings["quote_order"])
        self.assertEqual(settings["quote_visible"], ["xau"])

    def test_atomic_save_and_load_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "settings.json"
            save_settings({"config_version": 2, "text_opacity": 0.68, "fx_decimals": 4}, path=path)
            self.assertTrue(path.exists())
            self.assertFalse(path.with_suffix(".json.tmp").exists())
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(raw["config_version"], CONFIG_VERSION)
            loaded = load_settings(path=path)
            self.assertAlmostEqual(loaded["text_opacity"], 0.68)
            self.assertEqual(loaded["fx_decimals"], 4)

    def test_corrupt_json_falls_back_to_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "settings.json"
            path.write_text("{invalid json", encoding="utf-8")
            loaded = load_settings(path=path)
            self.assertEqual(loaded["width"], DEFAULT_SETTINGS["width"])
            self.assertEqual(loaded["fx_decimals"], DEFAULT_SETTINGS["fx_decimals"])

    def test_blend_hex(self) -> None:
        self.assertEqual(blend_hex("#ffffff", "#000000", 0.5), "#808080")
        self.assertEqual(blend_hex("#ff0000", "#000000", 1.0), "#ff0000")
        self.assertEqual(blend_hex("#ff0000", "#00ff00", 0.0), "#00ff00")


if __name__ == "__main__":
    unittest.main()
