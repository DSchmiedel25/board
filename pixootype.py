"""
pixootype.py — lettering for the Pixoo, drawn dot by dot.

At 64 dots a normal font turns to gray fuzz, since its strokes fall between the
LEDs. Here every stroke is whole dots, fully lit. Letters are as wide as they
need to be, in upper and lower case.

The small letters are drawn below. Headings and big numbers are Adobe's bold
Helvetica screen fonts, in fonts/ with their notice, drawn the same way.
"""

import functools
import os
import re
import unicodedata

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))

# Seven rows from the top of a capital to the line, then two below it.
_SMALL = r"""
A .##. #..# #..# #### #..# #..# #..#
B ###. #..# #..# ###. #..# #..# ###.
C .##. #..# #... #... #... #..# .##.
D ###. #..# #..# #..# #..# #..# ###.
E #### #... #... ###. #... #... ####
F #### #... #... ###. #... #... #...
G .##. #..# #... #.## #..# #..# .##.
H #..# #..# #..# #### #..# #..# #..#
I # # # # # # #
J ..# ..# ..# ..# ..# #.# .#.
K #..# #..# #.#. ##.. #.#. #..# #..#
L #.. #.. #.. #.. #.. #.. ###
M #...# ##.## #.#.# #.#.# #...# #...# #...#
N #..# ##.# ##.# #.## #.## #..# #..#
O .##. #..# #..# #..# #..# #..# .##.
P ###. #..# #..# ###. #... #... #...
Q .##. #..# #..# #..# #..# #.## .### ...#
R ###. #..# #..# ###. #.#. #..# #..#
S .### #... #... .##. ...# ...# ###.
T ##### ..#.. ..#.. ..#.. ..#.. ..#.. ..#..
U #..# #..# #..# #..# #..# #..# .##.
V #...# #...# #...# .#.#. .#.#. ..#.. ..#..
W #...# #...# #...# #.#.# #.#.# ##.## #...#
X #..# #..# #..# .##. #..# #..# #..#
Y #...# #...# .#.#. ..#.. ..#.. ..#.. ..#..
Z #### ...# ..#. ..#. .#.. #... ####
a .... .... .##. ...# .### #..# .###
b #... #... ###. #..# #..# #..# ###.
c ... ... .## #.. #.. #.. .##
d ...# ...# .### #..# #..# #..# .###
e .... .... .##. #..# #### #... .###
f .## #.. ### #.. #.. #.. #..
g .... .... .### #..# #..# #..# .### ...# .##.
h #... #... ###. #..# #..# #..# #..#
i # . # # # # #
j .# .. .# .# .# .# .# .# #.
k #... #... #..# #.#. ##.. #.#. #..#
l # # # # # # #
m ..... ..... ##.#. #.#.# #.#.# #.#.# #.#.#
n .... .... ###. #..# #..# #..# #..#
o .... .... .##. #..# #..# #..# .##.
p .... .... ###. #..# #..# #..# ###. #... #...
q .... .... .### #..# #..# #..# .### ...# ...#
r ... ... #.# ##. #.. #.. #..
s ... ... .## #.. .#. ..# ##.
t #.. #.. ### #.. #.. #.. .##
u .... .... #..# #..# #..# #..# .###
v ..... ..... #...# #...# .#.#. .#.#. ..#..
w ..... ..... #.#.# #.#.# #.#.# #.#.# .#.#.
x ... ... #.# #.# .#. #.# #.#
y .... .... #..# #..# #..# #..# .### ...# .##.
z .... .... #### ..#. .#.. #... ####
0 .##. #..# #..# #..# #..# #..# .##.
1 .# ## .# .# .# .# .#
2 .##. #..# ...# ..#. .#.. #... ####
3 .##. #..# ...# .##. ...# #..# .##.
4 ..#. .##. #.#. #.#. #### ..#. ..#.
5 #### #... ###. ...# ...# #..# .##.
6 .##. #... #... ###. #..# #..# .##.
7 #### ...# ...# ..#. ..#. .#.. .#..
8 .##. #..# #..# .##. #..# #..# .##.
9 .##. #..# #..# .### ...# ...# .##.
. . . . . . . #
, .. .. .. .. .. .. .# #.
: . . # . . . #
; .. .. .# .. .. .. .# #.
! # # # # # . #
? .##. #..# ...# ..#. .#.. .... .#..
' # # . . . . .
" #.# #.# ... ... ... ... ...
- ... ... ... ### ... ... ...
+ ... ... .#. ### .#. ... ...
= ... ... ### ... ### ... ...
/ ..# ..# .#. .#. .#. #.. #..
% ##..# ##.#. ...#. ..#.. .#... .#.## #..##
& .#.. #.#. #.#. .#.. #.## #..# .###
( .# #. #. #. #. #. .#
) #. .# .# .# .# .# #.
# .#.#. .#.#. ##### .#.#. ##### .#.#. .#.#.
* ... #.# .#. #.# ... ... ...
@ .###. #...# #.### #.#.# #.### #.... .###.
_ .... .... .... .... .... .... ####
$ ..#.. .#### #.#.. .###. ..#.# ####. ..#..
° .#. #.# .#. ... ... ... ...
• .. .. .. ## ## .. ..
– .... .... .... #### .... .... ....
"""

