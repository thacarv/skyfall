"""Windows API helpers via ctypes (with safe non-Windows fallbacks for tests)."""

from __future__ import annotations

import ctypes
import os
import sys
import time
from dataclasses import dataclass

import psutil

IS_WINDOWS = sys.platform == "win32"

# Ephemeral popups that should settle/close before taking a screenshot
_EPHEMERAL_OVERLAY_CLASSES = frozenset(
    {
        "#32768",  # Win32 popup context menu (pystray)
        "NotifyIconOverflowWindow",
        "TopLevelWindowForOverflowXamlIsland",
        "TaskListThumbnailWnd",
        "XamlExplorerHostWindow",
    }
)
# Permanent taskbar/tray chrome skipped in Z-order walk without waiting 300ms
_PERMANENT_SHELL_CLASSES = frozenset(
    {
        "Shell_TrayWnd",
        "Shell_SecondaryTrayWnd",
        "TrayNotifyWnd",
    }
)
_TRANSIENT_SHELL_CLASSES = _EPHEMERAL_OVERLAY_CLASSES | _PERMANENT_SHELL_CLASSES
_SHELL_OVERLAY_PROCESSES = frozenset(
    {
        "explorer.exe",
        "shellexperiencehost.exe",
        "searchhost.exe",
        "startmenuexperiencehost.exe",
        "textinputhost.exe",
    }
)
_DESKTOP_SHELL_CLASSES = frozenset({"Progman", "WorkerW"})
_WIN32_TYPES_CONFIGURED = False


@dataclass(frozen=True)
class ForegroundWindowInfo:
    """Metadata and screen bounding box of the foreground window."""

    title: str
    process_name: str
    rect: tuple[int, int, int, int] | None


def _ensure_win32_argtypes() -> None:
    """Declare explicit 64-bit safe HWND argtypes/restypes for user32 and dwmapi."""
    global _WIN32_TYPES_CONFIGURED
    if _WIN32_TYPES_CONFIGURED or not IS_WINDOWS:
        return
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetTopWindow.argtypes = [wintypes.HWND]
    user32.GetTopWindow.restype = wintypes.HWND
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.c_void_p]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = wintypes.LONG
    try:
        dwmapi = ctypes.windll.dwmapi
        dwmapi.DwmGetWindowAttribute.argtypes = [
            wintypes.HWND,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
    except Exception:
        pass
    _WIN32_TYPES_CONFIGURED = True


def set_dpi_aware() -> None:
    """Enable per-monitor DPI awareness so coordinates match physical pixels."""
    if not IS_WINDOWS:
        return
    user32 = ctypes.windll.user32
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def _is_ephemeral_overlay(
    info: ForegroundWindowInfo,
    class_name: str,
    *,
    pid: int = 0,
) -> bool:
    """Return True for short-lived popups/HUD windows expected to close before capture."""
    proc = info.process_name.casefold()
    if proc == "skyfall_desktop.exe" or (pid and pid == os.getpid()):
        return True
    if class_name in _EPHEMERAL_OVERLAY_CLASSES:
        return True
    return class_name == "Windows.UI.Core.CoreWindow" and proc in _SHELL_OVERLAY_PROCESSES


def _is_transient_window(
    info: ForegroundWindowInfo,
    class_name: str,
    *,
    pid: int = 0,
) -> bool:
    """Return True for Skyfall's own windows and transient tray/taskbar/menu windows."""
    if _is_ephemeral_overlay(info, class_name, pid=pid):
        return True
    return class_name in _PERMANENT_SHELL_CLASSES


def _read_window_metadata(hwnd: int) -> tuple[ForegroundWindowInfo, str, int]:
    """Read title, process name, rect, Win32 class name, and PID for `hwnd`."""
    _ensure_win32_argtypes()
    user32 = ctypes.windll.user32

    length = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    title = buf.value or ""

    cls_buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, cls_buf, 256)
    class_name = cls_buf.value or ""

    pid_val = ctypes.c_ulong()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_val))
    pid = int(pid_val.value or 0)
    process_name = ""
    if pid:
        try:
            process_name = psutil.Process(pid).name()
        except Exception:
            process_name = ""

    class _RECT(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]

    rect_struct = _RECT()
    rect: tuple[int, int, int, int] | None = None
    if user32.GetWindowRect(hwnd, ctypes.byref(rect_struct)):
        if rect_struct.right > rect_struct.left and rect_struct.bottom > rect_struct.top:
            rect = (rect_struct.left, rect_struct.top, rect_struct.right, rect_struct.bottom)

    return ForegroundWindowInfo(title=title, process_name=process_name, rect=rect), class_name, pid


