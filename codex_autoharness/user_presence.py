"""Windows Hello desktop interop. No password handling or approval flags."""

import ctypes
import os
import sys
import time
import uuid

from .validation import HarnessError


# Microsoft WinRT ABI identifiers. UUIDv5 below identifies a generic interface;
# it is not a signature, token, or cryptographic user-approval mechanism.
INTEROP_IID = "39e050c3-4e74-441a-8dc0-b81104df949c"
ASYNC_INFO_IID = "00000036-0000-0000-c000-000000000046"
ASYNC_RESULT_IID = str(uuid.uuid5(
    uuid.UUID("11f47ad5-7b73-42c0-abae-878b1e16adee"),
    "pinterface({9fc2b0bb-e446-44e2-aa61-9cab8f636af2};enum(Windows.Security.Credentials.UI.UserConsentVerificationResult;i4))"))
_ISSUER = object()


class _UserGrant:
    """Ephemeral, one-use internal result of a fresh OS verification."""
    def __init__(self, issuer, scope):
        if issuer is not _ISSUER:
            raise HarnessError("Only a successful native user verification can issue a grant")
        self._scope = scope
        self._until = time.monotonic() + 15
        self._used = False

    def consume(self, scope):
        valid = not self._used and self._scope == scope and time.monotonic() < self._until
        self._used = True
        if not valid:
            raise HarnessError("User verification is stale, reused, or scoped to another operation")


class GUID(ctypes.Structure):
    _fields_ = [("data1", ctypes.c_uint32), ("data2", ctypes.c_uint16),
                ("data3", ctypes.c_uint16), ("data4", ctypes.c_ubyte * 8)]

    @classmethod
    def parse(cls, value):
        return cls.from_buffer_copy(uuid.UUID(value).bytes_le)


def _checked(result):
    if result < 0:
        raise HarnessError("Windows user verification is unavailable or failed")


def _method(pointer, index, result, *arguments):
    table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(result, ctypes.c_void_p, *arguments)(table[index])


def _system_dll(name):
    if os.name != "nt":
        raise HarnessError("User-controlled background learning currently requires Windows 11")
    return ctypes.WinDLL(name, winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32


def window_visible(hwnd):
    """Fail closed on hidden/minimized/cloaked windows or a locked desktop."""
    if os.name != "nt" or type(hwnd) is not int or hwnd <= 0:
        return False
    try:
        user = _system_dll("user32.dll")
        user.IsWindowVisible.argtypes = [ctypes.c_void_p]
        user.IsIconic.argtypes = [ctypes.c_void_p]
        user.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        pid = ctypes.c_uint32()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value != os.getpid() or not user.IsWindowVisible(hwnd) or user.IsIconic(hwnd):
            return False
        # A mapped window can still be off-screen or lose its always-on-top style.
        from ctypes import wintypes
        user.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        if not user.GetWindowLongW(hwnd, -20) & 0x8:
            return False
        user.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)]
        user.MonitorFromRect.argtypes = [ctypes.POINTER(wintypes.RECT), ctypes.c_uint32]
        user.MonitorFromRect.restype = ctypes.c_void_p
        class MonitorInfo(ctypes.Structure):
            _fields_ = [("size", ctypes.c_uint32), ("monitor", wintypes.RECT),
                        ("work", wintypes.RECT), ("flags", ctypes.c_uint32)]
        rectangle = wintypes.RECT()
        if not user.GetWindowRect(hwnd, ctypes.byref(rectangle)):
            return False
        monitor = user.MonitorFromRect(ctypes.byref(rectangle), 0)
        info = MonitorInfo()
        info.size = ctypes.sizeof(info)
        user.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(MonitorInfo)]
        if not monitor or not user.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return False
        if (rectangle.left < info.monitor.left or rectangle.top < info.monitor.top
                or rectangle.right > info.monitor.right or rectangle.bottom > info.monitor.bottom
                or rectangle.right - rectangle.left < 200 or rectangle.bottom - rectangle.top < 100):
            return False
        dwm = _system_dll("dwmapi.dll")
        dwm.DwmGetWindowAttribute.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]
        cloaked = ctypes.c_uint32()
        if dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)) != 0 or cloaked.value:
            return False
        user.OpenInputDesktop.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        user.OpenInputDesktop.restype = ctypes.c_void_p
        user.CloseDesktop.argtypes = [ctypes.c_void_p]
        desktop = user.OpenInputDesktop(0, False, 1)
        if not desktop:
            return False
        try:
            user.GetUserObjectInformationW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p,
                                                     ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)]
            name = ctypes.create_unicode_buffer(256)
            needed = ctypes.c_uint32()
            if not user.GetUserObjectInformationW(desktop, 2, name, ctypes.sizeof(name), ctypes.byref(needed)):
                return False
            return name.value.lower() == "default"
        finally:
            user.CloseDesktop(desktop)
    except (OSError, AttributeError, ValueError, HarnessError):
        return False


