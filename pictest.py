"""
pictest.py — can the sign scroll in full color?

    sudo systemctl stop ticker
    python3 pictest.py
    sudo systemctl start ticker

Sends one long message as a row of pictures, twice, at different speeds. It
should glide by smoothly with full-color emoji. What could go wrong: it jumps
from picture to picture, leaves seams, or shows the flashing play icon.
"""

import time

import signlink
from config import SIGN_ADDR

MESSAGE = [("purple", "LOVE YOU \u2764 "), ("white", "PIZZA TONIGHT? \U0001f355 "),
           ("cyan", "SEE YOU AT 6 \U0001f618")]


def main():
    columns = signlink.typeset(MESSAGE) + signlink.blank(signlink.SECTION)
    columns += signlink.blank(-len(columns) % signlink.WIDTH)
    frames = [columns[i:i + signlink.WIDTH] for i in range(0, len(columns), signlink.WIDTH)]
    for n, speed in enumerate((50, 80), 1):
        body = signlink.program(frames, scroll=True, speed=speed)
        print("TEST %d: speed %d, %d pictures, %d bytes" % (n, speed, len(frames), len(body)),
              flush=True)
        began = time.monotonic()
        try:
            signlink._send(SIGN_ADDR, [body])
            print("  accepted in %.1f seconds" % (time.monotonic() - began), flush=True)
        except OSError as e:
            print("  failed: %s" % e, flush=True)
        time.sleep(25)
    print("All done")


if __name__ == "__main__":
    main()
