"""Nonactivating Win32 popup from the standalone NapCat alert."""
import ctypes
from ctypes import wintypes as W
from pathlib import Path
from queue import Empty
import time


def notification_surface(path, width, height):
    """Keep the per-account portrait from the original 500 × 132 BMP."""
    import ui_theme as ui
    if not ui.Image:
        return None
    with ui.Image.open(path) as original:
        face = original.crop((17, 16, 117, 116)).convert("RGB")
    surface = ui.Image.new("RGB", (500, 132), ui.KEY)
    draw = ui.ImageDraw.Draw(surface)
    draw.rounded_rectangle((0, 5, 494, 131), 17, ui.PAPER, ui.WALNUT, 2)
    draw.rounded_rectangle((6, 11, 488, 125), 12, ui.PAPER, ui.GOLD)
    mask = ui.Image.new("L", (86, 86))
    ui.ImageDraw.Draw(mask).ellipse((0, 0, 85, 85), fill=255)
    surface.paste(face.resize(mask.size, ui.Image.Resampling.LANCZOS), (28, 25), mask)
    for key, xy, side in (("flower", (476, 0), 24), ("bell", (134, 78), 16)):
        icon = ui.icon_tile(key, side)
        if icon:
            surface.paste(icon, xy, icon)
    return surface.resize((width, height), ui.Image.Resampling.LANCZOS)


def popup_worker(notices, stop):
    # Create the native window on this thread and pump its message queue.
    user = ctypes.windll.user32
    gdi = ctypes.windll.gdi32
    create = user.CreateWindowExW
    create.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int,
                       ctypes.c_int, ctypes.c_int, ctypes.c_int, W.HWND,
                       W.HMENU, W.HINSTANCE, W.LPVOID]
    create.restype = W.HWND
    user.SetLayeredWindowAttributes.argtypes = [W.HWND, W.DWORD, W.BYTE, W.DWORD]
    user.ShowWindow.argtypes = [W.HWND, ctypes.c_int]
    user.DestroyWindow.argtypes = [W.HWND]
    user.SendMessageW.restype = ctypes.c_ssize_t
    user.SendMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
    gdi.GetStockObject.restype = W.HANDLE
    user.LoadImageW.argtypes = [W.HINSTANCE, W.LPCWSTR, W.UINT, ctypes.c_int, ctypes.c_int, W.UINT]
    user.LoadImageW.restype = W.HANDLE
    gdi.CreateCompatibleDC.argtypes = [W.HDC]
    gdi.CreateCompatibleDC.restype = W.HDC
    gdi.SelectObject.argtypes = [W.HDC, W.HANDLE]
    gdi.SelectObject.restype = W.HANDLE
    gdi.DeleteObject.argtypes = [W.HANDLE]
    gdi.DeleteDC.argtypes = [W.HDC]
    gdi.SetBkMode.argtypes = [W.HDC, ctypes.c_int]
    gdi.SetTextColor.argtypes = [W.HDC, W.DWORD]
    gdi.CreateFontW.argtypes = [ctypes.c_int]*5 + [W.DWORD]*8 + [W.LPCWSTR]
    gdi.CreateFontW.restype = W.HANDLE
    user.DrawTextW.argtypes = [W.HDC, W.LPCWSTR, ctypes.c_int, ctypes.POINTER(W.RECT), W.UINT]
    while not stop.is_set():
        try:
            name, display, portrait, test = notices.get(timeout=.25)
        except Empty:
            continue
        if stop.is_set():
            return
        area = W.RECT()
        user.SystemParametersInfoW(0x30, 0, ctypes.byref(area), 0)
        if area.right - area.left <= 20:
            continue
        from win32_sprite import BitmapInfo, create_dib, monitor_short_side
        from sprite_layout import SpriteLayout
        # The worker uses the primary work area, in the calling thread's logical units.
        side = monitor_short_side((0, 0))
        dpi = side/min(user.GetSystemMetrics(0), user.GetSystemMetrics(1)) if side else 1
        scale = min(SpriteLayout(500, 132, dpi, short_side=side).ui_scale,
                    (area.right-area.left-20)/500, (area.bottom-area.top-20)/132)
        if scale <= 0:
            continue
        width, height = round(500*scale), round(132*scale)
        path = Path(__file__).with_name("portraits") / (portrait + ".bmp")
        try:
            surface = notification_surface(path, width, height)
        except OSError:
            surface = None
        # Retain the previous topmost, tool-window and nonactivation flags.
        hwnd = create(0x08000088 | (0x80000 if surface else 0), 'STATIC', '', 0x80000000 | 0x08000000 | 0x0E,
                      area.right-width-14, area.bottom-height-14, width, height,
                      None, None, None, None)
        if not hwnd:
            print('弹窗创建失败：', ctypes.WinError(), flush=True)
            continue
        if surface:
            user.SetLayeredWindowAttributes(hwnd, 0x020301, 255, 1)  # ui.KEY, LWA_COLORKEY
            info = BitmapInfo()
            header = info.header
            header.size = ctypes.sizeof(header)
            header.width, header.height = width, -height
            header.planes, header.bit_count = 1, 32
            bits = ctypes.c_void_p()
            bmp = create_dib(None, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
            if bmp:
                ctypes.memmove(bits, surface.tobytes("raw", "BGRX"), width*height*4)
        else:
            bmp = user.LoadImageW(None, str(path), 0, width, height, 0x2010)
        if not bmp:
            user.DestroyWindow(hwnd)
            print('头像背景加载失败：', path, flush=True)
            continue
        dc = gdi.CreateCompatibleDC(None)
        previous = gdi.SelectObject(dc, bmp)
        gdi.SetBkMode(dc, 1)
        title = display
        subtitle = ('模拟提醒' if test else 'NapCat') + '  ·  ' + name
        for label, left, top, bottom, size, weight, color in (
                (title, 134, 34, 74, 24, 700, 0x183C82 if surface else 0xFFFFFF),
                (subtitle, 156, 73, 99, 14, 400, 0x2254A8 if surface else 0xE7DCCC)):
            font = gdi.CreateFontW(-round(size*scale), 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 5, 0, 'Microsoft YaHei UI')
            previous_font = gdi.SelectObject(dc, font)
            gdi.SetTextColor(dc, color)
            rect = W.RECT(*(round(v*scale) for v in (left, top, 474, bottom)))
            user.DrawTextW(dc, label, -1, ctypes.byref(rect), 0x8824)
            gdi.SelectObject(dc, previous_font)
            gdi.DeleteObject(font)
        gdi.SelectObject(dc, previous)
        gdi.DeleteDC(dc)
        user.SendMessageW(hwnd, 0x0172, 0, bmp)  # STM_SETIMAGE / IMAGE_BITMAP
        user.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
        msg = W.MSG()
        deadline = time.monotonic() + 8
        while not stop.is_set() and time.monotonic() < deadline:
            while user.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                user.TranslateMessage(ctypes.byref(msg))
                user.DispatchMessageW(ctypes.byref(msg))
            stop.wait(.05)
        attached = user.SendMessageW(hwnd, 0x0172, 0, 0)
        user.DestroyWindow(hwnd)
        if attached and attached != bmp:
            gdi.DeleteObject(attached)
        gdi.DeleteObject(bmp)

