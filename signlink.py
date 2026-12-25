"""
signlink.py — text on the VEVOR S1696 / SpotLED 96x16 Bluetooth sign.

    python3 signlink.py "yellow:CAUTION" "white: LAP 42   "
    python3 signlink.py --still "green:HELLO"

Standard library only. The protocol was worked out from a recording of the
phone app, and a few things about it are easy to break:

  - It speaks plain ATT over an L2CAP socket instead of going through BlueZ
    and bleak, because the connection has to ask for a 185-byte MTU like the
    phone does. Through bleak the sign accepted every upload, reported no
    error, and played none of them.
  - Text mode does its own spacing: it trims the blank columns off both sides
    of every shape and puts exactly one between shapes. Wider gaps have to be
    shapes themselves, lit in black. See compose().
  - Letter shapes are matched to the text by position. A repeated letter must
    be sent again each time, or everything after the repeat comes out wrong.
  - Picture mode has none of those rules: 96x16 dots, any color each. Anything
    that stands still is sent that way. Scrolling text still uses text mode.
  - The greeting and the two short requests after connecting are what the app
    sends, byte for byte. What they mean is unknown.

The sign takes one connection at a time, so close the phone app first. It
keeps playing its last message after we disconnect.
"""

import argparse
import ctypes
import os
import re
import socket
import struct
import sys
import time

from signemoji import COLOR, EMOJI
from signfont import GLYPHS, SMALL

CTL, DAT = 77, 80                     # characteristic handles on this sign
MTU = 185
MAX_SHAPES = 150                      # what fits the sign's 7280-byte buffer
STATIC, SCROLL_LEFT = 0, 3
WIDTH, HEIGHT, BUFFER = 96, 16, 7280
QUICK = 1200                          # bytes that load too fast to see
FRAME_MS = 300                        # each picture of an animation
LETTER, WORD, SECTION = 1, 5, 14      # gaps, in dots
EMOJI_GAP = 3                         # text mode can't make a gap of 2
ADDRESS = re.compile(r"([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}")

COLORS = {
    "red": (255, 0, 0), "green": (0, 255, 0), "blue": (0, 0, 255),
    "white": (255, 255, 255), "yellow": (255, 200, 0),
    "orange": (255, 80, 0), "purple": (160, 0, 255), "cyan": (0, 255, 255),
}

GREETING = bytes.fromhex("00000014800c00000001000000000000000000a1")
AFTER_GREETING = (bytes.fromhex("0000000d80000000000200109f"),
                  bytes.fromhex("0000000d8000000000030020b0"))


class SignError(OSError):
    pass


# ---------------------------------------------------------------- encoding

def _checksum(raw):
    s = sum(raw)
    return bytes([(-s if s > 255 else s) & 255])


def _block(kind, body):
    raw = struct.pack(">IH", len(body) + 7, kind) + body
    return raw + _checksum(raw)


def packet(serial, content):
    raw = struct.pack(">IHII", 15, 0x8004, serial, len(content))
    return raw + _checksum(raw) + content


def _rows(ch):
    """Sixteen strings of seven, '1' for lit."""
    return [format(b, "08b")[:7] for b in bytes.fromhex(GLYPHS[ch])]


def _trim(rows):
    """Cut the unlit columns off both sides."""
    lit = [i for r in rows for i, d in enumerate(r) if d == "1"]
    return [r[min(lit):max(lit) + 1] for r in rows] if lit else rows


def _small_rows(ch):
    """The 5x7 letter, in the middle of sixteen rows."""
    rows = [format(b, "05b") for b in bytes.fromhex(SMALL.get(ch, SMALL[" "]))]
    return ["00000"] * 4 + rows + ["00000"] * 5


def _cell(rows):
    """Rows of up to 16 dots -> 32 bytes."""
    return b"".join(int(r.ljust(16, "0"), 2).to_bytes(2, "big") for r in rows)


def _block_text(items):
    """items = [(code, rgb, 32-byte cell), ...] -> the two uploads' halves."""
    shapes = _block(5, struct.pack(">H", len(items))) + b"".join(
        _block(13, struct.pack(">BHHHB", 1, 16, 16, code, 32) + cell)
        for code, _, cell in items)
    text = _block(4, struct.pack(">HB", len(items), 1)) + b"".join(
        _block(2, bytes(rgb)) + _block(3, struct.pack(">H", code))
        for code, rgb, _ in items)
    return shapes, text


