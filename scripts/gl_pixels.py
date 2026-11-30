#!/usr/bin/env python3
"""Tiny screenshot reader for the YouTube like/comment flows (standard library only).

The phone's UI text cannot be read reliably while a video plays, so flows check what they did by looking at the pixels of the
screenshot they already take. Every probe works on RELATIVE positions (fractions of width/height), so it is not tied to one
screen size, and every probe can answer "unknown" (None / "unknown"): callers must treat unknown as "carry on, but say so",
never as proof either way.

Only 8-bit, non-interlaced PNG is decoded (that is what GeeLark sends). Anything else returns None from `decode_png`.
Not related to gl_vision.py, which captures and OCRs the desktop app's window.
"""

import struct
import zlib


class Image:
    """Decoded screenshot: .w, .h and a pixel accessor returning (r, g, b)."""

    def __init__(self, w, h, rows, channels):
        self.w, self.h, self._rows, self._ch = w, h, rows, channels

    def px(self, x, y):
        x = min(self.w - 1, max(0, int(x)))
        y = min(self.h - 1, max(0, int(y)))
        row, c = self._rows[y], self._ch
        i = x * c
        if c >= 3:
            return row[i], row[i + 1], row[i + 2]
        return row[i], row[i], row[i]                        # grey / grey+alpha

    def at(self, fx, fy):
        """Pixel at a relative position (0..1, 0..1)."""
        return self.px(fx * self.w, fy * self.h)


def decode_png(data):
    """Return an Image, or None if `data` is not a PNG this reader understands."""
    if not data or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    pos, idat, ihdr = 8, [], None
    while pos + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if kind == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat.append(body)
        elif kind == b"IEND":
            break
    if not ihdr:
        return None
    w, h, depth, ctype, _comp, _filt, interlace = ihdr
    channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(ctype)
    if depth != 8 or interlace or channels is None or w * h > 12_000_000:
        return None
    try:
        raw = zlib.decompress(b"".join(idat))
    except zlib.error:
        return None
    stride = w * channels
    if len(raw) < h * (stride + 1):
        return None
    rows, prev = [], bytearray(stride)
    p = 0
    for _ in range(h):
        f = raw[p]
        line = bytearray(raw[p + 1:p + 1 + stride])
        p += 1 + stride
        if f == 1:
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 255
        elif f == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 255
        elif f == 3:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 255
        elif f == 4:
            for i in range(stride):
                a = line[i - channels] if i >= channels else 0
                b = prev[i]
                c = prev[i - channels] if i >= channels else 0
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 255
        elif f != 0:
            return None
        rows.append(line)
        prev = line
    return Image(w, h, rows, channels)


