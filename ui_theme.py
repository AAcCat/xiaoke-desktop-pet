"""Parchment palette and drawing primitives shared by the desktop surfaces."""
from math import ceil, cos, sin, radians
from functools import lru_cache
from pathlib import Path
import tkinter as tk
import sys

from media import Image

if Image:
    from PIL import ImageDraw, ImageFilter, ImageTk

PAPER = "#FFF9F0"
SUB = "#F7EAD6"
CARD = "#FCF1E0"
TAB = "#F8EDDC"
FIELD = "#FFFEFD"
WALNUT = "#823C18"
GOLD = "#ECA952"
ORANGE = "#E87634"
HOVER = "#FFEACC"
INK = "#462414"
MUTED = "#94603E"
USER = "#3E2418"
COPPER = "#A85422"
USER_GOLD = "#E0984A"
CREAM = "#FFF6E8"
QUIT = "#C44434"
KEY = "#010302"
FACE = "Microsoft YaHei UI"

MENU_ICONS = ("history settings connection monitor quit chat folder plus edit trash bell user "
              "eye clock reset check copy portrait search link close play").split()


@lru_cache(maxsize=96)
def icon_tile(key, size):
    if not Image:
        return None
    if key in MENU_ICONS:
        path, index = "menu_r5.png", MENU_ICONS.index(key)
    else:
        path, index = "menu_r4.png", {"back": 6, "flower": 11, "interact": 0, "heart": 8}[key]
    try:
        with Image.open(Path(__file__).with_name("art") / "ui" / path) as atlas:
            tile = atlas.crop((96*index, 0, 96*(index+1), 96))
            if key == "heart":
                tint = Image.new("RGBA", tile.size, COPPER)
                tint.putalpha(tile.getchannel("A"))
                tile = tint
            return tile.resize((size, size), Image.Resampling.LANCZOS)
    except OSError:
        return None


def icon(canvas, key, x, y, size):
    tile = icon_tile(key, max(1, round(size))) if Image else None
    if tile is None:
        flower(canvas, x, y, size*.39)
        return canvas.find_all()[-1]
    if not hasattr(canvas, "tiles"):
        canvas.tiles = {}
    if (key, size) not in canvas.tiles:
        canvas.tiles[key, size] = ImageTk.PhotoImage(tile, master=canvas)
    return canvas.create_image(x, y, image=canvas.tiles[key, size])


# Angles, length and width multipliers from Gemini's preview_ui_and_blush_v2.
PETALS = (
    (-82, 1, 1), (-50, .92, 1.06), (-18, .88, .90), (8, .96, .98),
    (38, .86, .84), (66, .93, .94), (97, 1, 1.02), (130, .95, .92),
    (154, .96, .92), (183, .98, .90), (214, .94, 1.04), (242, .98, 1.02),
)


def petals(cx, cy, radius):
    for angle, length, width in PETALS:
        u, v = cos(radians(angle)), sin(radians(angle))
        yield [(cx + radius * (x * length * u - y * width * v),
                cy + radius * (x * length * v + y * width * u))
               for x, y in ((.10, -.058), (.86, -.132), (.96, -.10), (1, 0),
                            (.96, .10), (.86, .132), (.10, .058))]


def flower(canvas, x, y, radius, color=ORANGE, *, tags=()):
    if Image:
        size = int(2*radius+2)
        center = size*2
        image = Image.new("RGBA", (size*4, size*4))
        d = ImageDraw.Draw(image)
        for polygon in petals(center, center, 4*radius):
            d.polygon(polygon, fill=color)
        d.ellipse((center-radius, center-radius, center+radius, center+radius), fill=color)
        if not hasattr(canvas, "flowers"):
            canvas.flowers = {}
        key = radius, color
        if key not in canvas.flowers:
            canvas.flowers[key] = ImageTk.PhotoImage(image.resize((size, size), Image.Resampling.LANCZOS),
                                                     master=canvas)
        canvas.create_image(x, y, image=canvas.flowers[key], tags=tags)
        return
    for polygon in petals(x, y, radius):
        canvas.create_polygon(*polygon, fill=color, tags=tags)
    r = radius * .24
    canvas.create_oval(x-r, y-r, x+r, y+r, fill=color, outline="", tags=tags)