def encode(items, still=False, speed=50):
    shapes, text = _block_text(items)
    text += _block(7, struct.pack(">BH", 0, 200))
    if not still:
        text += _block(9, bytes([speed]))
    return shapes, text + _block(8, bytes([STATIC if still else SCROLL_LEFT]))


def rgb_of(name):
    """A name from COLORS, or "#rrggbb"."""
    return COLORS[name] if name in COLORS else tuple(bytes.fromhex(name[1:]))


def clean(text):
    return "".join(c if c in GLYPHS or c in EMOJI else "?" for c in str(text).upper())


def _spacer(gap):
    """For text mode. Black shapes that leave this many dark dots between their neighbours."""
    if gap <= 1:
        return []                             # the sign leaves one by itself
    count = 1
    while gap - count - 1 > 16 * count:
        count += 1
    ink = max(count, gap - count - 1)
    widths = [ink // count + (i < ink % count) for i in range(count)]
    return [((0, 0, 0), ["1" * w] * 16) for w in widths]


class Dim(list):
    """Parts to be drawn in small red letters. The sign's lowest brightness
    still lights up a dark room, and at it any color short of full goes out, so
    the way to go darker is to light less."""

    def __init__(self, parts):
        words = "".join(t for _, t in parts)
        super().__init__([("red", "".join(c for c in clean(words) if c not in EMOJI))])


def compose(parts):
    """[(color name, text)] -> [(rgb, rows)], ready for the sign to butt
    together. One space is a word gap, two or more a section gap."""
    if getattr(parts, "shapes", None):        # already worked out: see signterm.py
        return parts.shapes
    out, shape, spaces = [], None, 0
    draw = _small_rows if isinstance(parts, Dim) else _rows
    for name, text in parts:
        rgb = rgb_of(name)
        for ch in clean(text):
            if ch == " ":
                spaces += 1
                continue
            gap = (LETTER, WORD)[spaces] if spaces < 2 else SECTION
            spaces = 0
            if ch in EMOJI:                   # its own shapes, its own colors
                if shape:
                    out += [shape] + _spacer(max(gap, EMOJI_GAP))
                    shape = None
                elif out:
                    out += _spacer(max(gap, EMOJI_GAP))
                out += EMOJI[ch]
                continue
            rows = _trim(draw(ch))
            if not shape and out:             # just after an emoji
                gap = max(gap, EMOJI_GAP)
            if shape and shape[0] == rgb and \
                    len(shape[1][0]) + gap + len(rows[0]) <= 16:
                shape = (rgb, [a + "0" * gap + b for a, b in zip(shape[1], rows)])
                continue
            if shape:
                out.append(shape)
            if out:
                out += _spacer(gap)
            shape = (rgb, rows)
    if shape:
        out.append(shape)
    if out:
        if spaces > 1:
            out += _spacer(SECTION)           # before it comes round again
    return out


def two_lines(top, bottom):
    """Two rows of small text as sixteen rows of dots, or None if a character
    is missing."""
    n = max(len(top), len(bottom))
    out = []
    for text in (top, bottom):
        if any(c not in SMALL for c in text):
            return None
        cells = [bytes.fromhex(SMALL[c]) for c in text.ljust(n)]
        out.append(["0".join(format(c[y], "05b") for c in cells) for y in range(7)])
    return _trim(out[0] + ["0" * len(out[0][0])] * 2 + out[1])


class Picture(list):
    """Parts, for anything that wants words, that already know how to look.
    frames, if given, are pictures to cycle through, ms each; columns is the
    still one. always: move even when the owner has animation turned off."""

    def __init__(self, parts, columns, frames=None, ms=FRAME_MS, always=False):
        super().__init__(parts)
        self.columns, self.frames, self.ms, self.always = columns, frames, ms, always


def moving(parts, animate):
    """The frames to cycle through, or None."""
    return getattr(parts, "frames", None) if animate or getattr(parts, "always", False) else None


def width(shapes):
    return sum(len(rows[0]) for _, rows in shapes) + max(0, len(shapes) - 1)


# ---------------------------------------------------------------- pictures
#
# A picture is a list of columns, each of sixteen (r, g, b) dots.

DARK = (0, 0, 0)


def blank(n):
    return [[DARK] * HEIGHT for _ in range(n)]


def ink(rows, color):
    """Rows of dots -> columns. color is one (r, g, b), or a dict by letter."""
    if not isinstance(color, dict):
        color = {"1": color}
    return [[color.get(r[x], DARK) for r in rows] for x in range(len(rows[0]))]


def centered(columns, total=WIDTH):
    left = (total - len(columns)) // 2
    return blank(left) + columns + blank(total - len(columns) - left)


def typeset(parts, letter=LETTER, word=WORD):
    """[(color name, text)] -> columns, spaced exactly as asked."""
    out, spaces, last = [], 0, ""
    draw = _small_rows if isinstance(parts, Dim) else _rows
    for name, text in parts:
        for ch in clean(text):
            if ch == " ":
                spaces += 1
                continue
            if out:
                out += blank(word if spaces == 1 else SECTION if spaces else
                             EMOJI_GAP if ch in COLOR or last in COLOR else letter)
            if ch in COLOR:
                palette, rows = COLOR[ch]
                out += ink(rows, palette)
            else:
                out += ink(_trim(draw(ch)), rgb_of(name))
            spaces, last = 0, ch
    return out


def layout(parts):
    """Still text as a full picture: a lone part in the middle, or the first at
    the left edge and the last at the right. None if it can't fit."""
    parts = [(n, t.strip()) for n, t in parts if clean(t).strip()]
    for word in (WORD, 3) if parts else ():
        left = typeset(parts[:-1] or parts, word=word)
        if len(parts) == 1:
            if len(left) <= WIDTH:
                return centered(left)
            continue
        right = typeset(parts[-1:], word=word)
        room = WIDTH - len(left) - len(right)
        if room > 3:
            return left + blank(room) + right
    return None


def as_letters(columns):
    """A still picture as text-mode shapes in the very same places, or None if
    it can't be. That's an eighth of the data, and changes on the real sign in
    a few hundredths of a second instead of most of one. Each shape is a run
    of columns up to 16 wide in one color, with a dark column to either side."""
    whole = []                            # [first column, one past the last, color]
    for x, column in enumerate(columns):
        lit = {dot for dot in column if dot != DARK}
        if len(lit) > 1:
            return None
        if lit:
            rgb = lit.pop()
            if whole and whole[-1][1] == x:
                if whole[-1][2] != rgb:
                    return None
                whole[-1][1] = x + 1
            else:
                whole.append([x, x + 1, rgb])
    runs = []                             # joined where they fit in one shape
    for start, end, rgb in whole:
        if end - start > 16:
            return None
        if runs and runs[-1][2] == rgb and end - runs[-1][0] <= 16:
            runs[-1][1] = end
        else:
            runs.append([start, end, rgb])
    if not runs:
        return None
    # A margin of one dot can't be made, but a dot to the side it can.
    left, right = runs[0][0], len(columns) - runs[-1][1]
    shift = next((s for s in (0, 1, -1) if 1 not in (left + s, right - s)
                  and left + s >= 0 and right - s >= 0), None)
    if shift is None or any(b[0] - a[1] == 2 for a, b in zip(runs, runs[1:])):
        return None                       # nor can a gap of two

    def margin(n):
        return _spacer(n + 1) if n else []
    out, at = margin(left + shift), None
    for start, end, rgb in runs:
        if at is not None:
            out += _spacer(start - at)
        out.append((rgb, ["".join("1" if c[y] != DARK else "0" for c in columns[start:end])
                          for y in range(HEIGHT)]))
        at = end
    return out + margin(right - shift)


def program(frames, scroll=False, speed=50, ms=1000, effect=None):
    """Pictures as one upload. effect is one of the sign's own, by number."""
    if effect is None:
        effect = SCROLL_LEFT if scroll else STATIC
    out = _block(11, struct.pack(">H", len(frames)))
    for columns in frames:
        dots = b"".join(bytes(c[y]) for y in range(HEIGHT) for c in columns)
        out += _block(96, struct.pack(">HHB", WIDTH, HEIGHT, 24) + dots)
    out += _block(7, struct.pack(">BH", 0, ms))
    if effect != STATIC:
        out += _block(9, bytes([speed]))
    return out + _block(8, bytes([effect]))


# ---------------------------------------------------------------- choosing

def _items(shapes):
    # Any codes will do as long as they're wide characters.
    return [(0x4E00 + i, rgb, _cell(rows))
            for i, (rgb, rows) in enumerate(shapes[:MAX_SHAPES])]


# ---------------------------------------------------------------- bluetooth

def _dial(address, timeout=20):
    s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET,
                      socket.BTPROTO_L2CAP)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDTIMEO,
                     struct.pack("ll", timeout, 0))
        libc = ctypes.CDLL(None, use_errno=True)
        # Python's own connect() can't pick the ATT channel or an LE address.
        for call, addr in ((libc.bind, "00:00:00:00:00:00"),
                           (libc.connect, address)):
            mac = bytes.fromhex(addr.replace(":", ""))[::-1]
            sa = struct.pack("<HH6sHBx", socket.AF_BLUETOOTH, 0, mac, 4, 1)
            if call(s.fileno(), sa, len(sa)):
                e = ctypes.get_errno()
                raise SignError(e, "can't reach the sign: " + os.strerror(e))
    except BaseException:
        s.close()
        raise
    return s


