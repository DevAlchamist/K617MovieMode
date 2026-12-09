"""Smart one-click Windows installer for Redragon K617 Fizz Movie Mode."""

import argparse
import ctypes
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import ttk
import winreg

# Ensure local movie_mode package and sibling packaging helpers are importable
_PKG_DIR = Path(__file__).resolve().parent
_ROOT_DIR = _PKG_DIR.parent
for _p in (str(_ROOT_DIR), str(_PKG_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from movie_mode.hid_controller import K617HidController, detect_k617_device
from movie_mode.screen_capture import enumerate_monitors
from movie_mode.settings import AppSettings, save_settings
from process_utils import stop_running_movie_mode

APP_NAME = "K617 Movie Mode"
APP_KEY = "K617MovieMode"
APP_VERSION = "1.0.0"
PUBLISHER = "K617 Movie Mode Project"

DEFAULT_INSTALL_DIR = (
    Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Programs" / APP_KEY
)
DEFAULT_SETTINGS_DIR = (
    Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / APP_KEY
)
RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
UNINSTALL_REG_PATH = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_KEY}"

_BG = "#13161C"
_CARD = "#1B202A"
_BORDER = "#2A3140"
_TEXT = "#F1F5F9"
_MUTED = "#94A3B8"
_ACCENT = "#38BDF8"
_GREEN = "#10B981"
_AMBER = "#F59E0B"
_RED = "#EF4444"


def _payload_dir() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidate = Path(meipass) / "payload"
        if candidate.exists():
            return candidate
    # Fallback during development builds
    return _ROOT_DIR / "dist" / "payload"


def _asset_icon() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidate = Path(meipass) / "movie_mode" / "assets" / "app.ico"
        if candidate.exists():
            return candidate
    return _ROOT_DIR / "movie_mode" / "assets" / "app.ico"


def _create_shortcut(lnk_path: Path, target_exe: Path, arguments: str = "", icon_path: Path | None = None) -> None:
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    icon_target = str(icon_path or target_exe)
    ps_script = (
        '$s = (New-Object -ComObject WScript.Shell).CreateShortcut("{lnk}");'
        '$s.TargetPath = "{tgt}";'
        '$s.Arguments = "{args}";'
        '$s.WorkingDirectory = "{wd}";'
        '$s.IconLocation = "{ico}";'
        '$s.Save()'
    ).format(
        lnk=str(lnk_path).replace('"', '`"'),
        tgt=str(target_exe).replace('"', '`"'),
        args=arguments.replace('"', '`"'),
        wd=str(target_exe.parent).replace('"', '`"'),
        ico=icon_target.replace('"', '`"'),
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
        capture_output=True,
        creationflags=0x08000000,
        timeout=10,
    )


def _write_startup_entry(exe_path: Path) -> None:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, APP_KEY, 0, winreg.REG_SZ, f'"{exe_path.resolve()}" --minimized')


def _write_uninstall_registry(install_dir: Path, exe_path: Path, uninstaller_path: Path) -> None:
    total_kb = max(1, sum(p.stat().st_size for p in install_dir.glob("*") if p.is_file()) // 1024)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_REG_PATH) as key:
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, f"Redragon K617 Fizz — {APP_NAME}")
        winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, APP_VERSION)
        winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, PUBLISHER)
        winreg.SetValueEx(key, "DisplayIcon", 0, winreg.REG_SZ, f'"{exe_path}"')
        winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, str(install_dir))
        winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, f'"{uninstaller_path}"')
        winreg.SetValueEx(key, "QuietUninstallString", 0, winreg.REG_SZ, f'"{uninstaller_path}" --silent')
        winreg.SetValueEx(key, "EstimatedSize", 0, winreg.REG_DWORD, int(total_kb))
        winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)


