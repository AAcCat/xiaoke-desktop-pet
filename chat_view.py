"""Queued text and image bubbles with automatic reading and wheel browsing."""
from collections import deque
from math import ceil
import time
import tkinter as tk
from tkinter import font

import ui_theme as ui
from arc_menu import reduced_motion
from sprite_layout import SpriteLayout

DISPLAY_FIELDS = {
    "bubble_percent": ("气泡缩放（%）", 80, 120),
    "font_percent": ("正文字号（%）", 80, 160),
    "reveal_chars_per_second": ("小克打字速度（字／秒）", 4, 100),
    "min_display_seconds": ("气泡基础停留（秒）", 0.5, 60),
    "reading_chars_per_second": ("阅读速度（字／秒）", 4, 100),
    "bot_seconds": ("小克气泡最长停留（秒）", 0, 180),
    "user_seconds": ("用户气泡最长停留（秒）", 0, 180),
    "speaking_tail_seconds": ("回复结束后表情停留时间（秒）", 0, 12),
    "posture_minutes": ("空闲多久切换坐站姿（分钟）", 0.1, 1440),
    "thinking_seconds": ("思考超时（秒）", 1, 3600),
}
DISPLAY_HELP = {
    "bubble_percent": "在屏幕自动适配的基础上，同时调整双方气泡和正文大小。",
    "font_percent": "只调整双方气泡的正文和行距。气泡会按内容重新排版。",
    "reveal_chars_per_second": "只影响小克逐字显示的速度，你的消息一次显示。",
    "min_display_seconds": "消息显示完整或滚到底后，先预留这段时间。",
    "reading_chars_per_second": "字数除以阅读速度，得到额外停留时间。数值越大，停留越短。",
    "bot_seconds": "限制小克气泡的停留时间。设为 0 时保留最后一条。",
    "user_seconds": "限制你的气泡的停留时间。设为 0 时保留最后一条。",
    "speaking_tail_seconds": "小克打完最后一条回复后，闭口保持当前表情的时间。",
    "posture_minutes": "开启自动切换后，连续空闲达到此时长就切换一次。",
    "thinking_seconds": "等不到回复时，最多保持思考多久。不会取消模型请求。",
}

POP_DURATION = 0.32
USER_ENTER_DURATION = 0.22
USER_ENTER_OFFSET = 10
FADE_DURATION = 0.16
# Time, horizontal scale, vertical scale. The height leads the width.
POP_KEYFRAMES = (
    (0.00, 0.17, 0.34),
    (0.25, 0.34, 0.86),
    (0.57, 1.09, 1.12),
    (0.78, 0.97, 0.94),
    (1.00, 1.00, 1.00),
)


def pop_scale(progress):
    for (start, sx, sy), (end, ex, ey) in zip(POP_KEYFRAMES, POP_KEYFRAMES[1:]):
        if progress <= end:
            t = max(0, (progress - start) / (end - start))
            ease = t * t * (3 - 2 * t)
            return sx + (ex - sx) * ease, sy + (ey - sy) * ease
    return 1, 1


