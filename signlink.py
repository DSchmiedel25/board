"""
signlink.py — text on the VEVOR S1696 / SpotLED 96x16 Bluetooth sign.

    python3 signlink.py "yellow:CAUTION" "white: LAP 42   "
    python3 signlink.py --still "green:HELLO"

Standard library only. The protocol was worked out from a recording of the
phone app, and four things about it are easy to break:

  - It speaks plain ATT over an L2CAP socket instead of going through BlueZ
    and bleak, because the connection has to ask for a 185-byte MTU like the
    phone does. Through bleak the sign accepted every upload, reported no
    error, and played none of them.
  - The sign does its own spacing: it trims the blank columns off both sides
    of every shape and puts exactly one between shapes. Wider gaps have to be
    shapes themselves, lit in black. See compose().
  - Letter shapes are matched to the text by position. A repeated letter must
    be sent again each time, or everything after the repeat comes out wrong.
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

from signemoji import EMOJI
from signfont import GLYPHS, NARROW, SMALL

CTL, DAT = 77, 80                     # characteristic handles on this sign
MTU = 185
MAX_SHAPES = 150                      # what fits the sign's 7280-byte buffer
STATIC, SCROLL_LEFT = 0, 3
WIDTH = 96
LETTER, WORD, SECTION = 3, 6, 14      # gaps, in dots. 2 can't be made.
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


def _rows(ch, table=GLYPHS):
    """Sixteen strings of seven, '1' for lit."""
    return [format(b, "08b")[:7] for b in bytes.fromhex(table[ch])]


def _trim(rows):
    """Cut the unlit columns off both sides."""
    lit = [i for r in rows for i, d in enumerate(r) if d == "1"]
    return [r[min(lit):max(lit) + 1] for r in rows] if lit else rows


def _cell(rows):
    """Rows of up to 16 dots -> 32 bytes."""
    return b"".join(int(r.ljust(16, "0"), 2).to_bytes(2, "big") for r in rows)


def _slim(ch):
    """A letter at most six dots wide, so two share a shape. M and W can't."""
    rows = _trim(_rows(ch, NARROW if ch in NARROW else GLYPHS))
    if len(rows[0]) == 7 and ch not in "MW":
        rows = [r[:3] + r[4:] for r in rows]
    return rows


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


def clean(text):
    return "".join(c if c in GLYPHS or c in EMOJI else "?" for c in str(text).upper())


