"""Windows-native screen capture via DXGI Desktop Duplication with GDI fallback.

Includes automatic monitor enumeration, low-overhead strided downsampling from the
DXGI staging texture, idle-frame caching on DXGI_ERROR_WAIT_TIMEOUT, graceful
ACCESS_LOST recovery, GDI StretchBlt fallback, and DRM/unavailable-frame detection.
"""

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import time
from typing import List, Optional
import numpy as np

# ---------------------------------------------------------------------------
# COM & Win32 / DXGI / D3D11 / GDI32 Definitions
# ---------------------------------------------------------------------------

_d3d11 = ctypes.WinDLL("d3d11", use_last_error=True)
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

try:
    _user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
except Exception:
    try:
        _user32.SetProcessDPIAware()
    except Exception:
        pass


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _make_guid(s: str) -> _GUID:
    import uuid
    u = uuid.UUID(s)
    d4 = (ctypes.c_ubyte * 8).from_buffer_copy(u.bytes[8:])
    return _GUID(u.time_low, u.time_mid, u.time_hi_version, d4)


IID_IDXGIDevice = _make_guid("{54ec77fa-1377-44e6-8c32-88fd5f44c84c}")
IID_IDXGIAdapter = _make_guid("{2411e7e1-12ac-4ccf-bd14-9798e8534dc0}")
IID_IDXGIOutput1 = _make_guid("{00cddea8-939b-4b83-a340-a685226666cc}")
IID_ID3D11Texture2D = _make_guid("{6f15aaf2-d208-4e89-9ab4-489535d34f9c}")

DXGI_ERROR_NOT_FOUND = 0x887A0002
DXGI_ERROR_ACCESS_LOST = 0x887A0026
DXGI_ERROR_WAIT_TIMEOUT = 0x887A0027
DXGI_ERROR_ACCESS_DENIED = 0x887A002B
E_ACCESSDENIED = 0x80070005

D3D_DRIVER_TYPE_HARDWARE = 1
D3D11_SDK_VERSION = 7
D3D11_USAGE_STAGING = 3
D3D11_CPU_ACCESS_READ = 0x20000
D3D11_MAP_READ = 1

SRCCOPY = 0x00CC0020
COLORONCOLOR = 3
DIB_RGB_COLORS = 0


class _DXGI_OUTPUT_DESC(ctypes.Structure):
    _fields_ = [
        ("DeviceName", wintypes.WCHAR * 32),
        ("DesktopCoordinates", wintypes.RECT),
        ("AttachedToDesktop", wintypes.BOOL),
        ("Rotation", ctypes.c_int),
        ("Monitor", wintypes.HANDLE),
    ]


class _DXGI_SAMPLE_DESC(ctypes.Structure):
    _fields_ = [("Count", wintypes.UINT), ("Quality", wintypes.UINT)]


class _D3D11_TEXTURE2D_DESC(ctypes.Structure):
    _fields_ = [
        ("Width", wintypes.UINT),
        ("Height", wintypes.UINT),
        ("MipLevels", wintypes.UINT),
        ("ArraySize", wintypes.UINT),
        ("Format", wintypes.UINT),
        ("SampleDesc", _DXGI_SAMPLE_DESC),
        ("Usage", wintypes.UINT),
        ("BindFlags", wintypes.UINT),
        ("CPUAccessFlags", wintypes.UINT),
        ("MiscFlags", wintypes.UINT),
    ]


class _D3D11_MAPPED_SUBRESOURCE(ctypes.Structure):
    _fields_ = [
        ("pData", ctypes.c_void_p),
        ("RowPitch", wintypes.UINT),
        ("DepthPitch", wintypes.UINT),
    ]


class _DXGI_OUTDUPL_POINTER_POSITION(ctypes.Structure):
    _fields_ = [("Position", wintypes.POINT), ("Visible", wintypes.BOOL)]


