"""Screen-to-keyboard 61-key RGB mapper with temporal smoothing and brightness control."""

from dataclasses import dataclass
import math
import time
from typing import Dict, Optional, Tuple
import numpy as np

from .color_analysis import FrameAnalysis
from .keymap import KEYS, build_volatile_frame


@dataclass
class MapperConfig:
    """Tunable parameters for spatial mapping, smoothing, and brightness."""

    brightness: float = 0.85            # User brightness multiplier [0.0, 1.0]
    colour_intensity: float = 1.15      # Saturation/vibrancy boost [0.5, 2.0]
    transition_smoothness: float = 0.65 # Temporal smoothing [0.0 (snappy), 1.0 (very smooth)]
    enable_region_analysis: bool = True # False -> uniform global dominant colour
    auto_brightness: bool = True        # Adjust brightness dynamically from screen luminance
    led_gamma: float = 1.45             # Perceptual gamma for SMD keyboard LEDs


@dataclass
class MappedFrame:
    """Output of the RGB mapper for one frame."""

    key_rgb: Dict[int, Tuple[int, int, int]]  # slot -> (R, G, B)
    effective_brightness: float               # [0.0, 1.0]
    map_ms: float


class KeyboardRgbMapper:
    """Maps regional screen analysis onto the 61 K617 Fizz keys with smooth transitions."""

    def __init__(self, config: Optional[MapperConfig] = None) -> None:
        self.config = config or MapperConfig()
        self._slots = np.array([k.slot for k in KEYS], dtype=np.int32)
        self._nx = np.array([k.nx for k in KEYS], dtype=np.float32)
        self._ny = np.array([k.ny for k in KEYS], dtype=np.float32)

        self._prev_rgb: Optional[np.ndarray] = None  # shape (61, 3) float32
        self._prev_bright: float = 0.0
        self._last_time: Optional[float] = None

    def reset(self) -> None:
        """Clear temporal smoothing history."""
        self._prev_rgb = None
        self._prev_bright = 0.0
        self._last_time = None

    def _sample_spatial(self, region_rgb: np.ndarray, dominant_rgb: Tuple[int, int, int]) -> np.ndarray:
        """Bilinearly sample the (rows, cols, 3) grid at each key's normalized (nx, ny)."""
        if not self.config.enable_region_analysis:
            dom = np.array(dominant_rgb, dtype=np.float32)
            return np.broadcast_to(dom, (len(KEYS), 3)).copy()

        rows, cols, _ = region_rgb.shape
        # Map key [0..1] across cell centers [0 .. cols-1] and [0 .. rows-1]
        gx = self._nx * max(0, cols - 1) if cols > 1 else np.zeros_like(self._nx)
        gy = self._ny * max(0, rows - 1) if rows > 1 else np.zeros_like(self._ny)

        x0 = np.floor(gx).astype(np.int32)
        y0 = np.floor(gy).astype(np.int32)
        x1 = np.minimum(x0 + 1, cols - 1)
        y1 = np.minimum(y0 + 1, rows - 1)
        wx = (gx - x0)[:, None]
        wy = (gy - y0)[:, None]

        c00 = region_rgb[y0, x0]
        c10 = region_rgb[y0, x1]
        c01 = region_rgb[y1, x0]
        c11 = region_rgb[y1, x1]

        top = c00 * (1.0 - wx) + c10 * wx
        bot = c01 * (1.0 - wx) + c11 * wx
        return top * (1.0 - wy) + bot * wy

    def _apply_intensity_and_brightness(
        self, raw_rgb: np.ndarray, analysis: FrameAnalysis
    ) -> Tuple[np.ndarray, float]:
        """Apply saturation boost (protecting near-black/neutral), auto-brightness, and LED gamma."""
        cfg = self.config
        rgb = np.clip(raw_rgb, 0.0, 255.0)

        # Gentle saturation enhancement around luminance without amplifying dark sensor/compression noise
        if abs(cfg.colour_intensity - 1.0) > 1e-3:
            luma = (0.2126 * rgb[:, 0] + 0.7152 * rgb[:, 1] + 0.0722 * rgb[:, 2])[:, None]
            # Fade saturation boost down below luma=35 so dark scenes stay clean and non-neon
            dark_guard = np.clip((luma - 12.0) / 40.0, 0.0, 1.0)
            gain = 1.0 + (cfg.colour_intensity - 1.0) * dark_guard
            rgb = np.clip(luma + (rgb - luma) * gain, 0.0, 255.0)

        # Compute scene brightness gain
        if cfg.auto_brightness:
            scene_luma = 0.65 * analysis.avg_brightness + 0.35 * analysis.peak_brightness
            # Smooth curve: near-black (<0.04) dims strongly; explosions/snow reach 1.0
            if scene_luma < 0.03:
                auto_gain = scene_luma / 0.03 * 0.25
            else:
                auto_gain = 0.25 + 0.75 * math.pow(min(1.0, scene_luma), 0.75)
        else:
            auto_gain = 1.0

        # Smooth brightness target separately to prevent harsh flicker
        now = time.perf_counter()
        dt = 0.05 if self._last_time is None else max(0.001, min(0.25, now - self._last_time))
        tau_b = 0.04 + cfg.transition_smoothness * 0.32
        alpha_b = 1.0 - math.exp(-dt / tau_b)
        if self._last_time is None:
            smoothed_auto = auto_gain
        else:
            smoothed_auto = self._prev_bright + alpha_b * (auto_gain - self._prev_bright)
        self._prev_bright = smoothed_auto

        total_bright = max(0.0, min(1.0, cfg.brightness * smoothed_auto))

        # Apply perceptual LED gamma and brightness scaling
        norm = np.clip(rgb / 255.0, 0.0, 1.0)
        if abs(cfg.led_gamma - 1.0) > 1e-3:
            norm = np.power(norm, cfg.led_gamma)
        scaled = norm * (255.0 * total_bright)
        return np.clip(scaled, 0.0, 255.0), total_bright

    def map_frame(self, analysis: FrameAnalysis, now: Optional[float] = None) -> MappedFrame:
        """Map one FrameAnalysis onto all 61 K617 keys with smooth temporal interpolation."""
        t0 = time.perf_counter()
        cur_time = t0 if now is None else now

        # Hold previous output cleanly if DRM blackout is detected
        if analysis.drm_suspected and self._prev_rgb is not None:
            out_rgb = self._prev_rgb
            eff_bright = self._prev_bright * self.config.brightness
            key_rgb = {
                int(self._slots[i]): (int(round(out_rgb[i, 0])), int(round(out_rgb[i, 1])), int(round(out_rgb[i, 2])))
                for i in range(len(KEYS))
            }
            return MappedFrame(key_rgb=key_rgb, effective_brightness=eff_bright, map_ms=(time.perf_counter() - t0) * 1000.0)

        sampled = self._sample_spatial(analysis.region_rgb, analysis.dominant_rgb)
        target_rgb, eff_bright = self._apply_intensity_and_brightness(sampled, analysis)

        if self._prev_rgb is None or self._last_time is None:
            out_rgb = target_rgb
        else:
            dt = max(0.001, min(0.25, cur_time - self._last_time))
            # Map smoothness [0..1] -> time constant [0.025s .. 0.42s]
            tau = 0.025 + self.config.transition_smoothness * 0.395
            alpha = 1.0 - math.exp(-dt / tau)
            delta = target_rgb - self._prev_rgb
            # Small hysteresis deadband prevents micro-shimmer on static dark scenes
            mask = np.abs(delta) >= 0.75
            out_rgb = np.where(mask, self._prev_rgb + alpha * delta, self._prev_rgb)

        self._prev_rgb = out_rgb.copy()
        self._last_time = cur_time

        rounded = np.clip(np.rint(out_rgb), 0, 255).astype(np.uint8)
        key_rgb = {
            int(self._slots[i]): (int(rounded[i, 0]), int(rounded[i, 1]), int(rounded[i, 2]))
            for i in range(len(KEYS))
        }
        return MappedFrame(
            key_rgb=key_rgb,
            effective_brightness=eff_bright,
            map_ms=(time.perf_counter() - t0) * 1000.0,
        )

    @staticmethod
    def to_hid_packet(mapped: MappedFrame) -> bytearray:
        """Convert MappedFrame into the verified 382-byte COL08 volatile packet."""
        return build_volatile_frame(mapped.key_rgb)
