"""The pet's side menu. Navigation never dispatches an interaction."""
import sys
import time
import tkinter as tk

import ui_theme as ui
from astrbot_plugin_claude_pet.interactions import MODES, NOTE_LIMIT, InvalidNote, interaction_fields
from interaction_card import ACTIONS, ATLAS, HINT, KISSES, PAD, InteractionCard

WINDOWS = sys.platform == "win32"
if WINDOWS:
    import win32_desktop as win32
    import win32_sprite

def menu_position(sprite, area, width, height, scale=1):
    left, top, right, bottom = sprite
    l, t, r, b = area
    on_right = left-l < width+round(12*scale) and r-right > left-l
    x = right+round(10*scale) if on_right else left-width-round(10*scale)
    y = (top+bottom-height)//2 + round(12*scale)
    return max(l, min(x, r-width)), max(t, min(y, b-height)), on_right


def draw_icon(c, action, x, y, color, scale=1):
    first = len(c.find_all())

    def line(*coords):
        c.create_line(*(value + (x if i%2 == 0 else y) for i, value in enumerate(coords)),
                      width=1.5*scale, fill=color, capstyle="round", joinstyle="round")

    def circle(dx, dy, r, fill=""):
        c.create_oval(x+dx-r, y+dy-r, x+dx+r, y+dy+r, outline=color, fill=fill, width=1.3*scale)

    if action == "interact":
        ui.flower(c, x, y, 7*scale, color)
    elif action in ("history", "ask"):
        ui.rounded(c, (x-6, y-5, x+6, y+4), 3, ui.PAPER, color)
        line(-2, 4, -4, 6)
        if action == "ask":
            c.create_text(x, y-1, text="?", fill=color, font=(ui.FACE, -round(10*scale), "bold"))
        else:
            line(-3, -1, 3, -1)
    elif action == "settings":
        for row, dot in ((-3, 2), (3, -2)):
            line(-6, row, 6, row)
            circle(dot, row, 2, ui.PAPER)
    elif action == "connection":
        line(-7, 0, -4, 0, -2, -5, 1, 5, 4, -1, 7, -1)
    elif action == "monitor":
        circle(0, 0, 5)
        circle(0, 0, 1, color)
    elif action == "preview_posture":
        line(-6, -2, 5, -2, 2, -5)
        line(6, 2, -5, 2, -2, 5)
    elif action == "quit":
        c.create_arc(x-5, y-5, x+5, y+5, start=128, extent=284, style="arc", outline=color, width=1.5)
        line(0, -6, 0, 0)
    elif action == "pat":
        line(-6, 3, -4, 0, 0, -1, 4, 0, 6, 3)
        line(-3, -4, 3, -4)
        line(0, -6, 0, -3)
    elif action == "pinch":
        circle(0, 0, 4)
        for k in (-1, 1):
            line(k*6, -4, k*4, 0, k*6, 4)
    elif action == "hug":
        circle(0, 0, 2, color)
        for k in (-1, 1):
            line(k*4, -4, k*6, 0, k*4, 4)
    elif action == "custom":
        line(-5, 5, 3, -4, 5, -2, -5, 5)
        line(-1, 5, 5, 5)
    elif action == "direct":
        c.create_polygon(x+2, y-7, x-6, y+1, x-1, y+1, x-3, y+7, x+6, y-2, x+1, y-2, fill=color)
    elif action == "back":
        line(2, -5, -4, 0, 2, 5)
    else:
        c.create_polygon(x, y+5, x-6, y-1, x-6, y-4, x-3, y-6, x, y-3, x+3, y-6, x+6, y-4, x+6, y-1,
                         outline=color, fill=color if action == "kiss_lips" else "", width=1.3*scale)

    if scale != 1:
        for item in c.find_all()[first:]:
            c.scale(item, x, y, scale, scale)


def reduced_motion():
    if not WINDOWS:
        return False
    import ctypes
    enabled = ctypes.c_int()
    # SPI_GETCLIENTAREAANIMATION follows the Windows animation preference.
    return bool(win32.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)
                and not enabled.value)


def ease(progress):
    """Invert the x component of cubic-bezier(.2,.7,.3,1)."""
    if progress <= 0 or progress >= 1:
        return min(1., max(0., progress))
    low, high = 0., 1.
    for _ in range(12):
        t = (low+high)/2
        if t*(.6+t*(-.3+.7*t)) < progress:
            low = t
        else:
            high = t
    return t*(2.1+t*(-1.2+.1*t))


