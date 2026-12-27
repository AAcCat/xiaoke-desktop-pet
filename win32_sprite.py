"""Per-pixel alpha rendering for the pet's Win32 sprite window."""
from collections import deque
from contextlib import contextmanager
import ctypes as ct
from ctypes import wintypes as wt
from dataclasses import dataclass

from media import Image
from win32_desktop import (
    HWND_TOPMOST, SWP_KEEP_FOCUS, SWP_NOMOVE, SWP_NOSIZE, SWP_NOZORDER, SWP_SHOWWINDOW,
    WNDPROC, WindowClass, bind, create_window, cursor_position, default_window_proc,
    destroy_window, get_module_handle, get_window_rect, register_class, set_window_pos,
    unregister_class, user32, MonitorInfo, monitor_from_point, get_monitor_info,
)

WS_POPUP = 0x80000000
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
SWP_HIDEWINDOW = 0x0080
ULW_ALPHA = 2
AC_SRC_ALPHA = 1
WM_SETCURSOR = 0x0020
WM_MOUSEACTIVATE = 0x0021
WM_LBUTTONDOWN = 0x0201
WM_RBUTTONUP = 0x0205
WM_DPICHANGED = 0x02E0
MA_NOACTIVATE = 3
DPI_AWARE_PER_MONITOR = -3
SM_SWAPBUTTON = 23
VK_LBUTTON, VK_RBUTTON = 1, 2
HTCLIENT = 1
IDC_ARROW = 32512


class BitmapInfoHeader(ct.Structure):
    _fields_ = [
        ("size", wt.DWORD), ("width", wt.LONG), ("height", wt.LONG),
        ("planes", wt.WORD), ("bit_count", wt.WORD), ("compression", wt.DWORD),
        ("image_size", wt.DWORD), ("x_resolution", wt.LONG), ("y_resolution", wt.LONG),
        ("colors_used", wt.DWORD), ("colors_important", wt.DWORD),
    ]


class BitmapInfo(ct.Structure):
    _fields_ = [("header", BitmapInfoHeader), ("color", wt.DWORD)]


class BlendFunction(ct.Structure):
    _fields_ = [
        ("op", ct.c_ubyte), ("flags", ct.c_ubyte),
        ("opacity", ct.c_ubyte), ("format", ct.c_ubyte),
    ]


gdi32 = ct.WinDLL("gdi32", use_last_error=True)
create_dc = bind(gdi32, "CreateCompatibleDC", wt.HDC, wt.HDC)
delete_dc = bind(gdi32, "DeleteDC", wt.BOOL, wt.HDC)
create_dib = bind(gdi32, "CreateDIBSection", wt.HBITMAP, wt.HDC, ct.POINTER(BitmapInfo),
                  wt.UINT, ct.POINTER(ct.c_void_p), wt.HANDLE, wt.DWORD)
select_object = bind(gdi32, "SelectObject", wt.HANDLE, wt.HDC, wt.HANDLE)
delete_object = bind(gdi32, "DeleteObject", wt.BOOL, wt.HANDLE)
flush_gdi = bind(gdi32, "GdiFlush", wt.BOOL)
update_window = bind(user32, "UpdateLayeredWindow", wt.BOOL, wt.HWND, wt.HDC,
                     ct.POINTER(wt.POINT), ct.POINTER(wt.SIZE), wt.HDC, ct.POINTER(wt.POINT),
                     wt.DWORD, ct.POINTER(BlendFunction), wt.DWORD)
get_key_state = bind(user32, "GetAsyncKeyState", ct.c_short, ct.c_int)
get_system_metrics = bind(user32, "GetSystemMetrics", ct.c_int, ct.c_int)
load_cursor = bind(user32, "LoadCursorW", wt.HANDLE, wt.HINSTANCE, ct.c_void_p)
set_cursor = bind(user32, "SetCursor", wt.HANDLE, wt.HANDLE)
try:
    set_thread_dpi = bind(user32, "SetThreadDpiAwarenessContext", ct.c_void_p, ct.c_void_p)
    get_thread_dpi = bind(user32, "GetThreadDpiAwarenessContext", ct.c_void_p)
except AttributeError:
    set_thread_dpi = get_thread_dpi = None


