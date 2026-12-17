"""Start the companion and handle its shortcuts while Dirt Town has focus."""
import ctypes as ct
from ctypes import wintypes as wt
from pathlib import Path
import subprocess
import sys
from threading import Thread
import time

kernel = ct.WinDLL("kernel32", use_last_error=True)
user = ct.WinDLL("user32", use_last_error=True)
kernel.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
kernel.CreateMutexW.restype = wt.HANDLE
kernel.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel.OpenProcess.restype = wt.HANDLE
kernel.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ct.POINTER(wt.DWORD)]
kernel.CloseHandle.argtypes = [wt.HANDLE]
kernel.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
kernel.WaitForSingleObject.restype = wt.DWORD
kernel.GetCurrentThreadId.restype = wt.DWORD
kernel.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel.GetModuleHandleW.restype = wt.HMODULE
user.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
user.FindWindowW.restype = wt.HWND
user.GetWindowThreadProcessId.argtypes = [wt.HWND, ct.POINTER(wt.DWORD)]
user.GetWindowThreadProcessId.restype = wt.DWORD
user.GetForegroundWindow.restype = wt.HWND
user.SetForegroundWindow.argtypes = [wt.HWND]
user.SetForegroundWindow.restype = wt.BOOL
user.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
user.AttachThreadInput.restype = wt.BOOL
user.ClipCursor.argtypes = [ct.POINTER(wt.RECT)]
user.ClipCursor.restype = wt.BOOL
KeyHook = ct.WINFUNCTYPE(wt.LPARAM, ct.c_int, wt.WPARAM, wt.LPARAM)
user.SetWindowsHookExW.argtypes = [ct.c_int, KeyHook, wt.HMODULE, wt.DWORD]
user.SetWindowsHookExW.restype = wt.HANDLE
user.CallNextHookEx.argtypes = [wt.HANDLE, ct.c_int, wt.WPARAM, wt.LPARAM]
user.CallNextHookEx.restype = wt.LPARAM
user.UnhookWindowsHookEx.argtypes = [wt.HANDLE]
user.UnhookWindowsHookEx.restype = wt.BOOL
user.PeekMessageW.argtypes = [ct.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
user.PeekMessageW.restype = wt.BOOL
PANEL_TITLE = "Grade Assist 0.7"
CTRL_KEYS = (0x11, 0xA2, 0xA3)
VK_F6 = 0x75
CTRL_TAP_SECONDS = 0.35
folder = Path(__file__).resolve().parent


def claim(role):
    # The OS releases this process-owned handle when the program exits.
    handle = kernel.CreateMutexW(None, False, "Local\\DirtTownGradeAssist_" + role)
    error = ct.get_last_error()
    if not handle:
        raise ct.WinError(error)
    if error == 183:
        kernel.CloseHandle(handle)
        return False
    return True


def game_pid(window):
    pid = wt.DWORD()
    user.GetWindowThreadProcessId(window, ct.byref(pid))
    handle = kernel.OpenProcess(0x1000, False, pid.value)
    if not handle:
        return None
    try:
        size = wt.DWORD(32768)
        path = ct.create_unicode_buffer(size.value)
        if kernel.QueryFullProcessImageNameW(handle, 0, path, ct.byref(size)):
            if Path(path.value).name.lower() == "dirttown.exe":
                return pid.value
    finally:
        kernel.CloseHandle(handle)
    return None


def focus_panel(game_window, panel):
    if user.GetForegroundWindow() != game_window:
        return
    watcher_thread = kernel.GetCurrentThreadId()
    game_thread = user.GetWindowThreadProcessId(game_window, None)
    panel_thread = user.GetWindowThreadProcessId(panel, None)
    game_attached = user.AttachThreadInput(watcher_thread, game_thread, True)
    panel_attached = user.AttachThreadInput(watcher_thread, panel_thread, True)
    try:
        if user.SetForegroundWindow(panel):
            user.ClipCursor(None)
    finally:
        # Detach the game first so the panel keeps the foreground input queue.
        if game_attached:
            user.AttachThreadInput(watcher_thread, game_thread, False)
        if panel_attached:
            user.AttachThreadInput(watcher_thread, panel_thread, False)


def open_panel(pid):
    if getattr(sys,"frozen",False):
        executable=Path(sys.executable)
        return subprocess.Popen([str(executable),"--game",str(pid)],cwd=executable.parent)
    return subprocess.Popen([sys.executable,str(folder / "panel.py"),"--game",str(pid)],cwd=folder)


def watch_game(game, pid, game_window):
    child = open_panel(pid)
    reopen_requested = pointer_requested = False
    ctrl_started = None
    f6_down = False

    @KeyHook
    def on_key(code, message, data):
        nonlocal ctrl_started, f6_down, reopen_requested, pointer_requested
        if code == 0:
            if user.GetForegroundWindow() != game_window:
                ctrl_started = None
                f6_down = False
            else:
                key = wt.DWORD.from_address(data).value  # KBDLLHOOKSTRUCT.vkCode
                if message == 0x0100:  # WM_KEYDOWN
                    if key in CTRL_KEYS:
                        if ctrl_started is None:
                            ctrl_started = time.monotonic()
                    else:
                        if key == VK_F6 and not f6_down and ctrl_started is None:
                            reopen_requested = True
                        if key == VK_F6:
                            f6_down = True
                        ctrl_started = None
                elif message == 0x0101:  # WM_KEYUP
                    if key == VK_F6:
                        f6_down = False
                    elif key in CTRL_KEYS:
                        pointer_requested = (
                            ctrl_started is not None and time.monotonic() - ctrl_started <= CTRL_TAP_SECONDS
                        )
                        ctrl_started = None
        return user.CallNextHookEx(None, code, message, data)

    message = wt.MSG()
    user.PeekMessageW(ct.byref(message), None, 0, 0, 0)
    hook = user.SetWindowsHookExW(13, on_key, kernel.GetModuleHandleW(None), 0)  # WH_KEYBOARD_LL
    if not hook:
        # A system that blocks keyboard hooks can still auto-open the panel.
        kernel.WaitForSingleObject(game, 0xffffffff)
        return
    try:
        while kernel.WaitForSingleObject(game, 15) == 258:
            while user.PeekMessageW(ct.byref(message), None, 0, 0, 1):
                pass
            if reopen_requested or pointer_requested:
                panel = user.FindWindowW(None, PANEL_TITLE)
                if panel:
                    focus_panel(game_window, panel)
                elif reopen_requested and child.poll() is not None:
                    child = open_panel(pid)
                reopen_requested = pointer_requested = False
    finally:
        user.UnhookWindowsHookEx(hook)


def watch():
    from loader_update import background_check
    update_check=None
    next_update=0.
    while True:
        window = user.FindWindowW(None, "Dirt Town")
        pid = game_pid(window) if window else None
        game = kernel.OpenProcess(0x100000, False, pid) if pid else None
        if game:
            try:
                watch_game(game, pid, window)
            finally:
                kernel.CloseHandle(game)
            next_update=0.
        if time.monotonic()>=next_update and (update_check is None or not update_check.is_alive()):
            update_check=Thread(target=background_check,daemon=True)
            update_check.start()
            next_update=time.monotonic()+60
        time.sleep(2)


if __name__ == "__main__" and claim("watcher"):
    watch()
