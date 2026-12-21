from __future__ import annotations

import sys
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from ticker.config import normalize_settings
from ticker.models import COLOR_KEYS, TRANSPARENT_COLOR
from ticker.ui.main_window import BUTTON_WIDTH, TickerApp


@unittest.skipUnless(sys.platform == "win32", "Windows layered window tests")
class WindowTests(unittest.TestCase):
    def setUp(self):
        # Use actual Tk layout without showing a window or accessing user settings.
        settings = normalize_settings({
            **dict.fromkeys(COLOR_KEYS, ""),
            "always_on_top": False,
            "text_opacity": 0,
            "width": 220,
            "font_size": 20,
        })
        for p in (
            patch("ticker.ui.main_window.load_settings", return_value=settings),
            patch("ticker.ui.main_window.save_settings"),
            patch.object(TickerApp, "refresh"),
            patch.object(tk.Tk, "deiconify"),
            patch.object(tk.Toplevel, "deiconify"),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.app = TickerApp()
        self.addCleanup(self.app.close)
        self.app.root.attributes("-alpha", 0)
        self.app.root.wm_deiconify()
        self.app.root.update()

    def test_none_colors_do_not_break_startup_or_hide_controls(self):
        app = self.app
        self.assertEqual(app.rows["sh"]["name"].cget("fg"), TRANSPARENT_COLOR)
        self.assertEqual(app.rows["sh"]["price"].cget("fg"), TRANSPARENT_COLOR)
        self.assertEqual(len(app.button_widgets), 5)
        for button in app.button_widgets:
            self.assertEqual(button.cget("bg"), TRANSPARENT_COLOR)
            self.assertNotEqual(button.cget("fg"), TRANSPARENT_COLOR)
            self.assertNotEqual(button.cget("fg"), button.cget("bg"))
        app.settings["sina_codes"] = ["sh600519"]
        with patch.object(app.root, "attributes"):
            app.apply_settings()
        self.assertIn("custom:sh600519", app.rows)

    def test_toolbar_only_tints_icons_in_all_states(self):
        app = self.app
        for background in ("#202328", "#eeeeee", ""):
            app.settings.update(background=background, always_on_top=False)
            app.style_toolbar()
            normal = app.pin_button.cget("fg")
            app.settings["always_on_top"] = True
            app.toggle_lock()
            self.assertNotEqual(app.pin_button.cget("fg"), normal)
            self.assertNotEqual(app.lock_button.cget("fg"), normal)
            for button in app.button_widgets:
                self.assertEqual(button.cget("bg"), app.toolbar.cget("bg"))
                self.assertEqual(button.cget("activebackground"), TRANSPARENT_COLOR)
                self.assertNotEqual(button.cget("activeforeground"), TRANSPARENT_COLOR)
            app.toggle_lock()

    def test_click_in_padding_respects_lock_and_does_not_move_window(self):
        app = self.app
        app.toggle_lock()
        app.refresh.reset_mock()

        def corner(button):
            return SimpleNamespace(x_root=button.winfo_rootx() + 1, y_root=button.winfo_rooty() + 1)

        app.start_background_pointer(corner(app.refresh_button))
        app.refresh.assert_called_once()
        with patch.object(app.settings_dialog, "open") as opened:
            app.start_background_pointer(corner(app.settings_button))
            opened.assert_called_once()
        app.start_background_pointer(corner(app.lock_button))
        self.assertFalse(app.locked)
        with patch.object(app, "drag") as drag, patch.object(app, "finish_drag") as finish:
            app.drag_background_pointer(corner(app.lock_button))
            app.finish_background_pointer(corner(app.lock_button))
            drag.assert_not_called()
            finish.assert_not_called()
        app.double_click_background(corner(app.lock_button))
        self.assertTrue(app.locked)
        app.refresh.assert_called_once()

    def test_background_hit_area_follows_toolbar_when_backdrop_hidden(self):
        app = self.app
        for color, opacity, target in (("#202328", 0.72, app.root), ("", 0.72, app.toolbar),
                                       ("#202328", 0, app.toolbar)):
            app.settings.update(background=color, background_opacity=opacity)
            with patch.object(app.bg_root, "geometry") as geometry:
                app.sync_background_window()
            geometry.assert_called_with(
                f"{target.winfo_width()}x{target.winfo_height()}+{target.winfo_rootx()}+{target.winfo_rooty()}"
            )
            self.assertAlmostEqual(app.bg_root.attributes("-alpha"), 0.72 if target is app.root else 1/255, delta=0.004)

    def test_toolbar_hit_area_tracks_a_mapped_window_after_resize(self):
        app = self.app
        app.bg_root.wm_deiconify()
        for width, x, y in ((220, 140, 150), (380, 230, 200)):
            app.root.geometry(f"{width}x160+{x}+{y}")
            app.sync_background_window()
            app.root.update()
            for metric in ("winfo_rootx", "winfo_rooty", "winfo_width", "winfo_height"):
                self.assertEqual(getattr(app.bg_root, metric)(), getattr(app.toolbar, metric)(), metric)

    def test_all_controls_fit_at_minimum_width_and_maximum_font(self):
        app = self.app
        self.assertEqual(app.font_button.cget("size"), -11)
        right = app.root.winfo_rootx() + app.root.winfo_width()
        previous = app.status_label.winfo_rootx() + app.status_label.winfo_width()
        for button in app.button_widgets:
            self.assertTrue(button.winfo_ismapped())
            self.assertEqual((button.winfo_width(), button.winfo_height()), (30, 24))
            self.assertGreaterEqual(button.winfo_rootx(), previous)
            previous = button.winfo_rootx() + button.winfo_width()
            self.assertLessEqual(previous, right)
            self.assertLessEqual(app.font_button.measure(button.cget("text")), BUTTON_WIDTH)

    def test_toolbar_actions_available_while_locked(self):
        app = self.app
        app.lock_button.invoke()
        self.assertTrue(app.locked)
        self.assertEqual(app.lock_button.cget("text"), app.icons["unlock"])
        app.refresh.reset_mock()
        app.request_refresh()
        app.refresh.assert_not_called()
        app.refresh_button.invoke()
        app.refresh.assert_called_once()
        app.pin_button.invoke()
        self.assertTrue(app.settings["always_on_top"])
        with patch.object(app.settings_dialog, "open") as opened:
            app.settings_button.invoke()
            opened.assert_called_once()
        app.lock_button.invoke()
        self.assertFalse(app.locked)


if __name__ == "__main__":
    unittest.main()
