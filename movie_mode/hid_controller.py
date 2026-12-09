"""Windows HID controller for Redragon K617 Fizz (VID 0x258A, PID 0x0049).

Uses COL08 (Report ID 0x08, 382 bytes) exclusively for volatile RAM RGB updates.
Uses COL05/COL06 strictly for read-only snapshots and one-shot restore of the
user's original 0xB6 profile upon exiting Movie Mode.
"""

import ctypes
from ctypes import wintypes
import threading
import time
from typing import Dict, Optional

from .keymap import VOLATILE_REPORT_LEN

VID = 0x258A
PID = 0x0049
VENDOR_USAGE_PAGE = 0xFF00

FEATURE_LEN_CMD = 6       # COL05 (Report ID 0x05)
FEATURE_LEN_PROFILE = 1032  # COL06 (Report ID 0x06)
FEATURE_LEN_VOLATILE = VOLATILE_REPORT_LEN  # COL08 (Report ID 0x08, 382 bytes)

_REDRAGON_MUTEX_NAME = "OEMDRV_BY_K816_MUTEX"
_WRITER_MUTEX_NAME = "Local\\K617MovieMode_HIDWriter"

_DIGCF_PRESENT = 0x02
_DIGCF_DEVICEINTERFACE = 0x10
_GENERIC_READ_WRITE = 0xC0000000
_FILE_SHARE_RW = 0x03
_OPEN_EXISTING = 0x03
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_ERROR_ALREADY_EXISTS = 183


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("InterfaceClassGuid", _GUID),
        ("Flags", wintypes.DWORD),
        ("Reserved", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _HIDD_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("Size", wintypes.ULONG),
        ("VendorID", wintypes.USHORT),
        ("ProductID", wintypes.USHORT),
        ("VersionNumber", wintypes.USHORT),
    ]


class _HIDP_CAPS(ctypes.Structure):
    _fields_ = [
        ("Usage", wintypes.USHORT),
        ("UsagePage", wintypes.USHORT),
        ("InputReportByteLength", wintypes.USHORT),
        ("OutputReportByteLength", wintypes.USHORT),
        ("FeatureReportByteLength", wintypes.USHORT),
        ("Reserved", wintypes.USHORT * 17),
        ("NumberLinkCollectionNodes", wintypes.USHORT),
        ("NumberInputButtonCaps", wintypes.USHORT),
        ("NumberInputValueCaps", wintypes.USHORT),
        ("NumberInputDataIndices", wintypes.USHORT),
        ("NumberOutputButtonCaps", wintypes.USHORT),
        ("NumberOutputValueCaps", wintypes.USHORT),
        ("NumberOutputDataIndices", wintypes.USHORT),
        ("NumberFeatureButtonCaps", wintypes.USHORT),
        ("NumberFeatureValueCaps", wintypes.USHORT),
        ("NumberFeatureDataIndices", wintypes.USHORT),
    ]


_setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
_hid = ctypes.WinDLL("hid", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_hid.HidD_GetHidGuid.argtypes = [ctypes.POINTER(_GUID)]
_setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
_setupapi.SetupDiGetClassDevsW.argtypes = [
    ctypes.POINTER(_GUID), wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD
]
_setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
    ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(_GUID),
    wintypes.DWORD, ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA)
]
_setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
    ctypes.c_void_p, ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA),
    ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p
]
_setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]

_kernel32.CreateFileW.restype = ctypes.c_void_p
_kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
    wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p
]
_kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
_kernel32.CreateMutexW.restype = ctypes.c_void_p
_kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.OpenMutexW.restype = ctypes.c_void_p
_kernel32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]

_hid.HidD_GetAttributes.restype = wintypes.BOOLEAN
_hid.HidD_GetAttributes.argtypes = [ctypes.c_void_p, ctypes.POINTER(_HIDD_ATTRIBUTES)]
_hid.HidD_GetPreparsedData.restype = wintypes.BOOLEAN
_hid.HidD_GetPreparsedData.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
_hid.HidD_FreePreparsedData.restype = wintypes.BOOLEAN
_hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
_hid.HidP_GetCaps.restype = ctypes.c_long
_hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(_HIDP_CAPS)]
_hid.HidD_GetFeature.restype = wintypes.BOOLEAN
_hid.HidD_GetFeature.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.ULONG]
_hid.HidD_SetFeature.restype = wintypes.BOOLEAN
_hid.HidD_SetFeature.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.ULONG]


class HidDeviceError(RuntimeError):
    """Raised when the K617 Fizz HID interface is unavailable or locked."""


def is_redragon_app_running() -> bool:
    """Return True if the official Redragon KeyboardDrv.exe mutex is present."""
    h = _kernel32.OpenMutexW(0x00100000, False, _REDRAGON_MUTEX_NAME)
    if h:
        _kernel32.CloseHandle(h)
        return True
    return False