@contextmanager
def dpi_awareness(context):
    previous = set_thread_dpi(context) if context and set_thread_dpi else None
    try:
        yield bool(previous)
    finally:
        if previous:
            set_thread_dpi(previous)


def host_geometry(host, canvas_size, context=DPI_AWARE_PER_MONITOR):
    """Read the borderless Tk host in the sprite window's coordinate space."""
    rect = wt.RECT()
    with dpi_awareness(context) as enabled:
        if not get_window_rect(host, ct.byref(rect)):
            raise ct.WinError(ct.get_last_error())
    scale = 1.0
    if enabled and rect.right > rect.left and rect.bottom > rect.top:
        sx = (rect.right - rect.left) / canvas_size[0]
        sy = (rect.bottom - rect.top) / canvas_size[1]
        scale = round(48 * (sx + sy)) / 96
    return (rect.left, rect.top), scale


def _short_side(monitor):
    info = MonitorInfo()
    info.size = ct.sizeof(info)
    if monitor and get_monitor_info(monitor, ct.byref(info)):
        r = info.monitor
        return min(r.right-r.left, r.bottom-r.top)


def monitor_short_side(point):
    """The physical monitor, including taskbar, in the sprite's pixel space."""
    with dpi_awareness(DPI_AWARE_PER_MONITOR):
        return _short_side(monitor_from_point(wt.POINT(*point), 2))


def panel_monitor_metrics(point):
    """Resolve a saved Tk position before switching to physical coordinates."""
    monitor = monitor_from_point(wt.POINT(*point), 2)
    logical = _short_side(monitor)
    with dpi_awareness(DPI_AWARE_PER_MONITOR):
        physical = _short_side(monitor)
    if logical and physical:
        return physical, round(96 * physical / logical) / 96


def primary_button_down():
    key = VK_RBUTTON if get_system_metrics(SM_SWAPBUTTON) else VK_LBUTTON
    return bool(get_key_state(key) & 0x8000)


@dataclass(frozen=True)
class SpriteFrame:
    size: tuple[int, int]
    pixels: bytes
    bounds: tuple[int, int, int, int] | None

    @classmethod
    def from_image(cls, rgba):
        red, green, blue, alpha = rgba.convert("RGBa").split()
        pixels = Image.merge("RGBA", (blue, green, red, alpha)).tobytes()
        return cls(rgba.size, pixels, alpha.getbbox())


