"""Make the pictures of the README's feature grid from screenshots of the cards.

Usage: python dev/readme/tiles.py <folder with screenshots> docs/images

Needs Pillow. Every picture has the same size, so one screenshot can be replaced
by another and the grid keeps its shape. `TILES` names the screenshot behind each
picture: a PNG of one card or dialog, taken at twice its size on the screen, with
or without a transparent ground around it.
"""

import math
from pathlib import Path
import sys

from PIL import Image, ImageChops, ImageDraw, ImageFilter

K = 2  # the screenshots are at twice the CSS size
WIDTH, HEIGHT = 440, 400  # of a picture, in CSS px
SIDE, TOP = 36, 30  # the least room beside and above a card
RADIUS = 18

DARK = ((9, 11, 26, 255), (17, 20, 48, 255))
LIGHT = ((240, 243, 249, 255), (226, 231, 242, 255))
BLUE = (1, 13, 159, 255)

# Name of the picture, screenshot, ground, and how the card sits in it: WHOLE
# shrinks it until all of it shows, a number hides that many CSS px of its top.
WHOLE = None
TILES = [
    ("feature-now-playing", "now-movie-light", "light", WHOLE),
    ("feature-who-is-watching", "who-many-dark", "dark", 0),
    ("feature-library", "lib-featured-light", "light", 0),
    ("feature-details", "dlg-series-dark", "dark", 190),
    ("feature-message", "message-shown-light", "light", WHOLE),
    ("feature-play-on-tv", "dlg-tvs-dark", "dark", 205),
    ("feature-stream-details", "now-full-light", "light", WHOLE),
    ("feature-cover", "now-cover-dark", "dark", WHOLE),
    ("feature-shelves", "lib-continue-light", "light", WHOLE),
    ("feature-search", "lib-search-grid-dark", "dark", 0),
    ("feature-list", "lib-list-light", "light", 0),
    ("feature-controls", "who-controls-dark", "dark", WHOLE),
]


def px(value):
    return round(value * K)


def card(path):
    """A screenshot without the empty rows that a half-pixel position leaves at its edges."""
    image = Image.open(path).convert("RGBA")
    return image.crop(image.getchannel("A").getbbox())


def mask(size, radius):
    """A rounded rectangle with smooth corners."""
    big = Image.new("L", (size[0] * 3, size[1] * 3), 0)
    ImageDraw.Draw(big).rounded_rectangle(
        (0, 0, big.width - 1, big.height - 1), radius * 3, fill=255
    )
    return big.resize(size, Image.LANCZOS)


def ramp(size, angle):
    """Values from 0 to 255 that rise along `angle` degrees, stretched to `size`."""
    n = 96
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    low, high = min(0, cos) + min(0, sin), max(0, cos) + max(0, sin)
    data = [
        round(255 * ((x / (n - 1)) * cos + (y / (n - 1)) * sin - low) / (high - low))
        for y in range(n)
        for x in range(n)
    ]
    small = Image.new("L", (n, n))
    small.putdata(data)
    return small.resize(size, Image.BICUBIC)


def gradient(size, start, end, angle=0):
    """A linear gradient from `start` to `end`."""
    return Image.composite(
        Image.new("RGBA", size, end), Image.new("RGBA", size, start), ramp(size, angle)
    )


def glow(canvas, centre, radius, colour, strength):
    """A soft round light on the canvas, strongest in its centre and gone at its rim."""
    n = 128
    middle = (n - 1) / 2
    data = [
        round(255 * strength * max(0.0, 1 - math.hypot(x - middle, y - middle) / middle) ** 2)
        for y in range(n)
        for x in range(n)
    ]
    small = Image.new("L", (n, n))
    small.putdata(data)
    layer = Image.new("L", canvas.size, 0)
    layer.paste(
        small.resize((radius * 2, radius * 2), Image.BICUBIC),
        (centre[0] - radius, centre[1] - radius),
    )
    tint = Image.new("RGBA", canvas.size, colour)
    tint.putalpha(layer)
    canvas.alpha_composite(tint)


def ground(kind):
    """The backdrop of a picture."""
    size = (px(WIDTH), px(HEIGHT))
    if kind == "light":
        return gradient(size, *LIGHT, angle=20)
    canvas = gradient(size, *DARK, angle=35)
    glow(canvas, (size[0] - px(40), px(10)), px(330), BLUE, 0.8)
    return canvas


def place(canvas, image, at, shadow, blur=22, drop=12):
    """Paste a card with a soft shadow under it. The card may reach below the canvas."""
    pad = px(blur) * 3
    alpha = image.getchannel("A").point(lambda value: int(value * shadow))
    shade = Image.new("RGBA", (image.width + pad * 2, image.height + pad * 2), (0, 0, 0, 0))
    black = Image.new("RGBA", image.size, (0, 0, 0, 255))
    black.putalpha(alpha)
    shade.alpha_composite(black, (pad, pad))
    shade = shade.filter(ImageFilter.GaussianBlur(px(blur)))
    for layer, (x, y) in ((shade, (at[0] - pad, at[1] - pad + px(drop))), (image, at)):
        box = (max(x, 0), max(y, 0))
        crop = (max(-x, 0), max(-y, 0))
        right = min(layer.width, crop[0] + canvas.width - box[0])
        bottom = min(layer.height, crop[1] + canvas.height - box[1])
        canvas.alpha_composite(layer, box, (*crop, right, bottom))


def fade(canvas, backdrop, clear, gone):
    """Let the picture run out into its backdrop, from the height `clear` to the height `gone`."""
    column = Image.new("L", (1, canvas.height))
    steps = []
    for y in range(canvas.height):
        part = min(1.0, max(0.0, (y - clear) / (gone - clear)))
        steps.append(round(255 * part * part * (3 - 2 * part)))
    column.putdata(steps)
    return Image.composite(backdrop, canvas, column.resize(canvas.size))


def tile(source, kind, hidden):
    """One picture: a card on its ground, whole or running out at its edges."""
    backdrop = ground(kind)
    canvas = backdrop.copy()
    image = card(source)
    room = (px(WIDTH - SIDE * 2), px(HEIGHT - TOP * 2))
    scale = min(1.0, room[0] / image.width)
    if hidden is WHOLE:
        scale = min(scale, room[1] / image.height)
    if scale < 1.0:
        image = image.resize(
            (round(image.width * scale), round(image.height * scale)), Image.LANCZOS
        )
    x = (canvas.width - image.width) // 2
    fits = image.height <= room[1]
    y = (canvas.height - image.height) // 2 if fits else px(TOP + 4) - px(hidden)
    place(canvas, image, (x, y), shadow=0.16 if kind == "light" else 0.5)
    if not fits:
        canvas = fade(canvas, backdrop, canvas.height - px(108), canvas.height - px(12))
        if hidden:
            canvas = fade(canvas, backdrop, px(76), px(12))
    canvas.putalpha(ImageChops.multiply(canvas.getchannel("A"), mask(canvas.size, px(RADIUS))))
    return canvas


def main(raw, out):
    out.mkdir(parents=True, exist_ok=True)
    for name, shot, kind, hidden in TILES:
        picture = tile(raw / f"{shot}.png", kind, hidden)
        picture.save(out / f"{name}.webp", quality=92, method=6)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
