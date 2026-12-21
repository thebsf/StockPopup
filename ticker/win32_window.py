from __future__ import annotations

import ctypes
import os
import tkinter as tk
from ctypes import wintypes


SINGLE_INSTANCE_MUTEX_NAME = r"Local\DesktopMarketTicker.SingleInstance"
ERROR_ALREADY_EXISTS = 183
INSTANCE_MUTEX_HANDLE = None

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def acquire_single_instance() -> bool:
    global INSTANCE_MUTEX_HANDLE
    if os.name != "nt":
        return True
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, SINGLE_INSTANCE_MUTEX_NAME)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return False
    INSTANCE_MUTEX_HANDLE = handle
    return True


def release_single_instance() -> None:
    global INSTANCE_MUTEX_HANDLE
    if os.name == "nt" and INSTANCE_MUTEX_HANDLE is not None:
        ctypes.windll.kernel32.CloseHandle(INSTANCE_MUTEX_HANDLE)
        INSTANCE_MUTEX_HANDLE = None


def enable_per_monitor_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            pass


def geometry_offset(x: int, y: int) -> str:
    return f"+{int(x)}+{int(y)}"


def virtual_screen_bounds() -> tuple[int, int, int, int]:
    if os.name == "nt":
        try:
            user32 = ctypes.windll.user32
            left = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
            top = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
            width = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
            height = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
            if width > 0 and height > 0:
                return left, top, left + width, top + height
        except (AttributeError, OSError):
            pass
    return 0, 0, 1920, 1080


def monitor_work_areas() -> list[tuple[int, int, int, int]]:
    """Return actual monitor work-area rectangles so L-shaped multi-monitor dead zones are avoided."""
    if os.name == "nt":
        try:
            user32 = ctypes.windll.user32
            monitors: list[tuple[int, int, int, int]] = []
            callback_type = ctypes.WINFUNCTYPE(
                wintypes.BOOL,
                wintypes.HMONITOR,
                wintypes.HDC,
                ctypes.POINTER(_RECT),
                wintypes.LPARAM,
            )

            def _enum_proc(hmonitor, _hdc, _lprect, _lparam) -> int:
                info = _MONITORINFO()
                info.cbSize = ctypes.sizeof(_MONITORINFO)
                if user32.GetMonitorInfoW(hmonitor, ctypes.byref(info)):
                    rect = info.rcWork
                    if rect.right > rect.left and rect.bottom > rect.top:
                        monitors.append((rect.left, rect.top, rect.right, rect.bottom))
                return 1

            user32.EnumDisplayMonitors(0, 0, callback_type(_enum_proc), 0)
            if monitors:
                return monitors
        except (AttributeError, OSError):
            pass
    return [virtual_screen_bounds()]


def _clamp_to_rect(x: int, y: int, width: int, height: int, rect: tuple[int, int, int, int]) -> tuple[int, int]:
    left, top, right, bottom = rect
    max_x = max(left, right - max(1, int(width)))
    max_y = max(top, bottom - max(1, int(height)))
    return (
        max(left, min(int(x), max_x)),
        max(top, min(int(y), max_y)),
    )


def _overlap_area(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> int:
    dx = min(a[2], b[2]) - max(a[0], b[0])
    dy = min(a[3], b[3]) - max(a[1], b[1])
    return max(0, dx) * max(0, dy)


def _distance_sq_to_rect(px: float, py: float, rect: tuple[int, int, int, int]) -> float:
    left, top, right, bottom = rect
    cx = max(left, min(px, right))
    cy = max(top, min(py, bottom))
    return (px - cx) ** 2 + (py - cy) ** 2


def clamp_window_position(
    x: int,
    y: int,
    width: int,
    height: int,
    monitors: list[tuple[int, int, int, int]] | None = None,
) -> tuple[int, int]:
    areas = monitors if monitors is not None else monitor_work_areas()
    if not areas:
        areas = [virtual_screen_bounds()]

    win_w = max(1, int(width))
    win_h = max(1, int(height))
    win_x = int(x)
    win_y = int(y)
    win_rect = (win_x, win_y, win_x + win_w, win_y + win_h)

    # Keep position unchanged when already completely visible on any real monitor.
    for rect in areas:
        if (
            win_rect[0] >= rect[0]
            and win_rect[1] >= rect[1]
            and win_rect[2] <= rect[2]
            and win_rect[3] <= rect[3]
        ):
            return win_x, win_y

    # Prefer the monitor with the largest overlap; otherwise pick the nearest monitor by center distance.
    best_overlap = max(areas, key=lambda rect: _overlap_area(win_rect, rect))
    if _overlap_area(win_rect, best_overlap) > 0:
        return _clamp_to_rect(win_x, win_y, win_w, win_h, best_overlap)

    center_x = win_x + win_w / 2.0
    center_y = win_y + win_h / 2.0
    nearest = min(areas, key=lambda rect: _distance_sq_to_rect(center_x, center_y, rect))
    return _clamp_to_rect(win_x, win_y, win_w, win_h, nearest)


def window_handle(window: tk.Toplevel | tk.Tk) -> int:
    window.update_idletasks()
    hwnd = int(window.winfo_id())
    if os.name != "nt":
        return hwnd
    try:
        get_parent = ctypes.windll.user32.GetParent
        get_parent.argtypes = [ctypes.c_void_p]
        get_parent.restype = ctypes.c_void_p
        parent = int(get_parent(ctypes.c_void_p(hwnd)) or 0)
        return parent or hwnd
    except (AttributeError, OSError):
        return hwnd


def apply_tool_window_style(window: tk.Toplevel | tk.Tk) -> None:
    if os.name != "nt":
        return
    try:
        user32 = ctypes.windll.user32
        hwnd = window_handle(window)
        get_style = user32.GetWindowLongPtrW if hasattr(user32, "GetWindowLongPtrW") else user32.GetWindowLongW
        set_style = user32.SetWindowLongPtrW if hasattr(user32, "SetWindowLongPtrW") else user32.SetWindowLongW
        get_style.argtypes = [ctypes.c_void_p, ctypes.c_int]
        get_style.restype = ctypes.c_ssize_t
        set_style.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
        set_style.restype = ctypes.c_ssize_t
        user32.SetWindowPos.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        user32.SetWindowPos.restype = ctypes.c_bool
        style = get_style(ctypes.c_void_p(hwnd), GWL_EXSTYLE)
        set_style(ctypes.c_void_p(hwnd), GWL_EXSTYLE, (style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW)
        user32.SetWindowPos(
            ctypes.c_void_p(hwnd),
            ctypes.c_void_p(0),
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )
    except (AttributeError, OSError, tk.TclError):
        pass


def keep_window_behind(back_window: tk.Toplevel, front_window: tk.Tk) -> None:
    if not (back_window.winfo_exists() and front_window.winfo_exists()):
        return
    if os.name != "nt":
        back_window.lower(front_window)
        return
    try:
        set_window_pos = ctypes.windll.user32.SetWindowPos
        set_window_pos.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        set_window_pos.restype = ctypes.c_bool
        set_window_pos(
            ctypes.c_void_p(window_handle(back_window)),
            ctypes.c_void_p(window_handle(front_window)),
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        )
    except (AttributeError, OSError, tk.TclError):
        back_window.lower(front_window)