class _DXGI_OUTDUPL_FRAME_INFO(ctypes.Structure):
    _fields_ = [
        ("LastPresentTime", ctypes.c_int64),
        ("LastMouseUpdateTime", ctypes.c_int64),
        ("AccumulatedFrames", wintypes.UINT),
        ("RectsCoalesced", wintypes.BOOL),
        ("ProtectedContentMaskedOut", wintypes.BOOL),
        ("PointerPosition", _DXGI_OUTDUPL_POINTER_POSITION),
        ("TotalMetadataBufferSize", wintypes.UINT),
        ("PointerShapeBufferSize", wintypes.UINT),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


def _vcall(obj: ctypes.c_void_p, index: int, restype, *argtypes):
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    fn_type = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    fn = fn_type(vtbl[index])
    return lambda *args: fn(obj, *args)


def _release(obj: Optional[ctypes.c_void_p]) -> None:
    if obj:
        try:
            _vcall(obj, 2, wintypes.ULONG)()
        except Exception:
            pass


def _to_u32(hr: int) -> int:
    return hr & 0xFFFFFFFF


@dataclass(frozen=True)
class MonitorInfo:
    """Describes an attached Windows display output."""

    index: int
    device_name: str
    width: int
    height: int
    left: int
    top: int


@dataclass
class CapturedFrame:
    """Downsampled RGB frame and capture diagnostics."""

    rgb: np.ndarray            # uint8 HxWx3 RGB array
    protected_masked: bool     # True if OS masked protected (DRM) content
    timed_out: bool            # True if reused previous frame on WAIT_TIMEOUT
    capture_ms: float
    backend: str               # "dxgi" | "gdi" | "synthetic" | "video"


def enumerate_monitors() -> List[MonitorInfo]:
    """List attached monitors via DXGI without creating duplication sessions."""
    monitors: List[MonitorInfo] = []
    device = ctypes.c_void_p()
    context = ctypes.c_void_p()
    feature_level = wintypes.UINT()
    hr = _d3d11.D3D11CreateDevice(
        None, D3D_DRIVER_TYPE_HARDWARE, None, 0, None, 0,
        D3D11_SDK_VERSION, ctypes.byref(device), ctypes.byref(feature_level), ctypes.byref(context)
    )
    if hr < 0:
        return monitors

    dxgi_dev = ctypes.c_void_p()
    adapter = ctypes.c_void_p()
    try:
        if _vcall(device, 0, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))(
            ctypes.byref(IID_IDXGIDevice), ctypes.byref(dxgi_dev)
        ) < 0:
            return monitors
        if _vcall(dxgi_dev, 6, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))(
            ctypes.byref(IID_IDXGIAdapter), ctypes.byref(adapter)
        ) < 0:
            return monitors

        idx = 0
        while True:
            out = ctypes.c_void_p()
            hr_out = _to_u32(_vcall(adapter, 7, ctypes.c_long, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))(idx, ctypes.byref(out)))
            if hr_out == DXGI_ERROR_NOT_FOUND or not out:
                break
            desc = _DXGI_OUTPUT_DESC()
            if _vcall(out, 7, ctypes.c_long, ctypes.POINTER(_DXGI_OUTPUT_DESC))(ctypes.byref(desc)) >= 0:
                if desc.AttachedToDesktop:
                    r = desc.DesktopCoordinates
                    monitors.append(
                        MonitorInfo(
                            index=len(monitors),
                            device_name=desc.DeviceName,
                            width=r.right - r.left,
                            height=r.bottom - r.top,
                            left=r.left,
                            top=r.top,
                        )
                    )
            _release(out)
            idx += 1
    finally:
        _release(adapter)
        _release(dxgi_dev)
        _release(context)
        _release(device)
    return monitors


