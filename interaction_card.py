"""Single-window interaction cards in shared design coordinates."""
from pathlib import Path
import tkinter as tk

import ui_theme as ui
from astrbot_plugin_claude_pet.interactions import INTERACTIONS, MODES

ACTIONS = ("pat", "pinch", "hug", "kiss", "custom")
KISSES = ("kiss_cheek", "kiss_forehead", "kiss_lips")
LABELS = {**INTERACTIONS, **MODES, "kiss": "亲亲", "back": "返回"}
ICONS = ("interact", *ACTIONS, "back", "ask", "direct", "arrow", "selected_arrow", "flower")
ATLAS = Path(__file__).with_name("art") / "ui" / "menu_r4.png"
HINT = "附言会和动作一起交给小克。"
PAD = 6  # Extra space above and to the right for the flower.


class InteractionCard:
    def __init__(self, menu, width, height, fallback_icon):
        self.menu, self.c, self.scale = menu, menu.canvas, menu.scale
        self.fallback_icon = fallback_icon
        self.width, self.height = width, height
        self.box((1, 1, width-1, height-1), 15, ui.PAPER, ui.WALNUT, 2)
        self.box((6.5, 6.5, width-6.5, height-6.5), 9.5, ui.PAPER, "#ECAA52")
        self.icon("flower", width-6, 6, 24)
        if menu.stage == "main":
            self.main()
        elif menu.stage == "actions":
            self.actions()
        else:
            self.method()

    def xy(self, x, y):
        return round(x*self.scale), round((y+PAD)*self.scale)

    def bounds(self, rect):
        return (*self.xy(*rect[:2]), *self.xy(*rect[2:]))

    def face(self, size, bold=False):
        return (ui.FACE, -max(1, round(size*self.scale)), "bold" if bold else "normal")

    def label(self, x, y, text, size=13, *, bold=False, color=ui.INK, anchor="w"):
        return self.c.create_text(*self.xy(x, y), text=text, anchor=anchor, fill=color,
                                  font=self.face(size, bold))

    def box(self, rect, radius, fill, edge="", weight=1):
        return ui.rounded(self.c, self.bounds(rect), radius*self.scale, fill, edge,
                          max(1, round(weight*self.scale)))

    def icon(self, key, x, y, size=22):
        px, py = self.xy(x, y)
        if key in ui.MENU_ICONS:
            return ui.icon(self.c, key, px, py, size*self.scale)
        if ui.Image is None or not self.menu.atlas:
            if key == "flower":
                ui.flower(self.c, px, py, size*self.scale*.43)
            elif key.endswith("arrow"):
                self.label(x, y, "›", 17, color=ui.COPPER, anchor="center")
            else:
                self.fallback_icon(self.c, key, px, py, "white" if key == "direct" else ui.COPPER,
                                   self.scale * size/18)
            return
        side = max(1, round(size*self.scale))
        cache = self.menu.photos
        if (key, side) not in cache:
            left = 96 * ICONS.index(key)
            tile = self.menu.atlas.crop((left, 0, left+96, 96))
            tile = tile.resize((side, side), ui.Image.Resampling.LANCZOS)
            cache[key, side] = ui.ImageTk.PhotoImage(tile, master=self.c)
        return self.c.create_image(px, py, image=cache[key, side])

    def divider(self, y, inset):
        cx = self.width/2
        for start, end in ((inset, cx-10), (cx+10, self.width-inset)):
            self.c.create_line(*self.xy(start, y), *self.xy(end, y), fill="#F4D29E",
                               width=max(1, self.scale))
        self.c.create_polygon(*self.xy(cx-3.6, y), *self.xy(cx, y-3.6),
                              *self.xy(cx+3.6, y), *self.xy(cx, y+3.6), fill=ui.GOLD)

    def button(self, key, rect, fill="", hover="#F9EEDF", *, radius=9):
        bounds = self.bounds(rect)
        if ui.Image:
            x, y, right, bottom = bounds
            w, h = right-x, bottom-y

            def background(color):
                cache = self.menu.photos
                token = w, h, radius, color
                if token not in cache:
                    tile = ui.Image.new("RGB", (w*3, h*3), ui.PAPER)
                    ui.ImageDraw.Draw(tile).rounded_rectangle(
                        (0, 0, w*3-1, h*3-1), round(3*radius*self.scale), fill=color or ui.PAPER)
                    cache[token] = ui.ImageTk.PhotoImage(tile.resize((w, h), ui.Image.Resampling.LANCZOS),
                                                         master=self.c)
                return cache[token]

            images = background(fill), background(hover)
            face = self.c.create_image((x+right)/2, (y+bottom)/2, image=images[0])

            def highlight(active):
                self.c.itemconfigure(face, image=images[active])
        else:
            face = self.box(rect, radius, fill)

            def highlight(active):
                self.c.itemconfigure(face, fill=hover if active else fill)

        self.menu.buttons[key] = bounds, highlight

    def back(self, x, y, width):
        self.button("back", (x-width/2, y-13, x+width/2, y+13))
        self.icon("back", x-17, y, 16)
        self.label(x-5, y, "返回", color="#875034")

    def main(self):
        labels = {"interact": "主动互动", "history": "最近消息", "settings": "显示设置",
                  "connection": "连接诊断", "monitor": "掉线监控", "preview_posture": "切换姿势",
                  "quit": "退出桌宠"}
        self.c.create_oval(*self.bounds((24, 28, 36, 40)), fill="#EFEBD7", outline="")
        self.c.create_oval(*self.bounds((27, 31, 33, 37)), fill="#739555", outline="")
        self.menu.title_item = self.label(43, 34, self.menu.status(), 12, color="#875034")
        self.divider(59, 21)
        for i, key in enumerate(("interact", *self.menu.commands)):
            quit_row = key == "quit"
            y = self.height-33 if quit_row else 91 + 43*i
            if quit_row:
                self.divider(y-27, 21)
            self.button(key, (16, y-20, 210, y+20), hover="#FFE3D4" if quit_row else "#F9EEDF")
            self.icon(key, 38, y, 21)
            self.label(61, y, labels[key], color="#B64020" if quit_row else ui.INK)
            if not quit_row:
                self.icon("arrow", 190, y, 16)
        self.button("close", (182, 20, 210, 48))
        self.icon("close", 196, 34, 15)

    def actions(self):
        self.icon("interact", 33, 28)
        self.label(51, 28, "主动互动", 15, bold=True)
        self.divider(48, 19)
        for i, key in enumerate(ACTIONS):
            y = 76 + 38*i
            chosen = key == self.menu.last_action
            self.button(key, (16, y-19, 192, y+19), "#FFE8CD" if chosen else "",
                        "#FFE8CD" if chosen else "#F9EEDF")
            if chosen:
                self.box((16, y-9.5, 19, y+9.5), 1.5, ui.ORANGE)
            self.icon(key, 39, y)
            self.label(61, y, LABELS[key], 14, bold=chosen, color="#954014" if chosen else ui.INK)
            self.icon("selected_arrow" if chosen else "arrow", 172, y, 17)
        self.divider(255, 19)
        self.back(104, 277, 176)

    def field(self, entry, y, placeholder):
        m = self.menu
        rect = (19, y, 303, y+34)
        m.fields[entry] = self.bounds(rect)
        edge = self.box(rect, 8, "#FFFEFD", "#DDBC92")
        entry.configure(font=self.face(13), bg="#FFFEFD")
        self.c.create_window(*self.xy(161, y+17), width=round(260*self.scale),
                             height=round(24*self.scale), window=entry)
        hint = entry.placeholder
        hint.configure(text=placeholder, font=self.face(13))

        def focus(active):
            if m.card is not self or m.closing:
                return
            self.c.itemconfigure(edge, outline=ui.ORANGE if active else "#DDBC92")
            if active or entry.get():
                hint.place_forget()
            else:
                hint.place(x=0, rely=.5, anchor="w")
        entry.bind("<FocusIn>", lambda _: focus(True))
        entry.bind("<FocusOut>", lambda _: focus(False))
        if not entry.get():
            hint.place(x=0, rely=.5, anchor="w")

    def method(self):
        m = self.menu
        self.icon("kiss" if m.action in KISSES else m.action, 30, 27)
        self.title = self.label(48, 27, LABELS[m.action], 15, bold=True)
        self.back(265, 27, 74)
        self.divider(46, 19)
        if m.action in KISSES:
            self.box((19, 56, 303, 90), 11, "#F8EFE2")
            self.options = {}
            for i, key in enumerate(KISSES):
                x = 23 + 93*i
                rect = (x, 60, x+90, 86)
                face = self.box(rect, 8, "")
                text = self.label(x+45, 73, LABELS[key], anchor="center")
                self.options[key] = face, text
                m.buttons[key] = self.bounds(rect), lambda active, k=key: self.kiss_style(k, active)
                self.kiss_style(key, False)
        if m.action == "custom":
            self.label(19, 65, "互动动作", 12, bold=True)
            self.field(m.entry, 78, "填写一个动作")
        y = self.height-123-(41 if m.cc_send else 0)
        self.label(19, y, "附言", 12, bold=True)
        self.label(49, y, "（选填）", 11, color="#986548")
        m.counter = self.label(303, y, "", 11, color=ui.MUTED, anchor="e")
        self.field(m.note_entry, y+13, "想对小克说点什么？")
        m.feedback = self.label(19, y+59, m.method_hint, 11, color="#83583E")
        labels = {"ask": "复制问句", "direct": "复制动作"} if m.cc_copy else LABELS
        if m.cc_send:
            for key, x in (("ask", 19), ("direct", 165)):
                self.button(key, (x, self.height-49, x+138, self.height-16), "#F8E6CE", "#F3DDC2")
                self.label(x+69, self.height-32.5, labels[key], 13, anchor="center", color="#7B3816")
            labels = {"ask": "发送问句", "direct": "直接发送"}
        for key, x, fill, hover, ink in (
            ("ask", 19, "#F8E6CE", "#F3DDC2", "#7B3816"),
            ("direct", 165, "#CF561E", "#BF5018", "#FFFEF8"),
        ):
            top = self.height-49-(41 if m.cc_send else 0)
            self.button(("send_" if m.cc_send else "")+key, (x, top, x+138, top+33), fill, hover)
            cx = x+69-len(labels[key])*6.5
            self.icon(key, cx-2.5, top+16.5, 17)
            self.label(cx+11, top+16.5, labels[key], 13, bold=True, color=ink)

    def kiss_style(self, key, hover):
        face, text = self.options[key]
        chosen = self.menu.action == key
        self.c.itemconfigure(face, fill=ui.PAPER if chosen else "#F9EEDF" if hover else "")
        self.c.itemconfigure(text, fill="#B94F22" if chosen else ui.INK, font=self.face(13, chosen))

    def choose_kiss(self, key):
        self.menu.action = key
        self.c.itemconfigure(self.title, text=LABELS[key])
        for name in KISSES:
            self.kiss_style(name, False)
