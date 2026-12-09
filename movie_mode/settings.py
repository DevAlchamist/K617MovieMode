"""Persistent settings, Windows startup toggle, and global hotkey parsing."""

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import sys
from typing import Optional, Tuple
import winreg

APP_DIR_NAME = "K617MovieMode"
STARTUP_REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_VALUE_NAME = "K617MovieMode"

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

VALID_FPS = (10, 15, 20, 24)


@dataclass
class AppSettings:
    """User-configurable settings persisted across launches."""

    shortcut: str = "Ctrl+Alt+M"
    fps: int = 20
    monitor_index: int = 0
    brightness: float = 0.85
    colour_intensity: float = 1.15
    colour_sensitivity: float = 1.0
    transition_smoothness: float = 0.65
    enable_region_analysis: bool = True
    auto_brightness: bool = True
    start_minimized: bool = False
    start_with_windows: bool = False
    always_on_top: bool = False


def get_settings_path() -> Path:
    local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local_app) / APP_DIR_NAME / "settings.json"


def load_settings(path: Optional[Path] = None) -> AppSettings:
    """Load settings from disk, falling back to safe defaults on missing/corrupt files."""
    cfg_path = path or get_settings_path()
    defaults = AppSettings()
    if not cfg_path.exists():
        return defaults
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return defaults
        kwargs = {}
        for field_name, default_val in asdict(defaults).items():
            val = raw.get(field_name, default_val)
            if isinstance(default_val, bool):
                kwargs[field_name] = bool(val)
            elif isinstance(default_val, int):
                kwargs[field_name] = int(val)
            elif isinstance(default_val, float):
                kwargs[field_name] = float(val)
            else:
                kwargs[field_name] = str(val)
        # Clamp ranges
        if kwargs["fps"] not in VALID_FPS:
            kwargs["fps"] = min(VALID_FPS, key=lambda x: abs(x - kwargs["fps"]))
        kwargs["brightness"] = max(0.05, min(1.0, kwargs["brightness"]))
        kwargs["colour_intensity"] = max(0.5, min(2.0, kwargs["colour_intensity"]))
        kwargs["colour_sensitivity"] = max(0.0, min(2.5, kwargs["colour_sensitivity"]))
        kwargs["transition_smoothness"] = max(0.0, min(1.0, kwargs["transition_smoothness"]))
        kwargs["monitor_index"] = max(0, kwargs["monitor_index"])
        try:
            parse_hotkey(kwargs["shortcut"])
        except ValueError:
            kwargs["shortcut"] = defaults.shortcut
        return AppSettings(**kwargs)
    except Exception:
        return defaults


def save_settings(settings: AppSettings, path: Optional[Path] = None) -> None:
    """Persist settings atomically to JSON."""
    cfg_path = path or get_settings_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = cfg_path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(asdict(settings), indent=2), encoding="utf-8")
    tmp_path.replace(cfg_path)


def parse_hotkey(shortcut: str) -> Tuple[int, int, str]:
    """Parse a shortcut string like 'Ctrl+Alt+M' into (win32_mods, vk_code, canonical_str)."""
    tokens = [t.strip() for t in shortcut.split("+") if t.strip()]
    if len(tokens) < 2:
        raise ValueError("Shortcut must include at least one modifier and one key (e.g. Ctrl+Alt+M).")

    mods = 0
    canon_mods = []
    key_token = tokens[-1].upper()
    for mod_tok in tokens[:-1]:
        m = mod_tok.lower()
        if m in ("ctrl", "control"):
            if not (mods & MOD_CONTROL):
                mods |= MOD_CONTROL
                canon_mods.append("Ctrl")
        elif m == "alt":
            if not (mods & MOD_ALT):
                mods |= MOD_ALT
                canon_mods.append("Alt")
        elif m == "shift":
            if not (mods & MOD_SHIFT):
                mods |= MOD_SHIFT
                canon_mods.append("Shift")
        elif m in ("win", "super"):
            if not (mods & MOD_WIN):
                mods |= MOD_WIN
                canon_mods.append("Win")
        else:
            raise ValueError(f"Unknown modifier: {mod_tok}")

    if mods == 0:
        raise ValueError("Shortcut must specify Ctrl, Alt, Shift, or Win.")

    vk: Optional[int] = None
    if len(key_token) == 1 and ("A" <= key_token <= "Z" or "0" <= key_token <= "9"):
        vk = ord(key_token)
    elif key_token.startswith("F") and key_token[1:].isdigit():
        fnum = int(key_token[1:])
        if 1 <= fnum <= 24:
            vk = 0x70 + (fnum - 1)
    elif key_token in ("SPACE", "TAB", "HOME", "END", "INSERT", "DELETE", "PAUSE"):
        vk = {
            "SPACE": 0x20,
            "TAB": 0x09,
            "HOME": 0x24,
            "END": 0x23,
            "INSERT": 0x2D,
            "DELETE": 0x2E,
            "PAUSE": 0x13,
        }[key_token]

    if vk is None:
        raise ValueError(f"Unsupported hotkey key: {tokens[-1]}")

    canon = "+".join(canon_mods + [key_token.title() if len(key_token) > 1 and not key_token.startswith("F") else key_token])
    return mods | MOD_NOREPEAT, vk, canon


def _build_startup_command(entry_script: Optional[Path] = None) -> str:
    if getattr(sys, "frozen", False):
        exe_path = Path(sys.executable).resolve()
        return f'"{exe_path}" --minimized'
    if entry_script is None:
        entry_script = Path(__file__).resolve().parent.parent / "run_movie_mode.py"
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    runner = pythonw if pythonw.exists() else exe
    return f'"{runner}" "{entry_script.resolve()}" --minimized'


def is_windows_startup_enabled() -> bool:
    """Return True if HKCU Run contains the K617MovieMode entry."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_REG_KEY, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, STARTUP_VALUE_NAME)
            return True
    except FileNotFoundError:
        return False
    except OSError:
        return False


def set_windows_startup(enabled: bool, entry_script: Optional[Path] = None) -> None:
    """Enable or disable optional HKCU Run startup entry (disabled by default)."""
    if enabled:
        cmd = _build_startup_command(entry_script)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_REG_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, STARTUP_VALUE_NAME, 0, winreg.REG_SZ, cmd)
    else:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_REG_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, STARTUP_VALUE_NAME)
        except FileNotFoundError:
            pass