def _is_dwm_cloaked(hwnd: int) -> bool:
    """Return True if DWM considers `hwnd` cloaked (e.g. another virtual desktop)."""
    _ensure_win32_argtypes()
    try:
        cloaked = ctypes.c_int(0)
        hr = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
        )
        return hr == 0 and cloaked.value != 0
    except Exception:
        return False


def get_foreground_window_info() -> ForegroundWindowInfo:
    """Return title, process name, and bounding rect of the active Windows window."""
    if not IS_WINDOWS:
        return ForegroundWindowInfo(title="", process_name="", rect=None)

    set_dpi_aware()
    _ensure_win32_argtypes()
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    if not hwnd or not ctypes.windll.user32.IsWindow(hwnd):
        return ForegroundWindowInfo(title="", process_name="", rect=None)
    info, _, _ = _read_window_metadata(hwnd)
    return info


def is_foreground_transient() -> bool:
    """Return True when the current foreground window is an ephemeral HUD or tray/menu popup."""
    if not IS_WINDOWS:
        return False
    _ensure_win32_argtypes()
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    if not hwnd or not ctypes.windll.user32.IsWindow(hwnd):
        return False
    info, class_name, pid = _read_window_metadata(hwnd)
    return _is_ephemeral_overlay(info, class_name, pid=pid)


def get_active_user_window_info() -> ForegroundWindowInfo:
    """Return the user's active app window, skipping Skyfall HUD and tray/menu popups."""
    if not IS_WINDOWS:
        return ForegroundWindowInfo(title="", process_name="", rect=None)

    set_dpi_aware()
    _ensure_win32_argtypes()
    user32 = ctypes.windll.user32
    fg_hwnd = user32.GetForegroundWindow()

    candidate = 0
    if fg_hwnd and user32.IsWindow(fg_hwnd):
        fg_info, fg_class, fg_pid = _read_window_metadata(fg_hwnd)
        if (
            fg_class
            and not _is_transient_window(fg_info, fg_class, pid=fg_pid)
            and fg_class not in _DESKTOP_SHELL_CLASSES
        ):
            return fg_info
        GW_HWNDNEXT = 2
        candidate = user32.GetWindow(fg_hwnd, GW_HWNDNEXT)
    else:
        # Foreground popup disappeared mid-query: scan top-down from Z-order root
        candidate = user32.GetTopWindow(None)

    # Walk Z-order behind the tray overflow / HUD to find the actual app window beneath
    GW_HWNDNEXT = 2
    GWL_EXSTYLE = -20
    WS_EX_TOOLWINDOW = 0x00000080

    visited = 0
    while candidate and visited < 128:
        visited += 1
        if user32.IsWindow(candidate) and user32.IsWindowVisible(candidate) and not user32.IsIconic(candidate):
            ex_style = user32.GetWindowLongW(candidate, GWL_EXSTYLE)
            if not (ex_style & WS_EX_TOOLWINDOW) and not _is_dwm_cloaked(candidate):
                info, cls, pid = _read_window_metadata(candidate)
                if (
                    cls not in _DESKTOP_SHELL_CLASSES
                    and not _is_transient_window(info, cls, pid=pid)
                    and info.rect is not None
                    and (info.rect[2] - info.rect[0]) >= 50
                    and (info.rect[3] - info.rect[1]) >= 50
                    and (info.title.strip() or info.process_name.strip())
                ):
                    return info
        candidate = user32.GetWindow(candidate, GW_HWNDNEXT)

    return ForegroundWindowInfo(title="Desktop", process_name="explorer.exe", rect=None)


def copy_to_clipboard(text: str) -> None:
    """Copy Unicode text into the Windows clipboard."""
    if not IS_WINDOWS:
        raise RuntimeError("Clipboard copy via Win32 is only available on Windows.")

    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p

    data = text.encode("utf-16-le") + b"\x00\x00"
    h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if not h_mem:
        raise OSError("GlobalAlloc failed")

    ptr = kernel32.GlobalLock(h_mem)
    if not ptr:
        raise OSError("GlobalLock failed")
    try:
        ctypes.memmove(ptr, data, len(data))
    finally:
        kernel32.GlobalUnlock(h_mem)

    if not user32.OpenClipboard(None):
        raise OSError("OpenClipboard failed")
    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(CF_UNICODETEXT, h_mem):
            raise OSError("SetClipboardData failed")
    finally:
        user32.CloseClipboard()


