#!/usr/bin/env python3
"""One Image: A Friendly Robot Trying to Bake Bread.

Procedurally draws a 1024x1024 cartoon: a tiny, earnest kitchen robot,
dusted in flour and wearing a tilted chef hat, proudly hoisting a wooden
board with a hilariously lopsided sourdough loaf that is bigger than it is.

Standard library only. Renders at 2x and box-downsamples for anti-aliasing,
then writes a PNG with a hand-rolled encoder.
"""

import math
import os
import struct
import sys
import zlib

S = 2                      # supersample factor
W = H = 1024
CW, CH = W * S, H * S     # canvas size


# ---------------------------------------------------------------- canvas
class Canvas:
    def __init__(self, w, h):
        self.w, self.h = w, h
        self.px = bytearray(w * h * 3)

    def set(self, x, y, c):
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.px[i], self.px[i + 1], self.px[i + 2] = c

    def blend(self, x, y, c, a):
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            ia = 1.0 - a
            self.px[i] = int(self.px[i] * ia + c[0] * a)
            self.px[i + 1] = int(self.px[i + 1] * ia + c[1] * a)
            self.px[i + 2] = int(self.px[i + 2] * ia + c[2] * a)

    def span(self, y, x0, x1, c):
        if y < 0 or y >= self.h:
            return
        x0 = max(0, x0)
        x1 = min(self.w - 1, x1)
        if x1 < x0:
            return
        row = bytes(c) * (x1 - x0 + 1)
        i = (y * self.w + x0) * 3
        self.px[i:i + len(row)] = row

    def span_blend(self, y, x0, x1, c, a):
        if y < 0 or y >= self.h:
            return
        for x in range(max(0, x0), min(self.w - 1, x1) + 1):
            self.blend(x, y, c, a)


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


# ---------------------------------------------------------------- shapes
def ellipse(cv, cx, cy, rx, ry, c, a=1.0):
    cx, cy, rx, ry = cx * S, cy * S, rx * S, ry * S
    for y in range(int(cy - ry), int(cy + ry) + 1):
        t = (y - cy) / ry
        if abs(t) > 1:
            continue
        dx = rx * math.sqrt(1 - t * t)
        if a >= 1.0:
            cv.span(y, int(cx - dx), int(cx + dx), c)
        else:
            cv.span_blend(y, int(cx - dx), int(cx + dx), c, a)


def ellipse_ring(cv, cx, cy, rx, ry, width, c):
    steps = 220
    for i in range(steps):
        t = 2 * math.pi * i / steps
        x, y = cx + rx * math.cos(t), cy + ry * math.sin(t)
        ellipse(cv, x, y, width, width, c)


def circle(cv, cx, cy, r, c, a=1.0):
    ellipse(cv, cx, cy, r, r, c, a)


def rrect(cv, x, y, w, h, r, c, a=1.0):
    """Rounded rectangle, top-left (x, y)."""
    x, y, w, h, r = x * S, y * S, w * S, h * S, r * S
    for yy in range(int(y), int(y + h) + 1):
        if yy < y + r:
            dy = (y + r) - yy
            inset = r - math.sqrt(max(0.0, r * r - dy * dy))
        elif yy > y + h - r:
            dy = yy - (y + h - r)
            inset = r - math.sqrt(max(0.0, r * r - dy * dy))
        else:
            inset = 0
        if a >= 1.0:
            cv.span(yy, int(x + inset), int(x + w - inset), c)
        else:
            cv.span_blend(yy, int(x + inset), int(x + w - inset), c, a)


def poly(cv, pts, c, a=1.0):
    pts = [(x * S, y * S) for x, y in pts]
    ys = [p[1] for p in pts]
    for y in range(int(min(ys)), int(max(ys)) + 1):
        nodes = []
        n = len(pts)
        for i in range(n):
            x1, y1 = pts[i]
            x2, y2 = pts[(i + 1) % n]
            if (y1 <= y < y2) or (y2 <= y < y1):
                nodes.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
        nodes.sort()
        for i in range(0, len(nodes) - 1, 2):
            if a >= 1.0:
                cv.span(y, int(nodes[i]), int(nodes[i + 1]), c)
            else:
                cv.span_blend(y, int(nodes[i]), int(nodes[i + 1]), c, a)


