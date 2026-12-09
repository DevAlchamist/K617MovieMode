"""Phase C & D Test & Visual Keyboard Preview (with optional COL08 hardware output)."""

import argparse
import ctypes
from ctypes import wintypes
import time
from typing import Iterator, Optional, Tuple
import cv2
import numpy as np

from movie_mode.color_analysis import FrameAnalysis, ScreenColorAnalyzer
from movie_mode.hid_controller import K617HidController, is_redragon_app_running
from movie_mode.keymap import KEYS
from movie_mode.rgb_mapper import KeyboardRgbMapper, MapperConfig
from movie_mode.screen_capture import CapturedFrame, ScreenCapturer


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.GetCurrentProcess.restype = wintypes.HANDLE
_k32.GetProcessTimes.restype = wintypes.BOOL
_k32.GetProcessTimes.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(_FILETIME),
    ctypes.POINTER(_FILETIME),
    ctypes.POINTER(_FILETIME),
    ctypes.POINTER(_FILETIME),
]
_psapi = ctypes.WinDLL("psapi", use_last_error=True)
_psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
_psapi.GetProcessMemoryInfo.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(_PROCESS_MEMORY_COUNTERS),
    wintypes.DWORD,
]


def _get_cpu_sec() -> float:
    c, e, k, u = _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME()
    _k32.GetProcessTimes(_k32.GetCurrentProcess(), ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u))
    return (((k.dwHighDateTime << 32) | k.dwLowDateTime) + ((u.dwHighDateTime << 32) | u.dwLowDateTime)) * 1e-7


def _get_ram_mb() -> float:
    pmc = _PROCESS_MEMORY_COUNTERS()
    pmc.cb = ctypes.sizeof(pmc)
    _psapi.GetProcessMemoryInfo(_k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
    return pmc.WorkingSetSize / (1024.0 * 1024.0)


# Exact key widths (in relative units) to draw a proportional 61-key layout preview
_KEY_WIDTHS = {
    "Backspace": 2.0,
    "Tab": 1.5,
    "\\": 1.5,
    "CapsLock": 1.75,
    "Enter": 2.25,
    "LShift": 2.25,
    "RShift": 2.75,
    "LCtrl": 1.25,
    "LWin": 1.25,
    "LAlt": 1.25,
    "Space": 6.25,
    "RAlt": 1.25,
    "Fn": 1.25,
    "App": 1.25,
    "RCtrl": 1.25,
}


def make_demo_scenes() -> Iterator[Tuple[str, np.ndarray, bool]]:
    """Generate 96x54 test scenes including spatial gradient & movie scenarios."""
    h, w = 54, 96
    xs = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
    ys = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]

    # 1. Spatial test: Blue left -> Orange right
    lr = np.zeros((h, w, 3), dtype=np.float32)
    lr[:, :, 0] = 20 + 225 * xs
    lr[:, :, 1] = 100 + 40 * (1.0 - np.abs(xs - 0.5) * 2.0)
    lr[:, :, 2] = 240 * (1.0 - xs) + 15 * xs
    yield ("Spatial (Blue Left / Orange Right)", np.clip(lr, 0, 255).astype(np.uint8), False)

    # 2. Underwater
    uw = np.zeros((h, w, 3), dtype=np.float32)
    uw[:, :, 0] = 10 + 40 * (1.0 - ys)
    uw[:, :, 1] = 120 + 95 * (1.0 - ys) * (0.4 + 0.6 * xs)
    uw[:, :, 2] = 175 + 75 * (1.0 - ys)
    yield ("Underwater (Blue/Cyan)", np.clip(uw, 0, 255).astype(np.uint8), False)

    # 3. Sunset
    sun = np.zeros((h, w, 3), dtype=np.float32)
    sun[:38, :, 0] = 245 - 35 * xs
    sun[:38, :, 1] = 70 + 135 * (1.0 - ys[:38, :])
    sun[:38, :, 2] = 20 + 25 * xs
    sun[38:, :, :] = 18
    yield ("Sunset (Orange/Red/Gold)", np.clip(sun, 0, 255).astype(np.uint8), False)

    # 4. Forest
    forest = np.zeros((h, w, 3), dtype=np.float32)
    forest[:, :, 0] = 35 + 45 * xs
    forest[:, :, 1] = 135 + 65 * np.sin(xs * np.pi)
    forest[:, :, 2] = 28 + 20 * (1.0 - ys)
    yield ("Forest (Green/Earth)", np.clip(forest, 0, 255).astype(np.uint8), False)

    # 5. Night
    night = np.zeros((h, w, 3), dtype=np.float32)
    night[:, :, 0] = 10 + 12 * xs
    night[:, :, 1] = 18 + 18 * (1.0 - ys)
    night[:, :, 2] = 42 + 28 * (1.0 - ys)
    yield ("Night (Dark Blue)", np.clip(night, 0, 255).astype(np.uint8), False)

    # 6. Explosion
    r2 = (xs - 0.5) ** 2 + (ys - 0.5) ** 2
    blast = np.exp(-r2 * 10.0)
    exp = np.zeros((h, w, 3), dtype=np.float32)
    exp[:, :, 0] = 80 + 175 * blast
    exp[:, :, 1] = 35 + 195 * np.power(blast, 1.3)
    exp[:, :, 2] = 15 + 140 * np.power(blast, 2.0)
    yield ("Explosion (Bright Flash)", np.clip(exp, 0, 255).astype(np.uint8), False)

    # 7. Snow
    snow = np.zeros((h, w, 3), dtype=np.float32)
    snow[:, :, 0] = 215 + 30 * (1.0 - ys)
    snow[:, :, 1] = 225 + 25 * (1.0 - ys)
    snow[:, :, 2] = 240 + 15 * (1.0 - ys)
    yield ("Snow (White/Cool Blue)", np.clip(snow, 0, 255).astype(np.uint8), False)