class _NativeRequest:
    """All COM calls stay on the owning GUI thread; poll is nonblocking."""
    def __init__(self):
        self._factory = ctypes.c_void_p()
        self._operation = ctypes.c_void_p()
        self._info = ctypes.c_void_p()
        self._initialized = False
        if os.name != "nt" or sys.getwindowsversion().build < 22000:
            raise HarnessError("Windows 11 and Windows Hello are required; no fallback activation is allowed")
        self._dll = _system_dll("combase.dll")
        self._dll.RoInitialize.argtypes = [ctypes.c_uint32]
        self._dll.RoInitialize.restype = ctypes.c_long
        self._dll.RoUninitialize.argtypes = []
        self._dll.WindowsCreateString.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
        self._dll.WindowsCreateString.restype = ctypes.c_long
        self._dll.WindowsDeleteString.argtypes = [ctypes.c_void_p]
        self._dll.RoGetActivationFactory.argtypes = [ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
        self._dll.RoGetActivationFactory.restype = ctypes.c_long
        try:
            _checked(self._dll.RoInitialize(0))
            self._initialized = True
            name = self._string("Windows.Security.Credentials.UI.UserConsentVerifier")
            try:
                iid = GUID.parse(INTEROP_IID)
                _checked(self._dll.RoGetActivationFactory(name, ctypes.byref(iid), ctypes.byref(self._factory)))
            finally:
                self._dll.WindowsDeleteString(name)
        except BaseException:
            self.close()
            raise

    def _string(self, value):
        result = ctypes.c_void_p()
        _checked(self._dll.WindowsCreateString(value, len(value.encode("utf-16-le")) // 2, ctypes.byref(result)))
        return result

    def begin(self, hwnd, message):
        if not window_visible(hwnd) or self._operation:
            raise HarnessError("A visible, current-process control window is required")
        value = self._string(message)
        try:
            iid = GUID.parse(ASYNC_RESULT_IID)
            call = _method(self._factory, 6, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p,
                           ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))
            _checked(call(self._factory, hwnd, value, ctypes.byref(iid), ctypes.byref(self._operation)))
            iid_info = GUID.parse(ASYNC_INFO_IID)
            query = _method(self._operation, 0, ctypes.c_long, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))
            _checked(query(self._operation, ctypes.byref(iid_info), ctypes.byref(self._info)))
        finally:
            self._dll.WindowsDeleteString(value)

    def poll(self):
        if not self._info:
            return False
        status = ctypes.c_int32()
        _checked(_method(self._info, 7, ctypes.c_long, ctypes.POINTER(ctypes.c_int32))(self._info, ctypes.byref(status)))
        if status.value == 0:
            return None
        if status.value != 1:
            return False
        result = ctypes.c_int32(-1)
        _checked(_method(self._operation, 8, ctypes.c_long, ctypes.POINTER(ctypes.c_int32))(self._operation, ctypes.byref(result)))
        return result.value == 0  # UserConsentVerificationResult.Verified

    def close(self):
        if self._info:
            try:
                _method(self._info, 9, ctypes.c_long)(self._info)
            except (OSError, ValueError):
                pass
        for pointer in (self._info, self._operation, self._factory):
            if pointer:
                _method(pointer, 2, ctypes.c_uint32)(pointer)
                pointer.value = None
        if self._initialized:
            self._dll.RoUninitialize()
            self._initialized = False


class UserVerification:
    """No persisted grants, CLI approval strings, or headless success path."""
    def __init__(self, hwnd, scope_digest, message):
        self._scope = scope_digest
        self._closed = False
        self._started = time.monotonic()
        self._native = _NativeRequest()
        try:
            self._native.begin(hwnd, message)
        except BaseException:
            self.close()
            raise

    def poll(self):
        if self._closed:
            return False
        if time.monotonic() - self._started > 90:
            self.close()
            return False
        try:
            result = self._native.poll()
        except (OSError, ValueError, HarnessError):
            result = False
        if result is None:
            return None
        self.close()
        return _UserGrant(_ISSUER, self._scope) if result is True else False

    def close(self):
        if not self._closed:
            self._closed = True
            self._native.close()
