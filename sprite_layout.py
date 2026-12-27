"""Single transform from the 246-unit artwork canvas to Tk and display pixels."""
from dataclasses import dataclass
from math import ceil

BASE = 246
MIN_PERCENT, MAX_PERCENT = 50, 300
FOOT = 451 / 2


def saved_percent(value):
    return value if type(value) is int and MIN_PERCENT <= value <= MAX_PERCENT else None


@dataclass(frozen=True)
class SpriteLayout:
    width: int
    height: int
    dpi: float = 1.0
    percent: int | None = None

    short_side: int | None = None

    @property
    def system_percent(self):
        return round(100 * self.auto_scale)

    @property
    def auto_scale(self):
        if self.short_side is None:
            return min(2., self.dpi)
        return max(12, min(42, 13 + (self.short_side - 1080 + 36) // 72)) / 13

    @property
    def bitmap_scale(self):
        return self.auto_scale if self.percent is None else self.percent / 100

    @property
    def pixels(self):
        return round(BASE * self.bitmap_scale)

    @property
    def ratio(self):
        return self.pixels / (BASE * self.dpi)

    @property
    def ui_scale(self):
        # Only the artwork and its anchors use the manual portrait percentage.
        return self.auto_scale / self.dpi

    @property
    def center(self):
        # The projected shoe line stays put even when zooming near the taskbar.
        return self.width / 2, self.height * .55 + (FOOT - BASE / 2) * (1 - self.ratio)

    def canvas_size(self, minimum):
        # Tk clips at the host edges. Reserve a whole zoom step at a time
        # and allow six artwork units of vertical motion above the shoe line.
        zoom = ceil(self.ratio)
        height = ceil(((FOOT + 6) * zoom - (FOOT - BASE / 2)) / .55)
        return max(minimum[0], BASE * zoom), max(minimum[1], height)

    @property
    def offset(self):
        # Same rounding as LayeredSprite.draw, including odd-sized bitmaps.
        return tuple(round(c * self.dpi) - self.pixels // 2 for c in self.center)

    def anchor(self, x, y):
        return tuple(round((origin + coord * self.pixels / BASE) / self.dpi)
                     for origin, coord in zip(self.offset, (x, y)))

    def bubble_boundary(self, bot):
        # Keep text, the tail and the clearance around the artwork at UI scale.
        y = self.center[1]
        return round(y - 123 * self.ratio - 13 if bot else y + 110 * self.ratio + 10)
