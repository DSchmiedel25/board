"""
signpages.py — long text on the LED sign as screens of two small lines that
take turns, for anyone who'd rather not wait for it to scroll by.
"""

import signlink
from signfont import SMALL

CAN = ("news", "playing", "stocks", "nascar", "dirt")     # cards that may
ACROSS = 16                           # small letters in a line
HOLD = 3000                           # ms for each screen
MOST = 8                              # screens; each is 4.6 KB to send


def _lines(parts):
    """[[(rgb, letter), ...], ...], broken between words. Two spaces or more
    end a line, the way they part one thing from the next when it scrolls."""
    lines, line, word, spaces = [], [], [], 0

    def end_word():
        nonlocal line, word
        while word:
            room = ACROSS - len(line) - bool(line)
            if len(word) <= room:
                line += ([(None, " ")] if line else []) + word
                word = []
            elif line:
                end_line()
            else:                         # longer than the sign is wide
                line, word = word[:ACROSS], word[ACROSS:]

    def end_line():
        nonlocal line
        if line:
            lines.append(line)
        line = []
    for name, text in parts:
        rgb = signlink.rgb_of(name)
        for ch in text.upper():
            if ch.isspace():
                end_word()
                spaces += 1
                if spaces == 2:
                    end_line()
                continue
            spaces = 0
            if ch in SMALL:
                word.append((rgb, ch))
    end_word()
    end_line()
    return lines


def _draw(line):
    """Seven rows tall, as columns of (r, g, b), in the middle of the sign."""
    out = []
    for i, (rgb, ch) in enumerate(line):
        rows = [format(b, "05b") for b in bytes.fromhex(SMALL[ch])]
        out += ([[signlink.DARK] * 7] if i else []) + [
            [rgb if r[x] == "1" else signlink.DARK for r in rows] for x in range(5)]
    left = (signlink.WIDTH - len(out)) // 2
    empty = [signlink.DARK] * 7
    return [empty] * left + out + [empty] * (signlink.WIDTH - len(out) - left)


def turn(parts):
    """The parts as screens, or unchanged if there's nothing to draw."""
    lines = _lines(parts)[:2 * MOST]
    if not lines:
        return parts
    frames = []
    for i in range(0, len(lines), 2):
        top, bottom = (_draw(x) for x in (lines[i:i + 2] + [[]])[:2])
        gap = [signlink.DARK]
        frames.append([a + gap * 2 + b if len(lines) > i + 1 else gap * 4 + a + gap * 5
                       for a, b in zip(top, bottom)])
    got = signlink.Picture(parts, frames[0], frames if len(frames) > 1 else None, HOLD, always=True)
    got.seconds = len(frames) * HOLD / 1000 if len(frames) > 1 else 0
    return got
