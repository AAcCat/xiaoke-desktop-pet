"""Windows notification-area icon and virtual-desktop window coordinates."""
import ctypes as ct
from ctypes import wintypes as wt
import logging
from queue import Empty, SimpleQueue
from threading import Event, Thread


user32 = ct.WinDLL("user32", use_last_error=True)
shell32 = ct.WinDLL("shell32", use_last_error=True)
kernel32 = ct.WinDLL("kernel32", use_last_error=True)
WNDPROC = ct.WINFUNCTYPE(ct.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

GA_ROOT = 2
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SWP_NOOWNERZORDER = 0x0200
SWP_KEEP_FOCUS = SWP_NOACTIVATE | SWP_NOOWNERZORDER
HWND_TOPMOST = -1

TRAY_MESSAGE = 0x8001  # WM_APP + 1
TRAY_POPUP = 0x8002
PET_POPUP = 0x8003
WM_CLOSE = 0x0010
WM_TIMER = 0x0113
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
NIM_ADD = 0
NIM_DELETE = 2
NIF_MESSAGE = 1
NIF_ICON = 2
NIF_TIP = 4
TPM_RIGHTBUTTON = 0x0002
TPM_NONOTIFY = 0x0080
TPM_RETURNCMD = 0x0100
MF_GRAYED = 0x0001
MF_POPUP = 0x0010
MF_SEPARATOR = 0x0800


class MonitorInfo(ct.Structure):
    _fields_ = [("size", wt.DWORD), ("monitor", wt.RECT), ("work", wt.RECT), ("flags", wt.DWORD)]


class WindowClass(ct.Structure):
    _fields_ = [
        ("style", wt.UINT), ("proc", WNDPROC), ("class_extra", ct.c_int), ("window_extra", ct.c_int),
        ("instance", wt.HINSTANCE), ("icon", wt.HICON), ("cursor", wt.HANDLE),
        ("background", wt.HBRUSH), ("menu", wt.LPCWSTR), ("name", wt.LPCWSTR),
    ]


class NotifyIconData(ct.Structure):
    _fields_ = [
        ("size", wt.DWORD), ("hwnd", wt.HWND), ("icon_id", wt.UINT), ("flags", wt.UINT),
        ("callback", wt.UINT), ("icon", wt.HICON), ("tip", ct.c_wchar * 128),
        ("state", wt.DWORD), ("state_mask", wt.DWORD), ("info", ct.c_wchar * 256),
        ("version", wt.UINT), ("title", ct.c_wchar * 64), ("info_flags", wt.DWORD),
        ("guid", wt.BYTE * 16), ("balloon_icon", wt.HICON),
    ]


class WindowMessage(ct.Structure):
    _fields_ = [
        ("hwnd", wt.HWND), ("message", wt.UINT), ("wparam", wt.WPARAM), ("lparam", wt.LPARAM),
        ("time", wt.DWORD), ("point", wt.POINT), ("private", wt.DWORD),
    ]


def bind(dll, name, result, *arguments):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = arguments
    return function


get_ancestor = bind(user32, "GetAncestor", wt.HWND, wt.HWND, wt.UINT)
get_window_rect = bind(user32, "GetWindowRect", wt.BOOL, wt.HWND, ct.POINTER(wt.RECT))
get_cursor_pos = bind(user32, "GetCursorPos", wt.BOOL, ct.POINTER(wt.POINT))
monitor_from_point = bind(user32, "MonitorFromPoint", wt.HANDLE, wt.POINT, wt.DWORD)
get_monitor_info = bind(user32, "GetMonitorInfoW", wt.BOOL, wt.HANDLE, ct.POINTER(MonitorInfo))
get_window_long = bind(user32, "GetWindowLongW", wt.LONG, wt.HWND, ct.c_int)
set_window_long = bind(user32, "SetWindowLongW", wt.LONG, wt.HWND, ct.c_int, wt.LONG)
set_window_pos = bind(user32, "SetWindowPos", wt.BOOL, wt.HWND, wt.HWND,
                      ct.c_int, ct.c_int, ct.c_int, ct.c_int, wt.UINT)
get_module_handle = bind(kernel32, "GetModuleHandleW", wt.HMODULE, wt.LPCWSTR)
register_window_message = bind(user32, "RegisterWindowMessageW", wt.UINT, wt.LPCWSTR)
register_class = bind(user32, "RegisterClassW", wt.ATOM, ct.POINTER(WindowClass))
unregister_class = bind(user32, "UnregisterClassW", wt.BOOL, wt.LPCWSTR, wt.HINSTANCE)
create_window = bind(user32, "CreateWindowExW", wt.HWND, wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
                     ct.c_int, ct.c_int, ct.c_int, ct.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID)
destroy_window = bind(user32, "DestroyWindow", wt.BOOL, wt.HWND)
default_window_proc = bind(user32, "DefWindowProcW", ct.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
load_image = bind(user32, "LoadImageW", wt.HANDLE, wt.HINSTANCE, wt.LPCWSTR, wt.UINT,
                  ct.c_int, ct.c_int, wt.UINT)
destroy_icon = bind(user32, "DestroyIcon", wt.BOOL, wt.HICON)
notify_icon = bind(shell32, "Shell_NotifyIconW", wt.BOOL, wt.DWORD, ct.POINTER(NotifyIconData))
create_popup_menu = bind(user32, "CreatePopupMenu", wt.HMENU)
append_menu = bind(user32, "AppendMenuW", wt.BOOL, wt.HMENU, wt.UINT, ct.c_size_t, wt.LPCWSTR)
track_popup_menu = bind(user32, "TrackPopupMenu", wt.BOOL, wt.HMENU, wt.UINT, ct.c_int, ct.c_int,
                        ct.c_int, wt.HWND, ct.POINTER(wt.RECT))
destroy_menu = bind(user32, "DestroyMenu", wt.BOOL, wt.HMENU)
set_foreground_window = bind(user32, "SetForegroundWindow", wt.BOOL, wt.HWND)
post_message = bind(user32, "PostMessageW", wt.BOOL, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
get_message = bind(user32, "GetMessageW", wt.BOOL, ct.POINTER(WindowMessage), wt.HWND, wt.UINT, wt.UINT)
translate_message = bind(user32, "TranslateMessage", wt.BOOL, ct.POINTER(WindowMessage))
dispatch_message = bind(user32, "DispatchMessageW", ct.c_ssize_t, ct.POINTER(WindowMessage))
post_quit_message = bind(user32, "PostQuitMessage", None, ct.c_int)
end_menu = bind(user32, "EndMenu", wt.BOOL)
set_timer = bind(user32, "SetTimer", ct.c_size_t, wt.HWND, ct.c_size_t, wt.UINT, ct.c_void_p)
kill_timer = bind(user32, "KillTimer", wt.BOOL, wt.HWND, ct.c_size_t)


def window_handle(window):
    return get_ancestor(window.winfo_id(), GA_ROOT)


def window_rectangle(window):
    rect = wt.RECT()
    hwnd = window_handle(window)
    if hwnd and get_window_rect(hwnd, ct.byref(rect)):
        return rect.left, rect.top, rect.right, rect.bottom
    return None


def window_origin(window):
    if rect := window_rectangle(window):
        return rect[:2]
    return window.winfo_rootx(), window.winfo_rooty()


def cursor_position():
    point = wt.POINT()
    if get_cursor_pos(ct.byref(point)):
        return point.x, point.y
    return None


def work_area(point=(0, 0), *, nearest=False):
    monitor = monitor_from_point(wt.POINT(*point), 2 if nearest else 0)
    info = MonitorInfo()
    info.size = ct.sizeof(info)
    if monitor and get_monitor_info(monitor, ct.byref(info)):
        rect = info.work
        return rect.left, rect.top, rect.right, rect.bottom
    return None


def disable_activation(window):
    hwnd = window_handle(window)
    if hwnd:
        index = -20  # GWL_EXSTYLE
        style = get_window_long(hwnd, index)
        set_window_long(hwnd, index, style | 0x08000000 | 0x00000080)  # NOACTIVATE, TOOLWINDOW


def move(window, x, y):
    hwnd = window_handle(window)
    if hwnd:
        set_window_pos(hwnd, None, x, y, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_KEEP_FOCUS)


def bring_to_top(window, *, show=False):
    hwnd = window_handle(window)
    if hwnd:
        flags = SWP_NOMOVE | SWP_NOSIZE | SWP_KEEP_FOCUS
        set_window_pos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, flags | (SWP_SHOWWINDOW if show else 0))


def make_menu(items, actions):
    menu = create_popup_menu()
    if not menu:
        raise ct.WinError(ct.get_last_error())
    try:
        for label, target in items:
            if isinstance(target, tuple):
                submenu = make_menu(target, actions)
                if not append_menu(menu, MF_POPUP, submenu, label):
                    destroy_menu(submenu)
                    raise ct.WinError(ct.get_last_error())
            else:
                if target is None:
                    flags, identifier = (MF_GRAYED if label else MF_SEPARATOR), 0
                else:
                    actions.append(target)
                    flags, identifier = 0, len(actions)
                if not append_menu(menu, flags, identifier, label):
                    raise ct.WinError(ct.get_last_error())
    except OSError:
        destroy_menu(menu)
        raise
    return menu


class TrayIcon:
    def __init__(self, title, icon_path):
        self.actions = SimpleQueue()
        self.menu_requests = SimpleQueue()
        self.stopping = Event()
        self.hwnd = None
        self.thread = Thread(target=self.run, args=(title, icon_path), name="XiaokeTray", daemon=True)
        self.thread.start()

    def run(self, title, icon_path):
        """The Shell window and its popup menu use their own Win32 message loop."""
        icon = None
        registered = False
        instance = get_module_handle(None)
        self.added = False
        self.data = None
        self.class_name = f"XiaokeDesktopPetTray{id(self):x}"
        self.taskbar_created = register_window_message("TaskbarCreated")
        self.proc = WNDPROC(self.window_proc)
        try:
            window_class = WindowClass(proc=self.proc, instance=instance, name=self.class_name)
            registered = bool(register_class(ct.byref(window_class)))
            if not registered:
                raise ct.WinError(ct.get_last_error())
            # Use an invisible top-level window so Explorer's broadcast reaches it.
            self.hwnd = create_window(0, self.class_name, title, 0, 0, 0, 0, 0,
                                      None, None, instance, None)
            if not self.hwnd:
                raise ct.WinError(ct.get_last_error())
            icon = load_image(None, str(icon_path), 1, 0, 0, 0x50)  # ICON, LOADFROMFILE | DEFAULTSIZE
            if icon:
                self.data = NotifyIconData(size=ct.sizeof(NotifyIconData), hwnd=self.hwnd, icon_id=1,
                                           flags=NIF_MESSAGE | NIF_ICON | NIF_TIP,
                                           callback=TRAY_MESSAGE, icon=icon, tip=title[:127])
                self.add()
            else:
                logging.warning("无法加载桌宠托盘图标")
            if not self.menu_requests.empty():
                post_message(self.hwnd, PET_POPUP, 0, 0)
            message = WindowMessage()
            while not self.stopping.is_set():
                result = get_message(ct.byref(message), None, 0, 0)
                if result == 0:
                    break
                if result == -1:
                    raise ct.WinError(ct.get_last_error())
                if message.hwnd == self.hwnd and message.message == TRAY_POPUP:
                    if not self.stopping.is_set():
                        self.popup((("重新置顶小克", "restore"), ("退出桌宠", "quit")), cursor_position())
                elif message.hwnd == self.hwnd and message.message == PET_POPUP:
                    self.show_requested_menu()
                else:
                    translate_message(ct.byref(message))
                    dispatch_message(ct.byref(message))
        except OSError:
            logging.exception("桌宠通知区域图标无法运行")
        finally:
            if self.added:
                notify_icon(NIM_DELETE, ct.byref(self.data))
                self.added = False
            if self.hwnd:
                hwnd, self.hwnd = self.hwnd, None
                destroy_window(hwnd)
            if icon:
                destroy_icon(icon)
            if registered:
                unregister_class(self.class_name, instance)

    def add(self):
        if not self.added:
            self.added = bool(notify_icon(NIM_ADD, ct.byref(self.data)))
            if self.added:
                kill_timer(self.hwnd, 1)
            else:
                set_timer(self.hwnd, 1, 2000, None)

    def window_proc(self, hwnd, message, wparam, lparam):
        if message == TRAY_MESSAGE:
            if lparam == WM_LBUTTONUP:
                self.actions.put("restore")
            elif lparam == WM_RBUTTONUP:
                post_message(hwnd, TRAY_POPUP, 0, 0)
            return 0
        if message == WM_CLOSE:
            self.stopping.set()
            end_menu()
            post_quit_message(0)
            return 0
        if self.hwnd and self.data is not None and self.taskbar_created and message == self.taskbar_created:
            self.added = False
            # Queue the retry after Explorer's broadcast has finished.
            set_timer(hwnd, 1, 100, None)
            return 0
        if message == WM_TIMER and wparam == 1:
            self.add()
            return 0
        return default_window_proc(hwnd, message, wparam, lparam)

    def request_menu(self, items, point):
        if self.stopping.is_set():
            return
        self.menu_requests.put((items, point))
        if hwnd := self.hwnd:
            post_message(hwnd, PET_POPUP, 0, 0)

    def show_requested_menu(self):
        latest = None
        while True:
            try:
                latest = self.menu_requests.get_nowait()
            except Empty:
                break
        if latest:
            self.popup(*latest)

    def popup(self, items, point):
        if point is None or self.stopping.is_set():
            return
        actions = []
        try:
            menu = make_menu(items, actions)
        except OSError:
            logging.exception("无法创建桌宠右键菜单")
            return
        try:
            set_foreground_window(self.hwnd)
            command = track_popup_menu(menu, TPM_RIGHTBUTTON | TPM_NONOTIFY | TPM_RETURNCMD,
                                       *point, 0, self.hwnd, None)
            post_message(self.hwnd, 0, 0, 0)  # WM_NULL lets the next tray menu dismiss normally.
        finally:
            destroy_menu(menu)
        if 1 <= command <= len(actions) and not self.stopping.is_set():
            self.actions.put(actions[command - 1])

    def close(self):
        self.stopping.set()
        hwnd = self.hwnd
        if hwnd:
            post_message(hwnd, WM_CLOSE, 0, 0)
        self.thread.join(timeout=0.8)