class Link:
    def __init__(self, sock):
        self.s, self.cmd, self.serial = sock, 4, 3

    def _until(self, want, what, seconds=5):
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            self.s.settimeout(left)
            try:
                p = self.s.recv(1024)
            except socket.timeout:
                break
            if not p:
                raise SignError("the sign hung up")
            if p[0] == 0x02:                       # it asks for our MTU
                self.s.send(struct.pack("<BH", 3, MTU))
            elif p[0] in (0x04, 0x06, 0x08, 0x0A, 0x10):  # we offer nothing
                self.s.send(bytes([1, p[0], p[1], p[2], 0x0A]))
            elif p[0] == 0x1D:
                self.s.send(b"\x1e")
            if want(p):
                return p
        raise SignError("no answer from the sign: " + what)

    def _request(self, data, answer):
        self.s.send(data)
        self._until(lambda p: p[0] in (0x01, answer), "setup")

    def _put(self, handle, value):
        self.s.send(struct.pack("<BH", 0x52, handle) + value)

    def _reply(self, kind, what):
        # a 0x1B notification: 3 bytes of header, then length, kind, ...
        p = self._until(lambda p: p[0] == 0x1B and len(p) == 10
                        and p[3] == 7 and p[4] == kind, what)
        if p[7]:
            raise SignError("the sign refused: %s, code %d" % (what, p[7]))

    def open(self):
        self._request(struct.pack("<BH", 2, MTU), 0x03)
        for handle in (9, 14, 72, 78):             # turn on its replies
            self._request(struct.pack("<BHH", 0x12, handle, 1), 0x13)
        for i, ask in enumerate((16, 18, 26, 20), 1):
            self._put(CTL, bytes([4, ask, 0, i]))
        for data in (GREETING,) + AFTER_GREETING:
            self.upload(data)

    def upload(self, data):
        self.cmd += 1
        head = struct.pack(">H", self.cmd) + data[4:6] + struct.pack(">I", len(data))
        self._put(CTL, b"\x0a\x01" + head)
        self._reply(2, "upload")
        at = room = 0
        while at < len(data):
            self._put(DAT, data[at:at + MTU - 3])
            at, room = at + MTU - 3, room + MTU - 3
            if room >= BUFFER and at < len(data):      # full: wait to be told
                p = self._until(lambda p: p[0] == 0x1B and len(p) == 13
                                and p[4] == 0xFF, "buffer")
                at, room = int.from_bytes(p[9:13], "big"), 0
        self._put(CTL, b"\x0a\x03" + head)
        self._reply(4, "finish")

    def brightness(self, level):
        """0-100. From python-spotled; the phone recording didn't cover it."""
        self.serial += 1
        self.upload(packet(self.serial, _block(14, bytes([level]))))

    def show(self, contents):
        for content in contents:
            self.serial += 1
            self.upload(packet(self.serial, content))


