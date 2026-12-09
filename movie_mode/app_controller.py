"""Background application controller, global hotkey listener, and streaming loop."""

import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

from .color_analysis import FrameAnalysis, ScreenColorAnalyzer
from .hid_controller import HidDeviceError, K617HidController, is_redragon_app_running
from .keymap import KEYS
from .rgb_mapper import KeyboardRgbMapper, MapperConfig
from .screen_capture import MonitorInfo, ScreenCapturer, enumerate_monitors
from .settings import (
    AppSettings,
    load_settings,
    parse_hotkey,
    save_settings,
    set_windows_startup,
)

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_WM_HOTKEY = 0x0312
_WM_APP_RELOAD_HOTKEY = 0x8001
_WM_QUIT = 0x0012
_HOTKEY_ID = 1
_PM_REMOVE = 0x0001
_QS_ALLINPUT = 0x04FF

_APP_MUTEX_NAME = "Local\\K617MovieMode_AppInstance"
_EXIT_EVENT_NAME = "Local\\K617MovieMode_ExitSignal"
_ERROR_ALREADY_EXISTS = 183

_kernel32.CreateMutexW.restype = ctypes.c_void_p
_kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateEventW.restype = ctypes.c_void_p
_kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.SetEvent.restype = wintypes.BOOL
_kernel32.SetEvent.argtypes = [ctypes.c_void_p]
_kernel32.ResetEvent.restype = wintypes.BOOL
_kernel32.ResetEvent.argtypes = [ctypes.c_void_p]
_kernel32.CloseHandle.argtypes = [ctypes.c_void_p]

_user32.RegisterHotKey.restype = wintypes.BOOL
_user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
_user32.UnregisterHotKey.restype = wintypes.BOOL
_user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.GetMessageW.restype = wintypes.BOOL
_user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
_user32.PeekMessageW.restype = wintypes.BOOL
_user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
_user32.MsgWaitForMultipleObjects.restype = wintypes.DWORD
_user32.MsgWaitForMultipleObjects.argtypes = [wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), wintypes.BOOL, wintypes.DWORD, wintypes.DWORD]
_user32.PostThreadMessageW.restype = wintypes.BOOL
_user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_kernel32.GetCurrentThreadId.restype = wintypes.DWORD


@dataclass
class AppStatus:
    """Thread-safe snapshot of Movie Mode runtime state for tray & floating UI."""

    active: bool = False
    hid_state: str = "Idle (Redragon preserved)"
    firmware_version: Optional[int] = None
    capture_fps: float = 0.0
    effective_brightness: float = 0.0
    capture_backend: str = "dxgi"
    drm_active: bool = False
    error_message: str = ""
    hotkey_registered: bool = False
    key_rgb: Dict[int, Tuple[int, int, int]] = field(
        default_factory=lambda: {k.slot: (0, 0, 0) for k in KEYS}
    )


class SingleInstanceGuard:
    """Prevents multiple background Movie Mode tray processes simultaneously."""

    def __init__(self) -> None:
        self._handle = _kernel32.CreateMutexW(None, False, _APP_MUTEX_NAME)
        self.already_running = bool(self._handle and ctypes.get_last_error() == _ERROR_ALREADY_EXISTS)
        if self.already_running and self._handle:
            _kernel32.CloseHandle(self._handle)
            self._handle = None

    def release(self) -> None:
        if self._handle:
            _kernel32.CloseHandle(self._handle)
            self._handle = None


