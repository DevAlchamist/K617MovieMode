# Redragon K617 Fizz – Movie Mode

A lightweight Windows 11 background utility that dynamically synchronizes the 61 per-key RGB LEDs of the **Redragon K617 Fizz** (`VID 0x258A`, `PID 0x0049`) with the colours and brightness of movies playing on your screen.

- Uses **only** the verified volatile RAM HID endpoint (`COL08`, Report ID `0x08`, `382` bytes) for continuous animation—zero flash/EEPROM writes.
- Preserves the official Redragon software (`KeyboardDrv.exe`) and restores your original `0xB6` lighting profile automatically whenever Movie Mode is toggled OFF or exits.
- Uses Windows DXGI Desktop Duplication (with automatic GDI `StretchBlt` fallback) and conventional vectorized NumPy colour analysis—no AI models, cloud services, or external APIs.

---

## Requirements

- Windows 11 (64-bit)
- Python 3.10+ (tested on Python 3.13.1)
- Python packages (already verified on this machine):
  - `numpy`
  - `pillow`
  - `pystray`
  - *(Optional, only needed for Phase B/C/D OpenCV test scripts: `opencv-python`)*

---

## How to Run

### Standard Launch (Floating Window + System Tray)
```powershell
cd C:\Users\Asus\.gemini\antigravity\scratch\k617-movie-mode
python run_movie_mode.py
```

### Silent Background Launch (Minimized to Tray, No Console Window)
```powershell
cd C:\Users\Asus\.gemini\antigravity\scratch\k617-movie-mode
pythonw run_movie_mode.py --minimized
```

---

## Controls & Usage

- **Global Shortcut:** Press **`Ctrl + Alt + M`** from anywhere in Windows to toggle Movie Mode ON/OFF (customizable in the floating window).
- **Minimize to Tray:** Clicking the window close button (`X`) or **Minimize to Tray** keeps Movie Mode running quietly in the Windows system tray. Left-click or right-click the tray icon to show/hide controls, toggle Movie Mode, or exit.
- **Exit & Restore Lighting:** Restores your original Redragon onboard lighting profile, releases HID handles, unregisters the global hotkey, and closes cleanly.
- **Settings Persistence:** Automatically saved to `%LOCALAPPDATA%\K617MovieMode\settings.json`:
  - `Brightness`, `Colour Intensity`, `Smoothing`, `Sensitivity`
  - `FPS` (`10`, `15`, `20`, `24`), `Monitor` selection
  - `Region Gradients` (spatial gradients vs. single global colour), `Auto Brightness`, `Always on Top`
  - `Launch Minimized`, `Start with Windows` (optional HKCU Run entry, disabled by default)
- **Using Official Redragon Software:** When Movie Mode is IDLE/OFF, HID handles are closed so you can open Redragon's software normally. Close Redragon's software before activating Movie Mode so no two processes write to the keyboard simultaneously.

---

## Project Architecture

- `movie_mode/keymap.py` — 61-key K617 Fizz physical layout, normalized coordinates, and `COL08` packet builder.
- `movie_mode/hid_controller.py` — Thread-safe, single-writer HID controller (`COL08` volatile streaming + `COL05`/`COL06` snapshot & restore + reconnect).
- `movie_mode/screen_capture.py` — DXGI Desktop Duplication (`DxgiScreenCapturer`), GDI fallback (`GdiScreenCapturer`), and monitor enumeration.
- `movie_mode/color_analysis.py` — Downsampled (`96×54`) regional dominant colour, brightness/contrast, 21:9 letterbox crop, and DRM blackout detection.
- `movie_mode/rgb_mapper.py` — Bilinear spatial 61-key mapping, temporal EMA smoothing, anti-flicker deadband, and perceptual LED brightness scaling.
- `movie_mode/settings.py` — Persistent JSON settings, hotkey parser, and optional Windows startup registration.
- `movie_mode/app_controller.py` — Single-instance lock, `RegisterHotKey` message loop, streaming worker, and disconnect/reconnect handling.
- `movie_mode/ui.py` — Minimal Windows 11 dark-mode floating control window (`tkinter`) and system tray icon (`pystray`).
- `run_movie_mode.py` — Main application entry point.

---

## Verification & Test Scripts

- `python run_phase_a_test.py` — Phase A `COL08` volatile wave test + flash integrity verification.
- `python run_phase_b_test.py` — Phase B screen capture & regional colour analysis preview (`--demo`, `--benchmark`, `--video`).
- `python run_phase_cd_test.py` — Phase C/D side-by-side screen + 61-key RGB preview (add `--hardware` for live `COL08` output).
- `python run_phase_ef_tests.py` — Automated integration suite for settings, single-instance lock, hotkey, ON/OFF transitions, simulated disconnect/reconnect, and UI/tray exit.

@'
# K617 Movie Mode

An Ambilight-style RGB lighting application for the Redragon K617 Fizz keyboard.

K617 Movie Mode analyzes colours on your screen and synchronizes the keyboard RGB lighting with the content being displayed.

## Features

- Real-time screen colour analysis.
- Screen-to-keyboard RGB mapping.
- Smooth colour transitions and anti-flicker processing.
- Adjustable brightness, sensitivity and smoothing.
- Global keyboard shortcut to toggle Movie Mode.
- Floating application window and system tray controls.
- Automatic recovery when the keyboard disconnects.
- Restoration of original keyboard lighting when Movie Mode is disabled.

## Download

Visit the [Latest Release](https://github.com/DevAlchamist/K617MovieMode/releases/latest).

Choose one of the following:

| Download | Description |
|---|---|
| K617MovieMode_Setup.exe | Standard Windows installer |
| K617MovieMode.exe | Portable application; no installation required |
| Uninstall_K617MovieMode.exe | Standalone uninstaller for the portable distribution |

## Installation

1. Download `K617MovieMode_Setup.exe` from Releases.
2. Run the installer.
3. Follow the installation instructions.
4. Launch K617 Movie Mode.

**Note:** The installer enables Windows startup by default. The portable version does not enable startup automatically.

## Portable Version

1. Download `K617MovieMode.exe`.
2. Run it directly.
3. Use the system tray or floating window to control Movie Mode.

## Default Shortcut

`Ctrl + Alt + M`

This shortcut can be changed in application settings.

## Requirements

- Windows
- Redragon K617 Fizz keyboard
- USB connection
- Compatible screen capture environment

## Important Limitations

- DRM-protected video services may prevent screen capture and can result in black frames.
- The official Redragon keyboard software must not be running while Movie Mode controls the keyboard.
- Keyboard lighting is controlled through the device's volatile RGB interface.
- Hardware behaviour can vary depending on firmware and system configuration.

Read [Known Limitations](docs/KNOWN_LIMITATIONS.txt) before use.

## Documentation

- [Quick Start Guide](docs/QUICK_START_GUIDE.txt)
- [Installation and Uninstallation](docs/INSTRUCTIONS_INSTALL_UNINSTALL.txt)
- [Known Limitations](docs/KNOWN_LIMITATIONS.txt)

## Source Code

The source code is available in this repository.

## Project Status

Public preview. Real-world testing across different Windows systems and display environments is still required.

## License

A license has not yet been specified.
'@ | Set-Content -Encoding utf8 README.md# K617MovieMode