# --- SendInput structs for safe opt-in UI control ---

_INPUT_MOUSE = 0
_INPUT_KEYBOARD = 1
_MOUSEEVENTF_MOVE = 0x0001
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_RIGHTDOWN = 0x0008
_MOUSEEVENTF_RIGHTUP = 0x0010
_MOUSEEVENTF_WHEEL = 0x0800
_MOUSEEVENTF_ABSOLUTE = 0x8000
_MOUSEEVENTF_VIRTUALDESK = 0x4000

_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004

_VK_MAP: dict[str, int] = {
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "shift": 0x10,
    "win": 0x5B,
    "enter": 0x0D,
    "return": 0x0D,
    "esc": 0x1B,
    "escape": 0x1B,
    "tab": 0x09,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
}


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_ulong),
        ("wParamL", ctypes.c_ushort),
        ("wParamH", ctypes.c_ushort),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_ulong),
        ("union", _INPUT_UNION),
    ]


def _send_inputs(inputs: list[_INPUT]) -> None:
    if not IS_WINDOWS:
        raise RuntimeError("SendInput is only available on Windows.")
    arr = (_INPUT * len(inputs))(*inputs)
    sent = ctypes.windll.user32.SendInput(len(inputs), arr, ctypes.sizeof(_INPUT))
    if sent != len(inputs):
        raise OSError(f"SendInput sent {sent}/{len(inputs)} events")


def _to_virtual_desktop_coords(x: int, y: int) -> tuple[int, int]:
    user32 = ctypes.windll.user32
    vx = user32.GetSystemMetrics(76)  # SM_XVIRTUALSCREEN
    vy = user32.GetSystemMetrics(77)  # SM_YVIRTUALSCREEN
    vw = max(1, user32.GetSystemMetrics(78))  # SM_CXVIRTUALSCREEN
    vh = max(1, user32.GetSystemMetrics(79))  # SM_CYVIRTUALSCREEN
    norm_x = int(((x - vx) * 65535) / max(1, vw - 1))
    norm_y = int(((y - vy) * 65535) / max(1, vh - 1))
    return max(0, min(65535, norm_x)), max(0, min(65535, norm_y))


def send_click(x: int, y: int, button: str = "left", clicks: int = 1) -> None:
    """Move cursor to physical screen coordinates (x, y) and click."""
    if not IS_WINDOWS:
        raise RuntimeError("send_click is only available on Windows.")
    set_dpi_aware()
    nx, ny = _to_virtual_desktop_coords(x, y)
    down_flag = _MOUSEEVENTF_RIGHTDOWN if button == "right" else _MOUSEEVENTF_LEFTDOWN
    up_flag = _MOUSEEVENTF_RIGHTUP if button == "right" else _MOUSEEVENTF_LEFTUP

    events: list[_INPUT] = [
        _INPUT(
            type=_INPUT_MOUSE,
            union=_INPUT_UNION(
                mi=_MOUSEINPUT(
                    dx=nx,
                    dy=ny,
                    mouseData=0,
                    dwFlags=_MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK,
                    time=0,
                    dwExtraInfo=None,
                )
            ),
        )
    ]
    for _ in range(max(1, clicks)):
        events.append(
            _INPUT(
                type=_INPUT_MOUSE,
                union=_INPUT_UNION(mi=_MOUSEINPUT(0, 0, 0, down_flag, 0, None)),
            )
        )
        events.append(
            _INPUT(
                type=_INPUT_MOUSE,
                union=_INPUT_UNION(mi=_MOUSEINPUT(0, 0, 0, up_flag, 0, None)),
            )
        )
    _send_inputs(events)


def send_scroll(clicks: int) -> None:
    """Scroll vertically (positive = up, negative = down)."""
    if not IS_WINDOWS:
        raise RuntimeError("send_scroll is only available on Windows.")
    WHEEL_DELTA = 120
    delta = ctypes.c_ulong(int(clicks * WHEEL_DELTA) & 0xFFFFFFFF).value
    _send_inputs(
        [
            _INPUT(
                type=_INPUT_MOUSE,
                union=_INPUT_UNION(mi=_MOUSEINPUT(0, 0, delta, _MOUSEEVENTF_WHEEL, 0, None)),
            )
        ]
    )


