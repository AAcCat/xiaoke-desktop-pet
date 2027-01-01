"""Side-docked parchment panels for the current session and display settings."""
import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import font

import agent_link
import agent_pictures
from arc_menu import ease, reduced_motion
from chat_view import DISPLAY_FIELDS, MessageText
from posture import STANDING_AVAILABLE
from sprite_layout import MIN_PERCENT, MAX_PERCENT
import ui_theme as ui

if sys.platform == "win32":
    import win32_desktop as win32


def event_position(event):
    point = event.x_root, event.y_root
    return (win32.cursor_position() or point) if sys.platform == "win32" else point


DISABLED_INK = "#827E79"
DISABLED_BG = "#ECEAE6"
DISABLED_EDGE = "#B9B5AF"
EXPRESSION_SETUP_HINT = "请将表情提示词追加到 AI 对话的全局规则并保存。"


def preview_access_hint():
    launcher = "Xiaoke.exe" if getattr(sys, "frozen", False) else "Start-Live.vbs"
    return f"请退出预览，双击 {launcher} 后配置接入。"


def panel_area(root):
    if sys.platform == "win32":
        x, y = win32.window_origin(root)
        area = win32.work_area((x+root.winfo_width()//2, y+root.winfo_height()//2), nearest=True)
        if area:
            return area
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


class Panel(tk.Toplevel):
    """Design coordinates in logical Tk units, with room for the corner flower."""
    def __init__(self, root, title, icon, width, height, *, target=None):
        super().__init__(root)
        self.withdraw()
        self.overrideredirect(True)
        if root.winfo_viewable():
            self.transient(root)
        self.attributes("-topmost", True)
        self.title(title)
        if sys.platform == "win32":
            self.attributes("-alpha", 0)
            self.attributes("-transparentcolor", ui.KEY)
        self.panel_width = width
        self.target = target or (getattr(root, "ui_scale", 1), panel_area(root))
        scale, self.area = self.target
        left, top, right, bottom = self.area
        self.ui_scale = min(scale, (right-left)/(width+8), (bottom-top)/(height+8))
        self.title_height = self.p(64)
        self.sheet = c = tk.Canvas(self, bg=ui.KEY if sys.platform == "win32" else ui.PAPER,
                                   highlightthickness=0)
        c.pack(fill="both", expand=True)
        self.closing = False
        self.on_close = self.destroy
        self.timer = None
        self.progress = 0
        self.zoom, self.shift = 1., 0
        self.resize(height)
        self.icon("flower", width-6, 6, 24)
        self.icon(icon, 36, 36, 23)
        self.label(57, 36, title, 17, bold=True)
        self.button(width-53, 36, "返回", self.dismiss, 64, "plain", icon="back")
        for x, right in ((26, width/2-12), (width/2+12, width-26)):
            self.line(64, x, right)
        c.create_polygon(*self.coords(width/2, 60, width/2+4, 64, width/2, 68, width/2-4, 64),
                         fill=ui.GOLD)
        self.protocol("WM_DELETE_WINDOW", self.dismiss)
        self.bind("<Escape>", lambda _: self.dismiss())
        self.bind_position(None, lambda *_: None)

    def p(self, length):
        return round(length*self.ui_scale)

    def coords(self, *values):
        return tuple(self.p(v + (6 if i%2 else 0)) for i, v in enumerate(values))

    def resize(self, height):
        self.transform(1, 0)
        w = self.panel_width
        self.geometry(f"{self.p(w+6)}x{self.p(height+6)}")
        self.sheet.delete("frame")
        for d, radius, edge, weight in ((1, 17, ui.WALNUT, 2), (6.5, 12, "#ECAA52", 1)):
            face = self.box((d, d, w-d, height-d), radius, ui.PAPER, edge, weight)
            self.sheet.addtag_withtag("frame", face)
        self.sheet.tag_lower("frame")

    def face(self, size=13, bold=False):
        return ui.FACE, -max(1, self.p(size)), "bold" if bold else "normal"

    def box(self, rect, radius=10, fill=ui.CARD, edge="", weight=1):
        return ui.rounded(self.sheet, self.coords(*rect), self.p(radius), fill, edge, max(1, self.p(weight)))

    def label(self, x, y, text, size=13, *, bold=False, color=ui.INK, anchor="w", width=0):
        return self.sheet.create_text(*self.coords(x, y), text=text, font=self.face(size, bold),
                                      fill=color, anchor=anchor, width=self.p(width))

    def line(self, y, x=24, right=None):
        return self.sheet.create_line(*self.coords(x, y, right or self.panel_width-24, y), fill="#F4D29E",
                                      width=max(1, self.p(1)))

    def icon(self, key, x, y, size=16):
        return ui.icon(self.sheet, key, *self.coords(x, y), self.p(size))

    def window(self, widget, x, y, w=None, h=None, **kwargs):
        return self.sheet.create_window(*self.coords(x, y), window=widget, width=self.p(w or 0),
                                        height=self.p(h or 0), **kwargs)

    def button(self, x, y, label, command, width=84, style="soft", *, icon=None, height=35,
               parent=None, size=13, background=None):
        def invoke():
            if not self.closing:
                command()
        b = ui.button(parent or self.sheet, label, invoke, width=self.p(width), height=self.p(height),
                      scale=self.ui_scale, style=style, icon_key=icon, size=size, background=background)
        if parent is None:
            self.window(b, x, y)
        return b

    def entry(self, label, y, value="", *, secret=False, width=None):
        width = width or self.panel_width-48
        self.label(24, y, label, bold=True)
        edge = self.box((24, y+16, 24+width, y+53), 9, ui.FIELD, "#E8B880")
        field = tk.Entry(self.sheet, relief="flat", bd=0, highlightthickness=0, fg=ui.INK,
                         font=self.face(), bg=ui.FIELD, readonlybackground=ui.FIELD, show="*" if secret else "")
        field.insert(0, value)
        self.window(field, 24+width/2-(15 if secret else 0), y+34, width-(50 if secret else 20), 27)
        field.bind("<FocusIn>", lambda _: self.sheet.itemconfigure(edge, outline=ui.ORANGE))
        field.bind("<FocusOut>", lambda _: self.sheet.itemconfigure(edge, outline="#E8B880"))
        if sys.platform == "win32":
            def focus_field(_):
                if field["state"] == "normal":
                    field.focus_force()
            field.bind("<Button-1>", focus_field, add="+")
            self.sheet.tag_bind(edge, "<Button-1>", focus_field)
        if secret:
            self.button(width+4, y+34, "", lambda: field.configure(show="" if field["show"] else "*"),
                        28, "plain", icon="eye", height=26, background=ui.FIELD)
        return field

    def tabs(self, labels, select):
        w = (self.panel_width-56)/len(labels)
        self.box((24, 81, self.panel_width-24, 122), 11, ui.TAB)
        self.tab_buttons = [
            self.button(28+w*(i+.5), 101.5, text, lambda j=i: select(j), w-2, "tab",
                        height=33, background=ui.TAB)
            for i, text in enumerate(labels)]

    def highlight_tab(self, index):
        for i, b in enumerate(self.tab_buttons):
            b.choose(i == index)

    def present(self, focus=None):
        x0, y0, x1, y1 = self.area
        if sys.platform == "win32" and isinstance(focus, tk.Entry):
            # Tk 8.6 makes an override-redirect transient a WS_CHILD on Windows.
            # It cannot regain native keyboard focus from the non-activating pet.
            # Keep the Tk parent, centering and modal grab, but use a popup HWND.
            self.transient("")
        self.deiconify()
        self.update_idletasks()
        owner = self.master if isinstance(self.master, Panel) and self.master.winfo_viewable() else None
        left, top, right, bottom = owner.screen_rect() if owner else self.area
        width, height = self.winfo_width(), self.winfo_height()
        self.move_to(max(x0, min((left+right-width)//2, x1-width)),
                     max(y0, min((top+bottom-height)//2, y1-height)))
        self.lift()
        if owner and sys.platform == "win32":
            # Parent and sibling panels are already topmost. Raise after mapping.
            win32.bring_to_top(self)
        self.transition(True)
        (focus or self).focus_force()

    def modal(self, focus=None):
        previous = self.grab_current()
        self.present(focus)
        self.grab_set()
        self.wait_window()
        if previous and previous.winfo_exists():
            previous.grab_set()

    def destroy(self):
        for name in ("timer", "reflow_id", "refresh_id"):
            token = getattr(self, name, None)
            if token:
                self.after_cancel(token)
                setattr(self, name, None)
        super().destroy()

    def dismiss(self):
        if not self.closing:
            self.closing = True
            self.transition(False)

    def transform(self, zoom, shift):
        if self.zoom == zoom and self.shift == shift:
            return
        c = self.sheet
        c.move("all", -self.shift, 0)
        c.scale("all", self.p(self.panel_width/2), self.winfo_height()/2, zoom/self.zoom, zoom/self.zoom)
        c.move("all", shift, 0)
        self.zoom, self.shift = zoom, shift

    def transition(self, opening):
        self.closing = not opening
        if self.timer is not None:
            self.after_cancel(self.timer)
        start, initial = time.monotonic(), self.progress
        animate = not reduced_motion()
        direction = 1 if self.master.winfo_rootx() > self.winfo_rootx() else -1

        def frame():
            self.timer = None
            elapsed = time.monotonic()-start if animate else .16
            t = min(1., elapsed/.16)
            self.progress = initial + (float(opening)-initial)*ease(t)
            self.transform(.98+.02*self.progress, direction*self.p(8*(1-self.progress)))
            self.attributes("-alpha", initial + (float(opening)-initial)*min(1., elapsed/.13))
            if t < 1:
                self.timer = self.after(12, frame)
            elif not opening:
                self.on_close()
        frame()

    def screen_rect(self):
        if sys.platform == "win32" and (rect := win32.window_rectangle(self)):
            return rect
        x, y = self.winfo_rootx(), self.winfo_rooty()
        return x, y, x + self.winfo_width(), y + self.winfo_height()

    def move_to(self, x, y):
        if sys.platform == "win32":
            win32.move(self, x, y)
        else:
            self.geometry(f"+{x}+{y}")

    def bind_position(self, key, remember):
        self.position_key = key
        self.drag_start = None
        self.remember = remember
        c = self.sheet
        c.bind("<Motion>", lambda e: c.configure(cursor="fleur" if e.y < self.title_height else ""))
        c.bind("<ButtonPress-1>", self.start_move)
        c.bind("<B1-Motion>", self.move_panel)
        c.bind("<ButtonRelease-1>", self.end_move)
        c.bind("<Double-Button-1>", self.redock)

    def start_move(self, event):
        if event.y < self.title_height:
            self.lift()
            self.drag_start = event_position(event), self.screen_rect()[:2]

    def move_panel(self, event):
        if self.drag_start is None:
            return
        (px, py), (x, y) = self.drag_start
        mx, my = event_position(event)
        if max(abs(mx - px), abs(my - py)) < 3:
            self.move_to(x, y)
        else:
            self.move_to(x + mx - px, y + my - py)

    def end_move(self, event):
        if self.drag_start is None:
            return
        self.move_panel(event)
        if sys.platform != "win32":
            self.update_idletasks()
        _, original = self.drag_start
        self.drag_start = None
        position = self.screen_rect()[:2]
        if position != original:
            self.remember(self, position)

    def redock(self, event):
        if event.y < self.title_height:
            self.drag_start = None
            self.remember(self, None)


class ExitDialog(Panel):
    def __init__(self, root, confirm):
        super().__init__(root, "退出桌宠", "quit", 368, 218)
        self.box((24, 81, 344, 131))
        self.icon("quit", 44, 106, 19)
        self.label(64, 106, "退出后，本次的「最近消息」会清空。")
        self.line(146)
        self.cancel_button = self.button(228, 178, "取消", self.destroy, 54, "plain")
        self.exit_button = self.button(304, 178, "确认退出", confirm, 80, "danger")

    def dismiss(self):
        # Release the modal grab immediately, including Escape and system close.
        self.destroy()


class Form(Panel):
    def __init__(self, root, title, icon, height, *, width=400):
        super().__init__(root, title, icon, width, height)
        self.bottom = height-41
        self.result = None

    def actions(self, label, submit, *, danger=False, cancel=True):
        self.line(self.bottom-32)
        if cancel:
            self.cancel = self.button(self.panel_width-140, self.bottom, "取消", self.dismiss, 56, "plain")
        self.button(self.panel_width-68, self.bottom, label, submit, 88, "danger" if danger else "primary")

    def accept(self, result):
        self.result = result
        self.dismiss()


def show_error(title, message, *, parent):
    panel = Form(parent, title, "bell", 240)
    panel.box((24, 80, 376, 150), fill="#FFEADC")
    body = tk.Text(panel.sheet, font=panel.face(), fg="#9E381C", bg="#FFEADC", relief="flat",
                   wrap="char", highlightthickness=0, bd=0)
    body.insert("1.0", message)
    body.configure(state="disabled")
    panel.window(body, 200, 115, 326, 58)
    panel.actions("知道了", panel.dismiss, cancel=False)
    panel.modal()


class NumericSlider(tk.Canvas):
    """Share a variable with the entry. Incomplete edits leave the thumb in place."""
    def __init__(self, parent, variable, low, high, step, *, locked=False, system_percent=None):
        self.p = p = parent.winfo_toplevel().p
        width = p(220)
        super().__init__(parent, width=width, height=p(30), bg=ui.PAPER, highlightthickness=0,
                         takefocus=not locked, cursor="arrow" if locked else "hand2")
        self.left, self.right = p(12), width-p(12)
        self.low, self.high, self.step = low, high, step
        self.variable, self.locked = variable, locked
        self.system_percent = system_percent
        self.readout = tk.StringVar(self)
        self.auto = self.invalid = False
        self.entry = tk.Entry(parent, textvariable=variable, fg=ui.INK, bg="#FFFDF9", justify="right",
                              font=(ui.FACE, -p(13)), insertbackground=ui.INK, relief="flat",
                              highlightthickness=0)
        if locked:
            self.entry.configure(state="disabled", takefocus=False, disabledforeground=DISABLED_INK,
                                 disabledbackground=DISABLED_BG)
        else:
            self.bind("<Button-1>", self.pick)
            self.bind("<B1-Motion>", self.pick)
            for key, delta in (("Left", -step), ("Down", -step), ("Right", step), ("Up", step)):
                self.bind(f"<{key}>", lambda _, amount=delta: self.set(round(self.value + amount, 10)))
            self.bind("<Home>", lambda _: self.set(low))
            self.bind("<End>", lambda _: self.set(high))
            self.bind("<FocusIn>", self.paint)
            self.bind("<FocusOut>", self.paint)
        self.value = low
        variable.trace_add("write", self.typed)
        if system_percent is not None and not variable.get():
            self.set(None)
        else:
            self.typed()

    @property
    def percent(self):
        return None if self.auto else self.value

    def typed(self, *_):
        raw = self.variable.get().strip()
        try:
            if self.system_percent is not None and not raw.isdecimal():
                raise ValueError
            number = int(raw) if self.system_percent is not None else float(raw)
            if not self.low <= number <= self.high:
                raise ValueError
        except ValueError:
            self.invalid = True
        else:
            self.value = number
            self.invalid = self.auto = False
        self.entry.configure(fg=ui.QUIT if self.invalid else ui.INK)
        self.paint()

    def place_entry(self, center):
        panel = self.master.winfo_toplevel()
        panel.box((346, center-16, 424, center+16), 8, DISABLED_BG if self.locked else "#FFFDF9",
                  DISABLED_EDGE if self.locked else "#E8B880")
        self.entry.configure(justify="center")
        panel.window(self.entry, 385, center, 68, 24)

    def pick(self, event):
        self.focus_set()
        fraction = (event.x - self.left) / (self.right - self.left)
        steps = round(fraction * (self.high - self.low) / self.step)
        self.set(round(self.low + steps * self.step, 10))

    def set(self, number):
        if self.locked:
            return
        if number is None:
            self.variable.set(str(self.system_percent))
            self.auto, self.invalid = True, False
            self.value = self.system_percent
            self.entry.configure(fg=ui.INK)
            self.paint()
        else:
            number = max(self.low, min(self.high, number))
            self.variable.set(str(number))

    def paint(self, _=None):
        self.delete("all")
        p = self.p
        fraction = min(1, (self.value-self.low)/(self.high-self.low))
        x = self.left + round((self.right-self.left)*fraction)
        accent = "#E4C5A6" if self.locked else "#E87634"
        for end, color in ((self.right, "#EEDBC3"), (x, accent)):
            self.create_line(self.left, p(15), end, p(15), fill=color, width=p(5), capstyle="round")
        if self.focus_get() is self:
            self.create_oval(x-p(10), p(5), x+p(10), p(25), outline=ui.GOLD)
        self.create_oval(x-p(7), p(8), x+p(7), p(22), fill=ui.PAPER, outline=accent, width=p(2))
        if self.system_percent is not None:
            prefix = "自动 " if self.auto else ""
            self.readout.set(f"{prefix}{self.value}%")


FIELD_PAGES = {
    "posture_minutes": (0, 444, "空闲切换间隔", "分"),
    "reveal_chars_per_second": (1, 156, "小克打字速度", "字/秒"),
    "min_display_seconds": (1, 199, "基础停留", "秒"),
    "reading_chars_per_second": (1, 242, "阅读速度", "字/秒"),
    "bot_seconds": (1, 285, "小克最长停留", "秒"),
    "user_seconds": (1, 328, "我的最长停留", "秒"),
    "bubble_percent": (1, 371, "气泡缩放", "%"),
    "font_percent": (1, 414, "正文字号", "%"),
    "speaking_tail_seconds": (2, 216, "回复后表情停留", "秒"),
    "thinking_seconds": (2, 267, "思考超时", "秒"),
}


MODE_LABELS = {"astrbot": "AstrBot + NapCat", "agent": "Agent 应用自由接入"}


def mode_choices(panel, y, select):
    buttons = {}
    for i, (mode, title, hint) in enumerate((
        ("astrbot", "1  ·  AstrBot + NapCat 接入模式", "按步骤配置 QQ 私聊、消息上报和桌宠桥接。"),
        ("agent", "2  ·  Agent 应用自由接入模式", "配对 Claude Code、反重力，或复制通用接入词。"),
    )):
        row = y + 90*i
        buttons[mode] = panel.button(224, row, title, lambda key=mode: select(key),
                                     400, height=42, size=14)
        panel.label(224, row+39, hint, 12, anchor="center", color=ui.MUTED)
    return buttons


class FilterEditor:
    """Edit independent app profiles and an optional, memory-only binding override."""

    def __init__(self, panel, options, link):
        self.panel, self.link = panel, link
        self.bound = link.app if link and link.phase in ("active", "paused") else None
        self.binding = link.binding if self.bound else None
        self.drafts = agent_link.read_filters(options.get("dialogue_filters"))
        if self.bound and link.filter_override is not None:
            self.drafts["once"] = link.filter_override
        self.changed = False
        self.loading = True
        scopes = {"claude": "Claude Code", agent_link.AG: "反重力"}
        if self.bound:
            scopes["once"] = "本次配对"
        width = 404 / len(scopes)
        self.scopes = {
            key: panel.button(22 + width*(i+.5), 150, title, lambda k=key: self.select(k),
                              width-5, "tab", height=31, size=12)
            for i, (key, title) in enumerate(scopes.items())
        }
        self.hint = panel.label(24, 190, "", 12, color=ui.WALNUT)
        self.enabled = panel.button(366, 190, "", self.toggle, 116, "tab", height=30, size=12)
        self.titles = ("双星号 **", "单星号 *", "（全角）", "(半角)")
        self.presets = [
            panel.button(72 + i*101, 232, title, lambda j=i: self.toggle(j), 96, "tab",
                         height=32, size=12)
            for i, title in enumerate(self.titles)
        ]
        panel.label(24, 272, "自定义符号", 13, bold=True)
        panel.label(424, 272, "每端 1～8 字 · 两端留空即停用", 12, color=ui.MUTED, anchor="e")

        def field(x, y, width, initial=""):
            panel.box((x, y-15, x+width, y+15), 7, ui.FIELD, "#E8B880")
            var = tk.StringVar(panel, value=initial)
            entry = tk.Entry(panel.sheet, textvariable=var, font=panel.face(12), bg=ui.FIELD,
                             fg=ui.INK, bd=0, highlightthickness=0)
            panel.window(entry, x+width/2, y, width-14, 23)
            return var

        self.custom = []
        for y in (307, 345):
            panel.label(24, y, "开始", 12)
            panel.label(232, y, "结束", 12)
            self.custom.extend((field(67, y, 143), field(275, y, 149)))
        panel.label(24, 385, "试一试", 13, bold=True)
        panel.label(424, 385, "仅预览，不发送、不保存示例", 12, color=ui.MUTED, anchor="e")
        self.sample = field(24, 417, 400, "**抬头**（挥手）你回来啦！")
        self.preview = panel.label(24, 454, "", 12, color=ui.WALNUT)
        panel.label(24, 486, "仅过滤自动接入的 AI 回复。表情标记始终生效。", 12, color=ui.MUTED)
        for var in self.custom:
            var.trace_add("write", self.edit)
        self.sample.trace_add("write", self.refresh)
        self.select("once" if "once" in self.drafts else self.bound or "claude")

    def destroy(self):
        for var in (*self.custom, self.sample):
            for mode, command in var.trace_info():
                var.trace_remove(mode, command)

    def select(self, key):
        self.key, self.loading = key, True
        profile = self.drafts.get(key)
        if profile is None and key == "once":
            profile = self.drafts.get(self.bound)
        profile = profile or agent_link.filter_rules()
        self.on = profile["enabled"]
        self.flags = list(profile["presets"])
        for var, token in zip(self.custom, sum(profile["custom"], [])):
            var.set(token)
        self.loading = False
        self.refresh()

    def toggle(self, index=None):
        if index is None:
            self.on = not self.on
        else:
            self.flags[index] = not self.flags[index]
        self.edit()

    def edit(self, *_):
        if self.loading:
            return
        values = [v.get() for v in self.custom]
        self.drafts[self.key] = dict(enabled=self.on, presets=list(self.flags),
                                     custom=[values[:2], values[2:]])
        if self.key == "once":
            self.changed = True
        self.refresh()

    def restore(self):
        self.drafts.pop(self.key, None)
        if self.key == "once":
            self.changed = True
        self.select(self.key)

    def refresh(self, *_):
        if self.loading:
            return
        for key, button in self.scopes.items():
            button.choose(key == self.key)
        self.enabled.set_label("过滤已开启" if self.on else "过滤已关闭")
        self.enabled.choose(self.on)
        for button, flag, title in zip(self.presets, self.flags, self.titles):
            button.set_label(("✓ " if flag else "") + title)
            button.choose(flag)
        if self.key == "once":
            hint = "仅本次有效 · 恢复默认可跟随应用" if "once" in self.drafts else "跟随应用 · 修改后仅本次有效"
        elif self.key == self.bound and "once" in self.drafts:
            hint = "本次配对有单独规则，优先使用"
        else:
            hint = "保存后用于此应用的所有配对"
        self.panel.sheet.itemconfigure(self.hint, text=hint)
        try:
            draft = self.drafts.get(self.key)
            if draft is None and self.key == "once":
                draft = self.drafts.get(self.bound)
            pairs = agent_link.filter_pairs(agent_link.filter_rules(**(draft or {})))
            app = self.bound if self.key == "once" else self.key
            text, _ = agent_link.dialogue(self.sample.get(), (), pairs, app=app)
            result = "气泡  " + (text or "（不显示）")
        except ValueError as error:
            result = str(error)
        self.panel.sheet.itemconfigure(self.preview, text=result[:27] + ("…" if len(result) > 27 else ""))

    def validate(self):
        for key, draft in self.drafts.items():
            try:
                agent_link.filter_rules(**draft)
            except ValueError:
                self.select(key)
                raise
        if self.changed and self.binding is not self.link.binding:
            self.drafts.pop("once", None)
            self.changed = False
            self.select(self.bound)
            raise ValueError("配对已变化，本次临时规则未保存。请重新打开设置。")
        return {key: rules for key, rules in self.drafts.items() if key in agent_link.APPS}

    def copy_from(self, old):
        self.sample.set(old.sample.get())
        self.drafts = old.drafts.copy()
        if old.binding is not self.binding:
            self.drafts.pop("once", None)
            if self.bound and self.link.filter_override is not None:
                self.drafts["once"] = self.link.filter_override
        else:
            self.changed = old.changed
        self.select(old.key if old.key in self.scopes else self.bound or "claude")


class SettingsPanel(Panel):
    def __init__(self, root, options, defaults, save, *, system_percent=100, trial=None, target=None,
                 access=None, active_mode=None, next_mode=None, link=None):
        super().__init__(root, "显示设置", "settings", 448, 580, target=target)
        self.variables, self.sliders = {}, {}
        self.access = access
        self.active_mode, self.next_mode = active_mode, next_mode or active_mode
        self.access_draft = None
        self.tabs(("立绘", "气泡", "互动", "接入", "过滤", "表情"), self.select)
        self.link = link
        self.trial = trial
        c = self.sheet
        pages = (self.portrait, self.tempo, self.extras, self.access_page, self.filter_page, self.picture_page)
        for i, build in enumerate(pages):
            start = len(c.find_all())
            build(options, system_percent)
            for key, (page, y, label, unit) in FIELD_PAGES.items():
                if page != i:
                    continue
                _, low, high = DISPLAY_FIELDS[key]
                var = self.variables[key] = tk.StringVar(self, value=str(options[key]))
                locked = key == "posture_minutes" and not STANDING_AVAILABLE
                step = 1 if key.endswith(("_per_second", "_percent")) or key == "thinking_seconds" else 0.1
                track = self.sliders[key] = NumericSlider(c, var, low, high, step, locked=locked)
                self.row(track, label, y, unit)
            for item in c.find_all()[start:]:
                c.addtag_withtag(f"page{i}", item)

        def restore():
            if self.page == 1:
                for name, (page, *_) in FIELD_PAGES.items():
                    if page == 1:
                        self.sliders[name].set(defaults[name])
                return
            if self.page == 4:
                return self.filters.restore()
            if self.page == 5:
                return self.choose_picture_style("bubble")
            self.set_access_draft(None)
            self.slider.set(None)
            for name, var in self.variables.items():
                if not STANDING_AVAILABLE and name in ("auto_posture", "posture_minutes"):
                    continue
                var.set(defaults[name] if isinstance(var, tk.BooleanVar) else f"{defaults[name]:g}")

        controls = tk.Frame(c, bg=ui.PAPER)
        self.rule = self.line(508)
        self.footer = self.window(controls, 224, 539, 400, 36)
        self.restore_button = self.button(0, 0, "恢复默认", restore, 100, "plain", icon="reset", parent=controls)
        self.restore_button.pack(side="left")
        self.button(0, 0, "保存设置", lambda: save(self, self.variables), 82, "primary",
                    parent=controls).pack(side="right")
        self.button(0, 0, "取消", self.dismiss, 54, parent=controls).pack(side="right", padx=self.p(7))
        self.select(0)

    def destroy(self):
        # Tk variable traces otherwise keep closed panels and preview images alive.
        self.filters.destroy()
        for var in (*self.variables.values(), self.slider.variable, self.slider.readout):
            for mode, command in var.trace_info():
                var.trace_remove(mode, command)
        super().destroy()

    def select(self, index):
        self.page = index
        self.highlight_tab(index)
        if index == 5 and self.cc_text != self.cc_paired():
            for button in self.picture_buttons.values():
                button.destroy()
            self.sheet.delete("page5")
            start = len(self.sheet.find_all())
            self.picture_page({"agent_picture_style": self.picture_style}, None)
            for item in self.sheet.find_all()[start:]:
                self.sheet.addtag_withtag("page5", item)
        if index == 5 and self.cc_text:
            self.restore_button.pack_forget()
        elif not self.restore_button.winfo_manager():
            self.restore_button.pack(side="left")
        height = (580, 580, 404, 562, 580, 580)[index]
        self.resize(height)
        for i in range(len(self.tab_buttons)):
            self.sheet.itemconfigure(f"page{i}", state="normal" if i == index else "hidden")
        self.sheet.coords(self.rule, *self.coords(24, height-72, 424, height-72))
        self.sheet.coords(self.footer, *self.coords(224, height-41))
        if self.winfo_ismapped():
            self.update_idletasks()
            left, top, right, bottom = self.screen_rect()
            area = panel_area(self)
            self.move_to(left, max(area[1], min(top, area[3]-(bottom-top))))

    def filter_page(self, options, system_percent):
        self.filters = FilterEditor(self, options, self.link)

    def cc_paired(self):
        return bool(self.link and self.link.app == "claude" and self.link.phase in ("active", "paused"))

    def picture_page(self, options, system_percent):
        self.cc_text = self.cc_paired()
        if self.cc_text:
            self.picture_style = options.get("agent_picture_style", "bubble")
            self.picture_buttons, self.picture_slots, self.picture_photos = {}, {}, []
            self.label(24, 149, "Claude Code · 情绪标签", 15, bold=True)
            self.label(424, 149, "本地图片已停用", 12, anchor="e", color=ui.MUTED)
            self.box((24, 174, 424, 252), 10)
            self.label(40, 197, "原对话", 12, color=ui.WALNUT)
            self.label(119, 197, "好呀，明天见。〔开心〕", 13)
            self.label(40, 229, "桌宠气泡", 12, color=ui.WALNUT)
            self.label(119, 229, "好呀，明天见。", 13, bold=True)
            self.label(24, 278, "按语气选用，平常聊天可以省略。", 12, color=ui.MUTED)
            for i, cue in enumerate(agent_link.CC_CUES):
                x, y = 24 + (i % 2)*205, 312 + (i // 2)*35
                self.box((x, y-15, x+195, y+15), 8, ui.SUB)
                self.label(x+97.5, y, cue, 13, anchor="center")
            self.label(24, 457, "请在「连接诊断 → Claude Code」复制表情提示词。", 12, bold=True)
            self.label(24, 482, "替换全局规则中旧的小克表情规则，保存后生效。", 12, color=ui.WALNUT)
            return
        self.label(24, 149, "Agent 对话表情", 15, bold=True)
        self.label(424, 149, "不影响 Claude Code 和 QQ", 12, anchor="e", color=ui.MUTED)
        self.box((24, 172, 424, 215), 10, ui.SUB)
        self.picture_buttons = {
            key: self.button(126 + i*196, 193, title, lambda k=key: self.choose_picture_style(k),
                             192, "tab", height=35, background=ui.SUB)
            for i, (key, title) in enumerate(agent_pictures.STYLES.items())
        }
        self.picture_slots = {}
        for i, (name, title) in enumerate(agent_pictures.MOODS.items()):
            x, y = 72 + (i % 4)*101, 263 + (i // 4)*107
            self.box((x-47, y-37, x+47, y+62), 10)
            self.picture_slots[name] = self.sheet.create_image(*self.coords(x, y))
            self.label(x, y+45, title, 12, anchor="center", color=ui.WALNUT)
        self.picture_hint = self.label(24, 458, "", 12, bold=True)
        self.label(24, 483, "原窗口需支持本机图片，切换样式后无需再复制。", 12, color=ui.MUTED)
        self.choose_picture_style(options.get("agent_picture_style", "bubble"))

    def choose_picture_style(self, style):
        self.picture_style = style
        if self.cc_text:
            return
        for key, button in self.picture_buttons.items():
            button.choose(key == style)
            button.set_label(("✓ " if key == style else "") + agent_pictures.STYLES[key])
        self.picture_photos = []
        for name, item in self.picture_slots.items():
            try:
                if not ui.Image:
                    raise OSError
                with ui.Image.open(agent_pictures.picture_path(style, name)) as image:
                    photo = ui.ImageTk.PhotoImage(image.resize((self.p(66),)*2, ui.Image.Resampling.LANCZOS),
                                                  master=self)
            except OSError:
                self.sheet.itemconfigure(item, image="")
            else:
                self.picture_photos.append(photo)
                self.sheet.itemconfigure(item, image=photo)
        hint = ("请从「连接诊断」复制提示词，替换旧表情规则。" if len(self.picture_photos) == 8
                else "预览不完整，请检查图片文件和图像支持组件。")
        self.sheet.itemconfigure(self.picture_hint, text=hint)

    def access_page(self, options, system_percent):
        active = MODE_LABELS.get(self.active_mode, "离线预览")
        self.label(24, 154, f"当前模式    {active}", 14, bold=True)
        self.mode_buttons = mode_choices(self, 202, self.choose_mode)
        self.box((24, 364, 424, 412), 9)
        self.access_hint = self.label(224, 388, "", 12, anchor="center", width=376, color=ui.WALNUT)
        self.label(24, 436, "Agent 表情 · 在「连接诊断」复制表情提示词", 13, bold=True)
        self.label(24, 462, EXPRESSION_SETUP_HINT, 12, color=ui.WALNUT)
        self.set_access_draft(None)

    def choose_mode(self, mode):
        if not self.access or not self.active_mode:
            return show_error("离线预览", preview_access_hint(), parent=self)
        draft = self.access(self, mode)
        if draft:
            self.set_access_draft(draft)

    def set_access_draft(self, draft):
        self.access_draft = draft
        mode = draft["access_mode"] if draft else self.next_mode
        for key, button in self.mode_buttons.items():
            button.choose(key == mode)
        if draft:
            text = f"待保存 · {MODE_LABELS[mode]}。保存设置后重启生效。"
        elif self.next_mode != self.active_mode:
            text = f"下次启动 · {MODE_LABELS[mode]}"
        elif self.active_mode:
            text = "点选模式可重新配置。切换模式需保存设置并重启。"
        else:
            text = preview_access_hint()
        self.sheet.itemconfigure(self.access_hint, text=text)

    def row(self, track, label, y, unit):
        self.label(24, y-9, label, color=DISABLED_INK if track.locked else ui.INK)
        self.label(24, y+10, f"{track.low:g}～{track.high:g} {unit}", 11, color=ui.MUTED)
        self.window(track, 233, y)
        track.place_entry(y)

    def switch(self, options, key, label, y, locked=False, *, badge=None):
        var = self.variables[key] = tk.BooleanVar(self, value=False if locked else options[key])
        p = self.p
        tile = tk.Canvas(self.sheet, bg=ui.PAPER, highlightthickness=0, width=p(400), height=p(28),
                         takefocus=not locked, cursor="arrow" if locked else "hand2")
        title = tile.create_text(0, p(14), text=label, font=self.face(13, True), anchor="w",
                                 fill=DISABLED_INK if locked else ui.INK)
        if badge:
            face = self.face(12, True)
            width = font.Font(self, font=face).measure(badge) + p(16)
            left = min(tile.bbox(title)[2] + p(8), p(357) - width)
            ui.rounded(tile, (left, p(3), left + width, p(25)), p(11), ui.HOVER, ui.GOLD, max(1, p(1)))
            tile.create_text(left + width / 2, p(14), text=badge, font=face, fill=ui.WALNUT)
        track = ui.rounded(tile, (p(365), p(4), p(400), p(24)), p(10), "#E4D2BF")
        knob = tile.create_oval(0, 0, 1, 1, fill="white", outline="")

        def repaint(*_):
            on = var.get() and not locked
            x = 382 if on else 368
            tile.itemconfigure(track, fill=ui.ORANGE if on else "#EFE4D6" if locked else "#E4D2BF")
            tile.coords(knob, p(x), p(7), p(x+14), p(21))

        var.trace_add("write", repaint)
        repaint()
        if locked:
            tile.configure(state="disabled")
        else:
            for event in ("<Button-1>", "<space>", "<Return>"):
                tile.bind(event, lambda _: var.set(not var.get()))
        self.window(tile, 224, y)

    def portrait(self, options, system_percent):
        percent = options.get("sprite_percent")
        var = tk.StringVar(self, value="" if percent is None else str(percent))
        self.slider = NumericSlider(self.sheet, var, MIN_PERCENT, MAX_PERCENT, 1, system_percent=system_percent)
        self.row(self.slider, "立绘缩放", 156, "%")
        self.button(65, 204, "跟随系统", lambda: self.slider.set(None), 82)
        info = tk.Label(self.sheet, textvariable=self.slider.readout, font=self.face(12), fg=ui.MUTED, bg=ui.PAPER)
        self.window(info, 164, 204)
        self.label(424, 204, "菜单和面板自动适配屏幕", 12, anchor="e", color=ui.MUTED)
        self.box((24, 233, 424, 381), 11, "#FFF2E1", "#F2D1A9")
        for i in range(13):
            self.line(244+i*10, 37, 45)
        self.line(370, 41, 407)
        if ui.Image:
            path = Path(__file__).with_name("art") / "seated_idle" / "gemini" / "idle_0000.webp"
            try:
                with ui.Image.open(path) as image:
                    source = image.convert("RGBA")
                    source = source.crop(source.getbbox())
            except OSError:
                self.icon("portrait", 224, 308, 38)
            else:
                target = self.sheet.create_image(*self.coords(224, 310))
                def preview(*_):
                    h = max(1, self.p(126 * min(1, self.slider.value / MAX_PERCENT)))
                    w = round(h*source.width/source.height)
                    self.photo = ui.ImageTk.PhotoImage(source.resize((w, h), ui.Image.Resampling.LANCZOS), master=self)
                    self.sheet.itemconfigure(target, image=self.photo)
                self.slider.readout.trace_add("write", preview)
                preview()
        self.switch(options, "auto_posture", "自动切换坐姿 / 站姿", 403, locked=not STANDING_AVAILABLE,
                    badge=None if STANDING_AVAILABLE else "开发中")
        if not STANDING_AVAILABLE:
            self.label(24, 483, "当前仅支持坐姿，已保留空闲切换间隔。", 12, color=ui.MUTED)

    def tempo(self, options, system_percent):
        self.box((24, 439, 424, 497))
        self.label(36, 468, "字号只调双方文字，缩放调整整个气泡。\n最长停留填 0 可保留最后一条。", 12, color=ui.MUTED)
        self.button(364, 468, "试读长消息", self.try_read, 104, icon="play", size=12,
                    height=30, background=ui.CARD)

    def try_read(self):
        keys = ("reveal_chars_per_second", "bubble_percent", "font_percent")
        for key in keys:
            if self.sliders[key].invalid:
                self.sliders[key].entry.focus_set()
                label, low, high = DISPLAY_FIELDS[key]
                return show_error("数值无效", f"「{label}」请输入 {low}～{high} 之间的数值。", parent=self)
        if self.trial:
            speed, bubble_percent, font_percent = (self.sliders[key].value for key in keys)
            self.trial(self, speed, bubble_percent, font_percent)

    def extras(self, options, system_percent):
        agent = self.active_mode == "agent"
        self.switch(options, "qq_emotion_images", "QQ 私聊先发小克的情绪图标", 146, locked=agent)
        self.label(24, 177, "Agent 模式不使用 QQ，原有设置已保留。" if agent else
                   "仅限绑定私聊，每轮正文前一次，自然表情不发图。", 12, color=ui.MUTED)
        self.label(24, 306, "超时后结束思考动作，保留模型请求。", 12, color=ui.MUTED)


class HistoryPanel(Panel):
    def __init__(self, root, loader, name, *, target=None):
        super().__init__(root, "最近消息", "history", 400, 492, target=target)
        self.loader, self.name = loader, name
        self.cards = []
        self.tabs(("全部消息", "互动记录"), self.select)
        self.label(200, 459, "仅保留本次会话中最近的 100 条记录", 12, anchor="center", color=ui.MUTED)
        self.viewport = view = tk.Canvas(self.sheet, bg=ui.PAPER, highlightthickness=0, yscrollincrement=1)
        self.window(view, 24, 129, 345, 315, anchor="nw")
        self.stack = tk.Frame(view, bg=ui.PAPER)
        view.create_window(0, 0, window=self.stack, width=self.p(345), anchor="nw")
        self.track = bar = tk.Canvas(self.sheet, bg=ui.PAPER, width=self.p(8), height=self.p(315), highlightthickness=0)
        self.window(bar, 372, 129, anchor="nw")
        self.length = self.p(315)
        view.configure(yscrollcommand=self.thumb)
        bar.bind("<Button-1>", self.drag)
        bar.bind("<B1-Motion>", self.drag)
        for key in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.bind(key, self.wheel)
        self.empty = view.create_text(self.p(172), self.p(162), font=self.face(), fill=ui.MUTED)
        self.empty_icon = ui.icon(view, "chat", self.p(172), self.p(118), self.p(31))
        self.reflow_id = None
        self.thumb_height = self.length
        self.select(0)

    def select(self, index):
        self.page = index
        self.highlight_tab(index)
        for card, body in self.cards:
            card.pack_forget()
        for card, body in self.cards:
            if body is None or not index:
                card.pack(anchor=card.side, pady=self.p(4))
        self.viewport.itemconfigure(self.empty, text="这里还没有互动记录" if index else "这里还没有消息")
        self.viewport.yview_moveto(1)
        self.schedule_reflow()

    def thumb(self, first, last):
        length = self.length
        self.track.delete("all")
        self.thumb_height = min(length, max(self.p(22), length*(float(last)-float(first))))
        if self.thumb_height < length:
            start = min(length-self.thumb_height, length*float(first))
            ui.rounded(self.track, (self.p(2), start, self.p(6), start+self.thumb_height), self.p(2), "#E6B57B")

    def drag(self, event):
        self.viewport.yview_moveto((event.y-self.thumb_height/2)/self.length)

    def wheel(self, event):
        steps = -1 if event.num == 4 else 1 if event.num == 5 else -event.delta/120
        self.viewport.yview_scroll(self.p(steps*46), "units")
        return "break"

    def add_message(self, msg):
        if len(self.cards) == 100:
            self.cards.pop(0)[0].destroy()
        p = self.p
        card = tk.Canvas(self.stack, highlightthickness=0, bg=ui.PAPER, width=p(345), height=p(56))
        body = None
        if msg.role == "interaction":
            card.side = "center"
            text = card.create_text(p(182), p(13), text=msg.text, width=p(292), font=self.face(12), fill=ui.WALNUT)
            x0, y0, x1, y1 = card.bbox(text)
            h = max(p(26), y1-y0+p(9))
            card.configure(height=h)
            card.coords(text, p(182), h/2)
            bg = ui.rounded(card, (x0-p(26), 1, x1+p(10), h-1), p(13), "#FCE9CD")
            card.tag_lower(bg)
            ui.icon(card, "heart", x0-p(12), h/2, p(15))
        else:
            user = msg.role == "user"
            card.side = "e" if user else "w"
            fill, ink = ("#543023", ui.CREAM) if user else (ui.CARD, ui.INK)
            label = ("你" if user else self.name)+"   "+msg.timestamp
            card.create_text(p(14), p(17), text=label, anchor="w", font=self.face(11, True),
                             fill="#FFCA8E" if user else "#B4511E")
            face = font.Font(self, font=self.face())
            width = max((face.measure(line[:100]) for line in msg.text.splitlines()), default=0)
            if any(not isinstance(part, str) for part in msg.parts):
                width = p(280)
            card.width = min(p(322), max(p(138), width+p(36)))
            card.configure(width=card.width)
            body = MessageText(card, self.loader, fill=fill, ink=ink, compact=False)
            body.text.configure(font=self.face(), height=1, padx=0, pady=0)
            body.image_width = card.width-p(28)
            body.text.bind("<MouseWheel>", self.wheel)
            body.bind("<<MediaLoaded>>", self.schedule_reflow)
            card.create_window(p(14), p(29), width=card.width-p(28), height=p(22),
                               anchor="nw", window=body, tags="body")
            body.write([msg])
        if body is None or not self.page:
            card.pack(anchor=card.side, pady=p(4))
        self.cards.append((card, body))
        self.schedule_reflow()

    def schedule_reflow(self, event=None):
        if event:
            event.widget.master.delete("shell")
        if not self.reflow_id:
            self.reflow_id = self.after(20, self.reflow)

    def reflow(self):
        follow = self.viewport.yview()[1] >= .999
        visible = any(not body or not self.page for _, body in self.cards)
        for item in (self.empty, self.empty_icon):
            if item:
                self.viewport.itemconfigure(item, state="hidden" if visible else "normal")
        self.update_idletasks()
        for card, body in self.cards:
            if body and not self.page and not card.find_withtag("shell"):
                text = body.text
                pixels = int(text.tk.call(text._w, "count", "-update", "-ypixels", "1.0", "end"))
                height = max(self.p(18), pixels+2)
                card.itemconfigure("body", height=height)
                card.configure(height=height+self.p(40))
                fill = body["bg"]
                shell = ui.rounded(card, (1, 1, card.width-1, height+self.p(39)), self.p(13), fill,
                                   "" if card.side == "e" else "#F1CC96")
                card.addtag_withtag("shell", shell)
                card.tag_lower(shell)
        self.update_idletasks()
        self.viewport.configure(scrollregion=(0, 0, self.p(345), self.stack.winfo_reqheight() if visible else 1))
        if hasattr(self, "restore_scroll"):
            self.viewport.yview_moveto(self.restore_scroll)
            del self.restore_scroll
        elif follow:
            self.viewport.yview_moveto(1)
        self.reflow_id = None
