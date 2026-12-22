from __future__ import annotations

import math
import threading
import time
import tkinter as tk
from datetime import date, datetime
from tkinter import font

from ..config import blend_hex, hex_to_rgb, is_no_color, load_settings, normalize_settings, save_settings
from ..models import TRANSPARENT_COLOR, Quote, build_quote_defs
from ..sina_api import (
    beijing_now,
    china_trading_progress,
    fetch_sina_quotes,
    fetch_sina_trends,
    quote_trend_type,
    sge_session,
)
from ..win32_window import (
    apply_tool_window_style,
    clamp_window_position,
    geometry_offset,
    keep_window_behind,
)
from .settings_dialog import SettingsDialog


TREND_REFRESH_SECONDS = 300
TREND_RETRY_BACKOFF_SECONDS = 60
BUTTON_WIDTH = 30
BUTTON_HEIGHT = 24
ICON_SIZE_PX = 11
RESIZE_SIZE = 22


class TickerApp:
    def __init__(self) -> None:
        self.settings = load_settings()
        self.quote_defs = build_quote_defs(self.settings["sina_codes"])
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("桌面实时行情")
        initial_x, initial_y = clamp_window_position(
            self.settings["window_x"],
            self.settings["window_y"],
            self.settings["width"],
            self.settings["height"],
        )
        self.root.geometry(
            f"{self.settings['width']}x{self.settings['height']}"
            f"{geometry_offset(initial_x, initial_y)}"
        )
        self.root.minsize(220, 90)
        self.root.configure(bg=TRANSPARENT_COLOR)
        self.root.attributes("-topmost", self.settings["always_on_top"])
        self.root.attributes("-alpha", 1.0)
        try:
            self.root.attributes("-transparentcolor", TRANSPARENT_COLOR)
        except tk.TclError:
            pass
        self.root.overrideredirect(True)

        self.bg_root = tk.Toplevel(self.root)
        self.bg_root.withdraw()
        self.bg_root.overrideredirect(True)
        self.bg_root.configure(bg=self.settings["background"] or TRANSPARENT_COLOR)
        self.bg_root.attributes("-topmost", self.settings["always_on_top"])
        self.bg_root.attributes("-alpha", self.settings["background_opacity"])
        self.bg_toolbar = tk.Frame(self.bg_root, bg="#000000")
        self.bg_corner = tk.Frame(self.bg_root, cursor="size_nw_se")
        self.bg_corner.place(relx=1, rely=1, anchor="se", width=RESIZE_SIZE, height=RESIZE_SIZE)
        self.bg_root.bind("<ButtonPress-1>", self.start_background_pointer)
        self.bg_root.bind("<B1-Motion>", self.drag_background_pointer)
        self.bg_root.bind("<ButtonRelease-1>", self.finish_background_pointer)
        self.bg_root.bind("<Double-Button-1>", self.double_click_background)
        self.bg_root.bind("<Button-3>", lambda _event: self.request_close())

        self.root.bind("<Map>", self.request_layer_sync)
        self.root.bind("<Visibility>", self.request_layer_sync)
        self.bg_root.bind("<Map>", self.request_layer_sync)
        self.bg_root.bind("<Visibility>", self.request_layer_sync)

        self.drag_start = (0, 0)
        self.drag_mode = "move"
        self.drag_origin_pos = (initial_x, initial_y)
        self.resize_start = (0, 0, 0, 0)
        self.rows: dict[str, dict[str, tk.Widget]] = {}
        self.bg_widgets: list[tk.Widget] = []
        self.text_widgets: list[tk.Widget] = []
        self.muted_widgets: list[tk.Widget] = []
        self.button_widgets: list[tk.Button] = []
        self.latest_quotes: list[tuple[str, Quote]] = []
        self.sina_trends: dict[str, tuple[list[float], float]] = {}
        self.trend_due: dict[str, float] = {}
        self.trend_days: dict[str, date] = {}
        self.local_trends: dict[str, list[float]] = {}
        self.local_trend_starts: dict[str, datetime] = {}
        self.last_observations: dict[str, datetime] = {}
        self.quote_revision = 0
        self.refreshing = False
        self.refresh_pending = False
        self.refresh_job: str | None = None
        self.settings_dialog = SettingsDialog(self)
        self.locked = False
        self.closing = False
        self.position_restored = False
        self.starting = True
        self.layer_sync_job: str | None = None

        self.font_title = font.Font(family="Microsoft YaHei UI", size=self.settings["font_size"], weight="bold")
        self.font_small = font.Font(
            family="Microsoft YaHei UI",
            size=max(6, self.settings["font_size"] - 1),
            weight="bold",
        )
        self.font_status = font.Font(family="Microsoft YaHei UI", size=-12, weight="bold")
        if "Segoe MDL2 Assets" in font.families(self.root):
            self.icons = dict(refresh="\ue72c", pin="\ue718", settings="\ue713",
                              lock="\ue72e", unlock="\ue785", close="\ue711")
            self.font_button = font.Font(family="Segoe MDL2 Assets", size=-ICON_SIZE_PX)
        else:
            self.icons = dict(refresh="↻", pin="⌖", settings="⚙", lock="🔒", unlock="🔓", close="×")
            self.font_button = font.Font(family="Segoe UI Symbol", size=-ICON_SIZE_PX, weight="bold")
        self.font_price = font.Font(family="Segoe UI", size=self.settings["price_font_size"], weight="bold")

        self.build_ui()
        self.apply_settings()
        self.starting = False
        self.root.update_idletasks()
        apply_tool_window_style(self.root)
        apply_tool_window_style(self.bg_root)
        self.root.deiconify()
        self.sync_background_window()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.bg_root.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh()

    def _bind_widget_interactions(self, widget: tk.Widget, include_double_click: bool = True) -> None:
        widget.bind("<ButtonPress-1>", self.start_drag)
        widget.bind("<B1-Motion>", self.drag)
        widget.bind("<ButtonRelease-1>", self.finish_drag)
        widget.bind("<Button-3>", lambda _event: self.request_close())
        if include_double_click:
            widget.bind("<Double-Button-1>", lambda _event: self.request_refresh())

    def build_ui(self) -> None:
        background = self.display_background()
        self.shell = tk.Frame(self.root, bg=background, highlightthickness=0)
        self.bg_widgets.append(self.shell)
        self.shell.pack(fill="both", expand=True, padx=2, pady=2)
        self._bind_widget_interactions(self.shell)

        top = tk.Frame(self.shell, bg=background, height=28)
        self.bg_widgets.append(top)
        top.pack(fill="x")
        top.pack_propagate(False)
        self._bind_widget_interactions(top, include_double_click=False)

        # Reserve the right side before packing the expanding status label.
        toolbar = tk.Frame(top, bg=background, width=5 * (BUTTON_WIDTH + 2), height=BUTTON_HEIGHT)
        self.toolbar = toolbar
        toolbar.pack(side="right")
        toolbar.bind("<Configure>", self.request_layer_sync)
        self.refresh_button = self.action_button(toolbar, "refresh", self.refresh)
        self.pin_button = self.action_button(toolbar, "pin", self.toggle_top)
        self.settings_button = self.action_button(toolbar, "settings", self.open_settings)
        self.lock_button = self.action_button(toolbar, "lock", self.toggle_lock)
        self.close_button = self.action_button(toolbar, "close", self.close)

        self.status_label = tk.Label(
            top,
            text="行情",
            bg=background,
            fg=self.text_color("text"),
            font=self.font_status,
            anchor="w",
        )
        self.text_widgets.append(self.status_label)
        self.status_label.pack(side="left", fill="x", expand=True, padx=(5, 0))
        self._bind_widget_interactions(self.status_label, include_double_click=False)

        self.content = tk.Frame(self.shell, bg=background)
        self.bg_widgets.append(self.content)
        self.content.pack(fill="both", expand=True, padx=6, pady=(0, 2))
        self._bind_widget_interactions(self.content)

        self.empty_label = tk.Label(
            self.content,
            text="暂无行情，请在设置中添加",
            bg=background,
            fg=self.text_color("muted"),
            font=self.font_title,
        )
        self.muted_widgets.append(self.empty_label)
        self._bind_widget_interactions(self.empty_label)

        self.sync_quote_rows()
        self.apply_quote_visibility()

        # Reserve the footer before the rows consume the remaining height.
        footer = tk.Frame(self.shell, bg=background, height=18)
        self.bg_widgets.append(footer)
        footer.pack(side="bottom", before=self.content, fill="x", padx=(7, RESIZE_SIZE))
        footer.pack_propagate(False)
        self._bind_widget_interactions(footer)

        self.updated_label = tk.Label(
            footer,
            text="--",
            bg=background,
            fg=self.text_color("muted"),
            font=self.font_small,
            borderwidth=0,
            pady=0,
        )
        self.muted_widgets.append(self.updated_label)
        self.updated_label.pack(side="left")
        self._bind_widget_interactions(self.updated_label)

        self.resize_handle = tk.Label(
            self.root,
            text="◢",
            bg=background,
            font=self.font_status,
            anchor="se",
            padx=3,
            pady=2,
            borderwidth=0,
            cursor="size_nw_se",
        )
        self.resize_handle.place(relx=1, rely=1, anchor="se", width=RESIZE_SIZE, height=RESIZE_SIZE)
        self.resize_handle.bind("<ButtonPress-1>", self.start_resize)
        self.resize_handle.bind("<B1-Motion>", self.resize)
        self.resize_handle.bind("<ButtonRelease-1>", self.finish_resize)
        self.resize_handle.bind("<Button-3>", lambda _event: self.request_close())

        self.latency_label = tk.Label(
            footer,
            text="右键退出",
            bg=background,
            fg=self.text_color("muted"),
            font=self.font_small,
            borderwidth=0,
            pady=0,
        )
        self.muted_widgets.append(self.latency_label)
        self.latency_label.pack(side="right")
        self._bind_widget_interactions(self.latency_label)

    def action_button(self, parent, icon, command) -> tk.Button:
        button = tk.Button(
            parent,
            text=self.icons[icon],
            command=command,
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            font=self.font_button,
            cursor="hand2",
            padx=0,
            pady=0,
        )
        button.place(x=len(self.button_widgets) * (BUTTON_WIDTH + 2), y=0,
                     width=BUTTON_WIDTH, height=BUTTON_HEIGHT)
        self.button_widgets.append(button)
        return button

    def style_toolbar(self) -> None:
        r, g, b = hex_to_rgb(self.settings["background"] or "#202328")
        light = 299 * r + 587 * g + 114 * b > 145000
        ink, accent = ("#233043", "#095e9a") if light else ("#d8dee6", "#81c9ff")
        close_hover = "#a92b36" if light else "#ff9292"
        background = self.display_background()
        self.lock_button.config(text=self.icons["unlock" if self.locked else "lock"])
        cursor = "arrow" if self.locked else "size_nw_se"
        self.bg_corner.config(cursor=cursor)
        self.resize_handle.config(cursor=cursor, fg=ink if not self.locked else background)
        for button in self.button_widgets:
            active = (button is self.pin_button and self.settings["always_on_top"]) or (
                button is self.lock_button and self.locked
            )
            button.config(
                fg=accent if active else ink,
                bg=background,
                activebackground=background,
                activeforeground=close_hover if button is self.close_button else accent,
            )

    def create_row(self, parent, name: str, symbol: str) -> dict[str, tk.Widget]:
        background = self.display_background()
        row = tk.Frame(parent, bg=background)
        self.bg_widgets.append(row)
        row.pack(fill="x", expand=True, pady=0)
        self._bind_widget_interactions(row)

        left = tk.Frame(row, bg=background)
        self.bg_widgets.append(left)
        left.pack(side="left", fill="x", expand=True, padx=2)
        self._bind_widget_interactions(left)

        name_label = tk.Label(
            left,
            text=name,
            borderwidth=0,
            pady=0,
            bg=background,
            fg=self.text_color("text"),
            font=self.font_title,
        )
        self.text_widgets.append(name_label)
        name_label.pack(anchor="w")
        self._bind_widget_interactions(name_label)

        right = tk.Frame(row, bg=background)
        self.bg_widgets.append(right)
        right.pack(side="right", padx=2)
        self._bind_widget_interactions(right)

        price_label = tk.Label(
            right,
            text="--",
            borderwidth=0,
            pady=0,
            bg=background,
            fg=self.text_color("price"),
            font=self.font_price,
            width=10,
            anchor="e",
        )
        price_label.pack(side="left")
        self._bind_widget_interactions(price_label)

        change_label = tk.Label(
            right,
            text="--",
            borderwidth=0,
            pady=0,
            bg=background,
            fg=self.text_color("muted"),
            font=self.font_small,
            width=9,
            anchor="e",
        )
        self.muted_widgets.append(change_label)
        change_label.pack(side="left", padx=(4, 0))
        self._bind_widget_interactions(change_label)

        trend_canvas = tk.Canvas(
            row,
            bg=background,
            width=50,
            height=15,
            highlightthickness=0,
            borderwidth=0,
        )
        self.bg_widgets.append(trend_canvas)
        trend_canvas.pack(side="right", padx=(2, 2), pady=1)
        self._bind_widget_interactions(trend_canvas)

        return {
            "row": row,
            "left": left,
            "right": right,
            "name": name_label,
            "trend": trend_canvas,
            "price": price_label,
            "change": change_label,
        }

    def ordered_visible_quote_keys(self) -> list[str]:
        visible = set(self.settings["quote_visible"])
        return [key for key in self.settings["quote_order"] if key in visible and key in self.quote_defs]

    def apply_quote_visibility(self) -> None:
        for row in self.rows.values():
            row["row"].pack_forget()
        visible_keys = self.ordered_visible_quote_keys()
        self.empty_label.pack_forget()
        if not visible_keys:
            self.empty_label.pack(anchor="w", padx=4, pady=(10, 6))
            return
        for key in visible_keys:
            if key in self.rows:
                self.rows[key]["row"].pack(fill="x", expand=True, pady=0)

    def sync_quote_rows(self) -> None:
        removed_presets = set(self.settings["removed_preset_keys"])
        active_keys = {key for key in self.quote_defs if key not in removed_presets}

        # Destroy and clean up widgets and cached trends for removed quotes.
        stale_keys = [key for key in self.rows if key not in active_keys]
        if stale_keys:
            self.quote_revision += 1
            self.latest_quotes = [(key, quote) for key, quote in self.latest_quotes if key in active_keys]
        for key in stale_keys:
            row_widgets = self.rows.pop(key)
            widget_set = set(row_widgets.values())
            self.bg_widgets = [w for w in self.bg_widgets if w not in widget_set]
            self.text_widgets = [w for w in self.text_widgets if w not in widget_set]
            self.muted_widgets = [w for w in self.muted_widgets if w not in widget_set]
            try:
                if row_widgets["row"].winfo_exists():
                    row_widgets["row"].destroy()
            except tk.TclError:
                pass
            self.sina_trends.pop(key, None)
            self.trend_due.pop(key, None)
            self.trend_days.pop(key, None)
            self.local_trends.pop(key, None)
            self.local_trend_starts.pop(key, None)
            self.last_observations.pop(key, None)

        for key in active_keys:
            definition = self.quote_defs[key]
            if key not in self.rows:
                self.rows[key] = self.create_row(self.content, definition["name"], definition["symbol"])
            else:
                self.rows[key]["name"].config(text=definition["name"])

    def apply_settings(self) -> None:
        self.settings = normalize_settings(self.settings)
        self.quote_defs = build_quote_defs(self.settings["sina_codes"])
        width = self.settings["width"]
        height = self.settings["height"]
        if self.position_restored:
            window_x = self.root.winfo_x()
            window_y = self.root.winfo_y()
        else:
            window_x = self.settings["window_x"]
            window_y = self.settings["window_y"]
            self.position_restored = True
        window_x, window_y = clamp_window_position(window_x, window_y, width, height)
        self.root.geometry(f"{width}x{height}{geometry_offset(window_x, window_y)}")
        background = self.display_background()
        self.root.configure(bg=background)
        self.root.attributes("-alpha", 1.0)
        try:
            self.root.attributes("-transparentcolor", TRANSPARENT_COLOR)
        except tk.TclError:
            pass
        self.root.attributes("-topmost", self.settings["always_on_top"])
        self.sync_background_window()
        self.shell.config(
            highlightbackground=self.ui_color("border"),
            highlightthickness=0,
        )

        self.font_title.config(size=self.settings["font_size"])
        self.font_small.config(size=max(6, self.settings["font_size"] - 1))
        self.font_price.config(size=self.settings["price_font_size"])
        self.sync_quote_rows()
        self.apply_quote_visibility()

        for widget in self.bg_widgets:
            widget.config(bg=background)
        for widget in self.text_widgets:
            widget.config(bg=background, fg=self.text_color("text"))
        for widget in self.muted_widgets:
            widget.config(bg=background, fg=self.text_color("muted"))
        self.style_toolbar()

        if self.latest_quotes:
            for key, quote in self.latest_quotes:
                if key in self.rows:
                    self.update_row(key, quote)
        else:
            for row in self.rows.values():
                row["price"].config(bg=background, fg=self.text_color("price"))

    def is_background_transparent(self) -> bool:
        return self.settings["background_opacity"] <= 0.0 or is_no_color(self.settings["background"])

    def display_background(self) -> str:
        return TRANSPARENT_COLOR

    def position_background(self) -> None:
        self.root.update_idletasks()
        self.bg_root.geometry(
            f"{self.root.winfo_width()}x{self.root.winfo_height()}"
            f"{geometry_offset(self.root.winfo_rootx(), self.root.winfo_rooty())}"
        )
        if self.is_background_transparent():
            self.bg_toolbar.place(
                x=self.toolbar.winfo_rootx() - self.root.winfo_rootx(),
                y=self.toolbar.winfo_rooty() - self.root.winfo_rooty(),
                width=self.toolbar.winfo_width(), height=self.toolbar.winfo_height(),
            )
        # Commit the move before deiconify/SetWindowPos can restore the old coordinates.
        self.bg_root.update_idletasks()

    def sync_background_window(self) -> None:
        if self.starting or self.closing:
            try:
                if self.bg_root.winfo_exists():
                    self.bg_root.withdraw()
            except tk.TclError:
                pass
            return
        self.root.update_idletasks()
        apply_tool_window_style(self.root)
        apply_tool_window_style(self.bg_root)
        # With no backdrop, only the toolbar and resize corner should catch clicks.
        hidden = self.is_background_transparent()
        background = self.settings["background"]
        if not hidden:
            self.bg_toolbar.place_forget()
        self.bg_root.configure(bg=TRANSPARENT_COLOR if hidden else background)
        self.bg_corner.configure(bg="#000000" if hidden else background)
        self.bg_root.attributes("-transparentcolor", TRANSPARENT_COLOR if hidden else "")
        self.position_background()
        opacity = 1 / 255 if hidden else self.settings["background_opacity"]
        self.bg_root.attributes("-alpha", opacity)
        self.bg_root.attributes("-topmost", self.settings["always_on_top"])
        self.bg_root.deiconify()
        keep_window_behind(self.bg_root, self.root)

    def request_layer_sync(self, _event=None) -> None:
        if self.starting or self.closing or self.layer_sync_job is not None:
            return
        self.layer_sync_job = self.root.after_idle(self.restore_window_layers)

    def restore_window_layers(self) -> None:
        self.layer_sync_job = None
        if self.closing:
            return
        try:
            if self.root.state() != "normal":
                return
            apply_tool_window_style(self.root)
            self.sync_background_window()
        except tk.TclError:
            pass

    def text_color(self, key: str) -> str:
        value = self.settings[key]
        if is_no_color(value):
            return self.display_background()
        background = self.settings["background"]
        if is_no_color(background):
            return value
        return blend_hex(value, background, self.settings["text_opacity"])

    def ui_color(self, key: str) -> str:
        value = self.settings[key]
        return self.display_background() if is_no_color(value) else value

    def open_settings(self) -> None:
        self.settings_dialog.open()

    def reschedule_refresh(self) -> None:
        if self.closing or self.refreshing:
            return
        if self.refresh_job is not None:
            try:
                self.root.after_cancel(self.refresh_job)
            except tk.TclError:
                pass
        delay = self.settings["refresh_seconds"]
        now = time.monotonic()
        for key in self.ordered_visible_quote_keys():
            if key in self.trend_due:
                delay = min(delay, max(0.1, self.trend_due[key] - now))
        self.refresh_job = self.root.after(math.ceil(delay * 1000), self.refresh)

    def request_refresh(self) -> None:
        if not self.locked:
            self.refresh()

    def request_close(self) -> None:
        if not self.locked:
            self.close()

    def _schedule_ui(self, callback) -> None:
        if self.closing:
            return
        try:
            self.root.after(0, callback)
        except (tk.TclError, RuntimeError):
            pass

    def refresh(self) -> None:
        if self.closing:
            return
        if self.refreshing:
            self.refresh_pending = True
            return
        if self.refresh_job is not None:
            try:
                self.root.after_cancel(self.refresh_job)
            except tk.TclError:
                pass
            self.refresh_job = None

        self.refreshing = True
        self.refresh_pending = False
        self.status_label.config(text="刷新")

        visible = self.ordered_visible_quote_keys()
        removed = set(self.settings["removed_preset_keys"])
        definitions = {k: v.copy() for k, v in self.quote_defs.items() if k not in removed}
        threading.Thread(
            target=self.fetch_in_background,
            args=(list(self.settings["sina_codes"]), removed, visible, definitions,
                  self.trend_days.copy(), self.trend_due.copy(), self.quote_revision),
            daemon=True,
        ).start()

    def fetch_in_background(
        self,
        sina_codes: list[str],
        removed: set[str],
        visible: list[str],
        definitions: dict[str, dict[str, str]],
        previous_days: dict[str, date],
        deadlines: dict[str, float],
        revision: int,
    ) -> None:
        start = time.monotonic()
        quotes: dict[str, Quote] = {}
        fresh: dict[str, tuple[list[float], float]] = {}
        attempted: list[str] = []
        days: dict[str, date] = {}
        try:
            if visible:
                quotes = fetch_sina_quotes(sina_codes, removed_preset_keys=removed)
                # Fetch prices first: the exchange date, not the computer clock,
                # determines whether cached and incoming K-lines are usable.
                for key in visible:
                    quote = quotes.get(key)
                    if quote is None or quote.price is None or not quote_trend_type(quote.symbol):
                        continue
                    day = quote.observed_at.date() if quote.observed_at else beijing_now().date()
                    days[key] = day
                    if day != previous_days.get(key) or start >= deadlines.get(key, 0):
                        attempted.append(key)
                if attempted:
                    observations = {
                        key: stamp for key in attempted if (stamp := quotes[key].observed_at) is not None
                    }
                    fresh = fetch_sina_trends(attempted, definitions, observations)
        except Exception as exc:
            # A trend service failure must not discard already fetched prices.
            if not quotes:
                quotes = {
                    key: Quote(item["name"], item["symbol"], error=str(exc))
                    for key, item in definitions.items()
                }
        finally:
            elapsed_ms = int((time.monotonic() - start) * 1000)
            self._schedule_ui(
                lambda: self.apply_quotes(quotes, fresh, attempted, days, revision, elapsed_ms)
            )

    def apply_quotes(
        self,
        quotes: dict[str, Quote],
        fresh: dict[str, tuple[list[float], float]],
        attempted: list[str],
        days: dict[str, date],
        revision: int,
        elapsed_ms: int,
    ) -> None:
        if self.closing:
            return
        try:
            if revision != self.quote_revision:
                # Even a removed and re-added symbol must not inherit an old request.
                self.refresh_pending = True
                return
            now = time.monotonic()
            for key, day in days.items():
                if self.trend_days.get(key) != day:
                    self.sina_trends.pop(key, None)
                    self.trend_days[key] = day
            for key in attempted:
                if key in fresh:
                    self.sina_trends[key] = fresh[key]
                    self.trend_due[key] = now + TREND_REFRESH_SECONDS
                else:
                    self.trend_due[key] = now + TREND_RETRY_BACKOFF_SECONDS

            self.latest_quotes = list(quotes.items())
            visible = set(self.ordered_visible_quote_keys())
            for key in visible:
                if key not in quotes or quotes[key].price is None:
                    self.trend_due[key] = now + TREND_RETRY_BACKOFF_SECONDS
                elif key not in days:
                    self.trend_due.pop(key, None)
            ok_count = 0
            for key, quote in self.latest_quotes:
                if quote.price is not None:
                    self.attach_trend(key, quote)
                elif key in self.sina_trends:
                    values, quote.trend_progress = self.sina_trends[key]
                    quote.trend = list(values)
                self.update_row(key, quote)
                if key in visible and quote.error is None:
                    ok_count += 1

            status = "行情" if ok_count == len(visible) else f"{ok_count}/{len(visible)}"
            self.status_label.config(text=status if visible else "暂无行情")
            self.updated_label.config(text=datetime.now().strftime("%H:%M:%S"))
            self.latency_label.config(text=f"{elapsed_ms}ms")
        finally:
            self.refreshing = False
            if self.refresh_pending:
                self.refresh_pending = False
                self.refresh()
            else:
                self.reschedule_refresh()

    def attach_trend(self, key: str, quote: Quote) -> None:
        if quote.price is None:
            return
        moment = quote.observed_at or beijing_now()
        symbol = quote.symbol.lower()
        if symbol.startswith("sge_"):
            start, progress = sge_session(moment)
            if self.local_trend_starts.get(key) != start:
                self.local_trends.pop(key, None)
                self.local_trend_starts[key] = start
        else:
            start = self.local_trend_starts.get(key)
            if start is None or start.date() != moment.date():
                self.local_trends.pop(key, None)
                self.local_trend_starts[key] = start = moment
            if symbol.startswith(("sh", "sz", "bj")):
                progress = china_trading_progress(moment)
            elif symbol.startswith("fx_"):
                progress = (moment.hour * 60 + moment.minute) / 1440
            else:
                progress = (moment - start).total_seconds() / (23 * 60 * 60)

        local = self.local_trends.setdefault(key, [])
        if self.last_observations.get(key) != moment or not local or local[-1] != quote.price:
            local.append(quote.price)
            self.last_observations[key] = moment
            del local[:-2000]
        if key in self.sina_trends and self.trend_days.get(key) == moment.date():
            values, quote.trend_progress = self.sina_trends[key]
            quote.trend = list(values)
            if quote.trend[-1] != quote.price:
                quote.trend.append(quote.price)
        else:
            quote.trend = list(local)
            quote.trend_progress = min(1.0, max(0.04, progress))

    def _quote_decimals(self, quote: Quote) -> int:
        if quote.symbol.lower().startswith("fx_"):
            return self.settings.get("fx_decimals", quote.decimals)
        return self.settings.get("price_decimals", quote.decimals)

    def update_row(self, key: str, quote: Quote) -> None:
        if key not in self.rows:
            return
        row = self.rows[key]
        background = self.display_background()
        row["name"].config(text=quote.name)
        row["price"].config(bg=background)
        row["change"].config(bg=background)
        self.draw_trend(row["trend"], quote.trend, quote.trend_progress, quote.direction)
        if quote.error:
            row["price"].config(text="--", fg=self.text_color("muted"))
            row["change"].config(text="失败", fg=self.text_color("muted"))
            return

        color = {
            "up": self.text_color("up"),
            "down": self.text_color("down"),
            "flat": self.text_color("flat"),
        }[quote.direction]
        decimals = self._quote_decimals(quote)
        row["price"].config(text=f"{quote.price:,.{decimals}f}", fg=color)

        parts = []
        if quote.percent is not None:
            parts.append(f"{quote.percent:+.2f}%")
        elif quote.change is not None:
            parts.append(f"{quote.change:+,.2f}")
        row["change"].config(text=" / ".join(parts) if parts else "--", fg=color)

    def draw_trend(
        self,
        canvas: tk.Canvas,
        values: list[float],
        progress: float = 1.0,
        direction: str | None = None,
    ) -> None:
        canvas.delete("all")
        values = [value for value in values if math.isfinite(value)]
        if not values:
            return
        width = int(canvas.cget("width"))
        height = int(canvas.cget("height"))
        draw_width = max(2, round((width - 2) * max(0.0, min(1.0, progress))))
        if len(values) > draw_width:
            values = [
                values[round(index * (len(values) - 1) / (draw_width - 1))]
                for index in range(draw_width)
            ]
        color_key = direction if direction in {"up", "down", "flat"} else "flat"
        if direction not in {"up", "down", "flat"}:
            if values[-1] > values[0]:
                color_key = "up"
            elif values[-1] < values[0]:
                color_key = "down"
        color = self.trend_color(color_key)
        if len(values) == 1:
            canvas.create_line(1, height // 2, draw_width, height // 2, fill=color, width=1)
            return
        low = min(values)
        high = max(values)
        span = high - low
        points = []
        for index, value in enumerate(values):
            x = 1 + index * (draw_width - 1) / (len(values) - 1)
            y = height / 2 if span == 0 else 1 + (high - value) * (height - 2) / span
            points.extend((x, y))
        canvas.create_line(*points, fill=color, width=1, smooth=True)

    def trend_color(self, color_key: str) -> str:
        color = self.settings[color_key]
        if is_no_color(color):
            return self.display_background()
        background = self.settings["background"]
        if is_no_color(background):
            return color
        return blend_hex(color, background, self.settings["trend_opacity"])

    def persist_settings(self) -> bool:
        try:
            save_settings(self.settings)
        except (OSError, ValueError):
            if not self.closing:
                self.latency_label.config(text="设置未保存")
            return False
        return True

    def toggle_top(self) -> None:
        current = bool(self.root.attributes("-topmost"))
        next_value = not current
        self.root.attributes("-topmost", next_value)
        self.bg_root.attributes("-topmost", next_value)
        self.settings["always_on_top"] = next_value
        self.persist_settings()
        self.style_toolbar()
        self.sync_background_window()

    def toggle_lock(self) -> None:
        self.locked = not self.locked
        self.style_toolbar()

    def invoke_action_button_at(self, x_root: int, y_root: int) -> bool:
        for button in self.button_widgets:
            if str(button.cget("state")) == "disabled" or not button.winfo_ismapped():
                continue
            left = button.winfo_rootx()
            top = button.winfo_rooty()
            if left <= x_root < left + button.winfo_width() and top <= y_root < top + button.winfo_height():
                button.invoke()
                return True
        return False

    def start_drag(self, event) -> None:
        if self.locked:
            return
        self.drag_mode = "move"
        cur_x, cur_y = self.root.winfo_x(), self.root.winfo_y()
        self.drag_origin_pos = (cur_x, cur_y)
        self.drag_start = (event.x_root - cur_x, event.y_root - cur_y)

    def drag(self, event) -> None:
        if self.locked:
            return
        x = event.x_root - self.drag_start[0]
        y = event.y_root - self.drag_start[1]
        self.root.geometry(geometry_offset(x, y))
        self.position_background()
        keep_window_behind(self.bg_root, self.root)

    def finish_drag(self, _event=None) -> None:
        if self.locked or self.drag_mode != "move":
            return
        cur_x, cur_y = self.root.winfo_x(), self.root.winfo_y()
        if (cur_x, cur_y) != self.drag_origin_pos:
            self.settings["window_x"] = cur_x
            self.settings["window_y"] = cur_y
            self.persist_settings()

    def start_resize(self, event) -> None:
        if self.locked:
            return
        self.drag_mode = "resize"
        self.resize_start = (
            event.x_root,
            event.y_root,
            self.root.winfo_width(),
            self.root.winfo_height(),
        )

    def in_resize_corner(self, event) -> bool:
        # Depending on transparency, Windows can report the frame or its parent.
        dx = self.root.winfo_rootx() + self.root.winfo_width() - event.x_root
        dy = self.root.winfo_rooty() + self.root.winfo_height() - event.y_root
        return 0 < dx <= RESIZE_SIZE and 0 < dy <= RESIZE_SIZE

    def start_background_pointer(self, event) -> None:
        keep_window_behind(self.bg_root, self.root)
        self.drag_mode = "button"
        if self.invoke_action_button_at(event.x_root, event.y_root):
            return
        if self.in_resize_corner(event):
            self.start_resize(event)
        elif not self.is_background_transparent():
            self.start_drag(event)

    def double_click_background(self, event) -> None:
        if self.in_resize_corner(event):
            self.start_resize(event)
            return
        self.drag_mode = "button"
        if not self.invoke_action_button_at(event.x_root, event.y_root):
            self.request_refresh()

    def drag_background_pointer(self, event) -> None:
        if self.locked or self.drag_mode == "button":
            return
        if self.drag_mode == "resize":
            self.resize(event)
        else:
            self.drag(event)

    def finish_background_pointer(self, event) -> None:
        if self.locked or self.drag_mode == "button":
            return
        if self.drag_mode == "resize":
            self.finish_resize(event)
        else:
            self.finish_drag(event)

    def resize(self, event) -> None:
        if self.locked or self.drag_mode != "resize":
            return
        start_x, start_y, start_width, start_height = self.resize_start
        width = max(220, min(800, start_width + event.x_root - start_x))
        height = max(90, min(1000, start_height + event.y_root - start_y))
        self.root.geometry(f"{width}x{height}")
        self.position_background()
        keep_window_behind(self.bg_root, self.root)

    def finish_resize(self, _event) -> None:
        if self.locked or self.drag_mode != "resize":
            return
        self.drag_mode = "idle"
        self.settings["width"] = self.root.winfo_width()
        self.settings["height"] = self.root.winfo_height()
        self.persist_settings()
        self.sync_background_window()

    def close(self) -> None:
        if self.closing:
            return
        self.closing = True
        try:
            if self.root.winfo_exists():
                self.settings["window_x"] = self.root.winfo_x()
                self.settings["window_y"] = self.root.winfo_y()
                self.persist_settings()
        except tk.TclError:
            pass
        if self.refresh_job is not None:
            try:
                self.root.after_cancel(self.refresh_job)
            except tk.TclError:
                pass
            self.refresh_job = None
        if self.layer_sync_job is not None:
            try:
                self.root.after_cancel(self.layer_sync_job)
            except tk.TclError:
                pass
            self.layer_sync_job = None
        self.settings_dialog.close_if_open()
        for window in (self.bg_root, self.root):
            try:
                if window is not None and window.winfo_exists():
                    window.destroy()
            except tk.TclError:
                pass

    def run(self) -> None:
        try:
            self.root.mainloop()
        finally:
            self.closing = True
            try:
                if self.bg_root.winfo_exists():
                    self.bg_root.destroy()
            except tk.TclError:
                pass
