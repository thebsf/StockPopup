from __future__ import annotations

import unittest

from ticker.win32_window import clamp_window_position, geometry_offset


class Win32WindowTests(unittest.TestCase):
    def test_geometry_offset_preserves_negative_coordinates(self) -> None:
        self.assertEqual(geometry_offset(-500, 120), "+-500+120")
        self.assertEqual(geometry_offset(80, -40), "+80+-40")

    def test_preserves_visible_window_on_left_secondary_monitor(self) -> None:
        monitors = [
            (-1920, 0, 0, 1080),
            (0, 0, 2560, 1440),
        ]
        self.assertEqual(clamp_window_position(-1000, 200, 300, 260, monitors=monitors), (-1000, 200))

    def test_clamps_window_out_of_l_shaped_dead_zone(self) -> None:
        # Left monitor is 1920x1080, right monitor is 2560x1440.
        # Region (-1920..0, 1080..1440) is inside the virtual bounding box but has NO monitor!
        monitors = [
            (-1920, 0, 0, 1080),
            (0, 0, 2560, 1440),
        ]
        x, y = clamp_window_position(-800, 1150, 300, 260, monitors=monitors)
        # Should snap back inside the left monitor (y <= 1080 - 260 = 820).
        self.assertGreaterEqual(x, -1920)
        self.assertLessEqual(x + 300, 0)
        self.assertGreaterEqual(y, 0)
        self.assertLessEqual(y + 260, 1080)

    def test_recovers_window_after_secondary_monitor_disconnected(self) -> None:
        primary_only = [(0, 0, 1920, 1040)]
        x, y = clamp_window_position(-1200, 100, 282, 260, monitors=primary_only)
        self.assertEqual((x, y), (0, 100))


if __name__ == "__main__":
    unittest.main()