def _spacer(gap):
    """Black shapes that leave this many dark dots between their neighbours."""
    if gap <= 1:
        return []                             # the sign leaves one by itself
    count = 1
    while gap - count - 1 > 16 * count:
        count += 1
    ink = max(count, gap - count - 1)
    widths = [ink // count + (i < ink % count) for i in range(count)]
    return [((0, 0, 0), ["1" * w] * 16) for w in widths]


def compose(parts, slim=True, letter=LETTER, word=WORD):
    """[(color name, text)] -> [(rgb, rows)], ready for the sign to butt
    together. One space is a word gap, two or more a section gap."""
    out, shape, spaces = [], None, 0
    for name, text in parts:
        rgb = COLORS[name]
        for ch in clean(text):
            if ch == " ":
                spaces += 1
                continue
            gap = (letter, word)[spaces] if spaces < 2 else SECTION
            spaces = 0
            if ch in EMOJI:                   # its own shapes, its own colors
                if shape:
                    out += [shape] + _spacer(max(gap, LETTER))
                    shape = None
                elif out:
                    out += _spacer(max(gap, LETTER))
                out += EMOJI[ch]
                continue
            rows = _slim(ch) if slim else _trim(_rows(ch))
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


def cut(rows, rgb):
    """Split a wide drawing into shapes the sign will put back together: only
    at blank columns, and never at a gap of two, which it can't leave."""
    lit = [any(r[x] == "1" for r in rows) for x in range(len(rows[0]))]
    best = {len(lit): (0, [])}                # start -> (twos, [(end, blanks)])
    for a in reversed(range(len(lit))):
        if not lit[a]:
            continue
        for end in range(a + 1, min(a + 16, len(lit)) + 1):
            if not lit[end - 1] or (end < len(lit) and lit[end]):
                continue
            b = next((x for x in range(end, len(lit)) if lit[x]), len(lit))
            if b in best:
                twos = best[b][0] + (b - end == 2)
                plan = [(end, b - end)] + best[b][1]
                if a not in best or (twos, len(plan)) < (best[a][0], len(best[a][1])):
                    best[a] = twos, plan
    if 0 not in best:
        raise ValueError("nowhere to cut")
    out, a = [], 0
    for end, blank in best[0][1]:
        out.append((rgb, [r[a:end] for r in rows]))
        a = end + blank
        if a < len(lit):
            out += _spacer(blank)
    return out


class Picture(list):
    """Parts, for anything that wants words, that already know how to look."""

    def __init__(self, parts, shapes):
        super().__init__(parts)
        self.shapes = shapes


MARKS = ":-.,'!\u00b0"


def pairs(part):
    """Tighter still text: letters two dots apart, one either side of a mark.

    The sign can't leave two dots between shapes, only inside one, so this is
    for words of one or two characters, like the clock's. None otherwise.
    """
    name, text = part
    if any(c in EMOJI for c in text):
        return None
    words = []
    for word in clean(text).split():
        runs = [""]
        for ch in word:
            if ch in MARKS:
                runs += [ch, ""]
            else:
                runs[-1] += ch
        words.append([r for r in runs if r])
    if any(len(r) > 2 for w in words for r in w):
        return None
    out = []
    for word in words:
        out += _spacer(5) if out else []
        for run in word:
            rows = [_trim(_rows(ch)) for ch in run]
            out.append((COLORS[name], ["00".join(r) for r in zip(*rows)]))
    return out


def width(shapes):
    return sum(len(rows[0]) for _, rows in shapes) + max(0, len(shapes) - 1)


def layout(parts):
    """Still text: the first part at the left edge, the last at the right, a
    lone one in the middle. None if it can't fit."""
    parts = [(n, t.strip()) for n, t in parts if clean(t).strip()]
    if parts:
        tight = [pairs(p) or compose([p], False, LETTER, 5) for p in parts]
        if len(parts) == 1 and pairs(parts[0]):
            side = (WIDTH - width(tight[0])) // 2
            if side >= 0:
                return (_spacer(side + 1) if side > 1 else []) + tight[0]
        if len(parts) == 2:
            room = WIDTH - width(tight[0]) - width(tight[1])
            if room > 3:
                return tight[0] + _spacer(room) + tight[1]
    for letter, word in ((LETTER, 5), (1, 4)):
        left = compose(parts[:-1] or parts, False, letter, word)
        if len(parts) == 1:
            side = (WIDTH - width(left)) // 2
            if side >= 0:
                return (_spacer(side + 1) if side > 1 else []) + left
            continue
        right = compose(parts[-1:], False, letter, word)
        room = WIDTH - width(left) - width(right)
        if parts and room > 3:
            return left + _spacer(room) + right
    return None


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
        for i in range(0, len(data), MTU - 3):
            self._put(DAT, data[i:i + MTU - 3])
        self._put(CTL, b"\x0a\x03" + head)
        self._reply(4, "finish")

    def brightness(self, level):
        """0-100. From python-spotled; the phone recording didn't cover it."""
        self.serial += 1
        self.upload(packet(self.serial, _block(14, bytes([level]))))

    def show(self, items, **kw):
        for content in encode(items, **kw):
            self.serial += 1
            self.upload(packet(self.serial, content))


def arrange(parts, still=False):
    """(shapes, still) as they'll go to the sign."""
    shapes = getattr(parts, "shapes", None)
    if shapes:
        return shapes, True
    if still:
        shapes = layout(parts)
        if shapes:
            return shapes, True
    return compose(parts), False              # too long to stand still


def preview(parts, still=False):
    """The same arrangement as plain data, placed the way the sign places it:
    one blank column between shapes. Black shapes are only gaps."""
    shapes, still = arrange(parts, still)
    out, x = [], 0
    for rgb, rows in shapes[:MAX_SHAPES]:
        if any(rgb):
            out.append({"x": x, "color": "#%02x%02x%02x" % tuple(rgb), "rows": rows})
        x += len(rows[0]) + 1
    return {"still": still, "width": max(0, x - 1), "shapes": out}


def show(address, parts, still=False, speed=50, brightness=None, tries=4):
    """parts = [(color name, text), ...]. Raises OSError if it didn't land."""
    shapes, still = arrange(parts, still)
    items = _items(shapes)
    if not items:
        raise ValueError("nothing to show")
    if not ADDRESS.fullmatch(address or ""):
        raise SignError("SIGN_ADDR is not a Bluetooth address: %r" % address)
    for left in reversed(range(tries)):
        try:
            return _send(address, items, still, speed, brightness)
        except OSError:
            # A connection often fails to take the first time. Linux reports
            # that as "Function not implemented", which it isn't.
            if not left:
                raise
            time.sleep(2)


def _send(address, items, still, speed, brightness):
    sock = _dial(address)
    try:
        link = Link(sock)
        link.open()
        if brightness is not None:
            try:
                link.brightness(max(0, min(100, brightness)))
            except SignError as e:       # a bright sign beats a blank one
                print("brightness: %s" % e, file=sys.stderr)
        link.show(items, still=still, speed=speed)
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