class LayeredSprite:
    """An owned popup. The Tk thread dispatches its messages and owns its bitmap."""

    def __init__(self, owner, *, click_through=False):
        self.events = deque()
        self.owner = owner
        self.input_context = get_thread_dpi() if get_thread_dpi else None
        self.render_context = None
        self.dpi_changed = False
        self.scale = 1.0
        self.visible_bounds = None
        self.position = None
        self.size = None
        self.hwnd = self.dc = self.bitmap = self.original_bitmap = None
        self.bits = None
        self.registered = False
        self.instance = get_module_handle(None)
        self.arrow_cursor = load_cursor(None, IDC_ARROW)
        self.class_name = f"XiaokeLayeredSprite{id(self):x}"
        self.proc = WNDPROC(self.window_proc)
        try:
            if not owner:
                raise OSError("Missing Tk window for the layered sprite")
            definition = WindowClass(proc=self.proc, instance=self.instance, cursor=self.arrow_cursor,
                                     name=self.class_name)
            self.registered = bool(register_class(ct.byref(definition)))
            if not self.registered:
                raise ct.WinError(ct.get_last_error())
            style = WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
            if click_through:
                style |= 0x20  # WS_EX_TRANSPARENT for decorative backgrounds
            with dpi_awareness(DPI_AWARE_PER_MONITOR) as enabled:
                if enabled:
                    self.render_context = DPI_AWARE_PER_MONITOR
                self.hwnd = create_window(style, self.class_name, "", WS_POPUP, 0, 0, 0, 0,
                                          owner, None, self.instance, None)
            if not self.hwnd:
                raise ct.WinError(ct.get_last_error())
            self.dc = create_dc(None)
            if not self.dc:
                raise ct.WinError(ct.get_last_error())
        except OSError:
            self.close()
            raise

    def window_proc(self, hwnd, message, wparam, lparam):
        if message == WM_SETCURSOR and (lparam & 0xffff) == HTCLIENT and self.arrow_cursor:
            set_cursor(self.arrow_cursor)
            return 1
        if message == WM_MOUSEACTIVATE:
            return MA_NOACTIVATE
        if message == WM_DPICHANGED:
            self.dpi_changed = True
            return 0
        if message in (WM_LBUTTONDOWN, WM_RBUTTONUP):
            with dpi_awareness(self.input_context):
                point = cursor_position()
            if point is not None:
                self.events.append(("drag" if message == WM_LBUTTONDOWN else "menu", point))
            return 0
        return default_window_proc(hwnd, message, wparam, lparam)

    def allocate_bitmap(self, size):
        self.release_bitmap()
        width, height = size
        header = BitmapInfoHeader(size=ct.sizeof(BitmapInfoHeader), width=width, height=-height,
                                  planes=1, bit_count=32)
        info = BitmapInfo(header)
        bits = ct.c_void_p()
        bitmap = create_dib(self.dc, ct.byref(info), 0, ct.byref(bits), None, 0)
        if not bitmap:
            raise ct.WinError(ct.get_last_error())
        original = select_object(self.dc, bitmap)
        if not original or original == ct.c_void_p(-1).value or not bits.value:
            if original and original != ct.c_void_p(-1).value:
                select_object(self.dc, original)
            delete_object(bitmap)
            raise ct.WinError(ct.get_last_error())
        self.bitmap, self.original_bitmap, self.bits, self.size = bitmap, original, bits, size

    def geometry(self, canvas_size, *, host=None):
        return host_geometry(host or self.owner, canvas_size, self.render_context)

    def draw(self, frame, origin, center, scale=1.0, *, opacity=255):
        self.dpi_changed = False
        self.scale = scale
        if self.size != frame.size:
            self.allocate_bitmap(frame.size)
        width, height = frame.size
        self.offset = round(center[0] * scale) - width // 2, round(center[1] * scale) - height // 2
        x, y = self.offset
        position = origin[0] + x, origin[1] + y
        flush_gdi()
        ct.memmove(self.bits, frame.pixels, len(frame.pixels))
        blend = BlendFunction(opacity=opacity, format=AC_SRC_ALPHA)
        with dpi_awareness(self.render_context):
            if not update_window(self.hwnd, None, ct.byref(wt.POINT(*position)),
                                 ct.byref(wt.SIZE(width, height)), self.dc, ct.byref(wt.POINT()),
                                 0, ct.byref(blend), ULW_ALPHA):
                raise ct.WinError(ct.get_last_error())
        if self.position is None:
            self.bring_to_top(show=True)
        self.position = position
        self.visible_bounds = tuple(round((edge + offset) / scale)
                                    for edge, offset in zip(frame.bounds, (x, y, x, y))) if frame.bounds else None

    def move(self, origin):
        if self.position is None:
            return
        position = origin[0] + self.offset[0], origin[1] + self.offset[1]
        if position != self.position:
            flags = SWP_NOSIZE | SWP_NOZORDER | SWP_KEEP_FOCUS
            with dpi_awareness(self.render_context):
                if not set_window_pos(self.hwnd, None, *position, 0, 0, flags):
                    raise ct.WinError(ct.get_last_error())
            self.position = position

    def bring_to_top(self, *, show=False):
        flags = SWP_NOMOVE | SWP_NOSIZE | SWP_KEEP_FOCUS
        if not set_window_pos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0, flags | (SWP_SHOWWINDOW if show else 0)):
            raise ct.WinError(ct.get_last_error())

    def hide(self):
        if self.position is not None:
            flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_KEEP_FOCUS | SWP_HIDEWINDOW
            set_window_pos(self.hwnd, None, 0, 0, 0, 0, flags)
            self.position = self.visible_bounds = None

    def release_bitmap(self):
        if self.bitmap:
            select_object(self.dc, self.original_bitmap)
            delete_object(self.bitmap)
            self.bitmap = self.original_bitmap = self.bits = self.size = None

    def close(self):
        if self.hwnd:
            destroy_window(self.hwnd)
            self.hwnd = None
        self.release_bitmap()
        if self.dc:
            delete_dc(self.dc)
            self.dc = None
        if self.registered:
            unregister_class(self.class_name, self.instance)
            self.registered = False