def arrange(parts, still=False):
    """(columns, None) for a still picture or (None, shapes) for scrolling text."""
    if isinstance(parts, Dim):                # still whenever it can be
        columns = typeset(parts)
        columns = centered(columns) if len(columns) <= WIDTH else None
    else:
        columns = getattr(parts, "columns", None) or (layout(parts) if still else None)
    return (columns, None) if columns else (None, compose(parts)[:MAX_SHAPES])


def travel(parts, still=False):
    """Dots a scrolling message covers, from its first letter coming in on the
    right to its last going out on the left. 0 if it stands still."""
    columns, shapes = arrange(parts, still)
    return 0 if columns else width(shapes) + WIDTH


def _by_color(columns):
    return [{"x": 0, "color": "#%02x%02x%02x" % color,
             "rows": ["".join("1" if c[y] == color else "0" for c in columns)
                      for y in range(HEIGHT)]}
            for color in sorted({dot for c in columns for dot in c} - {DARK})]


def preview(parts, still=False, animate=False):
    """The same arrangement as plain data for a web page to draw."""
    columns, shapes = arrange(parts, still)
    if columns:
        frames = moving(parts, animate) or [columns]
        return {"still": True, "width": WIDTH, "shapes": _by_color(frames[0]),
                "frames": [_by_color(f) for f in frames] if len(frames) > 1 else [],
                "ms": getattr(parts, "ms", FRAME_MS)}
    out, x = [], 0
    for rgb, rows in shapes:
        if any(rgb):                          # black ones are only gaps
            out.append({"x": x, "color": "#%02x%02x%02x" % tuple(rgb), "rows": rows})
        x += len(rows[0]) + 1
    return {"still": False, "width": max(0, x - 1), "shapes": out, "frames": []}


