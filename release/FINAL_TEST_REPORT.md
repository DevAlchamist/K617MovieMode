# Final Test & Release Report — Redragon K617 Fizz Movie Mode

**Project Directory:** `C:\Users\Asus\.gemini\antigravity\scratch\k617-movie-mode`  
**Release Folder:** `C:\Users\Asus\.gemini\antigravity\scratch\k617-movie-mode\release`  
**Target Hardware:** Redragon K617 Fizz (`VID 0x258A`, `PID 0x0049`, `FW 0x0103`)  
**Safety Protocol:** Volatile `COL08` (`Report ID 0x08`, `382` bytes) for continuous RGB updates; persistent `0xB6` / `0xBC` onboard flash never used for animation and automatically restored on disable/exit.  

---

## 1. Release Deliverables

| Artifact | Size | SHA-256 | Purpose |
| :--- | :---: | :--- | :--- |
| `release/K617MovieMode_Setup.exe` | 63.67 MB (`66,761,344` bytes) | `8b76d8dbfba56ea5dd28e7988dba6e05d915bde3a9f1d11188ea381c179c982d` | Self-contained one-click Windows 11 installer (`PyInstaller 6.22.3`, zero external downloads needed). Checks K617 HID readiness & OS DLLs, installs app + uninstaller to `%LOCALAPPDATA%\Programs\K617MovieMode`, enables Windows Startup (`--minimized`), launches in tray, and opens `QUICK_START_GUIDE.txt` in Notepad. |
| `release/portable/K617MovieMode.exe` | 30.26 MB (`31,726,313` bytes) | `5e5ce6ca5d141023a3e8b7f6d551b32a2012cfd9a73c52790a3b974025e1bb0` | Standalone portable Windows executable (`numpy`, `Pillow`, `pystray`, `tkinter`, and custom icons bundled). Stores settings in `%LOCALAPPDATA%\K617MovieMode\settings.json`. Windows Startup is **OFF** by default (`start_with_windows = false`). |
| `release/portable/Uninstall_K617MovieMode.exe` | 10.84 MB (`11,366,673` bytes) | `779f581ab44c367b85c2d79de2c4ea1cda66ef962a3347d326741a40652a26c3` | Minimal `tkinter`-only uninstaller (`numpy`, `PIL`, `pystray` excluded). Signals running `K617MovieMode.exe` to restore `0xB6` and exit cleanly, removes Startup/Uninstall registry keys, shortcuts, optional settings, and install folder. |
| `release/QUICK_START_GUIDE.txt` | — | — | User quick-start manual opened automatically after installation. |
| `release/INSTRUCTIONS_INSTALL_UNINSTALL.txt` | — | — | Installation & uninstallation guide for Setup and Portable modes. |
| `release/KNOWN_LIMITATIONS.txt` | — | — | Documented constraints (DRM blackouts, exclusive fullscreen, Redragon coexistence, USB HID scope). |

All development scripts (`run_movie_mode.py`, `run_phase_a_test.py`, `run_phase_b_test.py`, `run_phase_cd_test.py`, `run_phase_ef_tests.py`) and the original Redragon backup (`K616RGB_backup_20261209`) remain separate from `release/`.

---

## 2. Phase G Audit Fixes Applied

1. **Graceful External Shutdown (`Local\K617MovieMode_ExitSignal`):**  
   - Replaced blind `taskkill /F` calls in both `packaging/installer_app.py` and `packaging/uninstaller_app.py` with a shared stdlib helper (`packaging/process_utils.py`) that signals `Local\K617MovieMode_ExitSignal`.  
   - `AppController._hotkey_loop` waits zero-CPU on `MsgWaitForMultipleObjects` and triggers `MovieModeApp.exit_app()` on the Tk main thread so `0xB6` keyboard lighting is restored before exit.
2. **Uninstaller Self-Deletion Fix:**  
   - Fixed `packaging/uninstaller_app.py` where `CREATE_NO_WINDOW | DETACHED_PROCESS` and `cmd.exe` nested parentheses prevented `Uninstall_K617MovieMode.exe` from self-deleting its own folder. Replaced with a hidden `powershell.exe -EncodedCommand` retry loop (`CREATE_NO_WINDOW` only, `cwd=install_dir.parent`).
3. **DRM Counter Reset on Re-Activation:**  
   - Added `ScreenColorAnalyzer.reset()` in `movie_mode/color_analysis.py` and invoked it in `AppController.start_movie_mode()` alongside `self._mapper.reset()`.