def _scan_k617_interfaces(keep_handles: bool) -> tuple[Dict[int, int], Optional[int], int]:
    """Scan present HID interfaces for Redragon K617 Fizz (VID 258A / PID 0049).

    Returns (discovered_handles_by_feature_len, firmware_version, matching_path_count).
    When keep_handles is False all opened handles are closed before returning.
    """
    discovered: Dict[int, int] = {}
    firmware_version: Optional[int] = None
    path_count = 0

    guid = _GUID()
    _hid.HidD_GetHidGuid(ctypes.byref(guid))
    hdev = _setupapi.SetupDiGetClassDevsW(
        ctypes.byref(guid), None, None, _DIGCF_PRESENT | _DIGCF_DEVICEINTERFACE
    )
    if hdev == _INVALID_HANDLE_VALUE:
        return discovered, firmware_version, path_count

    try:
        idx = 0
        cb_size = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
        while True:
            did = _SP_DEVICE_INTERFACE_DATA()
            did.cbSize = ctypes.sizeof(did)
            if not _setupapi.SetupDiEnumDeviceInterfaces(
                hdev, None, ctypes.byref(guid), idx, ctypes.byref(did)
            ):
                break
            idx += 1
            req = wintypes.DWORD(0)
            _setupapi.SetupDiGetDeviceInterfaceDetailW(
                hdev, ctypes.byref(did), None, 0, ctypes.byref(req), None
            )
            if req.value == 0:
                continue
            buf = ctypes.create_string_buffer(req.value)
            ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0] = cb_size
            if not _setupapi.SetupDiGetDeviceInterfaceDetailW(
                hdev, ctypes.byref(did), buf, req.value, None, None
            ):
                continue
            path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
            if f"vid_{VID:04x}" not in path.lower() or f"pid_{PID:04x}" not in path.lower():
                continue
            path_count += 1

            h = _kernel32.CreateFileW(
                path, _GENERIC_READ_WRITE, _FILE_SHARE_RW, None, _OPEN_EXISTING, 0, None
            )
            if h == _INVALID_HANDLE_VALUE:
                continue

            attrs = _HIDD_ATTRIBUTES()
            attrs.Size = ctypes.sizeof(attrs)
            pp = ctypes.c_void_p()
            caps = _HIDP_CAPS()
            keep = False
            if _hid.HidD_GetAttributes(h, ctypes.byref(attrs)):
                if attrs.VendorID == VID and attrs.ProductID == PID:
                    if _hid.HidD_GetPreparsedData(h, ctypes.byref(pp)):
                        _hid.HidP_GetCaps(pp, ctypes.byref(caps))
                        _hid.HidD_FreePreparsedData(pp)
                        if (
                            caps.UsagePage == VENDOR_USAGE_PAGE
                            and caps.FeatureReportByteLength in (
                                FEATURE_LEN_CMD,
                                FEATURE_LEN_PROFILE,
                                FEATURE_LEN_VOLATILE,
                            )
                            and caps.FeatureReportByteLength not in discovered
                        ):
                            discovered[caps.FeatureReportByteLength] = h
                            firmware_version = attrs.VersionNumber
                            keep = keep_handles
            if not keep:
                _kernel32.CloseHandle(h)
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(hdev)

    return discovered, firmware_version, path_count


def detect_k617_device() -> Dict[str, object]:
    """Probe whether Redragon K617 Fizz (VID 258A / PID 0049) is currently connected."""
    discovered, fw, path_count = _scan_k617_interfaces(keep_handles=False)
    col05 = FEATURE_LEN_CMD in discovered
    col06 = FEATURE_LEN_PROFILE in discovered
    col08 = FEATURE_LEN_VOLATILE in discovered
    return {
        "connected": col08,
        "col05": col05,
        "col06": col06,
        "col08": col08,
        "firmware_version": fw,
        "hid_paths": path_count,
        "redragon_app_running": is_redragon_app_running(),
    }