def render_keyboard_and_screen(
    screen_rgb: np.ndarray,
    key_rgb: dict,
    fps: float,
    latency_ms: float,
    brightness: float,
    hw_enabled: bool,
    status_text: str,
) -> np.ndarray:
    """Render side-by-side screen capture and 61-key K617 Fizz RGB preview."""
    W, H = 1060, 340
    canvas = np.full((H, W, 3), 20, dtype=np.uint8)

    # Left panel: Captured screen
    scr_bgr = cv2.resize(screen_rgb[:, :, ::-1], (416, 234), interpolation=cv2.INTER_NEAREST)
    canvas[54:288, 20:436] = scr_bgr
    cv2.rectangle(canvas, (20, 54), (436, 288), (70, 70, 70), 1)
    cv2.putText(canvas, "Captured Screen", (20, 44), cv2.FONT_HERSHEY_SIMPLEX, 0.50, (200, 200, 200), 1, cv2.LINE_AA)

    # Right panel: 61-key K617 physical layout
    kb_x0, kb_y0 = 460, 62
    unit = 38.0
    gap = 4
    rows_def = [KEYS[0:14], KEYS[14:28], KEYS[28:41], KEYS[41:53], KEYS[53:61]]
    cv2.putText(canvas, "Redragon K617 Fizz (61-Key Output Preview)", (kb_x0, 44),
                cv2.FONT_HERSHEY_SIMPLEX, 0.50, (200, 200, 200), 1, cv2.LINE_AA)

    for r_idx, row_keys in enumerate(rows_def):
        cur_x = float(kb_x0)
        y1 = int(kb_y0 + r_idx * (unit + gap))
        y2 = int(y1 + unit)
        for k in row_keys:
            kw = _KEY_WIDTHS.get(k.name, 1.0) * unit + (_KEY_WIDTHS.get(k.name, 1.0) - 1.0) * gap
            x1 = int(round(cur_x))
            x2 = int(round(cur_x + kw))
            r, g, b = key_rgb.get(k.slot, (0, 0, 0))
            cv2.rectangle(canvas, (x1, y1), (x2, y2), (b, g, r), -1)
            cv2.rectangle(canvas, (x1, y1), (x2, y2), (65, 65, 65), 1)
            luma = 0.2126 * r + 0.7152 * g + 0.0722 * b
            txt_c = (15, 15, 15) if luma > 135 else (235, 235, 235)
            lbl = k.name if len(k.name) <= 5 else k.name[:4]
            cv2.putText(canvas, lbl, (x1 + 4, y1 + 23), cv2.FONT_HERSHEY_SIMPLEX, 0.34, txt_c, 1, cv2.LINE_AA)
            cur_x += kw + gap

    # Status bar
    hw_lbl = "HARDWARE ON (COL08)" if hw_enabled else "PREVIEW ONLY"
    hdr = f"Phase C/D | {hw_lbl} | FPS: {fps:.1f} | Latency: {latency_ms:.2f}ms | Bright: {brightness*100:.0f}%"
    cv2.putText(canvas, hdr, (20, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (235, 235, 235), 1, cv2.LINE_AA)
    cv2.putText(canvas, status_text, (20, 318), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (140, 200, 255), 1, cv2.LINE_AA)
    return canvas


def run_benchmark(args: argparse.Namespace) -> None:
    analyzer = ScreenColorAnalyzer(cols=args.cols, rows=args.rows, colour_sensitivity=args.sensitivity)
    mapper = KeyboardRgbMapper(
        MapperConfig(
            brightness=args.brightness,
            colour_intensity=args.intensity,
            transition_smoothness=args.smoothness,
            enable_region_analysis=not args.no_regions,
        )
    )
    scenes = list(make_demo_scenes())

    print("=== Phase C/D Scene Mapping Check ===")
    for name, rgb, drm in scenes:
        mapper.reset()
        an = analyzer.analyze(rgb, protected_masked=drm)
        mapped = mapper.map_frame(an)
        esc_rgb = mapped.key_rgb[1]
        g_rgb = mapped.key_rgb[33]
        enter_rgb = mapped.key_rgb[81]
        print(
            f"  [{name:34s}] Esc={esc_rgb} G={g_rgb} Enter={enter_rgb} "
            f"eff_bright={mapped.effective_brightness:.2f} map={mapped.map_ms:.2f}ms"
        )

    kb = None
    prof_before = None
    bc_before = None
    if args.hardware:
        if is_redragon_app_running():
            print("WARNING: Official Redragon software is running; close it before hardware output.")
        kb = K617HidController()
        if not kb.connect():
            kb.close()
            raise RuntimeError("K617 Fizz HID interface not found.")
        prof_before = kb.snapshot_profile()
        bc_before = kb.read_page_1024(0x89, 0xBC)
        print(f"Connected K617 Fizz (FW=0x{kb.firmware_version:04X}) for hardware output.")

    capturer = ScreenCapturer(monitor_index=args.monitor)
    try:
        test_cap = capturer.capture(timeout_ms=50)
        offline_mode = test_cap is None and capturer.access_denied
        if offline_mode:
            print("Live desktop capture unavailable in isolated desktop; benchmarking pipeline with synthetic frames...")

        t0 = time.perf_counter()
        cpu0 = _get_cpu_sec()
        interval = 1.0 / args.fps
        total_frames = max(1, int(args.fps * args.seconds))
        cap_ms, an_ms, map_ms, hid_ms = [], [], [], []
        ok_hid = 0

        for idx in range(total_frames):
            t_frame = time.perf_counter()
            if offline_mode:
                _, rgb, drm = scenes[(idx // max(1, int(args.fps))) % len(scenes)]
                fr = CapturedFrame(rgb=rgb, protected_masked=drm, timed_out=False, capture_ms=0.0, backend="demo")
            else:
                fr = capturer.capture(timeout_ms=16)
                if fr is None:
                    continue

            an = analyzer.analyze(fr.rgb, protected_masked=fr.protected_masked)
            mapped = mapper.map_frame(an, now=t_frame)

            if kb is not None:
                pkt = mapper.to_hid_packet(mapped)
                th0 = time.perf_counter()
                if kb.send_volatile_frame(pkt):
                    ok_hid += 1
                hid_ms.append((time.perf_counter() - th0) * 1000.0)

            cap_ms.append(fr.capture_ms)
            an_ms.append(an.analysis_ms)
            map_ms.append(mapped.map_ms)

            rem = interval - (time.perf_counter() - t_frame)
            if rem > 0:
                time.sleep(rem)

        elapsed = time.perf_counter() - t0
        cpu_pct = ((_get_cpu_sec() - cpu0) / max(1e-6, elapsed)) * 100.0
        n = max(1, len(map_ms))
        print(
            f"Pipeline benchmark ({'HARDWARE COL08' if kb else 'PREVIEW'}): {n} frames in {elapsed:.2f}s "
            f"({n/elapsed:.1f} FPS) | cap={sum(cap_ms)/n:.2f}ms analysis={sum(an_ms)/n:.2f}ms "
            f"map={sum(map_ms)/n:.2f}ms"
            + (f" hid={sum(hid_ms)/max(1,len(hid_ms)):.2f}ms ({ok_hid}/{n} ok)" if kb else "")
            + f" | CPU={cpu_pct:.2f}% | RAM={_get_ram_mb():.1f}MB"
        )

        if kb is not None:
            prof_after = kb.read_page_1024(0x83, 0xB6)[:136]
            bc_after = kb.read_page_1024(0x89, 0xBC)
            print("Persistent 0xB6 unchanged:", prof_after == prof_before)
            print("Persistent 0xBC unchanged:", bc_after == bc_before)
            print("Original profile restored:", kb.restore_profile())
    finally:
        capturer.close()
        if kb is not None:
            kb.close()


def run_preview(args: argparse.Namespace) -> None:
    analyzer = ScreenColorAnalyzer(cols=args.cols, rows=args.rows, colour_sensitivity=args.sensitivity)
    mapper = KeyboardRgbMapper(
        MapperConfig(
            brightness=args.brightness,
            colour_intensity=args.intensity,
            transition_smoothness=args.smoothness,
            enable_region_analysis=not args.no_regions,
        )
    )
    scenes = list(make_demo_scenes())

    kb = None
    if args.hardware:
        if is_redragon_app_running():
            print("WARNING: Official Redragon software is running; close it to avoid competing writers.")
        kb = K617HidController()
        if not kb.connect():
            kb.close()
            raise RuntimeError("K617 Fizz HID interface not found.")
        kb.snapshot_profile()

    capturer = None if args.demo else ScreenCapturer(monitor_index=args.monitor)
    interval = 1.0 / args.fps
    last_rgb = np.zeros((54, 96, 3), dtype=np.uint8)
    idx = 0
    t_win = time.perf_counter()
    frames_win = 0
    disp_fps = 0.0

    try:
        while True:
            t_start = time.perf_counter()
            if args.demo:
                name, rgb, drm = scenes[(idx // max(1, int(args.fps * 2.5))) % len(scenes)]
                fr = CapturedFrame(rgb=rgb, protected_masked=drm, timed_out=False, capture_ms=0.0, backend="demo")
                note = f"Demo Scene: {name} | Press Q or ESC to exit"
            else:
                fr = capturer.capture(timeout_ms=16)
                note = "Press Q or ESC to exit"
                if fr is None:
                    if capturer.access_denied:
                        note = "Capture unavailable (ACCESS_DENIED)"
                    fr = CapturedFrame(rgb=last_rgb, protected_masked=False, timed_out=True, capture_ms=0.0, backend="none")
                else:
                    last_rgb = fr.rgb

            an = analyzer.analyze(fr.rgb, protected_masked=fr.protected_masked)
            mapped = mapper.map_frame(an, now=t_start)
            hid_dt = 0.0
            if kb is not None:
                th0 = time.perf_counter()
                if not kb.send_volatile_frame(mapper.to_hid_packet(mapped)):
                    kb.connect()
                hid_dt = (time.perf_counter() - th0) * 1000.0

            if an.drm_suspected:
                note = "DRM / PROTECTED CONTENT DETECTED — holding previous lighting"

            frames_win += 1
            now = time.perf_counter()
            if now - t_win >= 0.5:
                disp_fps = frames_win / (now - t_win)
                t_win = now
                frames_win = 0

            total_lat = fr.capture_ms + an.analysis_ms + mapped.map_ms + hid_dt
            img = render_keyboard_and_screen(
                fr.rgb, mapped.key_rgb, disp_fps, total_lat, mapped.effective_brightness, kb is not None, note
            )
            cv2.imshow("K617 Movie Mode - Phase C/D Preview", img)
            wait_ms = max(1, int(interval * 1000 - (time.perf_counter() - t_start) * 1000))
            if cv2.waitKey(wait_ms) in (27, ord("q"), ord("Q")):
                break
            idx += 1
    finally:
        if capturer is not None:
            capturer.close()
        if kb is not None:
            kb.close()
        cv2.destroyAllWindows()


def main() -> None:
    parser = argparse.ArgumentParser(description="Phase C/D Screen-to-Keyboard RGB Preview & Test")
    parser.add_argument("--monitor", type=int, default=0, help="Monitor index (default: 0)")
    parser.add_argument("--fps", type=float, default=20.0, help="Target FPS (default: 20)")
    parser.add_argument("--cols", type=int, default=6, help="Screen region columns (default: 6)")
    parser.add_argument("--rows", type=int, default=3, help="Screen region rows (default: 3)")
    parser.add_argument("--brightness", type=float, default=0.85, help="User brightness 0.0..1.0")
    parser.add_argument("--intensity", type=float, default=1.15, help="Colour intensity 0.5..2.0")
    parser.add_argument("--sensitivity", type=float, default=1.0, help="Colour sensitivity 0.0..2.5")
    parser.add_argument("--smoothness", type=float, default=0.65, help="Transition smoothness 0.0..1.0")
    parser.add_argument("--no-regions", action="store_true", help="Disable spatial regions (use global colour)")
    parser.add_argument("--hardware", action="store_true", help="Enable live COL08 hardware output")
    parser.add_argument("--demo", action="store_true", help="Run built-in synthetic movie scenes")
    parser.add_argument("--benchmark", action="store_true", help="Run headless benchmark")
    parser.add_argument("--seconds", type=float, default=3.0, help="Benchmark duration in seconds")
    args = parser.parse_args()

    if args.benchmark:
        run_benchmark(args)
    else:
        run_preview(args)


if __name__ == "__main__":
    main()