class DxgiScreenCapturer:
    """Low-overhead DXGI Desktop Duplication capturer with strided downsampling."""

    def __init__(self, monitor_index: int = 0, target_width: int = 96, target_height: int = 54) -> None:
        self.monitor_index = monitor_index
        self.target_width = max(16, target_width)
        self.target_height = max(9, target_height)

        self._device = ctypes.c_void_p()
        self._context = ctypes.c_void_p()
        self._dupl = ctypes.c_void_p()
        self._staging = ctypes.c_void_p()
        self._monitor: Optional[MonitorInfo] = None
        self._last_rgb: Optional[np.ndarray] = None
        self.last_hr: int = 0
        self.access_denied: bool = False

    @property
    def monitor(self) -> Optional[MonitorInfo]:
        return self._monitor

    def open(self) -> bool:
        """Initialize D3D11 device, IDXGIOutputDuplication, and staging texture."""
        self.close()
        self.access_denied = False
        self.last_hr = 0

        device = ctypes.c_void_p()
        context = ctypes.c_void_p()
        feature_level = wintypes.UINT()
        hr = _d3d11.D3D11CreateDevice(
            None, D3D_DRIVER_TYPE_HARDWARE, None, 0, None, 0,
            D3D11_SDK_VERSION, ctypes.byref(device), ctypes.byref(feature_level), ctypes.byref(context)
        )
        if hr < 0:
            self.last_hr = _to_u32(hr)
            return False

        dxgi_dev = ctypes.c_void_p()
        adapter = ctypes.c_void_p()
        out = ctypes.c_void_p()
        out1 = ctypes.c_void_p()
        dupl = ctypes.c_void_p()
        try:
            if _vcall(device, 0, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))(
                ctypes.byref(IID_IDXGIDevice), ctypes.byref(dxgi_dev)
            ) < 0:
                return False
            if _vcall(dxgi_dev, 6, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))(
                ctypes.byref(IID_IDXGIAdapter), ctypes.byref(adapter)
            ) < 0:
                return False

            attached_idx = 0
            enum_idx = 0
            selected_desc = None
            while True:
                cand = ctypes.c_void_p()
                hr_out = _to_u32(_vcall(adapter, 7, ctypes.c_long, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))(enum_idx, ctypes.byref(cand)))
                if hr_out == DXGI_ERROR_NOT_FOUND or not cand:
                    break
                desc = _DXGI_OUTPUT_DESC()
                if _vcall(cand, 7, ctypes.c_long, ctypes.POINTER(_DXGI_OUTPUT_DESC))(ctypes.byref(desc)) >= 0 and desc.AttachedToDesktop:
                    if attached_idx == self.monitor_index:
                        out = cand
                        selected_desc = desc
                        break
                    attached_idx += 1
                _release(cand)
                enum_idx += 1

            if not out or selected_desc is None:
                return False

            if _vcall(out, 0, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))(
                ctypes.byref(IID_IDXGIOutput1), ctypes.byref(out1)
            ) < 0:
                return False

            hr_dup = _to_u32(_vcall(out1, 22, ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(device, ctypes.byref(dupl)))
            self.last_hr = hr_dup
            if hr_dup in (DXGI_ERROR_ACCESS_DENIED, E_ACCESSDENIED) or not dupl:
                self.access_denied = hr_dup in (DXGI_ERROR_ACCESS_DENIED, E_ACCESSDENIED)
                return False

            r = selected_desc.DesktopCoordinates
            w = r.right - r.left
            h = r.bottom - r.top
            self._monitor = MonitorInfo(
                index=self.monitor_index,
                device_name=selected_desc.DeviceName,
                width=w,
                height=h,
                left=r.left,
                top=r.top,
            )

            tex_desc = _D3D11_TEXTURE2D_DESC(
                Width=w,
                Height=h,
                MipLevels=1,
                ArraySize=1,
                Format=87,  # DXGI_FORMAT_B8G8R8A8_UNORM
                SampleDesc=_DXGI_SAMPLE_DESC(1, 0),
                Usage=D3D11_USAGE_STAGING,
                BindFlags=0,
                CPUAccessFlags=D3D11_CPU_ACCESS_READ,
                MiscFlags=0,
            )
            staging = ctypes.c_void_p()
            if _vcall(device, 5, ctypes.c_long, ctypes.POINTER(_D3D11_TEXTURE2D_DESC), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                ctypes.byref(tex_desc), None, ctypes.byref(staging)
            ) < 0:
                _release(dupl)
                return False

            self._device = device
            self._context = context
            self._dupl = dupl
            self._staging = staging
            device = ctypes.c_void_p()
            context = ctypes.c_void_p()
            return True
        finally:
            _release(out1)
            _release(out)
            _release(adapter)
            _release(dxgi_dev)
            _release(context)
            _release(device)

    def capture(self, timeout_ms: int = 16) -> Optional[CapturedFrame]:
        """Acquire the next desktop frame and return a downsampled RGB array."""
        t0 = time.perf_counter()
        if not self._dupl:
            if not self.open():
                return None

        frame_info = _DXGI_OUTDUPL_FRAME_INFO()
        res = ctypes.c_void_p()
        hr = _to_u32(
            _vcall(
                self._dupl, 8, ctypes.c_long,
                wintypes.UINT, ctypes.POINTER(_DXGI_OUTDUPL_FRAME_INFO), ctypes.POINTER(ctypes.c_void_p)
            )(timeout_ms, ctypes.byref(frame_info), ctypes.byref(res))
        )
        self.last_hr = hr

        if hr == DXGI_ERROR_WAIT_TIMEOUT:
            if self._last_rgb is not None:
                return CapturedFrame(
                    rgb=self._last_rgb,
                    protected_masked=False,
                    timed_out=True,
                    capture_ms=(time.perf_counter() - t0) * 1000.0,
                    backend="dxgi",
                )
            return None

        if hr == DXGI_ERROR_ACCESS_LOST:
            self.close()
            return None

        if hr in (DXGI_ERROR_ACCESS_DENIED, E_ACCESSDENIED) or hr >= 0x80000000:
            self.access_denied = hr in (DXGI_ERROR_ACCESS_DENIED, E_ACCESSDENIED)
            self.close()
            return None

        tex = ctypes.c_void_p()
        try:
            if _vcall(res, 0, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))(
                ctypes.byref(IID_ID3D11Texture2D), ctypes.byref(tex)
            ) < 0:
                return None

            _vcall(self._context, 47, None, ctypes.c_void_p, ctypes.c_void_p)(self._staging, tex)

            mapped = _D3D11_MAPPED_SUBRESOURCE()
            hr_map = _vcall(
                self._context, 14, ctypes.c_long,
                ctypes.c_void_p, wintypes.UINT, wintypes.UINT, wintypes.UINT, ctypes.POINTER(_D3D11_MAPPED_SUBRESOURCE)
            )(self._staging, 0, D3D11_MAP_READ, 0, ctypes.byref(mapped))
            if hr_map < 0 or not mapped.pData:
                return None

            try:
                mon = self._monitor
                stride = mapped.RowPitch
                buf_type = ctypes.c_uint8 * (stride * mon.height)
                raw = np.frombuffer(buf_type.from_address(mapped.pData), dtype=np.uint8).reshape(mon.height, stride)
                step_y = max(1, mon.height // self.target_height)
                step_x = max(1, mon.width // self.target_width)
                b = raw[::step_y, 0 : mon.width * 4 : 4 * step_x]
                g = raw[::step_y, 1 : mon.width * 4 : 4 * step_x]
                r = raw[::step_y, 2 : mon.width * 4 : 4 * step_x]
                rgb = np.stack((r, g, b), axis=-1).copy()
            finally:
                _vcall(self._context, 15, None, ctypes.c_void_p, wintypes.UINT)(self._staging, 0)

            self._last_rgb = rgb
            return CapturedFrame(
                rgb=rgb,
                protected_masked=bool(frame_info.ProtectedContentMaskedOut),
                timed_out=False,
                capture_ms=(time.perf_counter() - t0) * 1000.0,
                backend="dxgi",
            )
        finally:
            _release(tex)
            _release(res)
            if self._dupl:
                _vcall(self._dupl, 14, ctypes.c_long)()

    def close(self) -> None:
        _release(self._staging)
        _release(self._dupl)
        _release(self._context)
        _release(self._device)
        self._staging = ctypes.c_void_p()
        self._dupl = ctypes.c_void_p()
        self._context = ctypes.c_void_p()
        self._device = ctypes.c_void_p()


class GdiScreenCapturer:
    """Win32 GDI StretchBlt fallback capturer targeting downsampled dimensions directly."""

    def __init__(self, monitor: MonitorInfo, target_width: int = 96, target_height: int = 54) -> None:
        self.monitor = monitor
        self.target_width = max(16, target_width)
        self.target_height = max(9, target_height)
        self.access_denied = False
        self._src_dc = None
        self._mem_dc = None
        self._dib = None
        self._old_bmp = None
        self._bits = ctypes.c_void_p()

    def open(self) -> bool:
        self.close()
        self.access_denied = False
        src_dc = _user32.GetDC(0)
        if not src_dc:
            return False
        mem_dc = _gdi32.CreateCompatibleDC(src_dc)
        if not mem_dc:
            _user32.ReleaseDC(0, src_dc)
            return False

        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = self.target_width
        bmi.bmiHeader.biHeight = -self.target_height  # top-down DIB
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = DIB_RGB_COLORS

        bits = ctypes.c_void_p()
        dib = _gdi32.CreateDIBSection(mem_dc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
        if not dib or not bits:
            _gdi32.DeleteDC(mem_dc)
            _user32.ReleaseDC(0, src_dc)
            return False

        old = _gdi32.SelectObject(mem_dc, dib)
        _gdi32.SetStretchBltMode(mem_dc, COLORONCOLOR)
        self._src_dc = src_dc
        self._mem_dc = mem_dc
        self._dib = dib
        self._old_bmp = old
        self._bits = bits
        return True

    def capture(self) -> Optional[CapturedFrame]:
        t0 = time.perf_counter()
        if not self._mem_dc and not self.open():
            return None
        m = self.monitor
        ok = _gdi32.StretchBlt(
            self._mem_dc, 0, 0, self.target_width, self.target_height,
            self._src_dc, m.left, m.top, m.width, m.height, SRCCOPY
        )
        if not ok:
            err = ctypes.get_last_error()
            if err == 5:
                self.access_denied = True
            self.close()
            return None

        buf_type = ctypes.c_uint8 * (self.target_width * self.target_height * 4)
        bgra = np.frombuffer(buf_type.from_address(self._bits.value), dtype=np.uint8).reshape(
            self.target_height, self.target_width, 4
        )
        rgb = bgra[:, :, [2, 1, 0]].copy()
        return CapturedFrame(
            rgb=rgb,
            protected_masked=False,
            timed_out=False,
            capture_ms=(time.perf_counter() - t0) * 1000.0,
            backend="gdi",
        )

    def close(self) -> None:
        if self._mem_dc and self._old_bmp:
            _gdi32.SelectObject(self._mem_dc, self._old_bmp)
        if self._dib:
            _gdi32.DeleteObject(self._dib)
        if self._mem_dc:
            _gdi32.DeleteDC(self._mem_dc)
        if self._src_dc:
            _user32.ReleaseDC(0, self._src_dc)
        self._old_bmp = None
        self._dib = None
        self._mem_dc = None
        self._src_dc = None
        self._bits = ctypes.c_void_p()


class ScreenCapturer:
    """Unified screen capturer: prefers DXGI Desktop Duplication, falls back to GDI."""

    def __init__(self, monitor_index: int = 0, target_width: int = 96, target_height: int = 54) -> None:
        self.monitor_index = monitor_index
        self.target_width = target_width
        self.target_height = target_height
        self._monitors = enumerate_monitors()
        self._dxgi = DxgiScreenCapturer(monitor_index, target_width, target_height)
        self._gdi: Optional[GdiScreenCapturer] = None
        self._use_gdi = False
        self.access_denied = False
        self.active_backend = "dxgi"

    @property
    def monitors(self) -> List[MonitorInfo]:
        return self._monitors

    def select_monitor(self, monitor_index: int) -> None:
        self.close()
        self.monitor_index = monitor_index
        self._dxgi = DxgiScreenCapturer(monitor_index, self.target_width, self.target_height)
        self._gdi = None
        self._use_gdi = False

    def capture(self, timeout_ms: int = 16) -> Optional[CapturedFrame]:
        self.access_denied = False
        if not self._use_gdi:
            frame = self._dxgi.capture(timeout_ms=timeout_ms)
            if frame is not None:
                self.active_backend = "dxgi"
                return frame
            # Switch to GDI fallback if DXGI duplication is denied/unsupported
            if self._dxgi.access_denied or self._dxgi.last_hr not in (0, DXGI_ERROR_WAIT_TIMEOUT, DXGI_ERROR_ACCESS_LOST):
                self._use_gdi = True
            else:
                return None

        if self._gdi is None:
            if not self._monitors:
                self._monitors = enumerate_monitors()
            if not self._monitors:
                return None
            idx = min(self.monitor_index, len(self._monitors) - 1)
            self._gdi = GdiScreenCapturer(self._monitors[idx], self.target_width, self.target_height)

        frame = self._gdi.capture()
        if frame is not None:
            self.active_backend = "gdi"
            return frame
        self.access_denied = self._gdi.access_denied or self._dxgi.access_denied
        return None

    def close(self) -> None:
        self._dxgi.close()
        if self._gdi:
            self._gdi.close()
            self._gdi = None

    def __enter__(self) -> "ScreenCapturer":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()
