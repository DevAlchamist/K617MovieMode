"""Minimal Windows 11 floating control panel and system tray interface."""

import ctypes
import threading
import tkinter as tk
from tkinter import ttk
from typing import Dict, Optional
from PIL import Image
import pystray

from .app_controller import AppController, AppStatus
from .icons import get_asset_path, render_brand_icon
from .keymap import KEYS
from .settings import VALID_FPS

_BG = "#13161C"
_CARD = "#1B202A"
_BORDER = "#2A3140"
_TEXT = "#F1F5F9"
_MUTED = "#94A3B8"
_ACCENT = "#38BDF8"
_GREEN = "#10B981"
_AMBER = "#F59E0B"
_RED = "#EF4444"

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


def _enable_win11_dark_titlebar(root: tk.Tk) -> None:
    """Apply DWM immersive dark mode to the Tk window on Windows 11."""
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        val = ctypes.c_int(1)
        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass


def _make_tray_icon(active: bool) -> Image.Image:
    """Load or render a crisp 64x64 tray icon reflecting Movie Mode active/idle state."""
    asset = get_asset_path("tray_active.png" if active else "tray_idle.png")
    if asset.exists():
        try:
            return Image.open(asset).convert("RGBA")
        except Exception:
            pass
    return render_brand_icon(active=active, size=64)