4. **Documentation Consistency:**  
   - Updated `packaging/QUICK_START_GUIDE.txt` and `packaging/installer_app.py` so shortcut (`Ctrl + Alt + M`) and UI button names (`Turn OFF` / `Exit & Restore Lighting`) match the implemented UI and settings defaults.
5. **Automated `release/` Staging:**  
   - Updated `packaging/build_release.py` to pass `--paths packaging` cleanly and copy final executables and `.txt` guides into `release/` and `release/portable/`.

---

## 3. Verification Results (Latest Runs Observed)

### A. Python Source Integration Suite (`python run_phase_ef_tests.py`)
- `[1/6]` Settings persistence, hotkey parser, and Windows startup HKCU toggle: **PASS**
- `[2/6]` Single-instance mutex guard (`Local\K617MovieMode_AppInstance`): **PASS**
- `[3/6]` Global hotkey (`RegisterHotKey`), live ON/OFF on physical K617 (`COL08`), shutdown `0xB6` restore, and unchanged `0xB6`/`0xBC` flash pages: **PASS**
- `[4/6]` HID disconnection & automatic live reconnection recovery: **PASS**
- `[5/6]` UI startup (`--minimized`) & tray lifecycle clean exit: **PASS**
- `[6/6]` Floating UI visible render, toggle, and clean exit (`after_cancel`): **PASS**
- **Result:** 6/6 passed with zero warnings.

### B. Packaged Executables End-to-End Verification (Clean Pass, Exit Code 0)
- **Hardware Baseline:** K617 connected (`FW 0x0103`), `KeyboardDrv.exe` closed, `0xB6` and `0xBC` snapshotted read-only.
- **Portable Executable (`release/portable/K617MovieMode.exe --minimized`):**
  - Self-extracted and reached ready state in **6.29s** (`Local\K617MovieMode_ExitSignal` active).
  - Verified settings stored in `%LOCALAPPDATA%\K617MovieMode\settings.json` (`start_with_windows = false`), zero files written into `release/portable/`, and `HKCU\...\Run\K617MovieMode` untouched.
  - Exited cleanly (`rc = 0`) when signaled via `Local\K617MovieMode_ExitSignal`.
- **One-Click Installer (`release/K617MovieMode_Setup.exe --silent --no-launch --no-notepad`) & Uninstaller (`Uninstall_K617MovieMode.exe --silent`):**
  - Setup completed in **23.95s** into an isolated test folder, creating `K617MovieMode.exe`, `Uninstall_K617MovieMode.exe`, `QUICK_START_GUIDE.txt`, `KNOWN_LIMITATIONS.txt`, `settings.json` (`start_with_windows = true`, `start_minimized = true`), `HKCU\...\Run\K617MovieMode` (`--minimized`), `HKCU\...\Uninstall\K617MovieMode`, Start Menu shortcuts, and Desktop shortcut.
  - Launched the installed `K617MovieMode.exe --minimized` and executed the installed `Uninstall_K617MovieMode.exe --silent` while it ran: uninstaller completed in **11.19s**, signaled graceful app exit (`rc = 0`), removed `HKCU Run` and `HKCU Uninstall` entries, removed Start Menu/Desktop shortcuts, removed test settings, and self-deleted its entire install directory (`Uninstall_K617MovieMode.exe` included).
- **Post-Test Hardware Integrity:**
  - Read-only `0xB6` and `0xBC` HID reports after all executable tests matched pre-test baseline **byte-for-byte**.

---

## 4. Known Limitations & Unverified Desktop-Only Items

- **DRM-Protected Video:** Windows DXGI/GDI blocks capturing protected content surfaces (e.g., Netflix app/Edge, Prime Video). `ScreenColorAnalyzer` detects protected/blackout frames cleanly without bypassing DRM and retains/dims previous lighting smoothly.
- **Original Redragon Software Conflict:** Official `KeyboardDrv.exe` shares the keyboard USB HID interface; close it before toggling Movie Mode ON. Saved Redragon onboard profiles and `C:\Users\Asus\AppData\Local\K616RGB` are never altered.
- **Unverified From Agent Session (`exebox` isolated desktop):**
  - Because the assistant session runs in an isolated Windows desktop (`exebox`), interactive desktop actions could not be triggered directly in this Phase G pass: double-clicking `K617MovieMode_Setup.exe` GUI + Notepad `QUICK_START_GUIDE.txt` popup on the logged-in desktop, physically pressing `Ctrl+Alt+M` to stream live DXGI video from `K617MovieMode.exe`, Windows sign-out/reboot autostart behavior, and SmartScreen prompts on an unsigned PyInstaller binary. These should be confirmed on your normal Windows 11 desktop.