def rounded(canvas, box, radius, fill, outline="", width=1):
    x, y, right, bottom = box
    r = min(radius, (right-x)/2, (bottom-y)/2)
    points = []
    for cx, cy, start in ((right-r, y+r, 270), (right-r, bottom-r, 0),
                          (x+r, bottom-r, 90), (x+r, y+r, 180)):
        for angle in range(start, start+91, 9):
            points.extend((cx+r*cos(radians(angle)), cy+r*sin(radians(angle))))
    return canvas.create_polygon(points, fill=fill, outline=outline, width=width, joinstyle="round")


def interaction_notice(canvas, x, y, label, max_width, *, failure=False, scale=1):
    """Use the panel borders and flower on a compact, content-sized notice."""
    canvas.delete("hint")
    def p(n):
        return round(n*scale)

    text = canvas.create_text(x+p(12), y, text=label, width=max_width-p(56), justify="center",
                              fill=COPPER if failure else INK, font=(FACE, -p(13), "bold"), tags="hint")
    left, top, right, bottom = canvas.bbox(text)
    box = left-p(38), top-p(11), right+p(14), bottom+p(11)
    outer = rounded(canvas, box, p(15), PAPER, WALNUT, p(2))
    padding = p(5)
    inner = rounded(canvas, (box[0]+padding, box[1]+padding, box[2]-padding, box[3]-padding),
                    p(11), PAPER, GOLD, max(1, p(1)))
    for item in (outer, inner):
        canvas.addtag_withtag("hint", item)
        canvas.tag_lower(item, text)
    if Image:
        item = icon(canvas, "bell" if failure else "check", left-p(18), y, p(18))
        if item:
            canvas.addtag_withtag("hint", item)
    else:
        flower(canvas, left-p(18), y, p(8), COPPER if failure else ORANGE, tags="hint")
    return canvas.bbox("hint")


def speech_shapes(width, height, tail, scale):
    # In the first pop frames shrink the radii to fit between tip and corners.
    s = min(scale, tail/30, (width-tail)/30, height/32)
    w, h, m = width/s, height/s, tail/s
    root = 2**.5

    def arc(x, y, r, start, sweep):
        for i in range(13):
            a = radians(start + sweep*i/12)
            yield ((x+r*cos(a))*s, (y+r*sin(a))*s)

    for a, fill, edge, weight in ((1, PAPER, WALNUT, 2), (6.5, None, "#ECAA52", 1)):
        r, d = 16-a, a-1
        rs, rt = 6+d, max(2-d, .6)
        half = 11-(root-1)*d
        shoulder = half + (root-1)*rs
        path = [*arc(w-16, 16, r, -90, 90),
                *arc(w-16, h-16, r, 0, 90),
                *arc(m+shoulder, h-a+rs, rs, -90, -45),
                *arc(m, h-a+half-root*rt, rt, 45, 90),
                *arc(m-shoulder, h-a+rs, rs, -45, -45),
                *arc(16, h-16, r, 90, 90),
                *arc(16, 16, r, 180, 90)]
        yield path, fill, edge, weight*s

    # The 22px SVG is positioned relative to the inside of the 2px border.
    cx, cy, k = w-6, 6, 22/32
    petals = []
    for angle in range(8, 368, 30):
        u, v = cos(radians(angle)), sin(radians(angle))
        petals.append([((cx+k*(x*u-y*v))*s, (cy+k*(x*v+y*u))*s)
                       for x, y in ((-1,-2), (-2,-13), (-1.5,-14.5), (0,-15),
                                    (1.5,-14.5), (2,-13), (1,-2))])
    for path in petals:
        yield path, "#8C421B", "#8C421B", 2*s
    for path in petals:
        yield path, ORANGE, None, 0
    for radius, color in ((4.8, GOLD), (2, PAPER)):
        yield list(arc(cx, cy, radius*k, 0, 360)), color, None, 0