class MovieModeApp:
    """Manages the floating Tkinter window and background pystray icon."""

    def __init__(self, controller: AppController, start_minimized: bool = False) -> None:
        self.ctrl = controller
        self._start_minimized = start_minimized or controller.settings.start_minimized
        self._is_visible = not self._start_minimized
        self._closing = False

        self.root = tk.Tk()
        self.root.title("K617 Movie Mode")
        self.root.configure(bg=_BG)
        self.root.resizable(False, False)
        self.root.geometry("474x570")
        ico_path = get_asset_path("app.ico")
        if ico_path.exists():
            try:
                self.root.iconbitmap(default=str(ico_path))
            except Exception:
                pass
        self.root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)

        if self.ctrl.settings.always_on_top:
            self.root.attributes("-topmost", True)

        self._style_ttk()
        self._key_rects: Dict[int, int] = {}
        self._build_ui()
        _enable_win11_dark_titlebar(self.root)

        if self._start_minimized:
            self.root.withdraw()

        self._tray_icon: Optional[pystray.Icon] = None
        self._last_tray_active: Optional[bool] = None
        self._after_id: Optional[str] = None
        self._start_tray()

        self.ctrl.set_exit_handler(lambda: self.root.after(0, self.exit_app))
        self.ctrl.start()
        self._schedule_refresh()

    def _style_ttk(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TCombobox", fieldbackground=_BG, background=_CARD, foreground=_TEXT, bordercolor=_BORDER)
        style.map("TCombobox", fieldbackground=[("readonly", _BG)], foreground=[("readonly", _TEXT)])

    def _build_ui(self) -> None:
        pad = 14
        outer = tk.Frame(self.root, bg=_BG)
        outer.pack(fill="both", expand=True, padx=pad, pady=12)

        # --- Header & Toggle ---
        hdr = tk.Frame(outer, bg=_CARD, highlightbackground=_BORDER, highlightthickness=1)
        hdr.pack(fill="x", pady=(0, 8))

        left_hdr = tk.Frame(hdr, bg=_CARD)
        left_hdr.pack(side="left", padx=12, pady=10)
        tk.Label(left_hdr, text="K617 Movie Mode", fg=_TEXT, bg=_CARD, font=("Segoe UI Semibold", 12)).pack(anchor="w")

        status_line = tk.Frame(left_hdr, bg=_CARD)
        status_line.pack(anchor="w", pady=(2, 0))
        self.badge_lbl = tk.Label(status_line, text="IDLE", fg="#0F172A", bg=_MUTED, font=("Segoe UI Bold", 8), padx=6, pady=1)
        self.badge_lbl.pack(side="left")
        self.hid_lbl = tk.Label(status_line, text="  Idle · Redragon preserved", fg=_MUTED, bg=_CARD, font=("Segoe UI", 9))
        self.hid_lbl.pack(side="left")

        right_hdr = tk.Frame(hdr, bg=_CARD)
        right_hdr.pack(side="right", padx=12, pady=10)
        self.toggle_btn = tk.Button(
            right_hdr,
            text="Turn ON",
            command=self._on_toggle,
            bg=_ACCENT,
            fg="#090D16",
            activebackground="#7DD3FC",
            relief="flat",
            font=("Segoe UI Semibold", 9),
            padx=14,
            pady=5,
            cursor="hand2",
        )
        self.toggle_btn.pack(anchor="e")
        self.metrics_lbl = tk.Label(right_hdr, text="0.0 FPS · 0% Bright", fg=_MUTED, bg=_CARD, font=("Segoe UI", 8))
        self.metrics_lbl.pack(anchor="e", pady=(4, 0))

        # --- Error / DRM Banner ---
        self.banner_lbl = tk.Label(
            outer,
            text="",
            fg=_AMBER,
            bg="#261F14",
            font=("Segoe UI", 8),
            anchor="w",
            padx=8,
            pady=4,
            wraplength=430,
        )

        # --- 61-Key Live Preview Canvas ---
        prev_card = tk.Frame(outer, bg=_CARD, highlightbackground=_BORDER, highlightthickness=1)
        prev_card.pack(fill="x", pady=(0, 8))
        self.kb_canvas = tk.Canvas(prev_card, width=438, height=136, bg="#101319", highlightthickness=0)
        self.kb_canvas.pack(padx=4, pady=4)
        self._init_keyboard_canvas()

        # --- Sliders Card ---
        ctrl_card = tk.Frame(outer, bg=_CARD, highlightbackground=_BORDER, highlightthickness=1)
        ctrl_card.pack(fill="x", pady=(0, 8))

        s = self.ctrl.settings
        self.var_bright = tk.DoubleVar(value=s.brightness)
        self.var_intensity = tk.DoubleVar(value=s.colour_intensity)
        self.var_smooth = tk.DoubleVar(value=s.transition_smoothness)
        self.var_sens = tk.DoubleVar(value=s.colour_sensitivity)

        self._add_slider(ctrl_card, "Brightness", self.var_bright, 0.05, 1.0, 0.01, "brightness", pct=True)
        self._add_slider(ctrl_card, "Colour Intensity", self.var_intensity, 0.5, 2.0, 0.05, "colour_intensity", pct=False)
        self._add_slider(ctrl_card, "Smoothing", self.var_smooth, 0.0, 1.0, 0.02, "transition_smoothness", pct=True)
        self._add_slider(ctrl_card, "Sensitivity", self.var_sens, 0.0, 2.5, 0.05, "colour_sensitivity", pct=False)

        # --- FPS & Monitor Row ---
        row_fm = tk.Frame(ctrl_card, bg=_CARD)
        row_fm.pack(fill="x", padx=12, pady=(4, 8))

        tk.Label(row_fm, text="FPS", fg=_MUTED, bg=_CARD, font=("Segoe UI", 9)).pack(side="left")
        self.var_fps = tk.IntVar(value=s.fps)
        for fps_val in VALID_FPS:
            rb = tk.Radiobutton(
                row_fm,
                text=str(fps_val),
                variable=self.var_fps,
                value=fps_val,
                command=lambda v=fps_val: self.ctrl.update_settings(fps=v),
                bg=_CARD,
                fg=_TEXT,
                selectcolor=_BG,
                activebackground=_CARD,
                activeforeground=_ACCENT,
                font=("Segoe UI", 8),
                highlightthickness=0,
            )
            rb.pack(side="left", padx=(4, 0))

        tk.Label(row_fm, text="Monitor", fg=_MUTED, bg=_CARD, font=("Segoe UI", 9)).pack(side="left", padx=(14, 6))
        monitors = self.ctrl.get_monitors()
        mon_labels = [f"Display {m.index + 1} ({m.width}x{m.height})" for m in monitors] or ["Display 1"]
        self.mon_combo = ttk.Combobox(row_fm, values=mon_labels, state="readonly", width=18, font=("Segoe UI", 8))
        sel_idx = min(s.monitor_index, len(mon_labels) - 1)
        self.mon_combo.current(sel_idx)
        self.mon_combo.bind("<<ComboboxSelected>>", self._on_monitor_change)
        self.mon_combo.pack(side="right")

        # --- Behaviour Checkboxes ---
        row_chk = tk.Frame(ctrl_card, bg=_CARD)
        row_chk.pack(fill="x", padx=12, pady=(0, 8))

        self.var_regions = tk.BooleanVar(value=s.enable_region_analysis)
        self.var_auto_b = tk.BooleanVar(value=s.auto_brightness)
        self.var_topmost = tk.BooleanVar(value=s.always_on_top)

        self._add_chk(row_chk, "Region Gradients", self.var_regions, lambda: self.ctrl.update_settings(enable_region_analysis=self.var_regions.get()))
        self._add_chk(row_chk, "Auto Brightness", self.var_auto_b, lambda: self.ctrl.update_settings(auto_brightness=self.var_auto_b.get()))
        self._add_chk(row_chk, "Always on Top", self.var_topmost, self._on_topmost_change)

        # --- Shortcut & Startup Card ---
        foot = tk.Frame(outer, bg=_CARD, highlightbackground=_BORDER, highlightthickness=1)
        foot.pack(fill="x")

        sc_row = tk.Frame(foot, bg=_CARD)
        sc_row.pack(fill="x", padx=12, pady=(8, 4))
        tk.Label(sc_row, text="Shortcut", fg=_MUTED, bg=_CARD, font=("Segoe UI", 9)).pack(side="left")
        self.var_shortcut = tk.StringVar(value=s.shortcut)
        sc_entry = tk.Entry(
            sc_row, textvariable=self.var_shortcut, bg=_BG, fg=_TEXT,
            insertbackground=_TEXT, relief="flat", font=("Segoe UI", 9), width=16,
            highlightbackground=_BORDER, highlightthickness=1,
        )
        sc_entry.pack(side="left", padx=8)
        tk.Button(
            sc_row, text="Apply", command=self._on_apply_shortcut,
            bg=_BORDER, fg=_TEXT, relief="flat", font=("Segoe UI", 8), padx=10, pady=2, cursor="hand2"
        ).pack(side="left")
        self.sc_status_lbl = tk.Label(sc_row, text="", fg=_MUTED, bg=_CARD, font=("Segoe UI", 8))
        self.sc_status_lbl.pack(side="right")

        st_row = tk.Frame(foot, bg=_CARD)
        st_row.pack(fill="x", padx=12, pady=(2, 8))
        self.var_min = tk.BooleanVar(value=s.start_minimized)
        self.var_win_start = tk.BooleanVar(value=s.start_with_windows)
        self._add_chk(st_row, "Launch Minimized", self.var_min, lambda: self.ctrl.update_settings(start_minimized=self.var_min.get()))
        self._add_chk(st_row, "Start with Windows", self.var_win_start, lambda: self.ctrl.update_settings(start_with_windows=self.var_win_start.get()))

        btn_row = tk.Frame(outer, bg=_BG)
        btn_row.pack(fill="x", pady=(8, 0))
        tk.Button(
            btn_row, text="Minimize to Tray", command=self.hide_to_tray,
            bg=_CARD, fg=_TEXT, relief="flat", font=("Segoe UI", 9), padx=12, pady=4,
            highlightbackground=_BORDER, highlightthickness=1, cursor="hand2"
        ).pack(side="left")
        tk.Button(
            btn_row, text="Exit & Restore Lighting", command=self.exit_app,
            bg="#2B181B", fg="#FCA5A5", relief="flat", font=("Segoe UI", 9), padx=12, pady=4,
            highlightbackground="#5B2127", highlightthickness=1, cursor="hand2"
        ).pack(side="right")

    def _add_slider(self, parent, label: str, var: tk.DoubleVar, frm: float, to: float, res: float, setting_key: str, pct: bool) -> None:
        row = tk.Frame(parent, bg=_CARD)
        row.pack(fill="x", padx=12, pady=(6, 0))
        tk.Label(row, text=label, fg=_TEXT, bg=_CARD, font=("Segoe UI", 9), width=14, anchor="w").pack(side="left")
        val_lbl = tk.Label(row, text="", fg=_ACCENT, bg=_CARD, font=("Segoe UI", 8), width=5, anchor="e")
        val_lbl.pack(side="right")

        def fmt(v: float) -> str:
            return f"{int(round(v * 100))}%" if pct else f"{v:.2f}"

        val_lbl.config(text=fmt(var.get()))

        def on_move(_val_str: str) -> None:
            v = var.get()
            val_lbl.config(text=fmt(v))
            self.ctrl.update_settings(**{setting_key: v})

        scale = tk.Scale(
            row, variable=var, from_=frm, to=to, resolution=res, orient="horizontal",
            showvalue=False, command=on_move, bg=_CARD, fg=_TEXT, troughcolor=_BG,
            activebackground=_ACCENT, highlightthickness=0, bd=0, sliderlength=14,
        )
        scale.pack(side="left", fill="x", expand=True, padx=(4, 6))

    def _add_chk(self, parent, text: str, var: tk.BooleanVar, cmd) -> None:
        tk.Checkbutton(
            parent, text=text, variable=var, command=cmd,
            bg=_CARD, fg=_MUTED, selectcolor=_BG, activebackground=_CARD,
            activeforeground=_TEXT, font=("Segoe UI", 8), highlightthickness=0
        ).pack(side="left", padx=(0, 8))

    def _init_keyboard_canvas(self) -> None:
        unit = 26.5
        gap = 2.5
        x0, y0 = 6.0, 5.0
        rows_def = [KEYS[0:14], KEYS[14:28], KEYS[28:41], KEYS[41:53], KEYS[53:61]]
        for r_idx, row_keys in enumerate(rows_def):
            cx = x0
            y1 = y0 + r_idx * (unit + gap)
            y2 = y1 + unit - 3
            for k in row_keys:
                w = _KEY_WIDTHS.get(k.name, 1.0) * unit + (_KEY_WIDTHS.get(k.name, 1.0) - 1.0) * gap
                rect_id = self.kb_canvas.create_rectangle(
                    cx, y1, cx + w - 2, y2, fill="#1E2430", outline="#2E3748", width=1
                )
                self._key_rects[k.slot] = rect_id
                cx += w + gap

    def _on_toggle(self) -> None:
        self.ctrl.toggle_movie_mode()

    def _on_monitor_change(self, _evt=None) -> None:
        idx = max(0, self.mon_combo.current())
        self.ctrl.update_settings(monitor_index=idx)

    def _on_topmost_change(self) -> None:
        top = self.var_topmost.get()
        self.root.attributes("-topmost", top)
        self.ctrl.update_settings(always_on_top=top)

    def _on_apply_shortcut(self) -> None:
        ok, err = self.ctrl.update_settings(shortcut=self.var_shortcut.get())
        if ok:
            self.var_shortcut.set(self.ctrl.settings.shortcut)
            self.sc_status_lbl.config(text="Saved", fg=_GREEN)
        else:
            self.sc_status_lbl.config(text=err[:26], fg=_RED)

    def _start_tray(self) -> None:
        menu = pystray.Menu(
            pystray.MenuItem("Show / Hide Controls", lambda _icon, _item: self.root.after(0, self.toggle_window), default=True),
            pystray.MenuItem("Toggle Movie Mode", lambda _icon, _item: self.ctrl.toggle_movie_mode()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Exit Movie Mode", lambda _icon, _item: self.root.after(0, self.exit_app)),
        )
        self._tray_icon = pystray.Icon(
            "K617MovieMode", _make_tray_icon(False), "K617 Movie Mode (Idle)", menu
        )
        threading.Thread(target=self._tray_icon.run, name="K617TrayThread", daemon=True).start()

    def toggle_window(self) -> None:
        if self._is_visible:
            self.hide_to_tray()
        else:
            self.show_window()

    def show_window(self) -> None:
        self._is_visible = True
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def hide_to_tray(self) -> None:
        self._is_visible = False
        self.root.withdraw()

    def exit_app(self) -> None:
        if self._closing:
            return
        self._closing = True
        if self._after_id is not None:
            try:
                self.root.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None
        self.ctrl.shutdown()
        if self._tray_icon:
            try:
                self._tray_icon.stop()
            except Exception:
                pass
        self.root.quit()
        self.root.destroy()

    def _schedule_refresh(self) -> None:
        if self._closing:
            return
        st = self.ctrl.get_status()
        self._apply_status(st)
        if not self._closing:
            self._after_id = self.root.after(66, self._schedule_refresh)  # ~15 Hz UI refresh only

    def _apply_status(self, st: AppStatus) -> None:
        # Update tray icon only on active state transition
        if self._tray_icon and self._last_tray_active != st.active:
            self._last_tray_active = st.active
            try:
                self._tray_icon.icon = _make_tray_icon(st.active)
                self._tray_icon.title = f"K617 Movie Mode ({'Active' if st.active else 'Idle'})"
            except Exception:
                pass

        if not self._is_visible:
            return

        if st.active:
            self.badge_lbl.config(text="ACTIVE", bg=_GREEN, fg="#052E16")
            self.toggle_btn.config(text="Turn OFF", bg="#334155", fg=_TEXT, activebackground="#475569")
        else:
            self.badge_lbl.config(text="IDLE", bg=_MUTED, fg="#0F172A")
            self.toggle_btn.config(text="Turn ON", bg=_ACCENT, fg="#090D16", activebackground="#7DD3FC")

        fw = f" · FW 0x{st.firmware_version:04X}" if st.firmware_version else ""
        self.hid_lbl.config(text=f"  {st.hid_state}{fw}")
        self.metrics_lbl.config(text=f"{st.capture_fps:.1f} FPS · {int(round(st.effective_brightness * 100))}% Bright")

        if st.error_message:
            self.banner_lbl.config(text=st.error_message)
            if not self.banner_lbl.winfo_ismapped():
                self.banner_lbl.pack(fill="x", pady=(0, 8), before=self.kb_canvas.master)
        else:
            if self.banner_lbl.winfo_ismapped():
                self.banner_lbl.pack_forget()

        for slot, rect_id in self._key_rects.items():
            r, g, b = st.key_rgb.get(slot, (0, 0, 0))
            if not st.active:
                fill = "#1E2430"
            else:
                fill = f"#{r:02x}{g:02x}{b:02x}"
            self.kb_canvas.itemconfig(rect_id, fill=fill)

    def run(self) -> None:
        self.root.mainloop()