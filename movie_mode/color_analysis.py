"""Lightweight regional colour, brightness, and contrast analysis for Movie Mode.

Uses vectorized NumPy operations on downsampled RGB frames (~160x90) to avoid
full-resolution CPU overhead while preserving vivid movie colours and handling
black letterbox bars and DRM-blacked-out frames gracefully.
"""

from dataclasses import dataclass
import time
from typing import Tuple
import numpy as np


@dataclass
class FrameAnalysis:
    """Extracted regional colours and global lighting metrics for one frame."""

    region_rgb: np.ndarray        # float32 (rows, cols, 3) in [0, 255]
    dominant_rgb: Tuple[int, int, int]
    avg_brightness: float         # [0.0, 1.0]
    peak_brightness: float        # [0.0, 1.0] (high luminance estimate)
    contrast: float               # [0.0, 1.0] (luminance spread)
    letterbox_crop: Tuple[int, int]  # (top_rows_trimmed, bottom_rows_trimmed)
    drm_suspected: bool
    analysis_ms: float


class ScreenColorAnalyzer:
    """Extracts weighted dominant colours across a configurable screen grid."""

    def __init__(
        self,
        cols: int = 6,
        rows: int = 3,
        colour_sensitivity: float = 1.0,
        trim_letterbox: bool = True,
    ) -> None:
        self.cols = max(1, cols)
        self.rows = max(1, rows)
        self.colour_sensitivity = max(0.0, min(2.5, colour_sensitivity))
        self.trim_letterbox = trim_letterbox
        self._consecutive_zero_frames = 0

    def reset(self) -> None:
        """Reset transient DRM/blackout frame counters for a fresh capture session."""
        self._consecutive_zero_frames = 0

    def analyze(self, rgb: np.ndarray, protected_masked: bool = False) -> FrameAnalysis:
        """Analyze a downsampled uint8 HxWx3 RGB frame."""
        t0 = time.perf_counter()
        img = rgb.astype(np.float32, copy=False)

        # Detect DRM blackout: OS ProtectedContentMaskedOut flag OR sustained all-zero frame
        max_val = float(img.max()) if img.size else 0.0
        if protected_masked or max_val <= 1.0:
            self._consecutive_zero_frames += 1
        else:
            self._consecutive_zero_frames = 0
        drm_suspected = protected_masked or (self._consecutive_zero_frames >= 3 and max_val <= 1.0)

        # Optional 21:9 letterbox detection on active image height
        top_crop, bot_crop = 0, 0
        if self.trim_letterbox and img.shape[0] >= 30 and not drm_suspected:
            h = img.shape[0]
            max_trim = int(h * 0.22)
            row_max = img.max(axis=(1, 2))
            while top_crop < max_trim and row_max[top_crop] < 12.0:
                top_crop += 1
            while bot_crop < max_trim and row_max[h - 1 - bot_crop] < 12.0:
                bot_crop += 1
            if (top_crop > 2 or bot_crop > 2) and row_max[top_crop : h - bot_crop].max() > 24.0:
                img = img[top_crop : h - bot_crop]
            else:
                top_crop, bot_crop = 0, 0

        # Luminance (Rec.709) and chroma per pixel
        inv_255 = np.float32(1.0 / 255.0)
        luma = np.float32(0.2126) * img[:, :, 0] + np.float32(0.7152) * img[:, :, 1] + np.float32(0.0722) * img[:, :, 2]
        chroma = img.max(axis=2) - img.min(axis=2)

        luma_norm = luma * inv_255
        avg_brightness = float(luma_norm.mean())
        luma_std = float(luma_norm.std())
        peak_brightness = float(min(1.0, avg_brightness + 1.65 * luma_std))
        contrast = float(min(1.0, 2.5 * luma_std))

        # Weight vibrant pixels higher (fast x * sqrt(x) ~= x^1.5) while keeping neutral baseline
        c_norm = chroma * inv_255
        sat_gain = np.float32(2.8 * self.colour_sensitivity)
        weights = np.float32(0.18) + sat_gain * (c_norm * np.sqrt(c_norm)) + np.float32(0.30) * luma_norm

        h_eff, w_eff = img.shape[0], img.shape[1]
        y_edges = np.linspace(0, h_eff, self.rows + 1, dtype=int)
        x_edges = np.linspace(0, w_eff, self.cols + 1, dtype=int)

        weighted_img = img * weights[:, :, None]
        region_rgb = np.zeros((self.rows, self.cols, 3), dtype=np.float32)
        for r_idx in range(self.rows):
            y0, y1 = y_edges[r_idx], y_edges[r_idx + 1]
            for c_idx in range(self.cols):
                x0, x1 = x_edges[c_idx], x_edges[c_idx + 1]
                w_sum = float(weights[y0:y1, x0:x1].sum())
                if w_sum > 1e-6:
                    region_rgb[r_idx, c_idx] = weighted_img[y0:y1, x0:x1].sum(axis=(0, 1)) / w_sum

        total_w = float(weights.sum())
        if total_w > 1e-6:
            dom = weighted_img.sum(axis=(0, 1)) / total_w
        else:
            dom = np.array([0.0, 0.0, 0.0], dtype=np.float32)
        dominant_rgb = (
            int(max(0, min(255, round(float(dom[0]))))),
            int(max(0, min(255, round(float(dom[1]))))),
            int(max(0, min(255, round(float(dom[2]))))),
        )

        return FrameAnalysis(
            region_rgb=region_rgb,
            dominant_rgb=dominant_rgb,
            avg_brightness=avg_brightness,
            peak_brightness=peak_brightness,
            contrast=contrast,
            letterbox_crop=(top_crop, bot_crop),
            drm_suspected=drm_suspected,
            analysis_ms=(time.perf_counter() - t0) * 1000.0,
        )
