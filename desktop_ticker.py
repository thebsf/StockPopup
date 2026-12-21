from __future__ import annotations

from ticker.ui.main_window import TickerApp
from ticker.win32_window import (
    acquire_single_instance,
    enable_per_monitor_dpi_awareness,
    release_single_instance,
)


def main() -> None:
    enable_per_monitor_dpi_awareness()
    if not acquire_single_instance():
        return
    try:
        TickerApp().run()
    finally:
        release_single_instance()


if __name__ == "__main__":
    main()
