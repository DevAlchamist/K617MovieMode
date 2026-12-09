"""Phase B Test & Preview: Screen capture and regional colour analysis (NO HID writes)."""

import argparse
import ctypes
from ctypes import wintypes
import os
import time
from typing import Iterator, Optional, Tuple
import cv2
import numpy as np

from movie_mode.color_analysis import FrameAnalysis, ScreenColorAnalyzer
from movie_mode.screen_capture import CapturedFrame, ScreenCapturer, enumerate_monitors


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


def _ft_to_sec(ft: _FILETIME) -> float:
    return ((ft.dwHighDateTime << 32) | ft.dwLowDateTime) * 1e-7


def get_process_cpu_time_sec() -> float:
    c, e, k, u = _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME()
    _k32.GetProcessTimes(_k32.GetCurrentProcess(), ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u))
    return _ft_to_sec(k) + _ft_to_sec(u)


def get_process_ram_mb() -> float:
    pmc = _PROCESS_MEMORY_COUNTERS()
    pmc.cb = ctypes.sizeof(pmc)
    _psapi.GetProcessMemoryInfo(_k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
    return pmc.WorkingSetSize / (1024.0 * 1024.0)


def make_synthetic_movie_frames() -> Iterator[Tuple[str, np.ndarray, bool]]:
    """Generate representative 96x54 movie scene test frames."""
    h, w = 54, 96
    xs = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
    ys = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]

    # 1. Underwater blue/cyan with dark seafloor
    uw = np.zeros((h, w, 3), dtype=np.float32)
    uw[:, :, 0] = 10 + 40 * (1.0 - ys)
    uw[:, :, 1] = 120 + 95 * (1.0 - ys) * (0.4 + 0.6 * xs)
    uw[:, :, 2] = 175 + 75 * (1.0 - ys)
    yield ("Underwater (Blue/Cyan)", np.clip(uw, 0, 255).astype(np.uint8), False)

    # 2. Sunset gradient (orange/red/yellow sky + dark horizon)
    sun = np.zeros((h, w, 3), dtype=np.float32)
    sun[:62, :, 0] = 245 - 35 * xs
    sun[:62, :, 1] = 70 + 135 * (1.0 - ys[:62, :])
    sun[:62, :, 2] = 20 + 25 * xs
    sun[62:, :, :] = 18
    yield ("Sunset (Orange/Red/Gold)", np.clip(sun, 0, 255).astype(np.uint8), False)

    # 3. 21:9 Letterboxed Forest scene (black top/bottom bars)
    forest = np.zeros((h, w, 3), dtype=np.float32)
    forest[9:45, :, 0] = 35 + 45 * xs
    forest[9:45, :, 1] = 135 + 65 * np.sin(xs * np.pi)
    forest[9:45, :, 2] = 28 + 20 * (1.0 - ys[9:45, :])
    yield ("Forest 21:9 Letterbox", np.clip(forest, 0, 255).astype(np.uint8), False)

    # 4. Night scene
    night = np.zeros((h, w, 3), dtype=np.float32)
    night[:, :, 0] = 10 + 12 * xs
    night[:, :, 1] = 18 + 18 * (1.0 - ys)
    night[:, :, 2] = 42 + 28 * (1.0 - ys)
    yield ("Night (Dark Blue)", np.clip(night, 0, 255).astype(np.uint8), False)

    # 5. Explosion flash
    r2 = (xs - 0.5) ** 2 + (ys - 0.5) ** 2
    blast = np.exp(-r2 * 10.0)
    exp = np.zeros((h, w, 3), dtype=np.float32)
    exp[:, :, 0] = 80 + 175 * blast
    exp[:, :, 1] = 35 + 195 * np.power(blast, 1.3)
    exp[:, :, 2] = 15 + 140 * np.power(blast, 2.0)
    yield ("Explosion (Bright Warm)", np.clip(exp, 0, 255).astype(np.uint8), False)

    # 6. Snow scene
    snow = np.zeros((h, w, 3), dtype=np.float32)
    snow[:, :, 0] = 215 + 30 * (1.0 - ys)
    snow[:, :, 1] = 225 + 25 * (1.0 - ys)
    snow[:, :, 2] = 240 + 15 * (1.0 - ys)
    yield ("Snow (White/Cool Blue)", np.clip(snow, 0, 255).astype(np.uint8), False)

    # 7. DRM black screen
    yield ("DRM Protected Frame", np.zeros((h, w, 3), dtype=np.uint8), True)