def _check_windows_prerequisites() -> tuple[bool, list[str]]:
    """Verify native Windows 10/11 HID, DXGI, D3D11, and GDI runtime DLLs."""
    notes: list[str] = []
    win_ver = platform.version()
    notes.append(f"OS: Windows {platform.release()} (build {win_ver})")

    required_dlls = ["hid.dll", "setupapi.dll", "d3d11.dll", "dxgi.dll", "gdi32.dll", "user32.dll"]
    missing = []
    for dll in required_dlls:
        try:
            ctypes.WinDLL(dll)
        except OSError:
            missing.append(dll)

    if missing:
        notes.append(f"Missing Windows runtime DLLs: {', '.join(missing)}")
        return False, notes

    notes.append("Native Windows HID + D3D11/DXGI + GDI runtime DLLs verified.")
    monitors = enumerate_monitors()
    notes.append(f"Display capture ready ({len(monitors)} monitor(s) enumerated).")
    return True, notes


def run_installation(
    install_dir: Path,
    settings_dir: Path,
    launch_after: bool = True,
    open_notepad: bool = True,
    progress_cb=None,
) -> dict[str, object]:
    """Execute hardware detection, prerequisite check, installation, startup, launch, and Notepad guide."""

    def emit(pct: int, msg: str) -> None:
        if progress_cb is not None:
            progress_cb(pct, msg)

    summary: dict[str, object] = {
        "keyboard_detected": False,
        "hid_probe": {},
        "profile_probe_ok": False,
        "prereq_ok": False,
        "notes": [],
        "install_dir": str(install_dir),
        "settings_path": str(settings_dir / "settings.json"),
    }

    emit(10, "Detecting Redragon K617 Fizz (VID 258A / PID 0049)...")
    hid_info = detect_k617_device()
    summary["hid_probe"] = hid_info
    summary["keyboard_detected"] = bool(hid_info.get("connected"))
    if hid_info.get("connected"):
        fw = hid_info.get("firmware_version")
        emit(22, f"K617 Fizz detected (COL05/06/08 ready, FW={fw}). Checking prerequisites...")
        summary["notes"].append(f"Keyboard detected: Redragon K617 Fizz (VID 258A / PID 0049, FW {fw}).")
    else:
        emit(22, "K617 Fizz not currently plugged in — installing software & startup trigger anyway...")
        summary["notes"].append(
            "K617 Fizz not plugged in during setup. App will connect automatically once USB is plugged in."
        )

    if hid_info.get("redragon_app_running"):
        summary["notes"].append(
            "Notice: Official Redragon software is open right now. Close it before pressing Ctrl+Alt+M."
        )

    emit(32, "Verifying Windows HID & graphics prerequisites...")
    prereq_ok, prereq_notes = _check_windows_prerequisites()
    summary["prereq_ok"] = prereq_ok
    summary["notes"].extend(prereq_notes)
    if not prereq_ok:
        raise RuntimeError("; ".join(prereq_notes))

    # Safe read-only 0xB6 probe when keyboard is attached & official app is closed
    if hid_info.get("connected") and not hid_info.get("redragon_app_running"):
        emit(42, "Verifying read-only HID communication with K617 Fizz (no flash writes)...")
        try:
            with K617HidController(acquire_writer_lock=True) as probe:
                probe.snapshot_profile()
            summary["profile_probe_ok"] = True
            summary["notes"].append("Read-only K617 profile snapshot check succeeded.")
        except Exception as exc:
            summary["notes"].append(f"HID read probe skipped/warned: {exc}")

    emit(52, "Closing any older K617 Movie Mode instance...")
    stop_running_movie_mode(timeout_sec=3.0)

    emit(64, f"Installing application files into {install_dir}...")
    payload = _payload_dir()
    main_src = payload / "K617MovieMode.exe"
    uninst_src = payload / "Uninstall_K617MovieMode.exe"
    guide_src = payload / "QUICK_START_GUIDE.txt"
    limits_src = payload / "KNOWN_LIMITATIONS.txt"

    if not main_src.exists():
        raise FileNotFoundError(f"Packaged application payload missing: {main_src}")

    install_dir.mkdir(parents=True, exist_ok=True)
    main_dst = install_dir / "K617MovieMode.exe"
    uninst_dst = install_dir / "Uninstall_K617MovieMode.exe"
    guide_dst = install_dir / "QUICK_START_GUIDE.txt"
    limits_dst = install_dir / "KNOWN_LIMITATIONS.txt"

    shutil.copy2(main_src, main_dst)
    if uninst_src.exists():
        shutil.copy2(uninst_src, uninst_dst)
    if guide_src.exists():
        shutil.copy2(guide_src, guide_dst)
    if limits_src.exists():
        shutil.copy2(limits_src, limits_dst)

    emit(76, "Configuring LocalAppData settings and Windows Startup...")
    settings_dir.mkdir(parents=True, exist_ok=True)
    settings_path = settings_dir / "settings.json"
    cfg = AppSettings()
    if settings_path.exists():
        try:
            raw = json.loads(settings_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for field_name in cfg.__dataclass_fields__:
                    if field_name in raw:
                        setattr(cfg, field_name, raw[field_name])
        except Exception:
            pass
    cfg.start_with_windows = True
    cfg.start_minimized = True
    save_settings(cfg, settings_path)
    _write_startup_entry(main_dst)
    summary["notes"].append(f"Enabled Windows automatic startup: {main_dst} --minimized")

    emit(86, "Creating Start Menu, Desktop shortcuts, and Uninstall entry...")
    start_menu_dir = (
        Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / APP_NAME
    )
    _create_shortcut(start_menu_dir / f"{APP_NAME}.lnk", main_dst)
    if uninst_dst.exists():
        _create_shortcut(start_menu_dir / f"Uninstall {APP_NAME}.lnk", uninst_dst, icon_path=main_dst)
        _write_uninstall_registry(install_dir, main_dst, uninst_dst)
    desktop_lnk = Path.home() / "Desktop" / f"{APP_NAME}.lnk"
    _create_shortcut(desktop_lnk, main_dst)

    if launch_after:
        emit(94, "Starting K617 Movie Mode in Windows system tray...")
        subprocess.Popen(
            [str(main_dst), "--minimized"],
            cwd=str(install_dir),
            creationflags=0x00000008,  # DETACHED_PROCESS
            close_fds=True,
        )

    if open_notepad and guide_dst.exists():
        emit(98, "Opening Quick Start instruction manual in Notepad...")
        subprocess.Popen(["notepad.exe", str(guide_dst)], close_fds=True)

    emit(100, "Installation complete! K617 Movie Mode is ready and active on Windows startup.")
    return summary


class InstallerWindow:
    """Minimal dark-themed one-click installer UI that begins installing automatically."""

    def __init__(self, install_dir: Path, settings_dir: Path, launch_after: bool, open_notepad: bool) -> None:
        self.install_dir = install_dir
        self.settings_dir = settings_dir
        self.launch_after = launch_after
        self.open_notepad = open_notepad

        self.root = tk.Tk()
        self.root.title("Install Redragon K617 Fizz — Movie Mode")
        self.root.configure(bg=_BG)
        self.root.resizable(False, False)
        self.root.geometry("520x380")
        ico = _asset_icon()
        if ico.exists():
            try:
                self.root.iconbitmap(default=str(ico))
            except Exception:
                pass

        outer = tk.Frame(self.root, bg=_BG, padx=20, pady=18)
        outer.pack(fill="both", expand=True)

        tk.Label(
            outer,
            text="Redragon K617 Fizz — Movie Mode Setup",
            font=("Segoe UI", 14, "bold"),
            bg=_BG,
            fg=_TEXT,
        ).pack(anchor="w")

        tk.Label(
            outer,
            text="Automatically checks your keyboard & Windows prerequisites, installs, and enables startup.",
            font=("Segoe UI", 9),
            bg=_BG,
            fg=_MUTED,
        ).pack(anchor="w", pady=(2, 12))

        self.status_var = tk.StringVar(value="Starting automatic installation...")
        tk.Label(
            outer,
            textvariable=self.status_var,
            font=("Segoe UI", 10, "bold"),
            bg=_BG,
            fg=_ACCENT,
            wraplength=475,
            justify="left",
        ).pack(anchor="w", pady=(0, 8))

        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "K617.Horizontal.TProgressbar",
            troughcolor=_CARD,
            background=_ACCENT,
            bordercolor=_BORDER,
            lightcolor=_ACCENT,
            darkcolor=_ACCENT,
        )
        self.progress = ttk.Progressbar(
            outer,
            style="K617.Horizontal.TProgressbar",
            orient="horizontal",
            mode="determinate",
            maximum=100,
        )
        self.progress.pack(fill="x", pady=(0, 12))

        log_frame = tk.Frame(outer, bg=_CARD, highlightbackground=_BORDER, highlightthickness=1)
        log_frame.pack(fill="both", expand=True, pady=(0, 14))
        self.log_text = tk.Text(
            log_frame,
            bg=_CARD,
            fg=_TEXT,
            font=("Consolas", 9),
            relief="flat",
            wrap="word",
            height=9,
            padx=10,
            pady=8,
            state="disabled",
        )
        self.log_text.pack(fill="both", expand=True)

        btn_row = tk.Frame(outer, bg=_BG)
        btn_row.pack(fill="x")
        self.close_btn = tk.Button(
            btn_row,
            text="Installing...",
            font=("Segoe UI", 10, "bold"),
            bg=_CARD,
            fg=_MUTED,
            activebackground=_ACCENT,
            activeforeground=_BG,
            relief="flat",
            padx=18,
            pady=6,
            state="disabled",
            command=self.root.destroy,
        )
        self.close_btn.pack(side="right")

        self.root.after(150, self._begin_worker)

    def _append_log(self, line: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", line + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _begin_worker(self) -> None:
        threading.Thread(target=self._worker, daemon=True).start()

    def _worker(self) -> None:
        def on_progress(pct: int, msg: str) -> None:
            self.root.after(0, lambda p=pct, m=msg: self._on_ui_progress(p, m))

        try:
            summary = run_installation(
                install_dir=self.install_dir,
                settings_dir=self.settings_dir,
                launch_after=self.launch_after,
                open_notepad=self.open_notepad,
                progress_cb=on_progress,
            )
            self.root.after(0, lambda s=summary: self._on_success(s))
        except Exception as exc:
            self.root.after(0, lambda e=str(exc): self._on_error(e))

    def _on_ui_progress(self, pct: int, msg: str) -> None:
        self.progress["value"] = pct
        self.status_var.set(msg)
        self._append_log(f"[{pct:3d}%] {msg}")

    def _on_success(self, summary: dict[str, object]) -> None:
        self._append_log("")
        for note in summary.get("notes", []):
            self._append_log(f"  * {note}")
        self.close_btn.configure(text="Finish & Close", bg=_GREEN, fg="#0B1215", state="normal")

    def _on_error(self, err: str) -> None:
        self.status_var.set("Installation encountered an error.")
        self._append_log(f"[ERROR] {err}")
        self.close_btn.configure(text="Close", bg=_RED, fg=_TEXT, state="normal")

    def run(self) -> None:
        self.root.mainloop()


def main() -> int:
    parser = argparse.ArgumentParser(description="Smart Installer for Redragon K617 Fizz Movie Mode")
    parser.add_argument("--silent", action="store_true", help="Install silently without GUI window")
    parser.add_argument("--no-launch", action="store_true", help="Do not launch K617MovieMode.exe after install")
    parser.add_argument("--no-notepad", action="store_true", help="Do not open Quick Start Guide in Notepad")
    parser.add_argument("--install-dir", type=Path, default=DEFAULT_INSTALL_DIR)
    parser.add_argument("--settings-dir", type=Path, default=DEFAULT_SETTINGS_DIR)
    args = parser.parse_args()

    if args.silent:
        run_installation(
            install_dir=args.install_dir,
            settings_dir=args.settings_dir,
            launch_after=not args.no_launch,
            open_notepad=not args.no_notepad,
        )
        return 0

    ui = InstallerWindow(
        install_dir=args.install_dir,
        settings_dir=args.settings_dir,
        launch_after=not args.no_launch,
        open_notepad=not args.no_notepad,
    )
    ui.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())