class MessageText(tk.Frame):
    def __init__(self, parent, loader, *, fill, ink, compact):
        super().__init__(parent, bg=fill)
        self.loader = loader
        self.compact = compact
        self.pending = {}
        self.photos = []
        self.embedded = {}
        self.image_serial = 0
        self.timer = None
        self.placeholder = tk.PhotoImage(master=self, width=168, height=58)
        self.placeholder.put("#c7b3a8", to=(0, 0, 168, 58))
        self.placeholder.put("#e7d5c9", to=(1, 1, 167, 57))
        self.placeholder.put("#bd9d97", to=(12, 14, 44, 44))
        self.placeholder.put("#e7d5c9", to=(16, 18, 40, 40))
        self.placeholder.put("#bd9d97", to=(57, 21, 149, 26))
        self.placeholder.put("#bd9d97", to=(57, 33, 119, 38))
        self.text = tk.Text(self, wrap="word", bg=fill, fg=ink, borderwidth=0,
                            highlightthickness=0, padx=5, pady=3,
                            font=("Microsoft YaHei UI", 11), state="disabled", cursor="arrow")
        self.text.pack(side="left", fill="both", expand=True)

    def destroy(self):
        if self.timer:
            self.after_cancel(self.timer)
        super().destroy()

    def write(self, messages):
        for tag in self.pending:
            self.text.tag_delete(tag)
        self.pending.clear()
        self.photos.clear()
        self.embedded.clear()
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        for message in messages:
            for part in message.parts:
                if isinstance(part, str):
                    self.text.insert("end", part)
                else:
                    self.write_image(part)
        self.text.configure(state="disabled")
        self.text.yview_moveto(0)
        if self.pending and self.timer is None:
            self.timer = self.after(50, self.poll_images)

    def append_parts(self, parts):
        self.text.configure(state="normal")
        for part in parts:
            if isinstance(part, str):
                self.text.insert("end", part)
            else:
                self.write_image(part)
        self.text.configure(state="disabled")
        if self.pending and self.timer is None:
            self.timer = self.after(50, self.poll_images)

    def write_image(self, ref):
        if self.text.index("end-1c").split(".")[1] != "0":
            self.text.insert("end", "\n")
        self.image_serial += 1
        tag = f"pending_image_{self.image_serial}"
        start = self.text.index("end-1c")
        self.embed(tag, "end", self.placeholder)
        self.text.insert("end", "\n图片加载中…")
        self.text.tag_add(tag, start, "end-1c")
        # Separate multiple images or an image and the next text segment.
        self.text.insert("end", "\n")
        self.pending[tag] = self.loader.load(ref)

    def embed(self, tag, index, photo):
        name = self.text.image_create(index, image=photo)
        if self.compact:
            self.embedded[tag] = name, photo, 1, photo

    def fit_images(self, width, height):
        for tag, (name, photo, old, _) in self.embedded.items():
            factor = max(ceil(photo.width()/max(1, width)), ceil(photo.height()/max(1, height)))
            if factor != old:
                scaled = photo.subsample(factor) if factor > 1 else photo
                self.text.image_configure(name, image=scaled)
                self.embedded[tag] = name, photo, factor, scaled

    def poll_images(self):
        self.timer = None
        for tag, job in list(self.pending.items()):
            if not job.done():
                continue
            del self.pending[tag]
            bounds = self.text.tag_ranges(tag)
            if len(bounds) != 2:
                continue
            start, end = bounds
            try:
                result = job.result()
                data = result.bubble if self.compact else result.history
                image = tk.PhotoImage(master=self, data=data, format=result.native_format or "png") if data else None
                if image and (result.native_format or not self.compact):
                    width, height = (250, 126) if self.compact else (getattr(self, "image_width", 282), 240)
                    divisor = max(ceil(image.width()/width), ceil(image.height()/height))
                    if divisor > 1:
                        image = image.subsample(divisor, divisor)
                note = result.note
            except (tk.TclError, OSError, ValueError):
                image, note = None, "无法显示图片"
            self.text.configure(state="normal")
            self.text.delete(start, end)
            self.embedded.pop(tag, None)
            if image:
                self.photos.append(image)
                self.embed(tag, start, image)
            else:
                self.text.insert(start, f"[图片：{note}]")
            self.text.tag_delete(tag)
            self.text.configure(state="disabled")
            self.event_generate("<<MediaLoaded>>")
        if self.pending:
            self.timer = self.after(50, self.poll_images)