def encode_png(w, h, rgb_rows):
    """Minimal RGB PNG writer (used to make small test fixtures)."""
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + bytes(row) for row in rgb_rows)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def downscale(img, factor):
    """Nearest-neighbour downscale by an integer factor; returns (w, h, rows of RGB bytes)."""
    w, h = img.w // factor, img.h // factor
    rows = []
    for y in range(h):
        row = bytearray()
        for x in range(w):
            row.extend(img.px(x * factor + factor // 2, y * factor + factor // 2))
        rows.append(row)
    return w, h, rows


def _lum(p):
    return 0.299 * p[0] + 0.587 * p[1] + 0.114 * p[2]


def _is_red(p):
    return p[0] > 190 and p[1] < 70 and p[2] < 100 and p[0] - p[1] > 140


# ---------------------------------------------------------------------------------------------------------------
# Probes
# ---------------------------------------------------------------------------------------------------------------
def dark_fraction(img, fx, fy, half_w, half_h, threshold=90):
    """Share of dark pixels in a box around a relative point (box size relative to the image width)."""
    cx, cy = fx * img.w, fy * img.h
    hw, hh = half_w * img.w, half_h * img.w
    step = max(1, img.w // 180)
    total = dark = 0
    y = cy - hh
    while y <= cy + hh:
        x = cx - hw
        while x <= cx + hw:
            total += 1
            if _lum(img.px(x, y)) < threshold:
                dark += 1
            x += step
        y += step
    return dark / total if total else 0.0


def like_fraction(img, fx=0.486, fy=0.446):
    return dark_fraction(img, fx, fy, 0.039, 0.039)


def like_state(img, fx=0.486, fy=0.446):
    """'filled' | 'outline' | 'unknown' for the Like thumb. Only trusted on the normal watch page: on an ad or any other screen
    the same spot shows unrelated pixels (one ad panel looked 'filled'), so the answer there is always 'unknown'."""
    if not watch_page_ready(img):
        return "unknown"
    f = like_fraction(img, fx, fy)
    if f >= LIKE_FILLED_MIN:
        return "filled"
    if f <= LIKE_OUTLINE_MAX:
        return "outline"
    return "unknown"


def red_blob(img, region=(0.78, 0.33, 1.0, 0.63), min_share=0.0025):
    """Centre (fx, fy) of the red Send arrow's circle inside a relative region, or None. Needs a solid red area."""
    x0, y0, x1, y1 = region
    xs, ys, n = 0.0, 0.0, 0
    step = max(1, img.w // 180)
    y = int(y0 * img.h)
    while y < int(y1 * img.h):
        x = int(x0 * img.w)
        while x < int(x1 * img.w):
            if _is_red(img.px(x, y)):
                xs += x
                ys += y
                n += 1
            x += step
        y += step
    area = ((x1 - x0) * img.w / step) * ((y1 - y0) * img.h / step)
    if n == 0 or n / area < min_share:
        return None
    return xs / n / img.w, ys / n / img.h


def watch_page_ready(img):
    """True when the page under the player is the normal watch page (the grey 'Comments' card is there), False when an ad
    panel or another screen covers it. Colours: card #F2F2F2, 'Comment...' pill about #E5E5E5, page white."""
    card = img.at(0.5, 0.505)
    pill = img.at(0.55, 0.566)
    page = img.at(0.5, 0.62)
    near = lambda p, ref, tol: all(abs(p[i] - ref[i]) <= tol for i in range(3))
    return near(card, (242, 242, 242), 7) and near(pill, (229, 229, 229), 9) and near(page, (255, 255, 255), 6)


def watch_page_basic(img):
    """Looser than watch_page_ready: the grey Comments card sits under the player and white page below it, with no check of what
    is inside the card. Some videos show a featured comment there instead of the 'Add a comment' pill, which fails the strict
    check. An ad panel, My Ad Center or an error page has no grey card at that height, so it is still told apart."""
    card = img.at(0.5, 0.505)
    page = img.at(0.5, 0.62)
    near = lambda p, ref, tol: all(abs(p[i] - ref[i]) <= tol for i in range(3))
    above, margin = img.at(0.5, 0.48), img.at(0.03, 0.52)      # the card has white above it and a white margin at its left
    return (near(card, (242, 242, 242), 7) and near(page, (255, 255, 255), 6)
            and near(above, (255, 255, 255), 6) and near(margin, (255, 255, 255), 6))


# Calibrated on real 720x1440 screenshots from 7 different videos: the outline thumb measures 0.138 every time and the filled
# thumb 0.236 every time, so the cut-offs sit in between with a gap that answers "unknown" (see tests/test_pixels.py).
LIKE_FILLED_MIN = 0.21
LIKE_OUTLINE_MAX = 0.165


# --- the video description sheet (used by the description-link task) -----------------------------------------------------
# Calibrated on a real 720x1440 screenshot: the description box is #E4EFFB and link text is exactly #065FD4.
DESC_BOX = (228, 239, 251)
LINK_BLUE = (6, 95, 212)


def _near(p, ref, tol):
    return all(abs(p[i] - ref[i]) <= tol for i in range(3))


def description_open(img):
    """True when the description sheet is showing. The sheet tints its text box to match the video (light blue, teal, ...; a plain grey box is not recognised, which fails safe), so
    the colour is not fixed: what identifies it is a strip inside the box that is one even colour and not plain white. The normal
    watch page (thumbnails, ads), an ad panel, My Ad Center, the comments list and an error page have no such strip."""
    samples = [img.at(fx, 0.64 + 0.16 * k / 9) for k in range(10) for fx in (0.07, 0.5, 0.93)]
    mid = [sorted(p[i] for p in samples)[len(samples) // 2] for i in range(3)]
    if min(mid) >= 250 or max(mid) - min(mid) < 6:         # white or plain grey: not a tinted box (ad panels and cards are grey)
        return False
    return sum(_near(p, mid, 8) for p in samples) / len(samples) >= 0.6


def link_bands(img, top=0.45, bottom=0.86):
    """Blue link text lines on the description sheet, top to bottom, as relative (x, y) centres to tap. A link that wraps onto
    a second line counts twice; the sheet shows each link on one line with an ellipsis, so that is rare."""
    bands, cur = [], None
    for y in range(int(img.h * top), int(img.h * bottom)):
        xs = [x for x in range(0, img.w, 2) if _near(img.px(x, y), LINK_BLUE, 25)]
        if len(xs) >= 4:
            if cur and y - cur["last"] <= 4:
                cur["last"] = y
                cur["xs"] += xs
            else:
                cur = {"first": y, "last": y, "xs": list(xs)}
                bands.append(cur)
    out = []
    for b in bands:
        if b["last"] - b["first"] < 8 or max(b["xs"]) - min(b["xs"]) < 0.15 * img.w:
            continue                                   # a few stray pixels or a blue emoji, not a line of link text
        out.append((sum(b["xs"]) / len(b["xs"]) / img.w, (b["first"] + b["last"]) / 2 / img.h))
    return out


def _row_sig(img, y, xs):
    return tuple(sum(img.px(x, y)) // 48 for x in xs)


def scroll_offset(prev, new, top=0.36, bottom=0.83):
    """How many pixels the description sheet's content moved up between two screenshots (a positive number = it scrolled down), or
    None when no shift matches (no movement, or a different screen). Rows are compared by a coarse colour signature at 24 spots;
    a row matches when at least 21 spots agree (the floating close button covers a few). Blank rows are ignored because they
    match at every shift."""
    if (prev.w, prev.h) != (new.w, new.h):
        return None
    xs = [int(prev.w * (0.06 + 0.88 * k / 23)) for k in range(24)]
    y0, y1 = int(prev.h * top), int(prev.h * bottom)
    old = {y: _row_sig(prev, y, xs) for y in range(y0, y1)}
    cur = {y: _row_sig(new, y, xs) for y in range(y0, y1)}
    busy = [y for y in range(y0, y1) if len(set(old[y])) >= 2]
    best = None
    for d in range(8, int(prev.h * 0.45)):
        total = hits = 0
        for y in busy:
            if y - d < y0:
                continue
            total += 1
            if sum(p == q for p, q in zip(old[y], cur[y - d])) >= 21:
                hits += 1
        if total >= 15 and hits / total >= 0.8 and (best is None or hits > best[1]):
            best = (d, hits)
    return best[0] if best else None


def sheet_tint(img, min_share=0.12):
    """The tint of the description box, wherever the sheet is scrolled to: the most common non-white, non-grey colour down the box's
    left margin (x = 6%) below the player, or None when no such colour fills at least `min_share` of those rows."""
    from collections import Counter
    ys = range(int(img.h * 0.34), int(img.h * 0.83))
    seen = Counter(img.px(img.w * 0.06, y) for y in ys)
    for color, count in seen.most_common(4):
        if count / len(ys) >= min_share and min(color) < 250 and max(color) - min(color) >= 6:
            return color
    return None


def see_more_button(img):
    """The 'See more' pill at the bottom of the collapsed description box, as a relative (x, y) to tap, or None. The pill is an
    outlined rounded box in the box tint; it is found from its top and bottom border lines (two darker lines across most of the
    box width, 55-120 px apart). It is hidden behind the 'Summarize the video' pill until the sheet is scrolled a little, so only
    the area above that pill is searched."""
    tint = sheet_tint(img)
    if tint is None:
        return None
    xs = list(range(int(img.w * 0.15), int(img.w * 0.85), 4))
    lines, last = [], None
    for y in range(int(img.h * 0.34), int(img.h * 0.83)):
        dark = [x for x in xs if sum(img.px(x, y)) < sum(tint) - 40]
        if len(dark) >= 0.85 * len(xs):
            if last is not None and y - last <= 3:
                lines[-1][1] = y
            else:
                lines.append([y, y])
            last = y
    for a, b in zip(lines, lines[1:]):
        gap = b[0] - a[1]
        if 55 <= gap <= 120 and a[1] - a[0] <= 6 and b[1] - b[0] <= 6:
            return 0.5, (a[0] + b[1]) / 2 / img.h
    return None


# --- ads: the Skip pill and "is the screen moving" -----------------------------------------------------------------------
SKIP_BOX = (0.80, 0.19, 0.985, 0.236)          # the Skip pill's spot at the right of the player (720x1440 layout)


def _lum(p):
    return (p[0] * 299 + p[1] * 587 + p[2] * 114) // 1000


def _skip_box_stats(img):
    x0, y0, x1, y1 = (int(SKIP_BOX[0] * img.w), int(SKIP_BOX[1] * img.h), int(SKIP_BOX[2] * img.w), int(SKIP_BOX[3] * img.h))
    white, dark, total = set(), 0, 0
    for y in range(y0, y1, 2):
        for x in range(x0, x1, 2):
            lum = _lum(img.px(x, y))
            total += 1
            dark += lum < 130
            if lum > 215:
                white.add((x // 2, y // 2))
    return white, dark / max(1, total), total


def skip_button(img, prev):
    """The centre (x, y) of the 'Skip' pill as a relative position, or None. One screenshot cannot tell the pill from a dark video
    frame with white text in the same corner, and a tap there on an UNSKIPPABLE ad would click through to the advertiser. So the
    pill only counts when two screenshots in a row show the same dark box with the same white text-and-arrow pattern: a video frame
    changes between the two, the pill does not."""
    if prev is None or (prev.w, prev.h) != (img.w, img.h):
        return None
    a, dark_a, total = _skip_box_stats(img)
    b, dark_b, _ = _skip_box_stats(prev)
    if total == 0 or min(dark_a, dark_b) < 0.6:
        return None
    share = len(a) / total
    if not (0.03 <= share <= 0.25) or not b:
        return None
    if len(a & b) / len(a | b) < 0.85:
        return None
    return (SKIP_BOX[0] + SKIP_BOX[2]) / 2, (SKIP_BOX[1] + SKIP_BOX[3]) / 2


def frame_signature(img):
    """A coarse fingerprint of the screen below the status bar, to tell a moving screen (an ad playing) from one that is stuck
    (an error page, a frozen player): the same screen twice gives the same signature."""
    return tuple(_lum(img.at(0.04 + 0.92 * i / 15, 0.06 + 0.84 * j / 15)) // 24 for j in range(16) for i in range(16))


def progress_fraction(img):
    """How far the red progress line under the player reaches, as a fraction (0..1) of the screen width, or None when there is no
    red line (an ad has a yellow one, and other screens have none). The line sits at about 31% of the screen height; the video's
    own pixels never form a 100%-saturated red run that thin, so the right-most red pixel of a thin band is used."""
    y0 = int(img.h * 0.3125)
    best = 0
    for y in range(max(0, y0 - 4), min(img.h, y0 + 5)):
        for x in range(img.w - 1, best, -1):
            p = img.px(x, y)
            if p[0] > 200 and p[1] < 60 and p[2] < 90:
                best = x
                break
    return best / img.w if best else None


def offline_screen(img):
    """True for YouTube's 'Connect to the internet' page: the purple astronaut-cow illustration fills the middle of an otherwise white
    screen (about 30% of that area is its purple #6F38D4; no other YouTube screen has any)."""
    def purple(p):
        return 90 <= p[0] <= 140 and 30 <= p[1] <= 80 and 170 <= p[2] <= 235
    hits = total = 0
    for y in range(int(img.h * 0.28), int(img.h * 0.52), max(1, img.h // 200)):
        for x in range(int(img.w * 0.25), int(img.w * 0.75), max(1, img.w // 150)):
            total += 1
            hits += purple(img.px(x, y))
    return total > 0 and hits / total >= 0.15