class K617HidController:
    """Thread-safe, single-writer HID controller for the Redragon K617 Fizz."""

    def __init__(self, acquire_writer_lock: bool = True) -> None:
        self._lock = threading.Lock()
        self._handles: Dict[int, int] = {}
        self._saved_profile_b6: Optional[bytes] = None
        self._firmware_version: Optional[int] = None
        self._writer_mutex: Optional[int] = None
        self._volatile_active = False

        if acquire_writer_lock:
            h_mtx = _kernel32.CreateMutexW(None, False, _WRITER_MUTEX_NAME)
            if not h_mtx:
                raise HidDeviceError(f"CreateMutexW failed: {ctypes.get_last_error()}")
            if ctypes.get_last_error() == _ERROR_ALREADY_EXISTS:
                _kernel32.CloseHandle(h_mtx)
                raise HidDeviceError("Another K617 Movie Mode writer instance is already running.")
            self._writer_mutex = h_mtx

    @property
    def connected(self) -> bool:
        return FEATURE_LEN_VOLATILE in self._handles

    @property
    def firmware_version(self) -> Optional[int]:
        return self._firmware_version

    @property
    def has_profile_snapshot(self) -> bool:
        return self._saved_profile_b6 is not None

    def connect(self) -> bool:
        """Discover and open COL05, COL06, and COL08 handles for VID 258A / PID 0049."""
        with self._lock:
            self._close_handles_unlocked()
            discovered, fw, _ = _scan_k617_interfaces(keep_handles=True)
            if fw is not None:
                self._firmware_version = fw
            if FEATURE_LEN_VOLATILE not in discovered:
                for h in discovered.values():
                    _kernel32.CloseHandle(h)
                return False
            self._handles = discovered
            return True

    def read_page_1024(self, cmd_byte: int, addr_byte: int) -> bytes:
        """Read a 1024-byte device page via COL05 trigger + COL06 GetFeature."""
        with self._lock:
            return self._read_page_unlocked(cmd_byte, addr_byte)

    def _read_page_unlocked(self, cmd_byte: int, addr_byte: int) -> bytes:
        h05 = self._handles.get(FEATURE_LEN_CMD)
        h06 = self._handles.get(FEATURE_LEN_PROFILE)
        if not h05 or not h06:
            raise HidDeviceError("COL05/COL06 handles are not open.")
        cmd = ctypes.create_string_buffer(bytes([0x05, cmd_byte, addr_byte, 0x00, 0x00, 0x00]), FEATURE_LEN_CMD)
        if not _hid.HidD_SetFeature(h05, cmd, FEATURE_LEN_CMD):
            raise HidDeviceError(f"HidD_SetFeature(COL05, 0x{cmd_byte:02X}) failed: {ctypes.get_last_error()}")
        time.sleep(0.025)
        resp = ctypes.create_string_buffer(FEATURE_LEN_PROFILE)
        resp[0] = b"\x06"
        if not _hid.HidD_GetFeature(h06, resp, FEATURE_LEN_PROFILE):
            raise HidDeviceError(f"HidD_GetFeature(COL06, 0x{cmd_byte:02X}) failed: {ctypes.get_last_error()}")
        return resp.raw[8 : 8 + 1024]

    def snapshot_profile(self) -> bytes:
        """Capture and cache the keyboard's active 136-byte 0xB6 profile."""
        with self._lock:
            page = self._read_page_unlocked(0x83, 0xB6)
            self._saved_profile_b6 = page[:136]
            return self._saved_profile_b6

    def send_volatile_frame(self, packet_382: bytes) -> bool:
        """Send one 382-byte volatile RGB frame to COL08.

        Validates header (08 0A 7A 01) and length. Never touches flash commands.
        Automatically attempts reconnect if the handle was invalidated.
        """
        if len(packet_382) != FEATURE_LEN_VOLATILE or packet_382[0:4] != b"\x08\x0a\x7a\x01":
            raise ValueError("Invalid COL08 volatile packet; expected 382 bytes starting with 08 0A 7A 01.")

        with self._lock:
            h08 = self._handles.get(FEATURE_LEN_VOLATILE)
            if not h08:
                return False
            buf = ctypes.create_string_buffer(bytes(packet_382), FEATURE_LEN_VOLATILE)
            ok = bool(_hid.HidD_SetFeature(h08, buf, FEATURE_LEN_VOLATILE))
            if ok:
                self._volatile_active = True
                return True
            # Handle may have been invalidated by sleep/unplug; close cleanly for caller reconnect.
            self._close_handles_unlocked()
            return False

    def restore_profile(self) -> bool:
        """Restore the previously snapshotted 0xB6 profile once to exit volatile RAM mode."""
        with self._lock:
            if not self._saved_profile_b6 or not self._volatile_active:
                return False
            h06 = self._handles.get(FEATURE_LEN_PROFILE)
            if not h06:
                return False
            pkt = bytearray(FEATURE_LEN_PROFILE)
            pkt[0:8] = b"\x06\x03\xb6\x00\x00\x00\x00\x00"
            pkt[8 : 8 + 136] = self._saved_profile_b6
            buf = ctypes.create_string_buffer(bytes(pkt), FEATURE_LEN_PROFILE)
            ok = bool(_hid.HidD_SetFeature(h06, buf, FEATURE_LEN_PROFILE))
            if ok:
                self._volatile_active = False
            return ok

    def _close_handles_unlocked(self) -> None:
        for h in self._handles.values():
            _kernel32.CloseHandle(h)
        self._handles.clear()

    def close(self) -> None:
        """Restore original lighting if volatile mode was used, then release handles and mutex."""
        try:
            with self._lock:
                needs_reconnect = (
                    self._volatile_active
                    and self._saved_profile_b6 is not None
                    and FEATURE_LEN_PROFILE not in self._handles
                )
            if needs_reconnect:
                self.connect()
            self.restore_profile()
        except Exception:
            pass
        with self._lock:
            self._close_handles_unlocked()
            if self._writer_mutex:
                _kernel32.CloseHandle(self._writer_mutex)
                self._writer_mutex = None

    def __enter__(self) -> "K617HidController":
        if not self.connect():
            raise HidDeviceError("Redragon K617 Fizz (VID 258A / PID 0049) COL08 not found.")
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()