"""
pictest.py — does the sign's picture mode work? One color per dot, not per shape.

    sudo systemctl stop ticker
    python3 pictest.py
    sudo systemctl start ticker

Shows four versions of one picture, ten seconds each. Every version has its
own number on the left. A flashing play icon means that one was rejected.
"""

import struct
import time

from config import SIGN_ADDR
from signlink import MTU, SMALL, Link, _block, _dial, packet

W, H = 96, 16
PIZZA = """
.BBBBBBBBBBBBB.
BbbbbbbbbbbbbbB
BBBBBBBBBBBBBBB
.YYYYYYYYYYYYY.
.YYRRYYYYYYYYY.
..YRRYYYYRRYY..
..YYYYYYYRRYY..
...YYYGYYYYY...
...YYYYYYYYY...
....YYRRYYY....
....YYRRYYG....
.....YYYYY.....
.....YYYYY.....
......YYY......
......YYY......
.......Y.......
""".split()
INK = {"B": (150, 60, 0), "b": (230, 120, 20), "Y": (255, 190, 0),
       "R": (255, 0, 0), "G": (0, 160, 0)}


def picture(number):
    px = [[(0, 0, 0)] * W for _ in range(H)]
    for y, b in enumerate(bytes.fromhex(SMALL[str(number)])):
        for x in range(5):
            if b >> (4 - x) & 1:
                px[y + 4][x + 1] = (255, 255, 255)
    for i, rgb in enumerate(((255, 0, 0), (0, 255, 0), (0, 0, 255))):
        for y in range(H):
            for x in range(6):
                px[y][10 + i * 8 + x] = rgb
    for y, row in enumerate(PIZZA):
        for x, c in enumerate(row):
            if c in INK:
                px[y][38 + x] = INK[c]
    for x in range(36):                                   # rainbow
        part, f = divmod(x / 6, 1)
        up, down = int(255 * f), int(255 * (1 - f))
        rgb = [(255, up, 0), (down, 255, 0), (0, 255, up),
               (0, down, 255), (up, 0, 255), (255, 0, down)][int(part) % 6]
        for y in range(H):
            px[y][58 + x] = rgb
    return px


def frame(px, depth):
    if depth == 1:
        body = b"".join(int("".join("1" if any(c) else "0" for c in row), 2)
                        .to_bytes(W // 8, "big") for row in px)
    else:
        body = b"".join(bytes(c) for row in px for c in row)
    return _block(96, struct.pack(">HHB", W, H, depth) + body)


def program(px, depth, speed):
    out = _block(11, struct.pack(">H", 1)) + frame(px, depth)
    out += _block(7, struct.pack(">BH", 0, 1000))
    if speed:
        out += _block(9, b"\x00")
    return out + _block(8, b"\x00")


TESTS = [("one color", 1, True), ("full color", 24, True),
         ("full color, no speed", 24, False), ("full color, other depth", 255, True)]


def main():
    for tries in range(4):
        try:
            sock = _dial(SIGN_ADDR)
            break
        except OSError as e:
            print("connecting:", e)
            time.sleep(2)
    else:
        return
    try:
        link = Link(sock)
        link.open()
        for n, (name, depth, speed) in enumerate(TESTS, 1):
            print("TEST %d: %s" % (n, name), flush=True)
            link.serial += 1
            try:
                link.upload(packet(link.serial, program(picture(n), depth, speed)))
                print("  accepted", flush=True)
            except OSError as e:
                print("  %s" % e, flush=True)
            time.sleep(10)
    finally:
        sock.close()
    print("All done. MTU was", MTU)


if __name__ == "__main__":
    main()
