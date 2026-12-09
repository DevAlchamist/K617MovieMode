"""Standalone uninstaller for Redragon K617 Fizz Movie Mode."""

import argparse
import base64
import os
import shutil
import subprocess
import sys
import tkinter as tk
from tkinter import messagebox
import winreg
from pathlib import Path

_PKG_DIR = Path(__file__).resolve().parent
if str(_PKG_DIR) not in sys.path:
    sys.path.insert(0, str(_PKG_DIR))

from process_utils import stop_running_movie_mode

APP_NAME = "K617 Movie Mode"
APP_KEY = "K617MovieMode"
INSTALL_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Programs" / APP_KEY
SETTINGS_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / APP_KEY
RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
UNINSTALL_REG_PATH = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_KEY}"


def _delete_reg_value(root, subkey: str, name: str) -> None:
    try:
        with winreg.OpenKey(root, subkey, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, name)
    except OSError:
        pass


def _delete_reg_tree(root, subkey: str) -> None:
    try:
        winreg.DeleteKey(root, subkey)
    except OSError:
        pass


def _stop_running_app() -> None:
    """Terminate K617MovieMode.exe gracefully first so it restores 0xB6 lighting, then fallback."""
    stop_running_movie_mode(timeout_sec=3.0)


def _remove_shortcuts() -> None:
    start_menu_dir = (
        Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / APP_NAME
    )
    if start_menu_dir.exists():
        shutil.rmtree(start_menu_dir, ignore_errors=True)

    desktop = Path.home() / "Desktop" / f"{APP_NAME}.lnk"
    if desktop.exists():
        try:
            desktop.unlink()
        except OSError:
            pass


def perform_uninstall(
    install_dir: Path = INSTALL_DIR,
    settings_dir: Path = SETTINGS_DIR,
    remove_settings: bool = True,
) -> list[str]:
    """Perform complete uninstallation and return a log of actions taken."""
    log: list[str] = []

    _stop_running_app()
    log.append("Stopped any running K617 Movie Mode background process.")

    _delete_reg_value(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, APP_KEY)
    log.append("Removed Windows Startup registry entry.")

    _delete_reg_tree(winreg.HKEY_CURRENT_USER, UNINSTALL_REG_PATH)
    log.append("Removed Windows Installed Apps uninstall entry.")

    _remove_shortcuts()
    log.append("Removed Start Menu and Desktop shortcuts.")

    if remove_settings and settings_dir.exists():
        shutil.rmtree(settings_dir, ignore_errors=True)
        log.append(f"Removed settings folder: {settings_dir}")

    if install_dir.exists():
        current_exe = Path(sys.executable).resolve() if getattr(sys, "frozen", False) else None
        running_from_install = current_exe is not None and install_dir.resolve() in current_exe.parents
        if running_from_install:
            for item in list(install_dir.iterdir()):
                if item.resolve() == current_exe:
                    continue
                try:
                    if item.is_dir():
                        shutil.rmtree(item, ignore_errors=True)
                    else:
                        item.unlink()
                except OSError:
                    pass
            # Self-delete remaining exe and folder cleanly after PyInstaller bootloader exits.
            # Run hidden PowerShell from parent directory using CREATE_NO_WINDOW only.
            parent_cwd = str(install_dir.parent if install_dir.parent.exists() else Path.home())
            escaped_dir = str(install_dir).replace("'", "''")
            ps = (
                f"$p = '{escaped_dir}'; "
                "for ($i = 0; $i -lt 24; $i++) { "
                "  if (-not (Test-Path -LiteralPath $p)) { break }; "
                "  Remove-Item -LiteralPath $p -Recurse -Force -ErrorAction SilentlyContinue; "
                "  Start-Sleep -Milliseconds 300 "
                "}"
            )
            enc = base64.b64encode(ps.encode("utf-16le")).decode("ascii")
            subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-EncodedCommand", enc],
                cwd=parent_cwd,
                creationflags=0x08000000,  # CREATE_NO_WINDOW
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            )
            log.append(f"Scheduled final cleanup of install folder: {install_dir}")
        else:
            shutil.rmtree(install_dir, ignore_errors=True)
            log.append(f"Removed install folder: {install_dir}")

    return log


def main() -> int:
    parser = argparse.ArgumentParser(description="Uninstall Redragon K617 Fizz Movie Mode")
    parser.add_argument("--silent", action="store_true", help="Uninstall without GUI prompts")
    parser.add_argument("--keep-settings", action="store_true", help="Preserve LocalAppData settings")
    parser.add_argument("--install-dir", type=Path, default=INSTALL_DIR)
    parser.add_argument("--settings-dir", type=Path, default=SETTINGS_DIR)
    args = parser.parse_args()

    if args.silent:
        perform_uninstall(
            install_dir=args.install_dir,
            settings_dir=args.settings_dir,
            remove_settings=not args.keep_settings,
        )
        return 0

    root = tk.Tk()
    root.withdraw()
    confirm = messagebox.askyesnocancel(
        f"Uninstall {APP_NAME}",
        f"Remove {APP_NAME} and its Windows startup entry?\n\n"
        f"Click YES to remove the app AND saved settings ({args.settings_dir}).\n"
        f"Click NO to remove the app while keeping your saved settings.\n"
        f"Click CANCEL to abort.",
    )
    if confirm is None:
        root.destroy()
        return 0

    log = perform_uninstall(
        install_dir=args.install_dir,
        settings_dir=args.settings_dir,
        remove_settings=bool(confirm),
    )
    messagebox.showinfo(
        f"{APP_NAME} Uninstalled",
        "\n".join(log) + "\n\nYour original Redragon keyboard software was never modified.",
    )
    root.destroy()
    return 0


if __name__ == "__main__":
    sys.exit(main())