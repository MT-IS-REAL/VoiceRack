"""Keep the native VST3 title bar inside the mixer's Windows work area."""
import ctypes as c
from ctypes import wintypes as w
from threading import get_native_id


class MonitorInfo(c.Structure):
    _fields_ = [('size', w.DWORD), ('bounds', w.RECT),
                ('work', w.RECT), ('flags', w.DWORD)]


user = c.WinDLL('user32', use_last_error=True)
WindowProc = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
TimerProc = c.WINFUNCTYPE(None, w.HWND, w.UINT, c.c_size_t, w.DWORD)
user.EnumThreadWindows.argtypes = [w.DWORD, WindowProc, w.LPARAM]
user.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, c.c_int]
user.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, c.c_int]
user.SetWindowTextW.argtypes = [w.HWND, w.LPCWSTR]
user.IsWindowVisible.argtypes = [w.HWND]
user.GetWindowRect.argtypes = [w.HWND, c.POINTER(w.RECT)]
user.MonitorFromWindow.argtypes = [w.HWND, w.DWORD]
user.MonitorFromWindow.restype = w.HMONITOR
user.GetMonitorInfoW.argtypes = [w.HMONITOR, c.POINTER(MonitorInfo)]
user.SetWindowPos.argtypes = [w.HWND, w.HWND, c.c_int, c.c_int, c.c_int, c.c_int, w.UINT]
user.SetTimer.argtypes = [w.HWND, c.c_size_t, w.UINT, TimerProc]
user.SetTimer.restype = c.c_size_t
user.KillTimer.argtypes = [w.HWND, c.c_size_t]


def editor_handles():
    # Only inspect top-level windows on this VoiceRack UI thread.
    result = set()
    text = c.create_unicode_buffer(128)

    @WindowProc
    def collect(hwnd, _):
        if (user.IsWindowVisible(hwnd)
                and user.GetClassNameW(hwnd, text, len(text))
                and text.value.startswith('JUCE_')
                and user.GetWindowTextW(hwnd, text, len(text))
                and text.value == 'Pedalboard'):
            result.add(hwnd)
        return True

    user.EnumThreadWindows(get_native_id(), collect, 0)
    return result


def position(work, width, height):
    # For oversized editors keep the top right (including the X) reachable.
    x = min((work.left + work.right - width) // 2, work.right - width)
    y = max((work.top + work.bottom - height) // 2, work.top)
    return x, y


_pending = {}


@TimerProc
def _place_editor(hwnd, message, timer, ticks):
    if timer not in _pending:
        return
    owner, title, existing = _pending[timer]
    targets = editor_handles() - existing
    if not targets:
        return
    editor = targets.pop()
    info = MonitorInfo(size=c.sizeof(MonitorInfo))
    rect = w.RECT()
    monitor = user.MonitorFromWindow(owner, 2)  # MONITOR_DEFAULTTONEAREST
    if not (user.GetMonitorInfoW(monitor, c.byref(info))
            and user.GetWindowRect(editor, c.byref(rect))):
        return
    x, y = position(info.work, rect.right - rect.left, rect.bottom - rect.top)
    # Move the entire outer frame, not the plug-in's client area.
    if user.SetWindowPos(editor, None, x, y, 0, 0, 0x0001 | 0x0004 | 0x0010):
        _pending.pop(timer, None)
        user.KillTimer(None, timer)
        user.SetWindowTextW(editor, title)


def show_editor(owner, plugin, close_event=None):
    # show_editor runs JUCE's nested Windows message loop, not Tk's after().
    # A native timer runs on that same thread and stops after the first move.
    title = plugin.name + '  —  VoiceRack'
    existing = editor_handles()
    timer = user.SetTimer(None, 0, 40, _place_editor)
    if not timer:
        raise c.WinError(c.get_last_error())
    _pending[timer] = (owner, title, existing)
    try:
        plugin.show_editor(close_event)
    finally:
        if _pending.pop(timer, None) is not None:
            user.KillTimer(None, timer)
