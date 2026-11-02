"""Steam cover art, decoded with nothing.

**Textual has no image decoder and neither do its dependencies** -- `textual`
requires markdown-it-py, mdit-py-plugins, platformdirs, pygments, rich and
typing-extensions, and not one of them reads a JPEG or a PNG. So "a decoder it
already depends on" is `zlib`, which is in the standard library: PNG is a deflate
stream plus five per-scanline filters, and that is all this file implements.

**Which image, and why it is the logo.** Steam serves
`/steam/apps/<appid>/header.jpg` (460x215, the pretty one `design.md` describes)
and `/steam/apps/<appid>/logo.png`. The first is JPEG, and nothing here can read
JPEG without adding Pillow -- a package this front end does not otherwise need.
The second is PNG and is the game's own wordmark on transparency, which is
exactly what suits a text interface: it is already a logo, so six rows of it read
as a logo rather than as a thumbnail nobody can see the detail in. Measured
2026-11-02: `736260/logo.png` answers `200 image/png`, 154 KB; `4019220` answers
404 for every asset path because it is a test fixture and not a store page, which
is the answer this file has to treat as normal.

**Only 8-bit, non-interlaced PNGs**, and the decoder says so rather than guessing:
colour types 0, 2, 3, 4 and 6 are handled, 16-bit and Adam7 are refused with a
sentence. That covers every Steam asset path this is aimed at, and a decoder that
silently mis-reads a 16-bit image would draw noise convincingly.

**Drawn at two pixels per cell**: `▀` with the upper sample as the foreground and
the lower as the background, which is Shino's trick and the one thing `zaku_tui.py`
could not do. Transparency is composited onto a fixed dark background rather than
passed to the terminal: half the logo is a transparent surround, and letting that
fall through to whatever the operator's theme is would make the art change colour
with their terminal.
"""
from __future__ import annotations

import struct
import urllib.error
import urllib.request
import zlib
from dataclasses import dataclass

from rich.text import Text

# The pane's background, for the transparent part of a logo. A fixed colour
# rather than the terminal's, for the reason in the docstring.
BACKGROUND = (12, 14, 18)

ASSET = "https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/logo.png"
_UA = "zaku-cover/1.0 (+terminal front end)"

# One fetch per app id per session. A miss is remembered too: the box is typed
# into a character at a time, and a 404 rediscovered on every keystroke is a
# request per keystroke for an answer that cannot change.
_CACHE: dict[str, bytes | None] = {}


@dataclass
class Picture:
    """Decoded pixels, RGBA, row-major, four bytes each."""

    width: int
    height: int
    rgba: bytearray

    def at(self, x: int, y: int) -> tuple[int, int, int, int]:
        index = (y * self.width + x) * 4
        return (self.rgba[index], self.rgba[index + 1],
                self.rgba[index + 2], self.rgba[index + 3])


def fetch(appid: str, *, timeout: float = 8.0) -> bytes | None:
    """The app's logo PNG, or `None`.

    `None` for every way this can fail -- no store page, no network, a 500 -- and
    the caller draws a sentence instead of art. A front end that raised here would
    turn a game the store does not list into a crash on the pane that was supposed
    to show it.
    """
    key = str(appid or "").strip()
    if not key or not key.isdigit():
        return None
    if key in _CACHE:
        return _CACHE[key]
    request = urllib.request.Request(ASSET.format(appid=key),
                                     headers={"User-Agent": _UA})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = response.read(4 * 1024 * 1024)
            body = data if response.headers.get("Content-Type", "").startswith(
                "image/") or data.startswith(b"\x89PNG") else None
    except (urllib.error.URLError, OSError, ValueError):
        body = None
    _CACHE[key] = body
    return body


# ------------------------------------------------------------------- decoding

def _chunks(data: bytes):
    """Every chunk: `(type, payload)`, after checking the signature."""
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("not a PNG")
    position = 8
    while position + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[position:position + 8])
        start = position + 8
        end = start + length
        if end > len(data):
            raise ValueError("truncated PNG chunk")
        yield kind, data[start:end]
        position = end + 4                       # skip the CRC, which zlib proves


def _unfilter(raw: bytes, width: int, height: int, bpp: int) -> bytearray:
    """Undo the five per-scanline filters.

    The only slow part of this file, and unavoidably so: filter 4 (Paeth) reads
    the byte to the left, the byte above and the byte above-left, so a scanline
    cannot be sampled at three places and skipped between.
    """
    stride = width * bpp
    out = bytearray(stride * height)
    previous = bytearray(stride)
    position = 0
    for row in range(height):
        if position >= len(raw):
            raise ValueError("PNG ran out of scanlines")
        kind = raw[position]
        position += 1
        line = bytearray(raw[position:position + stride])
        if len(line) != stride:
            raise ValueError("truncated PNG scanline")
        position += stride
        if kind == 0:
            pass
        elif kind == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif kind == 2:
            for i in range(stride):
                line[i] = (line[i] + previous[i]) & 0xFF
        elif kind == 3:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((left + previous[i]) >> 1)) & 0xFF
        elif kind == 4:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                above = previous[i]
                corner = previous[i - bpp] if i >= bpp else 0
                estimate = left + above - corner
                pa = abs(estimate - left)
                pb = abs(estimate - above)
                pc = abs(estimate - corner)
                best = left if (pa <= pb and pa <= pc) else (above if pb <= pc
                                                             else corner)
                line[i] = (line[i] + best) & 0xFF
        else:
            raise ValueError(f"PNG filter {kind} is not one of the five")
        out[row * stride:(row + 1) * stride] = line
        previous = line
    return out