class ChatBubble:
    def __init__(self, layer, role, options, loader):
        self.layer, self.role = layer, role
        self.canvas = canvas = layer.canvas
        self.options = options
        self.reveal_finished_at = float("-inf")
        self.paused_at = None
        self.scroll_delay = max(0, float(options.get("auto_scroll_delay", 3)))
        self.scroll_speed = max(4, float(options.get("auto_scroll_pixels_per_second", 24)))
        self.pending = deque(maxlen=100)
        self.active = False
        self.popping = False
        self.user_enter_at = None
        self.fade_started_at = None
        self.hover = False
        self.bottom_at = None
        self.scroll_position = 0
        self.scroll_pixels = 1
        self.revealing = False
        self.response_expression = "neutral"
        self.response_speaks = True
        fill, ink, outline = ((ui.PAPER, ui.WALNUT, ui.WALNUT) if role == "bot"
                              else (ui.USER, ui.CREAM, ui.COPPER))
        self.view = MessageText(canvas, loader, fill=fill, ink=ink, compact=True)
        self.shape = canvas.create_polygon(
            0, 0, 0, 0, fill=fill, outline=outline, width=2, smooth=True, state="hidden"
        )
        self.window = canvas.create_window(0, 0, window=self.view, anchor="nw", state="hidden")
        self.dirty = True
        self.geometry = None
        self.sprite_layout = None
        self.window_width = None
        self.drawn_bounds = None
        self.text_bounds = None
        self.view.bind("<<MediaLoaded>>", self.invalidate)
        self.view.text.configure(takefocus=False)
        self.text_font = font.Font(root=self.view, font=self.view.text["font"])
        if role == "user":
            self.view.text.bind("<Map>", self.finish_user_layout)
        else:
            widget = self.view.text
            widget.configure(font=self.text_font, padx=0, pady=0)
            widget.pack_forget()
            widget.place(x=0, y=0, relwidth=1, relheight=1)
            self.probe = tk.Text(self.view, font=self.text_font, wrap=widget["wrap"],
                                 borderwidth=0, highlightthickness=0, padx=0, pady=0,
                                 takefocus=False)
            self.probe.tag_configure("speech", justify="center")
            self.reserve = self.shift_px = 0
            self.view.text.tag_configure("speech", justify="center")
        self.view.text.bind("<Button-1>", lambda _: "break")
        self.view.text.bind("<MouseWheel>", self.wheel)
        self.view.text.bind("<Button-4>", self.wheel)
        self.view.text.bind("<Button-5>", self.wheel)

    def invalidate(self, _=None):
        if self.role == "bot":
            self.view.text.tag_add("speech", "1.0", "end")
        self.dirty = True
        self.bottom_at = None
        if self.role == "user":
            self.manual_until = max(self.manual_until, time.monotonic() + 0.5)

    def wheel(self, event):
        if self.active and self.fade_started_at is None:
            steps = (-1 if event.num == 4 else 1) if event.num in (4, 5) else (
                -max(1, abs(event.delta) // 120) if event.delta > 0 else max(1, abs(event.delta) // 120)
            )
            if self.role == "bot":
                self.shift(0)
                self.reserve = None
            self.view.text.yview_scroll(3 * steps, "units")
            self.scroll_position = self.view.text.yview()[0] * self.scroll_pixels
            self.manual_until = time.monotonic() + 4
            self.bottom_at = None
        return "break"

    def enqueue(self, message):
        if message.qq_icon:
            # The entrance already shows this icon. Keep it in QQ and history only.
            return
        for part in message.parts:
            if not isinstance(part, str):
                self.view.loader.load(part)
        self.pending.append(message)

    def pause(self, now):
        if self.paused_at is None:
            self.paused_at = now

    def resume(self, now):
        if self.paused_at is None:
            return
        delay = now - self.paused_at
        self.paused_at = None
        for key in ("last_tick", "manual_until", "bottom_at", "fade_started_at",
                    "pop_started_at", "user_enter_at", "previous_reveal_at", "reveal_finished_at"):
            value = getattr(self, key, None)
            if value is not None:
                setattr(self, key, value + delay)

    def speaking(self, now):
        if self.paused_at is not None:
            now = self.paused_at
        return (any(message.speaks for message in self.pending)
                or (self.response_speaks and (self.revealing
                    or now - self.reveal_finished_at < self.options["speaking_tail_seconds"])))

    @property
    def revealing_text(self):
        return (self.response_speaks and not self.popping and self.revealing and
                bool(self.parts) and isinstance(self.parts[0], str) and bool(self.parts[0].strip()))

    @property
    def animating(self):
        return (self.popping or self.user_enter_at is not None or self.fade_started_at is not None
                or (self.revealing and bool(self.reserve)))

    def show(self, message, now):
        self.active = True
        self.popping = self.role == "bot"
        self.pop_started_at = None
        self.last_tick = now
        self.manual_until = now if self.popping else now + self.scroll_delay
        if self.popping:
            self.shift(0)
        self.bottom_at = None
        self.scroll_position = 0
        self.hover = False
        self.parts = deque(message.parts if self.role == "bot" else ())
        self.part_offset = 0
        self.reveal_budget = 0
        self.revealing = bool(self.parts)
        self.response_expression = message.expression
        self.response_speaks = message.speaks
        self.reveal_finished_at = float("-inf") if self.popping else now
        self.char_count = len(message.text)
        self.message = message
        self.scale = None
        self.font_scale = None
        # Clear the old content before showing the next bubble.
        self.canvas.itemconfigure(self.window, state="hidden")
        self.view.write([message] if self.role == "user" else [])
        self.dirty = True

    def reveal(self, now):
        if now <= self.previous_reveal_at:
            return
        self.reveal_budget += min(0.15, now - self.previous_reveal_at) * self.options["reveal_chars_per_second"]
        self.previous_reveal_at = now
        budget = int(self.reveal_budget)
        output = []
        while budget > 0 and self.parts:
            part = self.parts[0]
            if isinstance(part, str):
                chunk = part[self.part_offset:self.part_offset + budget]
                if chunk:
                    output.append(chunk)
                count = len(chunk)
                self.part_offset += count
                if self.part_offset == len(part):
                    self.parts.popleft()
                    self.part_offset = 0
            else:
                output.append(self.parts.popleft())
                count = 1
            self.reveal_budget -= count
            budget -= count
        self.revealing = bool(self.parts)
        if not self.revealing:
            self.reveal_finished_at = now
        if output:
            start = self.view.text.index("end-1c")
            self.view.append_parts(output)
            self.view.text.tag_add("speech", start, "end")
            self.dirty = True

    @staticmethod
    def pixels(widget, start="1.0"):
        return int(widget.tk.call(widget._w, "count", "-update", "-ypixels", start, "end"))

    def shift(self, pixels):
        # Clip at the frame edge. Leave the Text buffer and scroll range intact.
        if self.shift_px != pixels:
            self.shift_px = pixels
            self.view.text.place_configure(y=-pixels)

    def predict(self):
        if not self.parts or not isinstance(self.parts[0], str):
            return 0
        widget = self.view.text
        height = self.text_bounds[2]
        if self.scroll_pixels < height or height <= self.line or reduced_motion():
            return 0
        char = self.parts[0][self.part_offset:self.part_offset + 1]
        # Images occupy separate paragraphs. Only the last paragraph can rewrap.
        start = widget.index("end-1c linestart")
        probe = self.probe
        probe.delete("1.0", "end")
        probe.insert("1.0", widget.get(start, "end-1c") + char)
        probe.tag_add("speech", "1.0", "end")
        growth = self.pixels(probe) - self.pixels(widget, start)
        return max(0, min(growth, height - self.line))

    def advance(self, now):
        elapsed = min(0.15, now - self.last_tick)
        self.last_tick = now
        if self.role == "bot":
            if now < self.manual_until:
                return False
            if self.reserve is None:
                self.view.text.yview_moveto(1)
                self.reserve = self.predict()
            t = min(1, self.reveal_budget)
            self.shift(round(self.reserve * t*t*(3 - 2*t)))
        first, last = self.view.text.yview()
        overflowing = first > 0.001 or last < 0.999
        if self.role == "user" and last < 0.999 and now >= self.manual_until:
            self.scroll_position = max(self.scroll_position, first * self.scroll_pixels)
            self.scroll_position += elapsed * self.scroll_speed
            self.view.text.yview_moveto(min(1, self.scroll_position / self.scroll_pixels))
            return False
        if self.revealing or self.view.pending or (overflowing and last < 0.999):
            return False
        if self.bottom_at is None:
            self.bottom_at = now
        widget = self.view.winfo_containing(*self.view.winfo_pointerxy())
        self.hover = widget in (self.view, self.view.text)
        if self.hover:
            return False
        seconds = self.options[self.role + "_seconds"]
        hold = self.options["min_display_seconds"] + self.char_count / self.options["reading_chars_per_second"]
        if overflowing:
            hold = max(float(self.options.get("tail_seconds", 3)), hold)
        if seconds:
            hold = min(seconds, hold)
        return bool((self.pending or seconds) and now >= max(self.manual_until if overflowing else 0,
                                                                   self.bottom_at + hold))

    def render(self, width, height, now, *, defer_new=False):
        if self.paused_at is not None:
            return
        if self.fade_started_at is not None:
            remaining = 1 - (now - self.fade_started_at) / FADE_DURATION
            if remaining > 0:
                self.layer.fade(remaining)
                return
            self.fade_started_at = None
            self.active = False
            if not self.pending or defer_new:
                self.layer.withdraw()
                return
        if self.active:
            if self.layer.preparing:
                self.finish_user_layout()
                return
            if self.popping:
                if self.geometry != (width, height):
                    self.layout(width, height)
                self.animate(width, now)
                return
            if self.revealing:
                self.reveal(now)
            if self.dirty or self.geometry != (width, height):
                self.layout(width, height)
                self.draw_resting()
            if self.user_enter_at is not None:
                progress = min(1, max(0, (now - self.user_enter_at) / USER_ENTER_DURATION))
                remaining = (1 - progress) ** 2
                self.layer.fade(1 - remaining, offset_y=round(USER_ENTER_OFFSET * self.scale * remaining))
                if progress < 1:
                    return
                self.user_enter_at = None
            if not self.advance(now):
                return
            self.fade_started_at = now
            return
        if self.pending and not defer_new:
            self.show(self.pending.popleft(), now)
            self.layout(width, height, initial=True)
            if self.popping:
                self.draw_pop(width, 0)
                self.show_layer()
            else:
                # A queued bubble may reuse an already mapped text widget.
                self.finish_user_layout()

    def finish_user_layout(self, _=None):
        widget = self.view.text
        if not self.layer.preparing or not widget.winfo_ismapped() or widget.winfo_width() != self.window_width:
            return
        self.layout(*self.geometry)
        self.draw_resting()
        widget.yview_moveto(0)
        widget.update_idletasks()
        # Animate the two windows together only after the full text has wrapped.
        self.user_enter_at = self.last_tick
        self.show_layer()

    def show_layer(self):
        if not ui.Image and self.role == "user":
            self.canvas.itemconfigure(self.shape, state="normal")
        if self.user_enter_at is None:
            self.layer.show()
        else:
            self.layer.show(opacity=0, offset_y=round(USER_ENTER_OFFSET*self.scale))

    def set_sprite_layout(self, layout):
        self.sprite_layout = layout
        if self.active and self.geometry and not self.layer.preparing:
            self.geometry = self.drawn_bounds = None
            self.layout(layout.width, layout.height)
            if not self.popping:
                self.draw_resting()
        else:
            if not self.active:
                self.geometry = None
            self.drawn_bounds = None

    def layout(self, width, height, *, initial=False):
        bot = self.role == "bot"
        sprite = self.sprite_layout or SpriteLayout(width, height)
        boundary = sprite.bubble_boundary(bot)
        # BubbleLayer converts logical pixels to device pixels once.
        s = sprite.ui_scale * (self.options.get("bubble_percent", 100) / 100)
        font_scale = s * (self.options.get("font_percent", 100) / 100)
        if self.scale != s or self.font_scale != font_scale:
            self.scale = s
            self.font_scale = font_scale
            self.text_font.configure(size=-max(1, round(13*font_scale)))
            self.view.text.configure(font=self.text_font)
            self.line = max(round(17*font_scale), self.text_font.metrics("linespace"))
            if bot:
                gap = self.line - self.text_font.metrics("linespace")
                for widget in (self.view.text, self.probe):
                    widget.configure(spacing1=gap, spacing2=gap)
            text = self.message.text
            self.text_width = max((self.text_font.measure(line[:200]) +
                                   (round(len(line[:200])*font_scale) if bot else 0)
                                   for line in text.splitlines()), default=0)
            if len(text) > 150:
                self.text_width = max(self.text_width, round(360*s))
            if any(not isinstance(part, str) for part in self.message.parts):
                self.text_width = max(self.text_width, 250)
        base = round(height * .55 - 136 if bot else height * .55 + 120)
        cap = max(34, base - 14 if bot else height - base - 12)
        self.dx, self.dy = (round(21*s), round(13*s)) if bot else (round(11*s), round(8*s))
        if bot:
            room = max(self.line, height - 2*self.dy - ceil(35*s))
            cap = max(round(47*s), min(room, max(5*self.line, cap - 2*self.dy)) + 2*self.dy)
        else:
            cap = max(round(cap*s), self.line + 2*self.dy + 6)
        if self.geometry != (width, height):
            if bot:
                top, bottom = boundary - ceil(cap*1.12 + 12*s), boundary + ceil(23*s)
            else:
                top, bottom = boundary - ceil(12*s), boundary + cap + ceil(12*s)
            self.layer.set_viewport(width, height, top, bottom)
        text_width = max(self.text_width, *(photo.width() for photo in self.view.photos),
                         0 if bot else 80)
        if self.view.pending:
            text_width = max(text_width, 145)
        if bot:
            self.margin = margin = min(ceil(12*s), width//8)
            self.dx = min(self.dx, width//6)
            bubble_width = min(width - 2*margin, max(ceil(80*s), text_width + 2*self.dx))
            x0 = (width - bubble_width) // 2
            self.tail_x = x0 + min(bubble_width/2, max(32*s, .35*bubble_width))
        else:
            margin = min(round(18*s), width//8)
            bubble_width = min(width - 2*margin, text_width + 2*margin)
            self.dx = min(self.dx, bubble_width//5)
            right_aligned = width - margin - bubble_width
            x0 = max(margin, right_aligned - max(0, round(123 * (1 - sprite.ratio))))
        x1 = x0+bubble_width
        content_width = bubble_width - 2*self.dx
        self.view.fit_images(content_width - (0 if bot else 10), cap - 2*self.dy - self.line)
        if initial and not bot:
            # Tk wraps using the previous window width until the widget is mapped.
            # Measure at the real width while the entire layer is transparent.
            self.layer.map_hidden()
            self.canvas.coords(self.window, x0 + self.dx, boundary + self.dy)
            self.canvas.itemconfigure(self.window, state="normal", width=content_width, height=cap - 2*self.dy)
            self.window_width = content_width
            self.text_bounds = None
            self.geometry = (width, height)
            return
        if content_width != self.window_width:
            self.canvas.itemconfigure(self.window, width=content_width)
            if bot:
                self.probe.place(x=-content_width-1, width=content_width, height=1)
            if not self.popping:
                self.view.update_idletasks()
            self.window_width = content_width
        if self.popping:
            pixels = self.line
        else:
            widget = self.view.text
            # Measure wrapped content without resizing the visible text area.
            pixels = self.pixels(widget)
        self.scroll_pixels = max(pixels, 1)
        natural = pixels + 2*self.dy + (0 if bot else 6)
        actual = min(cap, max(round(47*s) if bot else 34, natural))
        if bot:
            self.reserve = None
            self.shift(0)
            if not self.popping:
                # Count complete display lines, including empty rows and images.
                for back in range(4, -1, -1):
                    start = widget.index(f"end-1c display linestart -{back} display lines display linestart")
                    visible = self.pixels(widget, start)
                    if visible + 2*self.dy <= cap or not back:
                        actual = max(round(47*s), visible + 2*self.dy)
                        break
            self.dy += max(0, actual-natural)//2
        self.bounds = x0, x1, boundary, actual
        self.dirty = False
        self.geometry = (width, height)

    def animate(self, width, now):
        # Leave the first frame on screen before starting the clock so font and
        # character artwork loading cannot consume the start of the animation.
        if self.pop_started_at is None:
            self.pop_started_at = now
        progress = (now - self.pop_started_at) / POP_DURATION
        if progress >= 1:
            self.popping = False
            self.previous_reveal_at = now
            self.draw_resting()
            self.canvas.itemconfigure(self.window, state="normal")
            return

        self.draw_pop(width, progress)

    def draw_pop(self, width, progress):
        x0, x1, boundary, actual = self.bounds
        bot = self.role == "bot"
        sx, sy = pop_scale(progress)
        anchor = self.tail_x if bot else x1 - min(33, (x1 - x0) / 3)
        # Cap the overshoot on narrow screens without shifting the anchor.
        margin = self.margin if bot else 3
        sx = min(sx, (anchor - margin) / (anchor - x0), (width - margin - anchor) / (x1 - anchor))
        left = round(anchor + (x0 - anchor) * sx)
        right = round(anchor + (x1 - anchor) * sx)
        expanded = round(actual * sy)
        top, bottom = (boundary - expanded, boundary) if bot else (boundary, boundary + expanded)
        self.draw_shape((left, top, right, bottom))

    def draw_resting(self):
        x0, x1, boundary, actual = self.bounds
        y0 = boundary - actual if self.role == "bot" else boundary
        self.draw_shape((x0, y0, x1, y0 + actual))
        content = (x0 + self.dx, y0 + self.dy, actual - 2*self.dy)
        if content == self.text_bounds:
            return
        x, y, height = content
        if self.text_bounds is None or content[:2] != self.text_bounds[:2]:
            self.canvas.coords(self.window, x, y)
        if self.text_bounds is None or height != self.text_bounds[2]:
            self.canvas.itemconfigure(self.window, height=height)
        self.text_bounds = content
        if self.role == "bot" and not self.popping:
            if self.last_tick >= self.manual_until:
                self.view.text.yview_moveto(1)
            self.view.update_idletasks()

    def draw_shape(self, bounds):
        if bounds == self.drawn_bounds:
            return
        self.drawn_bounds = bounds
        x0, y0, x1, y1 = bounds
        bot = self.role == "bot"
        pad = ceil(12*self.scale)
        if bot:
            self.layer.set_content_bounds((x0-pad, y0-pad, x1+pad, y1+ceil(23*self.scale)))
        else:
            self.layer.set_content_bounds((x0-pad, y0-pad, x1+pad, y1+pad))
        tail = self.tail_x - x0 if bot else None
        if ui.Image:
            image = ui.bubble_image(x1-x0, y1-y0, tail, self.scale)
            self.layer.paint(image, x0-pad, y0-pad)
            return
        if bot:
            self.canvas.delete("speech")
            for path, fill, edge, weight in ui.speech_shapes(x1-x0, y1-y0, tail, self.scale):
                points = [(x+x0, y+y0) for x, y in path]
                self.canvas.create_polygon(points, fill=fill or "", outline=edge or "",
                                           width=weight, joinstyle="round", tags="speech")
            return
        width, height = x1 - x0, y1 - y0
        r = min(12, width / 6, height / 3)
        points = [
            x0, y0+r, x0, y0, x0+r, y0, x1-r, y0, x1, y0, x1, y0+r,
            x1, y1-r, x1, y1, x1-r, y1,
        ]
        points.extend([x0+r, y1, x0, y1, x0, y1-r])
        self.canvas.coords(self.shape, *points)
