from __future__ import annotations

import re
import threading
import tkinter as tk
from tkinter import colorchooser, ttk
from typing import TYPE_CHECKING

from .. import __version__
from ..config import DEFAULT_SETTINGS, clamp_float, is_no_color, normalize_settings
from ..models import (
    CUSTOM_KEY_PREFIX,
    build_quote_defs,
    custom_quote_key,
    custom_symbol_from_key,
)
from ..sina_api import normalize_sina_codes, resolve_sina_codes

if TYPE_CHECKING:
    from .main_window import TickerApp


class SettingsDialog:
    def __init__(self, app: TickerApp) -> None:
        self.app = app
        self.window: tk.Toplevel | None = None
        self._resolving = False

    def open(self) -> None:
        if self.window and self.window.winfo_exists():
            self.window.lift()
            self.window.focus_force()
            return

        window = tk.Toplevel(self.app.root)
        self.window = window
        self._resolving = False
        window.title(f"设置 · 桌面实时行情 V{__version__}")
        window.geometry("460x680")
        window.resizable(False, False)
        window.configure(bg="#eef2f7")
        window.attributes("-topmost", bool(self.app.root.attributes("-topmost")))
        window.bind("<Button-3>", lambda _event: window.focus_force())

        settings = self.app.settings
        quote_defs = build_quote_defs(settings["sina_codes"])

        values = {
            "background_opacity": tk.IntVar(value=int(settings["background_opacity"] * 100)),
            "trend_opacity": tk.IntVar(value=int(settings["trend_opacity"] * 100)),
            "text_opacity": tk.IntVar(value=int(settings["text_opacity"] * 100)),
            "font_size": tk.StringVar(value=str(settings["font_size"])),
            "price_font_size": tk.StringVar(value=str(settings["price_font_size"])),
            "price_decimals": tk.StringVar(value=str(settings["price_decimals"])),
            "fx_decimals": tk.StringVar(value=str(settings["fx_decimals"])),
            "refresh_seconds": tk.StringVar(value=str(settings["refresh_seconds"])),
            "sina_codes": tk.StringVar(value=""),
            "always_on_top": tk.BooleanVar(value=settings["always_on_top"]),
        }
        colors = {
            key: tk.StringVar(value=settings[key])
            for key in ["background", "text", "price", "up", "down", "flat", "border"]
        }
        quote_order = list(settings["quote_order"])
        removed_preset_keys = set(settings["removed_preset_keys"])
        quote_visible = {
            key: tk.BooleanVar(value=key in settings["quote_visible"])
            for key in quote_defs
        }

        style = ttk.Style(window)
        style.configure("Settings.TNotebook", background="#eef2f7", borderwidth=0)
        style.configure("Settings.TNotebook.Tab", padding=(14, 7))

        header = tk.Frame(window, bg="#eef2f7")
        header.pack(fill="x", padx=18, pady=(16, 8))
        tk.Label(
            header,
            text="行情窗口设置",
            bg="#eef2f7",
            fg="#111827",
            font=("Microsoft YaHei UI", 13, "bold"),
        ).pack(anchor="w")
        tk.Label(
            header,
            text="滑条是 0-100，拖动时只更新数字，松开后生效。",
            bg="#eef2f7",
            fg="#64748b",
        ).pack(anchor="w", pady=(3, 0))

        notebook = ttk.Notebook(window, style="Settings.TNotebook")
        notebook.pack(fill="both", expand=True, padx=16, pady=(0, 10))

        def make_scrollable_tab(parent) -> tuple[tk.Frame, tk.Frame, tk.Canvas]:
            outer = tk.Frame(parent, bg="#ffffff")
            canvas = tk.Canvas(outer, bg="#ffffff", highlightthickness=0)
            scrollbar = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
            content = tk.Frame(canvas, bg="#ffffff")
            content_window = canvas.create_window((0, 0), window=content, anchor="nw")

            def update_scroll_region(_event=None) -> None:
                if canvas.winfo_exists():
                    canvas.configure(scrollregion=canvas.bbox("all"))

            def resize_content(event) -> None:
                if canvas.winfo_exists():
                    canvas.itemconfigure(content_window, width=event.width)

            content.bind("<Configure>", update_scroll_region)
            canvas.bind("<Configure>", resize_content)
            canvas.configure(yscrollcommand=scrollbar.set)
            canvas.pack(side="left", fill="both", expand=True)
            scrollbar.pack(side="right", fill="y")
            return outer, content, canvas

        display_tab = tk.Frame(notebook, bg="#ffffff")
        quotes_tab_outer, quotes_tab, quotes_canvas = make_scrollable_tab(notebook)
        color_tab = tk.Frame(notebook, bg="#ffffff")
        behavior_tab = tk.Frame(notebook, bg="#ffffff")
        notebook.add(quotes_tab_outer, text="行情")
        notebook.add(display_tab, text="显示")
        notebook.add(color_tab, text="颜色")
        notebook.add(behavior_tab, text="行为")

        # Bind mousewheel only on this Toplevel (never bind_all) and support high-precision trackpads.
        def on_mousewheel(event) -> None:
            if not (window.winfo_exists() and quotes_canvas.winfo_exists()):
                return
            if notebook.select() != str(quotes_tab_outer):
                return
            delta = getattr(event, "delta", 0)
            if delta == 0:
                return
            step = (-1 if delta > 0 else 1) if abs(delta) < 120 else int(-delta / 120)
            quotes_canvas.yview_scroll(step, "units")

        window.bind("<MouseWheel>", on_mousewheel)

        resolve_status_var = tk.StringVar(value="")
        sina_entry_ref: list[tk.Entry] = []
        sina_add_btn_ref: list[tk.Button] = []

        def set_resolving_state(resolving: bool, message: str = "") -> None:
            self._resolving = resolving
            if not window.winfo_exists():
                return
            resolve_status_var.set(message)
            state = "disabled" if resolving else "normal"
            for widget in (*sina_entry_ref, *sina_add_btn_ref):
                if widget.winfo_exists():
                    widget.config(state=state)

        def commit_form(
            close_after: bool = False,
            refresh_quote_list: bool = True,
            sina_codes_override: list[str] | None = None,
            clear_sina_input: bool = False,
        ) -> None:
            if not window.winfo_exists():
                return
            previous_sina_codes = list(self.app.settings["sina_codes"])
            previous_removed_preset_keys = list(self.app.settings["removed_preset_keys"])
            previous_visible_quotes = set(self.app.settings["quote_visible"])

            if sina_codes_override is None:
                next_sina_codes = list(previous_sina_codes)
            else:
                next_sina_codes = normalize_sina_codes(sina_codes_override)

            next_quote_defs = build_quote_defs(next_sina_codes)
            custom_keys = [custom_quote_key(code) for code in next_sina_codes]
            current_custom_indexes = [
                index
                for index, key in enumerate(quote_order)
                if key.startswith(CUSTOM_KEY_PREFIX) and key in custom_keys
            ]
            next_order = [
                key
                for key in quote_order
                if key in next_quote_defs
                and key not in removed_preset_keys
                and (not key.startswith(CUSTOM_KEY_PREFIX) or key in custom_keys)
            ]
            new_custom_keys = [key for key in custom_keys if key not in next_order]
            insert_at = (max(current_custom_indexes) + 1) if current_custom_indexes else 0
            for key in new_custom_keys:
                next_order.insert(insert_at, key)
                insert_at += 1
            quote_order[:] = next_order + [
                key
                for key in next_quote_defs
                if key not in removed_preset_keys and key not in next_order
            ]

            for old_key in list(quote_visible):
                if old_key.startswith(CUSTOM_KEY_PREFIX) and old_key not in custom_keys:
                    quote_visible.pop(old_key, None)
            for key in custom_keys:
                quote_visible.setdefault(key, tk.BooleanVar(value=True))

            selected_quotes = [
                key
                for key, variable in quote_visible.items()
                if variable.get() and key in quote_order
            ]

            default_bg_opacity = int(DEFAULT_SETTINGS["background_opacity"] * 100)
            default_trend_opacity = int(DEFAULT_SETTINGS["trend_opacity"] * 100)
            default_text_opacity = int(DEFAULT_SETTINGS["text_opacity"] * 100)
            next_settings = {
                **self.app.settings,
                "background_opacity": clamp_float(values["background_opacity"].get(), default_bg_opacity, 0, 100) / 100,
                "trend_opacity": clamp_float(values["trend_opacity"].get(), default_trend_opacity, 0, 100) / 100,
                "text_opacity": clamp_float(values["text_opacity"].get(), default_text_opacity, 0, 100) / 100,
                "font_size": values["font_size"].get(),
                "price_font_size": values["price_font_size"].get(),
                "price_decimals": values["price_decimals"].get(),
                "fx_decimals": values["fx_decimals"].get(),
                "refresh_seconds": values["refresh_seconds"].get(),
                "sina_codes": next_sina_codes,
                "removed_preset_keys": list(removed_preset_keys),
                "always_on_top": values["always_on_top"].get(),
                "quote_order": quote_order,
                "quote_visible": selected_quotes,
            }
            next_settings.update({key: variable.get() for key, variable in colors.items()})
            self.app.settings = normalize_settings(next_settings)
            saved = self.app.persist_settings()
            save_status.config(text="" if saved else "设置未保存，请检查配置目录写入权限。")
            self.app.apply_settings()

            if clear_sina_input:
                values["sina_codes"].set("")
            self.app.reschedule_refresh()

            quote_list_changed = (
                self.app.settings["sina_codes"] != previous_sina_codes
                or self.app.settings["removed_preset_keys"] != previous_removed_preset_keys
            )
            visible_quotes_changed = set(self.app.settings["quote_visible"]) != previous_visible_quotes
            if quote_list_changed and refresh_quote_list:
                render_quote_settings()
            if quote_list_changed or visible_quotes_changed:
                self.app.refresh()
            if close_after and saved and window.winfo_exists():
                window.destroy()

        def resolve_and_add_codes(close_after: bool = False) -> None:
            raw_text = values["sina_codes"].get().strip()
            if not raw_text:
                commit_form(close_after=close_after)
                return
            if self._resolving:
                return
            set_resolving_state(True, "正在解析代码，请稍候...")

            def worker() -> None:
                try:
                    resolved = resolve_sina_codes(raw_text)
                except Exception:
                    resolved = []

                def finish() -> None:
                    if not window.winfo_exists():
                        return
                    if not resolved:
                        set_resolving_state(False, "未找到有效报价，请检查代码或网络后重试。")
                        return
                    current_codes = list(self.app.settings["sina_codes"])
                    added = [code for code in resolved if code not in current_codes]
                    merged = current_codes + added
                    status_msg = f"已添加：{', '.join(added)}" if added else "该行情已在列表中。"
                    set_resolving_state(False, status_msg)
                    commit_form(
                        close_after=close_after,
                        refresh_quote_list=True,
                        sina_codes_override=merged,
                        clear_sina_input=True,
                    )

                try:
                    window.after(0, finish)
                except (tk.TclError, RuntimeError):
                    pass

            threading.Thread(target=worker, daemon=True).start()

        def apply_from_form(
            close_after: bool = False,
            refresh_quote_list: bool = True,
            sina_codes_override: list[str] | None = None,
        ) -> None:
            if sina_codes_override is None and values["sina_codes"].get().strip():
                resolve_and_add_codes(close_after=close_after)
                return
            commit_form(
                close_after=close_after,
                refresh_quote_list=refresh_quote_list,
                sina_codes_override=sina_codes_override,
            )

        def section(parent, title: str, hint: str = "") -> tk.Frame:
            box = tk.Frame(parent, bg="#ffffff", highlightbackground="#d8dee9", highlightthickness=1)
            box.pack(fill="x", padx=12, pady=(12, 0))
            tk.Label(
                box,
                text=title,
                bg="#ffffff",
                fg="#111827",
                font=("Microsoft YaHei UI", 10, "bold"),
            ).pack(anchor="w", padx=12, pady=(10, 0))
            if hint:
                tk.Label(
                    box,
                    text=hint,
                    bg="#ffffff",
                    fg="#64748b",
                    wraplength=370,
                    justify="left",
                ).pack(anchor="w", padx=12, pady=(2, 0))
            return box

        def add_entry(parent, label: str, key: str, suffix: str = "") -> None:
            row = tk.Frame(parent, bg="#ffffff")
            row.pack(fill="x", padx=12, pady=8)
            tk.Label(row, text=label, bg="#ffffff", fg="#334155", width=12, anchor="w").pack(side="left")
            entry = tk.Entry(row, textvariable=values[key], width=10)
            entry.pack(side="left", padx=(6, 4))
            entry.bind("<Return>", lambda _event: commit_form(False))
            entry.bind("<FocusOut>", lambda _event: commit_form(False))
            if suffix:
                tk.Label(row, text=suffix, bg="#ffffff", fg="#64748b").pack(side="left")

        def add_wide_entry(parent, label: str, key: str) -> None:
            row = tk.Frame(parent, bg="#ffffff")
            row.pack(fill="x", padx=12, pady=(8, 4))
            tk.Label(row, text=label, bg="#ffffff", fg="#334155", width=12, anchor="w").pack(side="left")
            entry = tk.Entry(row, textvariable=values[key], width=26)
            entry.pack(side="left", fill="x", expand=True, padx=(6, 0))
            entry.bind("<Return>", lambda _event: resolve_and_add_codes(False))
            button = tk.Button(row, text="添加", command=lambda: resolve_and_add_codes(False), width=6)
            button.pack(side="left", padx=(6, 0))
            sina_entry_ref.append(entry)
            sina_add_btn_ref.append(button)
            tk.Label(
                parent,
                textvariable=resolve_status_var,
                bg="#ffffff",
                fg="#475569",
                anchor="w",
            ).pack(fill="x", padx=12, pady=(0, 8))

        def add_scale(parent, label: str, key: str, suffix: str = "") -> None:
            row = tk.Frame(parent, bg="#ffffff")
            row.pack(fill="x", padx=12, pady=10)
            tk.Label(row, text=label, bg="#ffffff", fg="#334155", width=12, anchor="w").pack(side="left")
            value_label = tk.Label(row, text=f"{values[key].get()}{suffix}", bg="#ffffff", fg="#0f172a", width=7)
            value_label.pack(side="right")
            scale = tk.Scale(
                row,
                from_=0,
                to=100,
                orient="horizontal",
                variable=values[key],
                showvalue=False,
                length=245,
                resolution=1,
                bg="#ffffff",
                highlightthickness=0,
                troughcolor="#e2e8f0",
                command=lambda value: value_label.config(text=f"{int(float(value))}{suffix}"),
            )
            scale.pack(side="left", padx=(6, 4))
            scale.bind("<ButtonRelease-1>", lambda _event: commit_form(False))
            scale.bind("<KeyRelease>", lambda _event: commit_form(False))

        def add_color(parent, label: str, key: str) -> None:
            row = tk.Frame(parent, bg="#ffffff")
            row.pack(fill="x", padx=12, pady=7)
            tk.Label(row, text=label, bg="#ffffff", fg="#334155", width=12, anchor="w").pack(side="left")
            sample_bg = colors[key].get() if colors[key].get() else "#f8fafc"
            sample = tk.Label(
                row,
                text="无" if not colors[key].get() else "",
                bg=sample_bg,
                fg="#6b7280",
                width=3,
                relief="groove",
            )
            sample.pack(side="left", padx=(6, 4))
            entry = tk.Entry(row, textvariable=colors[key], width=11)
            entry.pack(side="left", padx=(0, 6))
            entry.bind("<Return>", lambda _event: commit_form(False))
            entry.bind("<FocusOut>", lambda _event: commit_form(False))

            def sync_sample(*_args) -> None:
                if not sample.winfo_exists():
                    return
                value = colors[key].get()
                if is_no_color(value):
                    sample.config(text="无", bg="#f8fafc")
                elif re.fullmatch(r"#[0-9a-fA-F]{6}", value):
                    sample.config(text="", bg=value)

            colors[key].trace_add("write", sync_sample)

            def choose() -> None:
                was_topmost = bool(self.app.root.attributes("-topmost"))
                self.app.root.attributes("-topmost", False)
                window.attributes("-topmost", False)
                window.lift()
                try:
                    result = colorchooser.askcolor(
                        color=colors[key].get() or DEFAULT_SETTINGS[key],
                        parent=window,
                        title=f"选择{label}",
                    )
                finally:
                    if self.app.root.winfo_exists():
                        self.app.root.attributes("-topmost", was_topmost)
                    if window.winfo_exists():
                        window.attributes("-topmost", was_topmost)
                if result and result[1]:
                    colors[key].set(result[1])
                    commit_form(False)

            tk.Button(row, text="选择", command=choose, width=7).pack(side="left")
            tk.Button(
                row,
                text="无",
                command=lambda: (colors[key].set(""), commit_form(False)),
                width=4,
            ).pack(side="left", padx=(4, 0))

        drag_state: dict = {"key": None, "target": None, "after": False}
        quote_rows: dict[str, tk.Frame] = {}

        def find_drop_target_at_pointer(y_root: int) -> tuple[str | None, bool]:
            fallback_key = None
            for key in quote_order:
                row = quote_rows.get(key)
                if row is None or not row.winfo_exists():
                    continue
                top = row.winfo_rooty()
                bottom = top + row.winfo_height()
                if y_root < top:
                    return key, False
                if top <= y_root <= bottom:
                    return key, y_root >= top + row.winfo_height() / 2
                fallback_key = key
            if fallback_key:
                return fallback_key, True
            return None, False

        def set_row_drag_highlight(quote_key: str | None) -> None:
            for key, row in quote_rows.items():
                if row.winfo_exists():
                    row.config(bg="#eef2ff" if key == quote_key else "#ffffff")

        def move_quote_to_target(quote_key: str, target_key: str, after_target: bool) -> None:
            if quote_key == target_key or quote_key not in quote_order or target_key not in quote_order:
                return
            quote_order.remove(quote_key)
            target_index = quote_order.index(target_key)
            if after_target:
                target_index += 1
            quote_order.insert(target_index, quote_key)
            render_quote_settings()
            commit_form(False, refresh_quote_list=False)

        # Bind motion/release directly on the drag handle (Tk implicitly grabs pointer during button press)
        # instead of calling bind_all / unbind_all globally.
        def start_quote_drag(quote_key: str) -> None:
            drag_state["key"] = quote_key
            drag_state["target"] = None
            drag_state["after"] = False
            set_row_drag_highlight(quote_key)

        def drag_quote(event) -> None:
            quote_key = drag_state["key"]
            if not quote_key:
                return
            target_key, after_target = find_drop_target_at_pointer(event.y_root)
            if target_key and target_key != quote_key:
                drag_state["target"] = target_key
                drag_state["after"] = after_target
                set_row_drag_highlight(target_key)

        def finish_quote_drag(_event) -> None:
            quote_key = drag_state["key"]
            target_key = drag_state["target"]
            after_target = bool(drag_state["after"])
            drag_state["key"] = None
            drag_state["target"] = None
            drag_state["after"] = False
            set_row_drag_highlight(None)
            if quote_key and target_key:
                move_quote_to_target(quote_key, target_key, after_target)

        def remove_custom_quote(symbol: str) -> None:
            remaining_codes = [code for code in self.app.settings["sina_codes"] if code != symbol]
            commit_form(False, sina_codes_override=remaining_codes)

        def remove_quote(quote_key: str) -> None:
            if quote_key.startswith(CUSTOM_KEY_PREFIX):
                remove_custom_quote(custom_symbol_from_key(quote_key))
                return
            removed_preset_keys.add(quote_key)
            if quote_key in quote_order:
                quote_order.remove(quote_key)
            quote_visible.pop(quote_key, None)
            commit_form(False, refresh_quote_list=False)
            render_quote_settings()

        def render_quote_settings() -> None:
            quote_rows.clear()
            for child in quote_list_box.winfo_children():
                child.destroy()
            current_defs = build_quote_defs(self.app.settings["sina_codes"])
            if not quote_order:
                tk.Label(
                    quote_list_box,
                    text="暂无行情，请在下方添加代码或名称。",
                    bg="#ffffff",
                    fg="#64748b",
                ).pack(anchor="w", padx=12, pady=10)
                return
            for key in quote_order:
                definition = current_defs.get(key)
                if definition is None:
                    continue
                row = tk.Frame(quote_list_box, bg="#ffffff")
                quote_rows[key] = row
                row.pack(fill="x", padx=12, pady=4)
                tk.Checkbutton(
                    row,
                    text=f"{definition['name']}  {definition['symbol']}",
                    variable=quote_visible[key],
                    command=lambda: commit_form(False),
                    bg="#ffffff",
                    fg="#111827",
                    anchor="w",
                    width=23,
                ).pack(side="left")

                handle = tk.Label(row, text="☰", bg="#ffffff", fg="#64748b", width=3, cursor="sb_v_double_arrow")
                handle.pack(side="right", padx=(4, 0))
                handle.bind("<ButtonPress-1>", lambda _event, quote_key=key: start_quote_drag(quote_key))
                handle.bind("<B1-Motion>", drag_quote)
                handle.bind("<ButtonRelease-1>", finish_quote_drag)
                tk.Button(row, text="删除", command=lambda quote_key=key: remove_quote(quote_key), width=4).pack(
                    side="right"
                )

        quote_list_box = section(quotes_tab, "显示行情", "勾选要显示的品种，拖动排序；删除预设后可点“恢复默认”找回。")
        render_quote_settings()
        stock_box = section(
            quotes_tab,
            "自选新浪行情",
            "可输入 App 里看到的代码或名称，例如 NKY、HSKTECH、纳斯达克、纽约黄金；程序会自动在后台查找真实行情代码。",
        )
        add_wide_entry(stock_box, "代码或名称", "sina_codes")

        opacity_box = section(display_tab, "透明度", "0 表示完全透明，100 表示完全显示。")
        add_scale(opacity_box, "背景透明度", "background_opacity", "%")
        add_scale(opacity_box, "趋势线透明度", "trend_opacity", "%")
        add_scale(opacity_box, "文字透明度", "text_opacity", "%")
        tk.Label(
            display_tab,
            text="窗口大小：拖动主窗口右下角的小角标调整，松开后自动保存。",
            bg="#ffffff",
            fg="#64748b",
            wraplength=380,
            justify="left",
        ).pack(anchor="w", padx=24, pady=(12, 0))

        font_box = section(display_tab, "字号与小数位")
        add_entry(font_box, "普通字号", "font_size")
        add_entry(font_box, "价格字号", "price_font_size")
        add_entry(font_box, "价格小数位", "price_decimals", "位")
        add_entry(font_box, "汇率小数位", "fx_decimals", "位")

        color_box = section(color_tab, "颜色", "可输入 #RRGGBB，点“选择”打开颜色面板，点“无”隐藏这个颜色。")
        add_color(color_box, "背景颜色", "background")
        add_color(color_box, "文字颜色", "text")
        add_color(color_box, "价格颜色", "price")
        add_color(color_box, "上涨颜色", "up")
        add_color(color_box, "下跌颜色", "down")
        add_color(color_box, "平盘颜色", "flat")
        add_color(color_box, "边框颜色", "border")

        behavior_box = section(behavior_tab, "刷新和窗口")
        add_entry(behavior_box, "刷新间隔", "refresh_seconds", "秒")
        tk.Checkbutton(
            behavior_box,
            text="启动后默认置顶",
            variable=values["always_on_top"],
            command=lambda: commit_form(False),
            bg="#ffffff",
            fg="#111827",
        ).pack(anchor="w", padx=12, pady=10)

        save_status = tk.Label(header, text="", fg="#a02323", bg="#eef2f7")
        save_status.place(relx=1.0, y=0, anchor="ne")
        actions = tk.Frame(window, bg="#eef2f7")
        actions.pack(fill="x", padx=18, pady=(0, 16))

        def reset_defaults() -> None:
            before = self.app.settings
            self.app.settings = normalize_settings({})
            if not self.app.persist_settings():
                self.app.settings = before
                save_status.config(text="还原失败，请检查配置目录写入权限。")
                return
            self.app.apply_settings()
            self.app.reschedule_refresh()
            self.app.refresh()
            if window.winfo_exists():
                window.destroy()

        tk.Button(actions, text="恢复默认", command=reset_defaults, width=10).pack(side="left")
        tk.Button(actions, text="应用", command=lambda: apply_from_form(False), width=10).pack(side="right")
        tk.Button(actions, text="保存关闭", command=lambda: apply_from_form(True), width=10).pack(
            side="right",
            padx=(0, 8),
        )

    def close_if_open(self) -> None:
        if self.window is not None:
            try:
                if self.window.winfo_exists():
                    self.window.destroy()
            except tk.TclError:
                pass
            self.window = None