def bubble_image(width, height, tail, ratio=1):
    scale, pad = 3, ceil(12*ratio)
    size = width + 2*pad, height + 2*pad
    if tail is not None:
        size = size[0], size[1] + ceil(11*ratio)
        surface = Image.new("RGBA", tuple(n*scale for n in size))
        draw = ImageDraw.Draw(surface)
        for path, fill, edge, weight in speech_shapes(width, height, tail, ratio):
            points = [(round((x+pad)*scale), round((y+pad)*scale)) for x, y in path]
            if fill:
                draw.polygon(points, fill=fill)
            if edge:
                draw.line(points + points[:2], fill=edge, width=max(1, round(weight*scale)), joint="curve")
        surface = surface.resize(size, Image.Resampling.LANCZOS)
        shadow = Image.new("RGBA", size, (83, 36, 16, 0))
        alpha = surface.getchannel("A").filter(ImageFilter.GaussianBlur(2*ratio))
        shadow.paste((83, 36, 16, 24), (0, round(3*ratio)), alpha)
        return Image.alpha_composite(shadow, surface)

    fill, outer, inner = USER, COPPER, USER_GOLD
    surface = Image.new("RGBA", tuple(n*scale for n in size))
    draw = ImageDraw.Draw(surface)
    x = y = pad*scale
    right, bottom = x+width*scale, y+height*scale
    radius = min(round(13*scale*ratio), (right-x)//2, (bottom-y)//2)
    border = round(2.2*scale*ratio)
    draw.rounded_rectangle((x-border, y-border, right+border, bottom+border), radius+border, fill=outer)
    draw.rounded_rectangle((x, y, right, bottom), radius, fill=fill)
    inset = round(scale*4*ratio)
    if min(width, height)*scale > 2*inset:
        line = Image.new("L", surface.size)
        ImageDraw.Draw(line).rounded_rectangle((x+inset, y+inset, right-inset, bottom-inset),
                                                max(0, radius-inset), outline=255, width=max(1, round(scale*ratio)))
        surface.paste(inner, (0, 0), line)
    surface = surface.resize(size, Image.Resampling.LANCZOS)
    shadow = Image.new("RGBA", size, (76, 36, 16, 0))
    alpha = surface.getchannel("A").filter(ImageFilter.GaussianBlur(2.3))
    shadow.paste((76, 36, 16, 62), (1, 3), alpha)
    return Image.alpha_composite(shadow, surface)


def button(parent, label, command, *, width=84, height=35, scale=1., style="soft", icon_key=None,
           size=13, background=None):
    # The rectangular canvas covers the surface outside the rounded button face.
    paper = background or (PAPER if parent["bg"] == KEY else parent["bg"])
    c = tk.Canvas(parent, width=width, height=height, bd=0, highlightthickness=0, bg=paper,
                  cursor="hand2", takefocus=True)
    base, ink = {"primary": ("#CF561E", "white"), "plain": (paper, WALNUT),
                 "danger": ("#FFE0CF", "#B83619"),
                 "tab": (background or TAB, WALNUT)}.get(style, ("#F8E7D0", "#753613"))
    face = rounded(c, (1, 1, width-1, height-1), 9*scale, base)
    font = (FACE, -round(size*scale), "normal" if style == "tab" else "bold")
    cx = width/2
    if icon_key:
        icon(c, icon_key, cx-((len(label)*size+5)*scale/2 if label else 0), height/2, 16*scale)
        cx += 10*scale
    text = c.create_text(cx, height/2, text=label, fill=ink, font=font)
    c.chosen = False

    def highlight(active):
        color = "#BE4917" if style == "primary" else HOVER
        c.itemconfigure(face, fill=color if active else "#FFFDFA" if c.chosen else base)

    def choose(selected):
        c.chosen = selected
        c.itemconfigure(text, font=(*font[:2], "bold" if selected else "normal"),
                        fill="#B74A1B" if selected else ink)
        highlight(False)

    c.choose = choose
    c.set_label = lambda value: c.itemconfigure(text, text=value)
    for event in ("<Enter>", "<FocusIn>"):
        c.bind(event, lambda _: highlight(True))
    for event in ("<Leave>", "<FocusOut>"):
        c.bind(event, lambda _: highlight(False))
    for event in ("<Button-1>", "<Return>", "<space>"):
        c.bind(event, lambda _: command())
    return c
