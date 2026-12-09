"""Lightweight stdlib-only process shutdown helpers for installer and uninstaller."""

import ctypes
from ctypes import wintypes
import subprocess
import time

_EXIT_EVENT_NAME = "Local\\K617MovieMode_ExitSignal"
_EVENT_MODIFY_STATE = 0x0002

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.OpenEventW.restype = ctypes.c_void_p
_kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.SetEvent.restype = wintypes.BOOL
_kernel32.SetEvent.argtypes = [ctypes.c_void_p]
_kernel32.CloseHandle.argtypes = [ctypes.c_void_p]


def _is_process_running(exe_name: str = "K617MovieMode.exe") -> bool:
    try:
        res = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {exe_name}", "/NH"],
            capture_output=True,
            text=True,
            creationflags=0x08000000,
            timeout=5,
        )
        return exe_name.lower() in (res.stdout or "").lower()
    except Exception:
        return False


def stop_running_movie_mode(timeout_sec: float = 3.0) -> None:
    """Signal K617MovieMode.exe to exit gracefully so it restores 0xB6 lighting, then wait."""
    if not _is_process_running():
        return

    handle = _kernel32.OpenEventW(_EVENT_MODIFY_STATE, False, _EXIT_EVENT_NAME)
    if handle:
        try:
            _kernel32.SetEvent(handle)
        finally:
            _kernel32.CloseHandle(handle)

        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline:
            if not _is_process_running():
                return
            time.sleep(0.1)

    # Fallback only if process did not respond to graceful exit event in time
    try:
        subprocess.run(
            ["taskkill", "/IM", "K617MovieMode.exe", "/T"],
            capture_output=True,
            creationflags=0x08000000,
            timeout=5,
        )
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            if not _is_process_running():
                return
            time.sleep(0.1)
        if _is_process_running():
            subprocess.run(
                ["taskkill", "/IM", "K617MovieMode.exe", "/F", "/T"],
                capture_output=True,
                creationflags=0x08000000,
                timeout=5,
            )
    except Exception:
        pass