class AppController:
    """Coordinates global hotkey, screen capture, RGB mapping, and COL08 streaming."""

    def __init__(
        self,
        settings_path: Optional[Path] = None,
        on_status_change: Optional[Callable[[AppStatus], None]] = None,
        enable_hotkey: bool = True,
    ) -> None:
        self._settings_path = settings_path
        self.settings: AppSettings = load_settings(settings_path)
        self._on_status_change = on_status_change
        self._enable_hotkey = enable_hotkey

        self._state_lock = threading.RLock()
        self._status = AppStatus()
        self._monitors: List[MonitorInfo] = enumerate_monitors()

        self._analyzer = ScreenColorAnalyzer(
            cols=6, rows=3, colour_sensitivity=self.settings.colour_sensitivity
        )
        self._mapper = KeyboardRgbMapper(
            MapperConfig(
                brightness=self.settings.brightness,
                colour_intensity=self.settings.colour_intensity,
                transition_smoothness=self.settings.transition_smoothness,
                enable_region_analysis=self.settings.enable_region_analysis,
                auto_brightness=self.settings.auto_brightness,
            )
        )

        self._hid: Optional[K617HidController] = None
        self._capturer: Optional[ScreenCapturer] = None
        self._pending_monitor: Optional[int] = None

        self._worker_stop = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None

        self._hotkey_thread: Optional[threading.Thread] = None
        self._hotkey_tid: Optional[int] = None
        self._hotkey_ready = threading.Event()
        self._exiting = False
        self._on_exit_request: Optional[Callable[[], None]] = None
        self._exit_event = _kernel32.CreateEventW(None, True, False, _EXIT_EVENT_NAME)
        if self._exit_event:
            _kernel32.ResetEvent(self._exit_event)
        self._shutdown_lock = threading.Lock()
        self._shutdown_done = False

    def set_exit_handler(self, callback: Optional[Callable[[], None]]) -> None:
        """Register callback invoked when an external graceful-exit signal arrives."""
        self._on_exit_request = callback

    def start(self) -> None:
        """Start the global hotkey listener (without activating Movie Mode yet)."""
        if self._enable_hotkey and self._hotkey_thread is None:
            self._hotkey_ready.clear()
            self._hotkey_thread = threading.Thread(
                target=self._hotkey_loop, name="K617HotkeyThread", daemon=True
            )
            self._hotkey_thread.start()
            self._hotkey_ready.wait(timeout=2.0)

    def get_monitors(self, refresh: bool = False) -> List[MonitorInfo]:
        if refresh or not self._monitors:
            self._monitors = enumerate_monitors()
        return list(self._monitors)

    def get_status(self) -> AppStatus:
        with self._state_lock:
            return AppStatus(
                active=self._status.active,
                hid_state=self._status.hid_state,
                firmware_version=self._status.firmware_version,
                capture_fps=self._status.capture_fps,
                effective_brightness=self._status.effective_brightness,
                capture_backend=self._status.capture_backend,
                drm_active=self._status.drm_active,
                error_message=self._status.error_message,
                hotkey_registered=self._status.hotkey_registered,
                key_rgb=dict(self._status.key_rgb),
            )

    def update_settings(self, **changes) -> Tuple[bool, str]:
        """Apply setting changes live and persist them to disk."""
        with self._state_lock:
            new_cfg = AppSettings(**vars(self.settings))
            for k, v in changes.items():
                if hasattr(new_cfg, k):
                    setattr(new_cfg, k, v)

            # Validate shortcut before committing
            if "shortcut" in changes:
                try:
                    _, _, canon = parse_hotkey(new_cfg.shortcut)
                    new_cfg.shortcut = canon
                except ValueError as exc:
                    return False, str(exc)

            # Handle Windows startup registry change safely
            if "start_with_windows" in changes and changes["start_with_windows"] != self.settings.start_with_windows:
                try:
                    set_windows_startup(new_cfg.start_with_windows)
                except OSError as exc:
                    return False, f"Failed to update Windows startup setting: {exc}"

            old_shortcut = self.settings.shortcut
            old_monitor = self.settings.monitor_index
            self.settings = new_cfg
            save_settings(self.settings, self._settings_path)

            # Sync live analyzer & mapper parameters immediately
            self._analyzer.colour_sensitivity = self.settings.colour_sensitivity
            self._mapper.config.brightness = self.settings.brightness
            self._mapper.config.colour_intensity = self.settings.colour_intensity
            self._mapper.config.transition_smoothness = self.settings.transition_smoothness
            self._mapper.config.enable_region_analysis = self.settings.enable_region_analysis
            self._mapper.config.auto_brightness = self.settings.auto_brightness

            if self._capturer is not None and self.settings.monitor_index != old_monitor:
                self._pending_monitor = self.settings.monitor_index

        if self._enable_hotkey and self.settings.shortcut != old_shortcut and self._hotkey_tid:
            _user32.PostThreadMessageW(self._hotkey_tid, _WM_APP_RELOAD_HOTKEY, 0, 0)

        self._notify()
        return True, ""

    def toggle_movie_mode(self) -> bool:
        """Toggle Movie Mode ON or OFF. Returns new active state."""
        with self._state_lock:
            if self._status.active:
                self.stop_movie_mode()
                return False
            self.start_movie_mode()
            return self._status.active

    def start_movie_mode(self) -> bool:
        """Activate Movie Mode, snapshot 0xB6 profile, and begin COL08 streaming."""
        with self._state_lock:
            if self._status.active:
                return True
            if self._exiting:
                return False

            if is_redragon_app_running():
                self._status.error_message = (
                    "Official Redragon software is currently open. Close it before activating Movie Mode."
                )
                self._status.hid_state = "Blocked (Redragon app open)"
                self._notify()
                return False

            try:
                hid = K617HidController(acquire_writer_lock=True)
            except HidDeviceError as exc:
                self._status.error_message = str(exc)
                self._status.hid_state = "Writer locked"
                self._notify()
                return False

            if not hid.connect():
                hid.close()
                self._status.error_message = "Redragon K617 Fizz not found on USB. Check cable connection."
                self._status.hid_state = "Disconnected"
                self._notify()
                return False

            try:
                hid.snapshot_profile()
            except HidDeviceError as exc:
                hid.close()
                self._status.error_message = f"Failed to snapshot original lighting profile: {exc}"
                self._status.hid_state = "Error"
                self._notify()
                return False

            self._hid = hid
            self._capturer = ScreenCapturer(monitor_index=self.settings.monitor_index)
            self._analyzer.reset()
            self._mapper.reset()
            self._worker_stop.clear()

            self._status.active = True
            self._status.hid_state = "Connected (COL08)"
            self._status.firmware_version = hid.firmware_version
            self._status.error_message = ""
            self._status.drm_active = False

            self._worker_thread = threading.Thread(
                target=self._stream_loop, name="K617MovieStream", daemon=True
            )
            self._worker_thread.start()

        self._notify()
        return True

    def stop_movie_mode(self) -> None:
        """Stop streaming, restore original 0xB6 profile, and release HID/capture handles."""
        worker: Optional[threading.Thread]
        with self._state_lock:
            if not self._status.active and self._worker_thread is None:
                return
            self._worker_stop.set()
            worker = self._worker_thread
            self._worker_thread = None

        if worker and worker.is_alive() and threading.current_thread() is not worker:
            worker.join(timeout=2.5)

        with self._state_lock:
            if self._capturer is not None:
                self._capturer.close()
                self._capturer = None
            if self._hid is not None:
                self._hid.close()  # Automatically calls restore_profile() and releases mutex/handles
                self._hid = None

            self._status.active = False
            self._status.hid_state = "Idle (Redragon restored)"
            self._status.capture_fps = 0.0
            self._status.effective_brightness = 0.0
            self._status.drm_active = False
            self._status.key_rgb = {k.slot: (0, 0, 0) for k in KEYS}

        self._notify()

    def shutdown(self) -> None:
        """Cleanly stop Movie Mode, restore lighting, and stop hotkey thread (idempotent)."""
        with self._shutdown_lock:
            if self._shutdown_done:
                return
            self._shutdown_done = True
        with self._state_lock:
            self._exiting = True
        self.stop_movie_mode()
        if self._hotkey_tid:
            _user32.PostThreadMessageW(self._hotkey_tid, _WM_QUIT, 0, 0)
        if self._hotkey_thread and self._hotkey_thread.is_alive():
            self._hotkey_thread.join(timeout=1.5)
        self._hotkey_thread = None
        if self._exit_event:
            _kernel32.CloseHandle(self._exit_event)
            self._exit_event = None
        self._hotkey_tid = None

    def _stream_loop(self) -> None:
        t_fps_win = time.perf_counter()
        fps_frames = 0
        last_reconnect_attempt = 0.0
        last_analysis: Optional[FrameAnalysis] = None

        while not self._worker_stop.is_set():
            t_frame = time.perf_counter()
            fps_target = max(10, min(24, self.settings.fps))
            interval = 1.0 / fps_target

            with self._state_lock:
                hid = self._hid
                capturer = self._capturer
                pending_monitor = self._pending_monitor
                self._pending_monitor = None

            if hid is None or capturer is None:
                break

            if pending_monitor is not None:
                capturer.select_monitor(pending_monitor)

            # Handle unexpected USB disconnection & automatic reconnection
            if not hid.connected:
                now = time.perf_counter()
                if now - last_reconnect_attempt >= 1.0:
                    last_reconnect_attempt = now
                    if hid.connect():
                        try:
                            if not hid.has_profile_snapshot:
                                hid.snapshot_profile()
                            with self._state_lock:
                                self._status.hid_state = "Reconnected (COL08)"
                                self._status.firmware_version = hid.firmware_version
                                self._status.error_message = ""
                        except HidDeviceError:
                            pass
                    else:
                        with self._state_lock:
                            self._status.hid_state = "Disconnected — waiting..."
                            self._status.error_message = "K617 Fizz disconnected. Waiting for USB reconnection..."
                        self._notify()
                self._worker_stop.wait(0.25)
                continue

            # Capture screen frame
            frame = capturer.capture(timeout_ms=max(8, int(interval * 1000)))
            if frame is None:
                if capturer.access_denied:
                    with self._state_lock:
                        self._status.error_message = (
                            "Screen capture blocked (UAC/lock screen or desktop access denied)."
                        )
                        self._status.capture_fps = 0.0
                    self._notify()
                    self._worker_stop.wait(0.5)
                else:
                    self._worker_stop.wait(0.05)
                continue

            # Analyze colours & brightness
            analysis = self._analyzer.analyze(frame.rgb, protected_masked=frame.protected_masked)
            if analysis.drm_suspected and last_analysis is not None:
                mapped = self._mapper.map_frame(analysis, now=t_frame)
                drm_flag = True
                err_msg = "DRM-protected video detected — retaining previous lighting."
            else:
                last_analysis = analysis
                mapped = self._mapper.map_frame(analysis, now=t_frame)
                drm_flag = analysis.drm_suspected
                err_msg = ""

            # Transmit volatile COL08 frame
            pkt = self._mapper.to_hid_packet(mapped)
            sent_ok = hid.send_volatile_frame(pkt)

            fps_frames += 1
            now = time.perf_counter()
            dt_win = now - t_fps_win
            with self._state_lock:
                self._status.key_rgb = mapped.key_rgb
                self._status.effective_brightness = mapped.effective_brightness
                self._status.capture_backend = frame.backend
                self._status.drm_active = drm_flag
                self._status.error_message = err_msg if sent_ok else "K617 Fizz disconnected during update."
                self._status.hid_state = "Streaming (COL08)" if sent_ok else "Disconnected — waiting..."
                if dt_win >= 0.5:
                    self._status.capture_fps = fps_frames / dt_win
                    fps_frames = 0
                    t_fps_win = now
            self._notify()

            elapsed = time.perf_counter() - t_frame
            wait_sec = interval - elapsed
            if wait_sec > 0.001:
                self._worker_stop.wait(wait_sec)

    def _hotkey_loop(self) -> None:
        self._hotkey_tid = _kernel32.GetCurrentThreadId()
        registered = False

        def register_current() -> None:
            nonlocal registered
            if registered:
                _user32.UnregisterHotKey(None, _HOTKEY_ID)
                registered = False
            try:
                mods, vk, _ = parse_hotkey(self.settings.shortcut)
                ok = bool(_user32.RegisterHotKey(None, _HOTKEY_ID, mods, vk))
                registered = ok
                with self._state_lock:
                    self._status.hotkey_registered = ok
                    if not ok:
                        self._status.error_message = (
                            f"Could not register global shortcut '{self.settings.shortcut}' (already in use)."
                        )
            except ValueError as exc:
                with self._state_lock:
                    self._status.hotkey_registered = False
                    self._status.error_message = str(exc)
            self._notify()

        register_current()
        self._hotkey_ready.set()

        msg = wintypes.MSG()
        handles = (ctypes.c_void_p * 1)(self._exit_event) if self._exit_event else None
        while True:
            while _user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, _PM_REMOVE):
                if msg.message == _WM_QUIT:
                    break
                if msg.message == _WM_HOTKEY and msg.wParam == _HOTKEY_ID:
                    self.toggle_movie_mode()
                elif msg.message == _WM_APP_RELOAD_HOTKEY:
                    register_current()
            else:
                if handles is not None:
                    wait_res = _user32.MsgWaitForMultipleObjects(
                        1, handles, False, 0xFFFFFFFF, _QS_ALLINPUT
                    )
                    if wait_res == 0:
                        if not self._exiting:
                            cb = self._on_exit_request
                            if cb is not None:
                                try:
                                    cb()
                                except Exception:
                                    self.shutdown()
                            else:
                                self.shutdown()
                        break
                    continue
                ret = _user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                if msg.message == _WM_HOTKEY and msg.wParam == _HOTKEY_ID:
                    self.toggle_movie_mode()
                elif msg.message == _WM_APP_RELOAD_HOTKEY:
                    register_current()
                continue
            break

        if registered:
            _user32.UnregisterHotKey(None, _HOTKEY_ID)
        with self._state_lock:
            self._status.hotkey_registered = False

    def _notify(self) -> None:
        if self._on_status_change:
            try:
                self._on_status_change(self.get_status())
            except Exception:
                pass