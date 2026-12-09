"""Phase A Verification: Safe repeated volatile RGB streaming over COL08."""

import argparse
import colorsys
import time

from movie_mode.hid_controller import K617HidController, is_redragon_app_running
from movie_mode.keymap import KEYS, build_volatile_frame


def main() -> None:
    parser = argparse.ArgumentParser(description="Phase A volatile RGB streaming test")
    parser.add_argument("--fps", type=float, default=20.0, help="Target update FPS (default: 20)")
    parser.add_argument("--seconds", type=float, default=3.0, help="Duration in seconds (default: 3.0)")
    parser.add_argument("--brightness", type=float, default=0.8, help="Brightness scale 0.0..1.0")
    args = parser.parse_args()

    if is_redragon_app_running():
        print("WARNING: Official Redragon KeyboardDrv.exe appears to be running. Close it to avoid competing writers.")

    with K617HidController() as kb:
        print(f"Connected to Redragon K617 Fizz (Firmware=0x{kb.firmware_version:04X})")

        # 1. Snapshot persistent state before streaming
        prof_before = kb.snapshot_profile()
        bc_before = kb.read_page_1024(0x89, 0xBC)
        print(f"Captured initial 0xB6 profile header[8:16]: {prof_before[8:16].hex(' ')}")

        # 2. Stream smooth horizontal color wave across all 61 keys via COL08 only
        total_frames = max(1, int(args.fps * args.seconds))
        interval = 1.0 / args.fps
        latencies_ms = []
        ok_count = 0

        print(f"Streaming {total_frames} volatile frames at {args.fps:.1f} FPS (~{args.seconds:.1f}s)...")
        t_start = time.perf_counter()
        for frame_idx in range(total_frames):
            t_target = t_start + frame_idx * interval
            phase = (frame_idx / max(1, total_frames)) * 1.0
            slot_colors = {}
            for k in KEYS:
                hue = (k.nx * 0.45 + phase) % 1.0
                r_f, g_f, b_f = colorsys.hsv_to_rgb(hue, 0.95, args.brightness)
                slot_colors[k.slot] = (int(r_f * 255), int(g_f * 255), int(b_f * 255))

            # Note: Cfg.ini lists Esc at col_slot=1 while some docs cite 0; keep slot 1 from Cfg.ini.
            pkt = build_volatile_frame(slot_colors)
            t0 = time.perf_counter()
            if kb.send_volatile_frame(pkt):
                ok_count += 1
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)

            now = time.perf_counter()
            if t_target + interval > now:
                time.sleep((t_target + interval) - now)

        elapsed = time.perf_counter() - t_start
        avg_ms = sum(latencies_ms) / len(latencies_ms)
        max_ms = max(latencies_ms)
        min_ms = min(latencies_ms)
        print(
            f"Sent {ok_count}/{total_frames} frames in {elapsed:.2f}s "
            f"(actual {ok_count/elapsed:.1f} FPS, HID write min={min_ms:.2f}ms avg={avg_ms:.2f}ms max={max_ms:.2f}ms)"
        )

        # 3. Verify persistent flash pages were NOT modified
        prof_after = kb.read_page_1024(0x83, 0xB6)[:136]
        bc_after = kb.read_page_1024(0x89, 0xBC)
        print("Persistent 0xB6 unchanged:", prof_after == prof_before)
        print("Persistent 0xBC unchanged:", bc_after == bc_before)

        # 4. Restore original lighting
        restored = kb.restore_profile()
        print("Original profile restored:", restored)


if __name__ == "__main__":
    main()
