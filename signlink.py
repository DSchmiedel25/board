"""
signlink.py — text on the VEVOR S1696 / SpotLED 96x16 Bluetooth sign.

    python3 signlink.py "yellow:CAUTION" "white: LAP 42   "
    python3 signlink.py --still "green:HELLO"

Standard library only. The protocol was worked out from a recording of the
phone app, and three things about it are easy to break:

  - It speaks plain ATT over an L2CAP socket instead of going through BlueZ
    and bleak, because the connection has to ask for a 185-byte MTU like the
    phone does. Through bleak the sign accepted every upload, reported no
    error, and played none of them.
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

from signfont import GLYPHS

CTL, DAT = 77, 80                     # characteristic handles on this sign
MTU = 185
MAX_CHARS = 150                       # what fits the sign's 7280-byte buffer
STATIC, SCROLL_LEFT = 0, 3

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


def glyph(ch):
    """32 bytes: a 16x16 cell whose left half holds the letter."""
    rows = bytes.fromhex(GLYPHS[ch])
    return bytes(2) + b"".join(bytes([r, 0]) for r in rows) + bytes(2)


def shapes(message):
    return _block(5, struct.pack(">H", len(message))) + b"".join(
        _block(13, struct.pack(">BHHHB", 1, 16, 16, ord(c), 32) + glyph(c))
        for c in message)


def words(message, colors, still=False, speed=50):
    out = _block(4, struct.pack(">HB", len(message), 1))
    for ch, rgb in zip(message, colors):
        out += _block(2, bytes(rgb)) + _block(3, struct.pack(">H", ord(ch)))
    out += _block(7, struct.pack(">BH", 0, 200))
    if not still:
        out += _block(9, bytes([speed]))
    return out + _block(8, bytes([STATIC if still else SCROLL_LEFT]))


def flatten(parts):
    """[(color name, text)] -> message, one colour per letter. Cut to fit."""
    message, colors = "", []
    for name, text in parts:
        for ch in str(text).upper():
            message += ch if ch in GLYPHS else "?"
            colors.append(COLORS[name])
    return message[:MAX_CHARS], colors[:MAX_CHARS]


# ---------------------------------------------------------------- bluetooth

def _dial(address, timeout=20):
    if not re.fullmatch(r"([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}", address or ""):
        raise SignError("SIGN_ADDR is not a Bluetooth address: %r" % address)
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

    def show(self, message, colors, **kw):
        for content in (shapes(message), words(message, colors, **kw)):
            self.serial += 1
            self.upload(packet(self.serial, content))


def show(address, parts, still=False, speed=50, brightness=None):
    """parts = [(color name, text), ...]. Raises OSError if it didn't land."""
    message, colors = flatten(parts)
    if not message:
        raise ValueError("nothing to show")
    sock = _dial(address)
    try:
        link = Link(sock)
        link.open()
        if brightness is not None:
            try:
                link.brightness(max(0, min(100, brightness)))
            except SignError as e:       # a bright sign beats a blank one
                print("brightness: %s" % e, file=sys.stderr)
        link.show(message, colors, still=still, speed=speed)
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
