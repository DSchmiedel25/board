"""
pixoohome.py — Pixoo screens for the house: today's plans, the Pi's health and
holidays. board.py hands itself in, so this only has to know how to draw.
"""

import datetime as dt
import math
import os
import random

from PIL import Image, ImageDraw

import agenda
import safefile
import signhome
import signholiday
import signlink
import signpower

NIGHT = (6, 6, 16)
FRAMES, FRAME_MS = 12, 160


def _sign(data_dir):
    try:
        doc = safefile.read(os.path.join(data_dir, "sign.json"))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def _fit(b, text, room):
    """As much as fits, broken at a word if there's one to break at."""
    text = "".join(c for c in signhome.plain(text) if c not in "'&")
    if b.text_width(text, 1) <= room:
        return text
    while text and b.text_width(text, 1) > room:
        text = text[:-1]
    head, space, _ = text.rpartition(" ")
    return head if space and len(head) > 5 else text.strip()


# ---------------------------------------------------------------- today

def plans(data_dir, now):
    """[(kind, when, what)]: reminders due, then what's left of today, then
    tomorrow if there's room."""
    out = [("chore", "", c["name"]) for c, _ in signhome.due(_sign(data_dir), now)]
    for at, title, all_day in agenda.events(now):
        ahead = (at.date() - now.date()).days
        if ahead > 1:
            break
        out.append(("today" if not ahead else "tomorrow",
                    "" if all_day else at.strftime("%-I:%M"), title))
    return out


def today_screen(b, data_dir, now):
    img, d = b.canvas()
    found = plans(data_dir, now)
    first = "TODAY" if any(k != "tomorrow" for k, _, _ in found) or not found else "TOMORROW"
    b.draw_bar(d, b.SODIUM, first, b.LOAM)
    if not found:
        b.draw_centered(d, "NOTHING", 28, b.SLATE, 1)
        b.draw_centered(d, "PLANNED", 38, b.SLATE, 1)
        return img
    y, said = 20, first == "TOMORROW"
    for kind, when, what in found:
        if kind == "tomorrow" and not said:
            if y > 48:
                break
            b.draw_text(d, "TOMORROW", 2, y + 1, b.SLATE, 1)
            y, said = y + 9, True
        if y > 57:
            break
        if kind == "chore":
            d.rectangle([2, y, 6, y + 4], outline=b.SODIUM)
            x = 9
        elif when:
            b.draw_text(d, when, 2, y, b.SODIUM, 1)
            x = 2 + b.text_width(when, 1) + 4
        else:
            x = 2
        b.draw_text(d, _fit(b, what, 63 - x), x, y, b.DUST, 1)
        y += 9
    return img


# ---------------------------------------------------------------- the Pi

def pi_screen(b, sysnet):
    s = sysnet or {}
    img, d = b.canvas()
    ill = signhome.troubles(s)
    b.draw_bar(d, b.RED if ill else b.GREEN, "PI" if ill else "PI OK", b.DUST if ill else b.LOAM)
    rows = []
    if s.get("temp_c"):
        rows.append(("TEMP", "%dC" % round(s["temp_c"]), s["temp_c"] / 90, s["temp_c"] >= signhome.HOT))
    for x in s.get("disks") or []:
        main = x["mount"] == "/"
        name = "DISK" if main else signhome.plain(x["mount"].rstrip("/").split("/")[-1])[:6]
        rows.append((name, "GONE" if x.get("missing") else "%d%%" % x["pct"], 0 if x.get("missing") else x["pct"] / 100,
                     x.get("missing") or x["pct"] >= (signhome.FULL if main else signhome.PACKED)))
    if s.get("mem"):
        rows.append(("MEMORY", "%d%%" % s["mem"]["pct"], s["mem"]["pct"] / 100, False))
    if not rows:
        b.draw_centered(d, "NO READINGS", 34, b.SLATE, 1)
        return img
    other = [words for kind, words in ill if kind in ("power", "internet", "tailscale")]
    if other:
        words = {"PI POWER IS LOW": "LOW POWER", "INTERNET IS DOWN": "NO INTERNET", "TAILSCALE IS OFF": "NO TAILSCALE"}
        b.draw_centered(d, words[other[0]], 57, b.RED, 1)
    y = 20
    for name, value, share, bad in rows[:3 if other else 4]:
        b.draw_text(d, name, 2, y, b.DUST, 1)
        b.draw_text(d, value, 62 - b.text_width(value, 1), y, b.RED if bad else b.DUST, 1)
        d.rectangle([2, y + 6, 61, y + 7], fill=b.RAIL)
        if share > 0:
            d.rectangle([2, y + 6, 2 + round(59 * min(1, share)), y + 7], fill=b.RED if bad else b.GREEN)
        y += 11
    return img