def send_text(text: str) -> None:
    """Type Unicode text into the focused window using KEYEVENTF_UNICODE."""
    if not IS_WINDOWS:
        raise RuntimeError("send_text is only available on Windows.")
    events: list[_INPUT] = []
    for ch in text:
        code = ord(ch)
        events.append(
            _INPUT(
                type=_INPUT_KEYBOARD,
                union=_INPUT_UNION(
                    ki=_KEYBDINPUT(wVk=0, wScan=code, dwFlags=_KEYEVENTF_UNICODE, time=0, dwExtraInfo=None)
                ),
            )
        )
        events.append(
            _INPUT(
                type=_INPUT_KEYBOARD,
                union=_INPUT_UNION(
                    ki=_KEYBDINPUT(
                        wVk=0,
                        wScan=code,
                        dwFlags=_KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP,
                        time=0,
                        dwExtraInfo=None,
                    )
                ),
            )
        )
    if events:
        _send_inputs(events)


def _resolve_vk(key_name: str) -> int:
    normalized = key_name.strip().lower()
    if normalized in _VK_MAP:
        return _VK_MAP[normalized]
    if len(normalized) == 1 and normalized.isalnum():
        return ord(normalized.upper())
    if normalized.startswith("f") and normalized[1:].isdigit():
        fn = int(normalized[1:])
        if 1 <= fn <= 12:
            return 0x6F + fn
    raise ValueError(f"Unsupported key in hotkey: {key_name!r}")


def send_hotkey(keys: list[str]) -> None:
    """Press and release a key combination (e.g. ['ctrl', 'c'])."""
    if not IS_WINDOWS:
        raise RuntimeError("send_hotkey is only available on Windows.")
    vks = [_resolve_vk(k) for k in keys]
    events = [
        _INPUT(
            type=_INPUT_KEYBOARD,
            union=_INPUT_UNION(ki=_KEYBDINPUT(wVk=vk, wScan=0, dwFlags=0, time=0, dwExtraInfo=None)),
        )
        for vk in vks
    ]
    for vk in reversed(vks):
        events.append(
            _INPUT(
                type=_INPUT_KEYBOARD,
                union=_INPUT_UNION(
                    ki=_KEYBDINPUT(wVk=vk, wScan=0, dwFlags=_KEYEVENTF_KEYUP, time=0, dwExtraInfo=None)
                ),
            )
        )
    if events:
        _send_inputs(events)
        time.sleep(0.02)


def allow_set_foreground_window(pid: int) -> None:
    """Permit a child HUD process to focus itself when activated by a global hotkey."""
    if not IS_WINDOWS or pid <= 0:
        return
    try:
        ctypes.windll.user32.AllowSetForegroundWindow(ctypes.c_ulong(pid))
    except Exception:
        pass


_JOB_HANDLE: int | None = None


def assign_child_to_kill_job(pid: int) -> None:
    """Bind a child process to a Windows Job Object so it exits if Python exits/crashes."""
    global _JOB_HANDLE
    if not IS_WINDOWS or pid <= 0:
        return
    import ctypes.wintypes as wt

    kernel32 = ctypes.windll.kernel32
    kernel32.CreateJobObjectW.restype = wt.HANDLE
    kernel32.OpenProcess.restype = wt.HANDLE

    if _JOB_HANDLE is None:
        class _BasicLimit(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wt.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wt.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wt.DWORD),
                ("SchedulingClass", wt.DWORD),
            ]

        class _IoCounters(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_uint64),
                ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64),
                ("OtherTransferCount", ctypes.c_uint64),
            ]

        class _ExtendedLimit(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", _BasicLimit),
                ("IoInfo", _IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return
        info = _ExtendedLimit()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            kernel32.CloseHandle(job)
            return
        _JOB_HANDLE = int(job)

    PROCESS_SET_QUOTA = 0x0100
    PROCESS_TERMINATE = 0x0001
    proc = kernel32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
    if proc:
        try:
            kernel32.AssignProcessToJobObject(wt.HANDLE(_JOB_HANDLE), proc)
        finally:
            kernel32.CloseHandle(proc)


_SINGLE_INSTANCE_MUTEX: int | None = None


def acquire_single_instance_mutex(name: str = "Global\\SkyfallDesktopSingleton") -> bool:
    """Acquire a named Win32 mutex; return False if another instance already holds it."""
    global _SINGLE_INSTANCE_MUTEX
    if not IS_WINDOWS:
        return True
    import ctypes.wintypes as wt

    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = wt.HANDLE
    handle = kernel32.CreateMutexW(None, True, name)
    if not handle:
        return True
    ERROR_ALREADY_EXISTS = 183
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return False
    _SINGLE_INSTANCE_MUTEX = int(handle)
    return True
