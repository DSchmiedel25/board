#!/usr/bin/env python3
"""Can a phone read a QR code off the Pixoo? Stop pixoo first, or it draws over it.

    sudo systemctl stop pixoo; python3 qrtest.py; sudo systemctl start pixoo

The code holds HTTP://JELLYFIN.LOCAL, the smallest kind there is: 21 squares
across, two dots each, with the full white border around it.
"""
import time

from PIL import Image

import board

CODE = ("1fc97f 104e41 17595d 174b5d 17445d 104341 1fd57f 001a00 1dfec4 1a8adf 0aff30 "
        "171210 01ef01 0014e1 1fd00c 105277 1756d8 17410e 175c1d 105f87 1fdce9")


def picture():
    img = Image.new("RGB", (64, 64), "white")
    for y, row in enumerate(CODE.split()):
        for x in range(21):
            if int(row, 16) >> (20 - x) & 1:
                img.paste("black", (11 + 2 * x, 11 + 2 * y, 13 + 2 * x, 13 + 2 * y))
    return img


def main():
    dev = board.connect()
    for name, brightness in (("A", 60), ("B", 25), ("C", 8)):
        dev.set_brightness(brightness)
        dev.push_image(picture())
        print("%s: brightness %d%%. Point your phone's camera at it for 30 seconds." % (
            name, brightness), flush=True)
        time.sleep(30)


if __name__ == "__main__":
    main()