def render_preview_image(
    analysis: FrameAnalysis,
    fps: float,
    cpu_pct: float,
    ram_mb: float,
    backend: str,
    status_note: str = "",
) -> np.ndarray:
    """Render a crisp 640x360 BGR preview image of extracted screen regions."""
    W, H = 640, 360
    canvas = np.full((H, W, 3), 24, dtype=np.uint8)

    rows, cols, _ = analysis.region_rgb.shape
    grid_x0, grid_y0 = 20, 48
    grid_w, grid_h = 600, 220
    cw = grid_w // cols
    ch = grid_h // rows

    for r in range(rows):
        for c in range(cols):
            R, G, B = [int(max(0, min(255, round(v)))) for v in analysis.region_rgb[r, c]]
            x1 = grid_x0 + c * cw
            y1 = grid_y0 + r * ch
            x2 = x1 + cw - 4
            y2 = y1 + ch - 4
            cv2.rectangle(canvas, (x1, y1), (x2, y2), (B, G, R), -1)
            cv2.rectangle(canvas, (x1, y1), (x2, y2), (55, 55, 55), 1)
            luma = 0.2126 * R + 0.7152 * G + 0.0722 * B
            txt_col = (20, 20, 20) if luma > 140 else (235, 235, 235)
            cv2.putText(canvas, f"{R},{G},{B}", (x1 + 6, y1 + ch // 2 + 4),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.36, txt_col, 1, cv2.LINE_AA)

    # Header bar
    hdr = f"Phase B Preview | Backend: {backend.upper()} | Capture FPS: {fps:.1f} | CPU: {cpu_pct:.1f}% | RAM: {ram_mb:.1f} MB"
    cv2.putText(canvas, hdr, (20, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.50, (230, 230, 230), 1, cv2.LINE_AA)

    # Dominant swatch + Brightness / Contrast metrics
    dr, dg, db = analysis.dominant_rgb
    cv2.rectangle(canvas, (20, 286), (96, 338), (db, dg, dr), -1)
    cv2.rectangle(canvas, (20, 286), (96, 338), (180, 180, 180), 1)
    cv2.putText(canvas, f"Dominant: ({dr}, {dg}, {db})", (110, 304),
                cv2.FONT_HERSHEY_SIMPLEX, 0.50, (230, 230, 230), 1, cv2.LINE_AA)
    cv2.putText(
        canvas,
        f"Bright: {analysis.avg_brightness*100:.0f}%  Peak: {analysis.peak_brightness*100:.0f}%  "
        f"Contrast: {analysis.contrast*100:.0f}%  Crop: {analysis.letterbox_crop}",
        (110, 330), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (190, 190, 190), 1, cv2.LINE_AA,
    )
    if analysis.drm_suspected or status_note:
        msg = "DRM / PROTECTED CONTENT DETECTED" if analysis.drm_suspected else status_note
        cv2.putText(canvas, msg, (20, 353), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (80, 180, 255), 1, cv2.LINE_AA)
    else:
        cv2.putText(canvas, "Press Q or ESC to exit preview (no HID writes performed)", (20, 353),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.42, (130, 130, 130), 1, cv2.LINE_AA)
    return canvas


def run_benchmark(args: argparse.Namespace) -> None:
    mons = enumerate_monitors()
    print(f"Detected monitors ({len(mons)}):", mons)
    analyzer = ScreenColorAnalyzer(cols=args.cols, rows=args.rows, colour_sensitivity=args.sensitivity)

    if args.video:
        cap_vid = cv2.VideoCapture(args.video)
        if not cap_vid.isOpened():
            raise RuntimeError(f"Failed to open video: {args.video}")
        t0 = time.perf_counter()
        cpu0 = get_process_cpu_time_sec()
        frames = 0
        an_ms = []
        last_an: Optional[FrameAnalysis] = None
        while time.perf_counter() - t0 < args.seconds:
            ok, bgr = cap_vid.read()
            if not ok:
                cap_vid.set(cv2.CAP_PROP_POS_FRAMES, 0)
                continue
            small = cv2.resize(bgr, (96, 54), interpolation=cv2.INTER_AREA)
            rgb = small[:, :, ::-1]
            last_an = analyzer.analyze(rgb)
            an_ms.append(last_an.analysis_ms)
            frames += 1
        cap_vid.release()
        elapsed = time.perf_counter() - t0
        cpu_pct = ((get_process_cpu_time_sec() - cpu0) / max(1e-6, elapsed)) * 100.0
        print(f"Video benchmark: {frames} frames in {elapsed:.2f}s ({frames/elapsed:.1f} FPS), "
              f"analysis avg={sum(an_ms)/len(an_ms):.2f}ms, CPU={cpu_pct:.2f}%, RAM={get_process_ram_mb():.1f}MB")
        if last_an:
            print(f"Sample Dominant RGB={last_an.dominant_rgb}, Bright={last_an.avg_brightness:.2f}, Contrast={last_an.contrast:.2f}")
        return

    with ScreenCapturer(monitor_index=args.monitor) as capturer:
        first = capturer.capture(timeout_ms=50)
        if first is None and capturer.access_denied:
            print("Live desktop capture denied in this isolated/non-interactive desktop (ACCESS_DENIED).")
            print("Running offline colour-analysis benchmark on synthetic movie scenes...")
            scenes = list(make_synthetic_movie_frames())
            for name, rgb, drm in scenes:
                an = analyzer.analyze(rgb, protected_masked=drm)
                print(
                    f"  [{name:25s}] dom={str(an.dominant_rgb):15s} "
                    f"bright={an.avg_brightness:.2f} peak={an.peak_brightness:.2f} "
                    f"contrast={an.contrast:.2f} crop={an.letterbox_crop} drm={an.drm_suspected} "
                    f"({an.analysis_ms:.2f}ms)"
                )
            # Measure sustained analysis throughput at target FPS
            t0 = time.perf_counter()
            cpu0 = get_process_cpu_time_sec()
            count = int(args.fps * args.seconds)
            interval = 1.0 / args.fps
            an_times = []
            for i in range(count):
                t_next = t0 + (i + 1) * interval
                _, rgb, drm = scenes[i % (len(scenes) - 1)]
                an = analyzer.analyze(rgb, protected_masked=drm)
                an_times.append(an.analysis_ms)
                now = time.perf_counter()
                if t_next > now:
                    time.sleep(t_next - now)
            elapsed = time.perf_counter() - t0
            cpu_pct = ((get_process_cpu_time_sec() - cpu0) / max(1e-6, elapsed)) * 100.0
            print(
                f"Sustained {args.fps:.0f} FPS analysis benchmark: {count} frames in {elapsed:.2f}s "
                f"({count/elapsed:.1f} FPS), analysis avg={sum(an_times)/len(an_times):.2f}ms, "
                f"CPU={cpu_pct:.2f}%, RAM={get_process_ram_mb():.1f}MB"
            )
            return

        # Live desktop capture benchmark
        t0 = time.perf_counter()
        cpu0 = get_process_cpu_time_sec()
        interval = 1.0 / args.fps
        cap_times, an_times = [], []
        ok_frames = 0
        last_an = None
        while time.perf_counter() - t0 < args.seconds:
            t_frame = time.perf_counter()
            fr = capturer.capture(timeout_ms=16)
            if fr is not None:
                an = analyzer.analyze(fr.rgb, protected_masked=fr.protected_masked)
                cap_times.append(fr.capture_ms)
                an_times.append(an.analysis_ms)
                last_an = an
                ok_frames += 1
            rem = interval - (time.perf_counter() - t_frame)
            if rem > 0:
                time.sleep(rem)
        elapsed = time.perf_counter() - t0
        cpu_pct = ((get_process_cpu_time_sec() - cpu0) / max(1e-6, elapsed)) * 100.0
        print(
            f"Live capture ({capturer.active_backend.upper()}): {ok_frames} frames in {elapsed:.2f}s "
            f"({ok_frames/elapsed:.1f} FPS), cap_avg={sum(cap_times)/max(1,len(cap_times)):.2f}ms, "
            f"analysis_avg={sum(an_times)/max(1,len(an_times)):.2f}ms, "
            f"CPU={cpu_pct:.2f}%, RAM={get_process_ram_mb():.1f}MB"
        )
        if last_an:
            print(
                f"Last frame: dom={last_an.dominant_rgb} bright={last_an.avg_brightness:.2f} "
                f"peak={last_an.peak_brightness:.2f} contrast={last_an.contrast:.2f} drm={last_an.drm_suspected}"
            )


def _create_preview_presenter(title: str):
    """Displays BGR preview frames via OpenCV HighGUI, with a Tkinter+Pillow fallback if headless."""
    state = {"mode": "cv2", "root": None, "label": None, "photo": None, "closed": False}

    def show(img_bgr: np.ndarray, wait_ms: int) -> bool:
        if state["closed"]:
            return False
        if state["mode"] == "cv2":
            try:
                cv2.imshow(title, img_bgr)
                if cv2.waitKey(max(1, wait_ms)) in (27, ord("q"), ord("Q")):
                    return False
                return True
            except cv2.error:
                state["mode"] = "tk"

        if state["mode"] == "tk":
            import tkinter as tk
            from PIL import Image, ImageTk

            if state["root"] is None:
                root = tk.Tk()
                root.title(title)
                root.configure(bg="#121212")

                def _on_close():
                    state["closed"] = True

                def _on_key(ev):
                    if ev.keysym in ("Escape", "q", "Q"):
                        state["closed"] = True

                root.protocol("WM_DELETE_WINDOW", _on_close)
                root.bind("<Key>", _on_key)
                lbl = tk.Label(root, bg="#121212", bd=0)
                lbl.pack()
                state["root"] = root
                state["label"] = lbl

            if state["closed"]:
                return False

            rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
            photo = ImageTk.PhotoImage(Image.fromarray(rgb))
            state["photo"] = photo
            state["label"].configure(image=photo)
            state["root"].update_idletasks()
            state["root"].update()
            time.sleep(max(0.001, wait_ms / 1000.0))
            return not state["closed"]
        return False

    def close() -> None:
        if state["mode"] == "cv2":
            try:
                cv2.destroyAllWindows()
            except cv2.error:
                pass
        if state["root"] is not None:
            try:
                state["root"].destroy()
            except Exception:
                pass
            state["root"] = None

    return show, close


def run_preview(args: argparse.Namespace) -> None:
    analyzer = ScreenColorAnalyzer(cols=args.cols, rows=args.rows, colour_sensitivity=args.sensitivity)
    interval = 1.0 / args.fps
    show_frame, close_preview = _create_preview_presenter("K617 Movie Mode - Phase B Preview")

    if args.demo:
        scenes = list(make_synthetic_movie_frames())
        idx = 0
        try:
            while True:
                name, rgb, drm = scenes[(idx // max(1, int(args.fps * 2))) % len(scenes)]
                an = analyzer.analyze(rgb, protected_masked=drm)
                img = render_preview_image(an, args.fps, 0.5, get_process_ram_mb(), "demo", status_note=f"Demo Scene: {name}")
                if not show_frame(img, max(1, int(interval * 1000))):
                    break
                idx += 1
        finally:
            close_preview()
        return

    cap_vid = cv2.VideoCapture(args.video) if args.video else None
    capturer = None if cap_vid else ScreenCapturer(monitor_index=args.monitor)
    last_an: Optional[FrameAnalysis] = None
    t_win = time.perf_counter()
    cpu_win = get_process_cpu_time_sec()
    frames_win = 0
    disp_fps = 0.0
    disp_cpu = 0.0

    try:
        while True:
            t_start = time.perf_counter()
            if cap_vid is not None:
                ok, bgr = cap_vid.read()
                if not ok:
                    cap_vid.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    continue
                rgb = cv2.resize(bgr, (96, 54), interpolation=cv2.INTER_AREA)[:, :, ::-1]
                fr = CapturedFrame(rgb=rgb, protected_masked=False, timed_out=False, capture_ms=0.0, backend="video")
            else:
                fr = capturer.capture(timeout_ms=16)

            note = ""
            if fr is not None:
                an = analyzer.analyze(fr.rgb, protected_masked=fr.protected_masked)
                if an.drm_suspected and last_an is not None:
                    # Retain previous lighting state visually while warning about DRM
                    an = FrameAnalysis(
                        region_rgb=last_an.region_rgb,
                        dominant_rgb=last_an.dominant_rgb,
                        avg_brightness=last_an.avg_brightness,
                        peak_brightness=last_an.peak_brightness,
                        contrast=last_an.contrast,
                        letterbox_crop=last_an.letterbox_crop,
                        drm_suspected=True,
                        analysis_ms=an.analysis_ms,
                    )
                else:
                    last_an = an
                backend = fr.backend
            else:
                backend = capturer.active_backend if capturer else "none"
                note = "Capture unavailable (ACCESS_DENIED)" if (capturer and capturer.access_denied) else "Waiting for frame..."
                if last_an is None:
                    last_an = FrameAnalysis(
                        region_rgb=np.zeros((args.rows, args.cols, 3), dtype=np.float32),
                        dominant_rgb=(0, 0, 0),
                        avg_brightness=0.0,
                        peak_brightness=0.0,
                        contrast=0.0,
                        letterbox_crop=(0, 0),
                        drm_suspected=False,
                        analysis_ms=0.0,
                    )
                an = last_an

            frames_win += 1
            now = time.perf_counter()
            if now - t_win >= 0.5:
                dt = now - t_win
                disp_fps = frames_win / dt
                disp_cpu = ((get_process_cpu_time_sec() - cpu_win) / dt) * 100.0
                t_win = now
                cpu_win = get_process_cpu_time_sec()
                frames_win = 0

            img = render_preview_image(an, disp_fps, disp_cpu, get_process_ram_mb(), backend, status_note=note)
            elapsed_ms = (time.perf_counter() - t_start) * 1000.0
            wait_ms = max(1, int(interval * 1000 - elapsed_ms))
            if not show_frame(img, wait_ms):
                break
    finally:
        if cap_vid is not None:
            cap_vid.release()
        if capturer is not None:
            capturer.close()
        close_preview()


def main() -> None:
    parser = argparse.ArgumentParser(description="Phase B Screen Capture & Colour Analysis Test (no HID writes)")
    parser.add_argument("--monitor", type=int, default=0, help="Monitor index (default: 0)")
    parser.add_argument("--fps", type=float, default=20.0, help="Target capture FPS (default: 20)")
    parser.add_argument("--cols", type=int, default=6, help="Screen horizontal regions (default: 6)")
    parser.add_argument("--rows", type=int, default=3, help="Screen vertical regions (default: 3)")
    parser.add_argument("--sensitivity", type=float, default=1.0, help="Colour sensitivity 0.0..2.5")
    parser.add_argument("--seconds", type=float, default=3.0, help="Benchmark duration in seconds")
    parser.add_argument("--video", type=str, default="", help="Optional video file path for testing")
    parser.add_argument("--benchmark", action="store_true", help="Run headless benchmark instead of GUI preview")
    parser.add_argument("--demo", action="store_true", help="Preview synthetic movie scenes")
    args = parser.parse_args()

    if args.benchmark:
        run_benchmark(args)
    else:
        run_preview(args)


if __name__ == "__main__":
    main()