class ArcMenu(tk.Toplevel):
    def __init__(self, root, sprite, area, commands, status, submit, *, scale=1, cc_copy=False, cc_send=None):
        super().__init__(root)
        self.withdraw()
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        bg = ui.KEY if WINDOWS else ui.PAPER
        if WINDOWS:
            self.attributes("-transparentcolor", bg)
        self.canvas = tk.Canvas(self, highlightthickness=0, bg=bg, cursor="arrow")
        self.canvas.pack(fill="both", expand=True)
        self.sprite, self.area = sprite, area
        self.commands, self.status, self.submit = commands, status, submit
        self.cc_copy = cc_copy
        self.cc_send = cc_send
        self.method_hint = "复制后，30 秒内粘贴到原 Code 对话并发送。" if cc_copy else HINT
        if cc_send:
            self.method_hint = "发送将唤醒已配对的 Code 对话并使用模型额度。"
        main_height = 140 + 43 * len(commands)
        self.scale = min(scale, (area[2]-area[0])/(322+PAD),
                         (area[3]-area[1])/(max(304, main_height)+PAD))
        self.photos = {}
        self.atlas = None
        self.card = None
        self.last_action = "pat"
        self.note = tk.StringVar(self)
        self.traces = [(self.note, self.note.trace_add("write", self.update_note))]

        def editor(variable):
            entry = tk.Entry(self.canvas, relief="flat", bd=0, fg=ui.INK, insertbackground=ui.INK,
                             highlightthickness=0, textvariable=variable)
            entry.placeholder = tk.Label(entry, bg="#FFFEFD", fg="#946D54", bd=0, padx=0, pady=0)
            entry.placeholder.bind("<Button-1>", lambda _: entry.focus_set())

            def sync_hint(*_):
                if variable.get() or entry.focus_get() == entry:
                    entry.placeholder.place_forget()
                else:
                    entry.placeholder.place(x=0, rely=.5, anchor="w")

            self.traces.append((variable, variable.trace_add("write", sync_hint)))
            return entry

        self.custom = tk.StringVar(self)
        self.entry = editor(self.custom)
        self.note_entry = editor(self.note)
        self.entry.bind("<KeyRelease>", self.clear_error)
        self.timer = self.poll_timer = self.focus_timer = None
        self.closing = self.pressed = False
        self.animate = not reduced_motion()
        self.bind("<Escape>", self.escape)
        self.bind("<FocusOut>", self.check_focus)
        self.bind("<Up>", lambda _: self.navigate(-1))
        self.bind("<Down>", lambda _: self.navigate(1))
        self.bind("<Return>", self.activate)
        self.canvas.bind("<Motion>", self.hover)
        self.canvas.bind("<Leave>", lambda _: self.select(None))
        self.canvas.bind("<Button-1>", self.click)
        self.canvas.bind("<Button-3>", lambda _: self.close())
        self.page("main")
        self.deiconify()
        self.update_idletasks()
        self.place_menu()
        if WINDOWS:
            win32.set_foreground_window(win32.window_handle(self))
        self.focus_force()
        self.poll()

    def cancel_timer(self, name):
        token = getattr(self, name, None)
        if token is not None:
            self.after_cancel(token)
            setattr(self, name, None)

    def destroy(self):
        self.closing = True
        for name in ("timer", "focus_timer", "poll_timer"):
            self.cancel_timer(name)
        # Tcl variable callbacks otherwise keep the closed menu and its images alive.
        for variable, token in self.traces:
            variable.trace_remove("write", token)
        self.traces.clear()
        self.photos.clear()
        self.atlas = None
        super().destroy()

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.cancel_timer("focus_timer")
        self.cancel_timer("poll_timer")
        for entry in self.fields:
            entry.configure(state="disabled")
        self.transition(False)

    def escape(self, _=None):
        if self.stage == "main":
            self.close()
        else:
            self.choose("back")
        return "break"

    def inside(self, widget):
        return widget is not None and widget.winfo_toplevel() == self

    def check_focus(self, event):
        def outside():
            self.focus_timer = None
            if not self.inside(self.focus_displayof()):
                self.close()
        if not self.closing and self.focus_timer is None:
            self.focus_timer = self.after_idle(outside)

    def poll(self):
        self.poll_timer = None
        if self.closing:
            return
        down = WINDOWS and win32_sprite.primary_button_down()
        clicked = down and not self.pressed
        self.pressed = down
        if clicked:
            point = win32.cursor_position()
            if point and not self.inside(self.winfo_containing(*point)):
                self.close()
                return
        if self.stage == "main":
            self.canvas.itemconfigure(self.title_item, text=self.status())
        self.poll_timer = self.after(80, self.poll)

    def place_menu(self):
        x, y = self.position
        dx = round((1-self.progress)*8*self.page_scale) * (-1 if self.on_right else 1)
        x = max(self.area[0], min(x+dx, self.area[2]-self.width))
        if WINDOWS:
            win32.move(self, x, y)
        else:
            self.geometry(f"+{x}+{y}")

    def fade(self, opacity):
        self.attributes("-alpha", opacity)

    def transition(self, opening):
        self.cancel_timer("timer")
        start = time.monotonic()
        initial = self.progress
        alpha = self.opacity
        target = float(opening)

        def frame():
            self.timer = None
            elapsed = time.monotonic() - start if self.animate else .16
            t = min(1., elapsed/.16)
            self.progress = initial + (target-initial)*ease(t)
            self.opacity = alpha + (target-alpha)*min(1., elapsed/.13)
            zoom = .98 + .02*self.progress
            self.canvas.scale("all", self.pivot, self.height/2, zoom/self.zoom, zoom/self.zoom)
            self.zoom = zoom
            self.place_menu()
            self.fade(self.opacity)
            if t < 1:
                self.timer = self.after(12, frame)
            elif not opening:
                self.destroy()

        frame()

    def page(self, stage, action=None):
        if self.closing:
            return
        self.cancel_timer("timer")
        self.stage, self.action = stage, action
        self.selection = self.card = self.counter = None
        self.buttons, self.fields = {}, {}
        self.focus_set()
        self.canvas.delete("all")
        self.canvas.configure(cursor="arrow")
        self.note.set("")
        self.entry.delete(0, "end")
        self.page_scale = self.scale
        if stage == "method":
            w, h = 322, 250 if action == "custom" else 230 if action in KISSES else 188
            if self.cc_send:
                h += 41
        else:
            w, h = 208, 304
        if stage == "main":
            w, h = 226, 140 + 43 * len(self.commands)
        pad = PAD
        self.width, self.height = (round((v+pad)*self.page_scale) for v in (w, h))
        x, y, self.on_right = menu_position(self.sprite, self.area, self.width, self.height, self.page_scale)
        self.position = x, y
        self.pivot = 0 if self.on_right else self.width
        self.zoom = 1.
        self.progress = self.opacity = 0.
        self.fade(0)
        self.geometry(f"{self.width}x{self.height}")
        if ui.Image and self.atlas is None:
            try:
                with ui.Image.open(ATLAS) as atlas:
                    self.atlas = atlas.convert("RGBA")
            except OSError:
                pass
        self.card = InteractionCard(self, w, h, draw_icon)
        if stage == "method":
            self.update_note()
        self.update_idletasks()
        if self.closing:
            return
        self.transition(True)
        if action == "custom":
            self.entry.focus_set()

    def clear_error(self, _=None):
        if self.stage == "method":
            self.canvas.itemconfigure(self.feedback, text=self.method_hint, fill="#83583E")

    def update_note(self, *_):
        if self.stage == "method" and self.counter is not None:
            length = len(self.note.get().strip())
            self.canvas.itemconfigure(self.counter, text=f"{length} / {NOTE_LIMIT}",
                                      fill=ui.QUIT if length > NOTE_LIMIT else ui.MUTED)
            self.clear_error()

    def local_point(self, event):
        return (self.pivot + (event.x-self.pivot)/self.zoom,
                self.height/2 + (event.y-self.height/2)/self.zoom)

    def hit(self, event):
        x, y = self.local_point(event)
        for key, ((left, top, right, bottom), _) in self.buttons.items():
            if left <= x < right and top <= y < bottom:
                return key

    def select(self, key):
        if self.closing or self.selection == key:
            return
        self.selection = key
        self.canvas.configure(cursor="hand2" if key else "arrow")
        for name, (_, highlight) in self.buttons.items():
            highlight(name == key)

    def hover(self, event):
        self.select(self.hit(event))

    def navigate(self, direction):
        if self.closing:
            return
        if self.stage == "method" and self.focus_get() in self.fields:
            self.focus_set()
            self.select("ask" if direction > 0 else "back")
            return
        keys = list(self.buttons)
        index = keys.index(self.selection) if self.selection else (-1 if direction > 0 else 0)
        self.select(keys[(index+direction)%len(keys)])

    def activate(self, event):
        if self.selection and event.widget not in (self.entry, self.note_entry):
            self.choose(self.selection)

    def click(self, event):
        if self.closing:
            return
        self.pressed = True
        if key := self.hit(event):
            self.choose(key)
        elif self.stage == "main":
            self.close()
        else:
            px, py = self.local_point(event)
            for entry, (x, y, right, bottom) in self.fields.items():
                if x <= px <= right and y <= py <= bottom:
                    entry.focus_set()
                    break

    def choose(self, key):
        if self.closing or key not in self.buttons:
            return
        if key == "interact":
            self.page("actions")
        elif key == "close":
            self.close()
        elif key == "back":
            self.page("main" if self.stage == "actions" else "actions")
        elif key in KISSES:
            self.card.choose_kiss(key)
        elif key in ACTIONS:
            self.last_action = key
            self.page("method", KISSES[0] if key == "kiss" else key)
        elif key in MODES or (self.cc_send and key in ("send_ask", "send_direct")):
            send_now = key.startswith("send_")
            try:
                fields = interaction_fields(self.action, key.removeprefix("send_"), self.entry.get(), self.note.get())
            except ValueError as exc:
                self.canvas.itemconfigure(self.feedback, text=str(exc), fill=ui.QUIT)
                field = self.note_entry if isinstance(exc, InvalidNote) else self.entry
                field.focus_force()
                return
            self.close()
            (self.cc_send if send_now else self.submit)(**fields)
        else:
            self.close()
            self.commands[key]()
