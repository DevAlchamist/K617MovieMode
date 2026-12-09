"""Automated integration & safety verification for Phase E & F."""

from pathlib import Path
import tempfile
import time

from movie_mode.app_controller import AppController, SingleInstanceGuard
from movie_mode.hid_controller import K617HidController
from movie_mode.settings import (
    AppSettings,
    is_windows_startup_enabled,
    load_settings,
    parse_hotkey,
    save_settings,
    set_windows_startup,
)
from movie_mode.ui import MovieModeApp


def test_settings_and_startup() -> None:
    print("[1/6] Testing settings persistence, hotkey parser, and Windows startup...")
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "settings.json"
        s = AppSettings(
            shortcut="Ctrl+Shift+M",
            fps=24,
            monitor_index=0,
            brightness=0.72,
            colour_intensity=1.3,
            colour_sensitivity=1.2,
            transition_smoothness=0.5,
            enable_region_analysis=False,
            auto_brightness=True,
            start_minimized=True,
            start_with_windows=False,
            always_on_top=True,
        )
        save_settings(s, p)
        loaded = load_settings(p)
        assert loaded == s, f"Mismatch: {loaded} != {s}"

    mods, vk, canon = parse_hotkey("ctrl + alt + m")
    assert canon == "Ctrl+Alt+M" and vk == ord("M")
    try:
        parse_hotkey("M")
        raise AssertionError("Expected ValueError for modifier-less hotkey")
    except ValueError:
        pass

    orig_startup = is_windows_startup_enabled()
    set_windows_startup(True)
    assert is_windows_startup_enabled() is True
    set_windows_startup(False)
    assert is_windows_startup_enabled() is False
    if orig_startup:
        set_windows_startup(True)
    print("  PASS: Settings persistence, hotkey parser, and HKCU Run toggle verified.")


def test_single_instance() -> None:
    print("[2/6] Testing single-instance mutex guard...")
    g1 = SingleInstanceGuard()
    assert not g1.already_running
    g2 = SingleInstanceGuard()
    assert g2.already_running
    g2.release()
    g1.release()
    print("  PASS: Single-instance guard prevents duplicate background writers.")


def test_hotkey_and_on_off_and_exit() -> None:
    print("[3/6] Testing global hotkey, ON/OFF transitions, flash safety, and exit restore...")
    with K617HidController() as ref_kb:
        b6_orig = ref_kb.snapshot_profile()
        bc_orig = ref_kb.read_page_1024(0x89, 0xBC)

    with tempfile.TemporaryDirectory() as td:
        cfg_path = Path(td) / "settings.json"
        ctrl = AppController(settings_path=cfg_path, enable_hotkey=True)
        ctrl.start()
        time.sleep(0.2)
        st = ctrl.get_status()
        assert st.hotkey_registered, f"Hotkey failed to register: {st.error_message}"

        # Live shortcut change test
        ok, err = ctrl.update_settings(shortcut="Ctrl+Shift+K")
        assert ok, err
        time.sleep(0.2)
        assert ctrl.get_status().hotkey_registered
        ok, err = ctrl.update_settings(shortcut="Ctrl+Alt+M")
        assert ok, err

        # Turn ON
        assert ctrl.toggle_movie_mode() is True
        time.sleep(0.8)
        st_on = ctrl.get_status()
        assert st_on.active is True and st_on.firmware_version == 0x0103

        # Turn OFF (must restore original lighting & release HID handles)
        assert ctrl.toggle_movie_mode() is False
        st_off = ctrl.get_status()
        assert st_off.active is False and ctrl._hid is None

        # Turn ON again, then test shutdown() while active
        assert ctrl.start_movie_mode() is True
        time.sleep(0.6)
        ctrl.shutdown()
        assert ctrl.get_status().active is False and ctrl._hid is None

    with K617HidController() as ref_kb:
        b6_after = ref_kb.read_page_1024(0x83, 0xB6)[:136]
        bc_after = ref_kb.read_page_1024(0x89, 0xBC)
        assert b6_after == b6_orig, "0xB6 persistent profile changed unexpectedly!"
        assert bc_after == bc_orig, "0xBC persistent matrix changed unexpectedly!"
    print("  PASS: Hotkey, ON/OFF, shutdown restore, and zero flash writes verified.")


def test_disconnect_reconnect() -> None:
    print("[4/6] Testing HID disconnection & automatic reconnection...")
    with tempfile.TemporaryDirectory() as td:
        ctrl = AppController(settings_path=Path(td) / "settings.json", enable_hotkey=False)
        ctrl.start()
        assert ctrl.start_movie_mode() is True
        time.sleep(0.4)

        # Simulate handle invalidation (unexpected USB drop) while streaming loop is active
        with ctrl._hid._lock:
            ctrl._hid._close_handles_unlocked()
        assert not ctrl._hid.connected

        # Wait up to 2.5s for streaming loop to detect & reconnect
        reconnected = False
        for _ in range(25):
            time.sleep(0.1)
            if ctrl._hid and ctrl._hid.connected:
                reconnected = True
                break
        assert reconnected, f"Failed to reconnect: {ctrl.get_status()}"
        ctrl.shutdown()
    print("  PASS: Streaming loop recovered from simulated handle drop and reconnected cleanly.")


def test_ui_minimized_and_visible() -> None:
    print("[5/6] Testing UI startup (--minimized) and tray/exit lifecycle...")
    with tempfile.TemporaryDirectory() as td:
        ctrl = AppController(settings_path=Path(td) / "settings.json", enable_hotkey=False)
        app = MovieModeApp(ctrl, start_minimized=True)
        assert app.root.state() == "withdrawn"
        app.root.after(600, app.exit_app)
        app.run()

    print("[6/6] Testing floating UI visible render + toggle + exit...")
    with tempfile.TemporaryDirectory() as td:
        ctrl = AppController(settings_path=Path(td) / "settings.json", enable_hotkey=False)
        app = MovieModeApp(ctrl, start_minimized=False)
        assert app.root.state() == "normal"
        app.root.after(250, ctrl.toggle_movie_mode)
        app.root.after(750, app.exit_app)
        app.run()
        assert ctrl.get_status().active is False
    print("  PASS: Both minimized-to-tray and floating UI lifecycles exited cleanly.")


if __name__ == "__main__":
    test_settings_and_startup()
    test_single_instance()
    test_hotkey_and_on_off_and_exit()
    test_disconnect_reconnect()
    test_ui_minimized_and_visible()
    print("\nALL PHASE E/F INTEGRATION TESTS PASSED!")