def decode(data: bytes) -> Picture:
    """One PNG to RGBA, or `ValueError` naming what this does not read."""
    header: tuple[int, int, int, int, int] | None = None
    palette: list[tuple[int, int, int]] = []
    alpha: bytes = b""
    parts: list[bytes] = []
    for kind, payload in _chunks(data):
        if kind == b"IHDR":
            width, height, depth, colour, compression, filtering, interlace = \
                struct.unpack(">IIBBBBB", payload)
            if interlace:
                raise ValueError("interlaced PNG (Adam7)")
            if compression or filtering:
                raise ValueError("PNG with an unknown compression method")
            header = (width, height, depth, colour, interlace)
        elif kind == b"PLTE":
            palette = [(payload[i], payload[i + 1], payload[i + 2])
                       for i in range(0, len(payload) - 2, 3)]
        elif kind == b"tRNS":
            alpha = payload
        elif kind == b"IDAT":
            parts.append(payload)
        elif kind == b"IEND":
            break
    if header is None:
        raise ValueError("PNG without a header")
    width, height, depth, colour, _interlace = header
    if depth != 8:
        raise ValueError(f"{depth}-bit PNG; this reads 8-bit only")
    if not width or not height:
        raise ValueError("PNG with no pixels")
    bpp = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(colour)
    if bpp is None:
        raise ValueError(f"PNG colour type {colour}")
    raw = zlib.decompress(b"".join(parts))
    rows = _unfilter(raw, width, height, bpp)

    rgba = bytearray(width * height * 4)
    if colour == 6:
        rgba[:] = rows
    else:
        for pixel in range(width * height):
            source = pixel * bpp
            if colour == 2:
                rgba[pixel * 4:pixel * 4 + 4] = bytes(
                    (rows[source], rows[source + 1], rows[source + 2], 255))
            elif colour == 4:
                grey = rows[source]
                rgba[pixel * 4:pixel * 4 + 4] = bytes(
                    (grey, grey, grey, rows[source + 1]))
            elif colour == 0:
                grey = rows[source]
                rgba[pixel * 4:pixel * 4 + 4] = bytes((grey, grey, grey, 255))
            else:
                index = rows[source]
                if index >= len(palette):
                    raise ValueError("PNG palette index out of range")
                red, green, blue = palette[index]
                clear = alpha[index] if index < len(alpha) else 255
                rgba[pixel * 4:pixel * 4 + 4] = bytes((red, green, blue, clear))
    return Picture(width=width, height=height, rgba=rgba)


# ------------------------------------------------------------------ rendering

def _over(pixel: tuple[int, int, int, int],
          background: tuple[int, int, int]) -> tuple[int, int, int]:
    """One pixel composited onto the pane's background."""
    red, green, blue, clear = pixel
    if clear == 255:
        return red, green, blue
    if clear == 0:
        return background
    share = clear / 255.0
    return (round(red * share + background[0] * (1 - share)),
            round(green * share + background[1] * (1 - share)),
            round(blue * share + background[2] * (1 - share)))


def cells(picture: Picture, width: int, height: int,
          background: tuple[int, int, int] = BACKGROUND) -> list[Text]:
    """`height` lines of `width` cells, two pixels each, nearest-neighbour.

    Nearest-neighbour and not a resample: a logo is a wordmark, and box-filtering
    one to sixty cells wide turns thin strokes to grey. Point sampling keeps the
    edges that make it readable, and it needs no arithmetic beyond a lookup.
    """
    width = max(int(width), 1)
    height = max(int(height), 1)
    lines: list[Text] = []
    for row in range(height):
        line = Text()
        top_y = min(int((row * 2 + 0.5) * picture.height / (height * 2)),
                    picture.height - 1)
        bottom_y = min(int((row * 2 + 1.5) * picture.height / (height * 2)),
                       picture.height - 1)
        for column in range(width):
            x = min(int((column + 0.5) * picture.width / width), picture.width - 1)
            upper = _over(picture.at(x, top_y), background)
            lower = _over(picture.at(x, bottom_y), background)
            line.append("▀", style=(
                f"rgb({upper[0]},{upper[1]},{upper[2]}) on "
                f"rgb({lower[0]},{lower[1]},{lower[2]})"))
        lines.append(line)
    return lines


def art(appid: str, width: int, height: int) -> list[Text] | None:
    """The whole thing: fetch, decode, draw. `None` when there is no art."""
    data = fetch(appid)
    if not data:
        return None
    try:
        picture = decode(data)
    except (ValueError, zlib.error, struct.error):
        return None
    return cells(picture, width, height)