def power_now(data_dir, now):
    try:
        return signpower.read(safefile.read(os.path.join(data_dir, "power.json")), now)
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- holidays

def holiday_now(data_dir, now):
    saved = (_sign(data_dir).get("settings") or {}).get("holidays")
    return signholiday.today(now, signholiday.choices(saved))


def _burst(d, x, y, age, color):
    """One firework: a rising spark, then a ring that spreads and fades."""
    if age < 0:
        if age > -4:
            d.point([(x, y - age * 7), (x, y - age * 7 + 1)], fill=(255, 220, 150))
        return
    if age > 8:
        return
    dimmer = min(1, 1.3 - age / 8)
    for i in range(16):
        a = i * math.tau / 16
        for back in (0, 2, 4):
            r = 2 + age * 2.4 - back
            if r > 0:
                shade = tuple(int(c * dimmer * (1 - back * .2)) for c in color)
                d.point((round(x + r * math.cos(a)), round(y + r * math.sin(a) + age * age * .12)), fill=shade)


def fireworks(b, colors, words=(), frames=FRAMES * 2):
    """A loop of fireworks, with words under it if there are any."""
    rnd, out = random.Random(7), []
    shows = [(rnd.randint(10, 54), rnd.randint(10, 24 if words else 40), (i * frames) // 9,
              colors[i % len(colors)]) for i in range(9)]
    for f in range(frames):
        img = Image.new("RGB", (64, 64), NIGHT)
        d = ImageDraw.Draw(img)
        for x, y, start, color in shows:
            _burst(d, x, y, (f - start + 3) % frames - 3, color)
        for i, line in enumerate(words):
            b.draw_centered(d, line, 64 - 10 * (len(words) - i), (255, 255, 255), 1)
        out.append(img)
    return out, 110


def holiday_screen(b, found):
    """The day's picture, large, with something falling behind it."""
    if not found:
        img, d = b.canvas()
        b.draw_centered(d, "NO HOLIDAY", 30, b.SLATE, 1)
        return img
    _key, names, picture, words = found
    colors = [signlink.rgb_of(c) for c in names]
    lines = [_fit(b, w, 62) for w in (signhome.wrap(words, 13) or ()) if w] if words else []
    if picture == "fireworks":
        return fireworks(b, colors, lines)
    art, rnd, out = signholiday.art(picture), random.Random(3), []
    size, top = 3, 1 if lines else 8
    if lines:
        size = 2 if len(lines) > 1 else 3
        top = 4 if size == 2 else 1
    flakes = [(rnd.randrange(64), rnd.randrange(64), rnd.choice((1, 2)), rnd.randrange(len(colors))) for _ in range(22)]
    snow = picture == "tree"
    for f in range(FRAMES * (2 if snow else 1)):
        img = Image.new("RGB", (64, 64), NIGHT)
        d = ImageDraw.Draw(img)
        whole = FRAMES * (2 if snow else 1)
        for x, y, turns, c in flakes:                    # comes back to where it began
            at = (y + round(64 * turns * f / whole)) % 64
            d.point((x, at), fill=(150, 160, 190) if snow else tuple(v // 2 for v in colors[c]))
        left = (64 - 13 * size) // 2
        for y, row in enumerate(art):
            for x, dot in enumerate(row):
                if not dot:
                    continue
                if snow and dot != signlink.rgb_of("#10c020") and y < 14 and (x + y + f // 3) % 3 == 0:
                    dot = tuple(v // 4 for v in dot)      # the lights take turns
                d.rectangle([left + x * size, top + y * size,
                             left + x * size + size - 1, top + y * size + size - 1], fill=dot)
        for i, line in enumerate(lines):
            y = 64 - 11 * (len(lines) - i) + 2
            b.draw_centered(d, line, y, colors[i % len(colors)], 1)
        out.append(img)
    return out, FRAME_MS


def party_picture(b, year, left):
    """The last minute of the year: just the seconds, as big as they go."""
    img = Image.new("RGB", (64, 64), NIGHT)
    d = ImageDraw.Draw(img)
    text = str(max(1, math.ceil(left)))
    hot = left <= 10
    size = 6 if hot and len(text) == 1 else 5 if hot else 4
    b.draw_centered(d, str(year), 8, signlink.rgb_of("yellow"), 1)
    b.draw_centered(d, text, (64 - b.text_height(size)) // 2 + 5,
                    ((255, 60, 60), (255, 200, 0), (0, 255, 255))[int(left) % 3] if hot else (255, 255, 255), size)
    d.arc([1, 1, 62, 62], -90, -90 + max(3, 360 * min(1, left / signholiday.LAST)),
          fill=signlink.rgb_of("yellow"), width=1)
    return img