def line(cv, x1, y1, x2, y2, width, c, a=1.0):
    dist = math.hypot(x2 - x1, y2 - y1)
    steps = max(2, int(dist * S))
    for i in range(steps + 1):
        t = i / steps
        circle(cv, x1 + (x2 - x1) * t, y1 + (y2 - y1) * t, width / 2, c, a)


def bezier(cv, p0, p1, p2, width, c, a=1.0):
    steps = 90
    prev = p0
    for i in range(1, steps + 1):
        t = i / steps
        x = (1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * p1[0] + t * t * p2[0]
        y = (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * p1[1] + t * t * p2[1]
        line(cv, prev[0], prev[1], x, y, width, c, a)
        prev = (x, y)


def arc(cv, cx, cy, r, a0, a1, width, c):
    steps = 90
    prev = None
    for i in range(steps + 1):
        t = a0 + (a1 - a0) * i / steps
        p = (cx + r * math.cos(t), cy + r * math.sin(t))
        if prev:
            line(cv, prev[0], prev[1], p[0], p[1], width, c)
        prev = p


def star(cv, cx, cy, r, c):
    pts = []
    for i in range(8):
        ang = math.pi * i / 4 - math.pi / 2
        rad = r if i % 2 == 0 else r * 0.32
        pts.append((cx + rad * math.cos(ang), cy + rad * math.sin(ang)))
    poly(cv, pts, c)


# ---------------------------------------------------------------- palette
CREAM_TOP = (255, 243, 219)
CREAM_BOT = (255, 214, 170)
GLOW = (255, 252, 238)
TABLE = (196, 128, 84)
TABLE_DK = (166, 102, 62)
STEEL = (214, 226, 232)
STEEL_DK = (148, 168, 182)
STEEL_SH = (120, 142, 158)
FACE = (38, 52, 66)
EYE = (140, 240, 255)
CHEEK = (255, 150, 150)
RED = (226, 84, 84)
TEAL = (64, 170, 168)
YELLOW = (250, 196, 84)
WHITE = (255, 255, 255)
FLOUR = (255, 250, 240)
BREAD = (222, 152, 74)
BREAD_DK = (178, 106, 44)
BREAD_LT = (244, 192, 116)
CRUST_LINE = (146, 82, 34)
WOOD = (176, 118, 70)
WOOD_DK = (140, 88, 48)
INK = (74, 52, 40)


def background(cv):
    for y in range(CH):
        t = y / CH
        c = lerp(CREAM_TOP, CREAM_BOT, t)
        cv.span(y, 0, CW - 1, c)
    # big soft window glow behind the hero
    ellipse(cv, 512, 470, 430, 430, GLOW, a=0.55)
    ellipse(cv, 512, 470, 340, 340, GLOW, a=0.5)
    # bunting across the top
    cols = [RED, YELLOW, TEAL, (244, 150, 190), (130, 180, 240)]
    for row, (y0, sag) in enumerate([(26, 66), (6, 44)]):
        prev = None
        for i in range(61):
            x = -20 + i * (1064 / 60)
            y = y0 + sag * math.sin(math.pi * i / 60)
            if prev:
                line(cv, prev[0], prev[1], x, y, 4, (170, 130, 100))
            prev = (x, y)
        for k in range(9):
            x = 40 + k * 118 + row * 56
            if x > 1000:
                continue
            y = y0 + sag * math.sin(math.pi * (x + 20) / 1064)
            poly(cv, [(x - 34, y), (x + 34, y + 4), (x, y + 72)],
                 cols[(k + row * 2) % len(cols)])
    # tabletop
    rrect(cv, -40, 856, 1104, 220, 30, TABLE)
    rrect(cv, -40, 856, 1104, 26, 12, lerp(TABLE, WHITE, 0.25))
    for x in (120, 360, 640, 880):
        line(cv, x, 900, x - 30, 1024, 5, TABLE_DK, a=0.5)
    # scattered flour on the table
    for (x, y, rx) in [(180, 930, 90), (820, 950, 110), (520, 985, 140),
                       (90, 990, 70), (950, 905, 60)]:
        ellipse(cv, x, y, rx, rx * 0.16, FLOUR, a=0.45)


def loaf(cv):
    """The hilariously lopsided sourdough, on a tilted board above the robot."""
    dy = -46  # hoisted high so the chef hat peeks out underneath
    # wooden board, tilted so the heavy side dips
    poly(cv, [(238, 352 + dy), (812, 292 + dy), (830, 330 + dy),
              (256, 392 + dy)], WOOD)
    poly(cv, [(256, 392 + dy), (830, 330 + dy), (830, 348 + dy),
              (256, 410 + dy)], WOOD_DK)
    line(cv, 300, 366 + dy, 780, 312 + dy, 4, WOOD_DK, a=0.45)
    # loaf body: one huge bulging dome on the left, sad flat tail right
    ellipse(cv, 440, 268 + dy, 215, 128, BREAD)     # giant dome
    ellipse(cv, 640, 322 + dy, 150, 62, BREAD)      # flat tail
    ellipse(cv, 745, 330 + dy, 62, 40, BREAD)       # droopy tip
    poly(cv, [(250, 330 + dy), (800, 300 + dy), (800, 345 + dy),
              (260, 372 + dy)], BREAD)
    ellipse(cv, 440, 268 + dy, 215, 128, BREAD)     # re-round the dome
    # soft shading along the bottom edge only
    ellipse(cv, 452, 368 + dy, 190, 34, BREAD_DK, a=0.35)
    ellipse(cv, 660, 360 + dy, 130, 22, BREAD_DK, a=0.3)
    # golden highlight
    ellipse(cv, 400, 205 + dy, 130, 62, BREAD_LT, a=0.85)
    ellipse(cv, 368, 188 + dy, 70, 34, lerp(BREAD_LT, WHITE, 0.45), a=0.9)
    # sourdough score: one proud diagonal slash across the dome
    bezier(cv, (318, 300 + dy), (430, 212 + dy), (556, 196 + dy), 17, FLOUR)
    bezier(cv, (340, 292 + dy), (434, 222 + dy), (532, 206 + dy), 8, CRUST_LINE)
    bezier(cv, (596, 318 + dy), (640, 296 + dy), (686, 314 + dy), 11, FLOUR)
    bezier(cv, (690, 330 + dy), (722, 314 + dy), (756, 328 + dy), 9, FLOUR)
    # flour dusting on top
    for (x, y, r) in [(300, 210, 26), (520, 180, 20), (612, 282, 16),
                      (700, 300, 13), (250, 286, 18)]:
        ellipse(cv, x, y + dy, r, r * 0.45, FLOUR, a=0.8)
    # steam curls
    for (x, y) in [(360, 118), (500, 96), (648, 210)]:
        bezier(cv, (x, y + 52 + dy), (x - 26, y + 26 + dy), (x, y + dy),
               11, WHITE, a=0.75)
        bezier(cv, (x, y + dy), (x + 24, y - 24 + dy), (x + 2, y - 46 + dy),
               11, WHITE, a=0.6)


def robot(cv):
    # ---- legs and feet (one foot lifting with effort)
    line(cv, 452, 800, 438, 884, 40, STEEL_DK)
    line(cv, 580, 800, 612, 862, 40, STEEL_DK)
    ellipse(cv, 430, 898, 58, 24, RED)              # shoe L flat
    ellipse(cv, 636, 872, 56, 23, RED)              # shoe R tiptoe
    ellipse(cv, 430, 888, 58, 16, lerp(RED, WHITE, 0.3))
    # ---- body: round little torso
    ellipse(cv, 512, 712, 158, 138, STEEL)
    ellipse(cv, 512, 712, 158, 138, STEEL)
    ellipse(cv, 512, 780, 140, 66, STEEL_DK, a=0.45)
    ellipse(cv, 452, 648, 74, 52, WHITE, a=0.55)
    # apron
    poly(cv, [(430, 640), (594, 640), (622, 806), (402, 806)], WHITE)
    poly(cv, [(430, 640), (594, 640), (622, 806), (402, 806)], WHITE)
    rrect(cv, 424, 626, 176, 30, 14, lerp(TEAL, WHITE, 0.15))
    # apron pocket with a tiny wheat sprig
    rrect(cv, 472, 742, 80, 52, 12, lerp(TEAL, WHITE, 0.55))
    line(cv, 512, 788, 512, 748, 5, (196, 150, 60))
    for dy in (0, 11, 22):
        ellipse(cv, 501, 754 + dy, 8, 13, YELLOW)
        ellipse(cv, 523, 754 + dy, 8, 13, YELLOW)
    # heart badge pinned above the pocket
    circle(cv, 499, 692, 14, RED)
    circle(cv, 525, 692, 14, RED)
    poly(cv, [(486, 698), (538, 698), (512, 730)], RED)
    # ---- arms raised high, holding the board
    line(cv, 392, 668, 306, 424, 46, STEEL)         # left arm up
    line(cv, 632, 668, 742, 382, 46, STEEL)         # right arm up
    circle(cv, 300, 406, 40, STEEL)                 # hands under board
    circle(cv, 752, 366, 40, STEEL)
    for (hx, hy) in [(300, 406), (752, 366)]:
        for dx in (-22, 0, 22):
            circle(cv, hx + dx, hy - 30, 13, STEEL)
    # shoulder joints
    circle(cv, 388, 668, 42, STEEL_DK)
    circle(cv, 636, 668, 42, STEEL_DK)
    circle(cv, 388, 668, 20, TEAL)
    circle(cv, 636, 668, 20, TEAL)
    # ---- head
    rrect(cv, 356, 420, 312, 224, 96, STEEL)
    ellipse(cv, 512, 622, 140, 34, STEEL_DK, a=0.4)
    ellipse(cv, 428, 468, 66, 34, WHITE, a=0.6)
    # ear knobs
    circle(cv, 350, 540, 30, TEAL)
    circle(cv, 674, 540, 30, TEAL)
    circle(cv, 350, 540, 14, YELLOW)
    circle(cv, 674, 540, 14, YELLOW)
    # face screen
    rrect(cv, 392, 462, 240, 156, 70, FACE)
    # proud happy eyes: upturned arcs with sparkle
    arc(cv, 462, 548, 30, math.pi * 1.08, math.pi * 1.92, 15, EYE)
    arc(cv, 562, 548, 30, math.pi * 1.08, math.pi * 1.92, 15, EYE)
    # open proud smile: a happy half-moon
    ellipse(cv, 512, 572, 30, 24, EYE)
    rrect(cv, 478, 540, 68, 34, 6, FACE)
    ellipse(cv, 512, 588, 17, 9, (255, 138, 158))   # tongue
    # cheeks
    ellipse(cv, 424, 578, 24, 14, CHEEK, a=0.9)
    ellipse(cv, 600, 578, 24, 14, CHEEK, a=0.9)
    # flour dusted all over the face and head
    for (x, y, r) in [(420, 452, 30), (610, 446, 24), (512, 436, 20),
                      (448, 596, 16), (588, 602, 14), (392, 520, 15),
                      (640, 516, 15)]:
        ellipse(cv, x, y, r, r * 0.5, FLOUR, a=0.85)
    circle(cv, 540, 500, 9, FLOUR, a=0.9)           # flour blob on nose area
    # effort marks: little strain lines by the arms
    for (x1, y1, x2, y2) in [(238, 520, 196, 486), (252, 574, 204, 560),
                             (800, 500, 844, 466), (792, 556, 842, 544)]:
        line(cv, x1, y1, x2, y2, 10, (226, 140, 90))


def chef_hat(cv):
    """Drawn last so it peeks out from under the board, tilted with effort."""
    poly(cv, [(398, 452), (566, 424), (556, 356), (408, 384)], WHITE)
    circle(cv, 420, 362, 52, WHITE)
    circle(cv, 494, 330, 62, WHITE)
    circle(cv, 562, 356, 46, WHITE)
    ellipse(cv, 484, 384, 98, 38, WHITE)
    ellipse(cv, 446, 322, 40, 24, lerp(WHITE, (210, 228, 240), 0.6), a=0.8)
    line(cv, 402, 444, 562, 416, 7, (206, 220, 230))
    # flour puff bursting off the hat
    for (x, y, r) in [(372, 322, 20), (612, 312, 17), (336, 378, 14)]:
        circle(cv, x, y, r, FLOUR, a=0.85)


def props(cv):
    # flour sack, bottom left, spilling
    poly(cv, [(96, 776), (216, 776), (232, 910), (82, 910)], (238, 220, 192))
    rrect(cv, 92, 748, 132, 44, 16, (222, 198, 162))
    ellipse(cv, 158, 752, 58, 20, FLOUR)
    ellipse(cv, 158, 848, 44, 34, lerp(YELLOW, WHITE, 0.35))
    line(cv, 158, 872, 158, 826, 5, (196, 150, 60))
    for dy in (0, 11, 22):
        ellipse(cv, 147, 834 + dy, 8, 13, (196, 150, 60))
        ellipse(cv, 169, 834 + dy, 8, 13, (196, 150, 60))
    ellipse(cv, 250, 922, 52, 12, FLOUR, a=0.9)
    # rolling pin, bottom right
    line(cv, 806, 896, 946, 856, 44, (232, 196, 150))
    line(cv, 776, 906, 812, 894, 22, WOOD_DK)
    line(cv, 940, 858, 976, 846, 22, WOOD_DK)
    # small bowl of flour, right
    poly(cv, [(836, 780), (964, 780), (934, 846), (866, 846)], TEAL)
    ellipse(cv, 900, 780, 64, 18, lerp(TEAL, WHITE, 0.3))
    ellipse(cv, 900, 772, 48, 16, FLOUR)
    # sparkles of pride
    for (x, y, r, c) in [(168, 300, 26, YELLOW), (876, 250, 30, YELLOW),
                         (920, 430, 20, (244, 150, 190)),
                         (110, 500, 20, TEAL), (852, 130, 22, YELLOW),
                         (150, 140, 18, (244, 150, 190))]:
        star(cv, x, y, r, c)
    # floating flour motes
    for (x, y) in [(240, 180), (700, 150), (120, 640), (910, 620),
                   (300, 700), (740, 700), (520, 120)]:
        circle(cv, x, y, 7, WHITE, a=0.8)


def render():
    cv = Canvas(CW, CH)
    background(cv)
    props(cv)
    robot(cv)
    loaf(cv)
    chef_hat(cv)
    # box downsample 2x
    out = bytearray(W * H * 3)
    px = cv.px
    for y in range(H):
        for x in range(W):
            i = ((2 * y) * CW + 2 * x) * 3
            j = ((2 * y) * CW + 2 * x + 1) * 3
            k = ((2 * y + 1) * CW + 2 * x) * 3
            m = ((2 * y + 1) * CW + 2 * x + 1) * 3
            o = (y * W + x) * 3
            out[o] = (px[i] + px[j] + px[k] + px[m]) // 4
            out[o + 1] = (px[i + 1] + px[j + 1] + px[k + 1] + px[m + 1]) // 4
            out[o + 2] = (px[i + 2] + px[j + 2] + px[k + 2] + px[m + 2]) // 4
    return bytes(out)


def write_png(path, rgb):
    raw = bytearray()
    stride = W * 3
    for y in range(H):
        raw.append(0)
        raw += rgb[y * stride:(y + 1) * stride]

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(raw), 9))
    png += chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)
    return len(png)


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else "/output/entry.png"
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    size = write_png(out, render())
    print(f"wrote {out} ({size} bytes)")


if __name__ == "__main__":
    main()