def show(address, parts, still=False, speed=50, brightness=None, tries=4, animate=False,
         hide=False):
    """parts = [(color name, text), ...]. Raises OSError if it didn't land.
    hide keeps the sign dark through a slow load, and needs the brightness to go
    back to. Otherwise it blinks a play icon, about half a second a picture."""
    columns, shapes = arrange(parts, still)
    if not columns and not shapes:
        raise ValueError("nothing to show")
    if not ADDRESS.fullmatch(address or ""):
        raise SignError("SIGN_ADDR is not a Bluetooth address: %r" % address)
    if columns:
        frames = moving(parts, animate)
        letters = None if frames else as_letters(columns)
        contents = encode(_items(letters), still=True) if letters else [
            program(frames or [columns], ms=parts.ms if frames else 1000)]
    else:
        contents = encode(_items(shapes), speed=speed)
    _send(address, contents, brightness, tries, hide
          and brightness is not None and sum(map(len, contents)) > QUICK)


def dim(address, level):
    """Change the brightness and leave the message alone."""
    _send(address, [], level)


def _send(address, contents, brightness=None, tries=4, hide=False):
    for left in reversed(range(tries)):
        try:
            return _send_once(address, contents, brightness, hide)
        except OSError:
            # A connection often fails to take the first time. Linux reports
            # that as "Function not implemented", which it isn't.
            if not left:
                raise
            time.sleep(2)


def _send_once(address, contents, brightness, hide=False):
    sock = _dial(address)
    try:
        link = Link(sock)
        link.open()

        def light(level):
            try:
                link.brightness(max(0, min(100, level)))
            except SignError as e:       # a bright sign beats a blank one
                print("brightness: %s" % e, file=sys.stderr)
        if hide:
            light(0)
            try:
                link.show(contents)
            finally:                     # if this fails too, so does the send,
                light(brightness)        # and the next try lights it
        else:
            if brightness is not None:
                light(brightness)
            link.show(contents)
    finally:
        sock.close()


def main():
    p = argparse.ArgumentParser(description="Put text on the LED sign")
    p.add_argument("parts", nargs="+", help="TEXT or color:TEXT")
    p.add_argument("--still", action="store_true")
    p.add_argument("--speed", type=int, default=50, choices=range(0, 101),
                   metavar="0-100")
    p.add_argument("--brightness", type=int, choices=range(0, 101),
                   metavar="0-100")
    a = p.parse_args()
    from config import SIGN_ADDR
    parts = []
    for s in a.parts:
        name, sep, rest = s.partition(":")
        parts.append((name, rest) if sep and name in COLORS else ("white", s))
    show(SIGN_ADDR, parts, a.still, a.speed, a.brightness)


if __name__ == "__main__":
    main()