# Capitals six rows tall, for messages. Everything the LED sign can say.
_TINY = r"""
A .##. #..# #..# #### #..# #..#
B ###. #..# ###. #..# #..# ###.
C .##. #..# #... #... #..# .##.
D ###. #..# #..# #..# #..# ###.
E ### #.. ##. #.. #.. ###
F ### #.. ##. #.. #.. #..
G .### #... #.## #..# #..# .###
H #..# #..# #### #..# #..# #..#
I # # # # # #
J ..# ..# ..# ..# #.# .#.
K #..# #.#. ##.. ##.. #.#. #..#
L #.. #.. #.. #.. #.. ###
M #...# ##.## #.#.# #.#.# #...# #...#
N #..# ##.# ##.# #.## #.## #..#
O .##. #..# #..# #..# #..# .##.
P ###. #..# #..# ###. #... #...
Q .##. #..# #..# #..# #.## .### ...#
R ###. #..# #..# ###. #.#. #..#
S .### #... .##. ...# ...# ###.
T ### .#. .#. .#. .#. .#.
U #..# #..# #..# #..# #..# .##.
V #...# #...# #...# .#.#. .#.#. ..#..
W #...# #...# #.#.# #.#.# #.#.# .#.#.
X #..# #..# .##. .##. #..# #..#
Y #.# #.# #.# .#. .#. .#.
Z #### ...# ..#. .#.. #... ####
0 .##. #..# #..# #..# #..# .##.
1 .# ## .# .# .# .#
2 .##. #..# ..#. .#.. #... ####
3 ###. ...# .##. ...# ...# ###.
4 #..# #..# #### ...# ...# ...#
5 #### #... ###. ...# ...# ###.
6 .##. #... ###. #..# #..# .##.
7 #### ...# ..#. ..#. .#.. .#..
8 .##. #..# .##. #..# #..# .##.
9 .##. #..# #..# .### ...# .##.
. . . . . . #
, .. .. .. .. .. .# #.
: . . # . . #
; .. .. .# .. .. .# #.
! # # # # . #
? ##. ..# .#. .#. ... .#.
' # # . . . .
" #.# #.# ... ... ... ...
` #. .# .. .. .. ..
- ... ... ... ### ... ...
_ .... .... .... .... .... ####
+ ... ... .#. ### .#. ...
= ... ... ### ... ### ...
* ... #.# .#. #.# ... ...
/ ..# ..# .#. .#. #.. #..
\ #.. #.. .#. .#. ..# ..#
| # # # # # #
( .# #. #. #. #. .#
) #. .# .# .# .# #.
[ ## #. #. #. #. ##
] ## .# .# .# .# ##
{ .## .#. #.. .#. .#. .##
} ##. .#. ..# .#. .#. ##.
< ... ..# .#. #.. .#. ..#
> ... #.. .#. ..# .#. #..
^ .#. #.# ... ... ... ...
~ .... .... .#.# #.#. .... ....
# .#.#. ##### .#.#. .#.#. ##### .#.#.
$ .### #.#. .##. .#.# ###. .#..
% #..# ...# ..#. .#.. #... #..#
& .#.. #.#. .#.. #.## #.#. .#.#
@ .###. #...# #.### #.### #.... .###.
° .#. #.# .#. ... ... ...
"""


@functools.lru_cache(maxsize=None)
def _face(name):
    """{letter: (step to the next, [(x, y) lit, from the line's start])}"""
    out = {}
    if name in ("small", "tiny"):
        base = 6 if name == "small" else 5
        for line in (_SMALL if name == "small" else _TINY).strip().split("\n"):
            ch, *rows = line.split(" ")
            out[ch] = len(rows[0]) + 1, [(x, y - base) for y, row in enumerate(rows) for x, dot in enumerate(row) if dot == "#"]
        out[" "] = 3, []
        return out
    with open(os.path.join(HERE, "fonts", name + ".bdf"), encoding="utf-8") as f:
        text = f.read()
    for m in re.finditer(r"ENCODING (\d+)\n.*?DWIDTH (\d+).*?BBX (\S+) (\S+) (\S+) (\S+)\nBITMAP\n(.*?)ENDCHAR", text, re.S):
        w, h, left, low = (int(m[i]) for i in range(3, 7))
        dots = []
        for y, row in enumerate(m[7].split()):
            bits, size = int(row, 16), len(row) * 4
            dots += [(left + x, y - low - h + 1) for x in range(w) if bits >> (size - 1 - x) & 1]
        out[chr(int(m[1]))] = int(m[2]), dots
    return out


def _letters(text, name):
    """The letters this face has, with accents dropped if it must."""
    face, out = _face(name), []
    for ch in str(text).replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"').replace("\u2014", "-"):
        if ch not in face:
            ch = unicodedata.normalize("NFKD", ch)[0]
        if ch not in face and ch == "\u2013":
            ch = "-"
        if ch in face:
            out.append(face[ch])
    return out


@functools.lru_cache(maxsize=512)
def _set(text, name):
    """([(letter's start, its dots)], dots across). Letters that would touch,
    even at a corner, are moved one apart."""
    out, x, edge = [], 0, {}                  # edge: row -> last lit dot so far
    for step, lit in _letters(text, name):
        if edge and lit and any(x + dx - edge.get(dy + near, -9) < 2 for dx, dy in lit for near in (-1, 0, 1)):
            x += 1
        out.append((x, lit))
        if lit:
            edge = {}
        for dx, dy in lit:
            edge[dy] = max(edge.get(dy, -9), x + dx)
        x += step
    return out, max(0, x - 1)


def wide(text, name="small"):
    return _set(text, name)[1]


@functools.lru_cache(maxsize=256)
def mask(text, name="small"):
    """(picture of the letters, how far down it the line is)"""
    up, down = (9, 3) if name in ("small", "tiny") else (26, 7)
    img = Image.new("1", (max(1, wide(text, name) + 3), up + down))
    dots = img.load()
    for x, lit in _set(text, name)[0]:
        for dx, dy in lit:
            if 0 <= x + 1 + dx < img.width and 0 <= up + dy - 1 < img.height:
                dots[x + 1 + dx, up + dy - 1] = 1
    return img, up
