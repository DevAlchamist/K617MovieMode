"""Main entry point for Redragon K617 Fizz Movie Mode."""

import argparse
import atexit
import ctypes
from ctypes import wintypes
import signal
import sys

from movie_mode.app_controller import AppController, SingleInstanceGuard
from movie_mode.ui import MovieModeApp

_CTRL_HANDLER_REF = None


def _install_shutdown_hooks(ctrl: AppController, app: MovieModeApp) -> None:
    """Register atexit, signal, and Windows console/logoff cleanup hooks."""
    global _CTRL_HANDLER_REF
    atexit.register(ctrl.shutdown)

    def _on_signal(_sig, _frame) -> None:
        ctrl.shutdown()
        try:
            app.root.after(0, app.exit_app)
        except Exception:
            pass

    for sig_name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _on_signal)
            except Exception:
                pass

    try:
        handler_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)

        def _ctrl_handler(_ctrl_type: int) -> bool:
            ctrl.shutdown()
            return False

        _CTRL_HANDLER_REF = handler_type(_ctrl_handler)
        ctypes.windll.kernel32.SetConsoleCtrlHandler(_CTRL_HANDLER_REF, True)
    except Exception:
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Redragon K617 Fizz Movie Mode")
    parser.add_argument("--minimized", action="store_true", help="Launch minimized to system tray")
    args = parser.parse_args()

    guard = SingleInstanceGuard()
    if guard.already_running:
        ctypes.windll.user32.MessageBoxW(
            None,
            "K617 Movie Mode is already running in the Windows system tray.",
            "K617 Movie Mode",
            0x40,
        )
        return 0

    ctrl = AppController()
    app = MovieModeApp(ctrl, start_minimized=args.minimized)
    _install_shutdown_hooks(ctrl, app)
    try:
        app.run()
    finally:
        ctrl.shutdown()
        guard.release()
    return 0


if __name__ == "__main__":
    sys.exit(main())