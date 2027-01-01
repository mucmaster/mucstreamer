"""Text for the HDMI screen in more than the page fonts' letters.

The fonts in www/fonts hold Western European letters only, and pygame draws every line left to right in
one font, a box standing for each letter that font lacks. This module picks a font that has each letter,
and puts right-to-left words (Hebrew) in the order the eye reads them:

    visual("שלום Live")  ->  the letters from left to right, as they stand on the screen
"""
import functools
import os
import struct
import unicodedata

# After the page's own font: ours, then what the system may have (python3-pygame brings FreeSans; the
# others only if someone installed them). {w} is the weight.
MORE = ("inter_more_{w}.ttf", "noto_hebrew_{w}.ttf")
SYSTEM = ("/usr/share/fonts/truetype/freefont/FreeSans.ttf",
          "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
          "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
          "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf")


@functools.lru_cache(maxsize=32)
def letters(path):
    """The code points the font file at [path] has (its cmap table); empty if it can't be read."""
    try:
        with open(path, "rb") as f:
            def read(at, fmt):
                f.seek(at)
                return struct.unpack(fmt, f.read(struct.calcsize(fmt)))
            base = read(12, ">I")[0] if read(0, "4s")[0] == b"ttcf" else 0   # a collection: its first font
            cmap = next(off for tag, _, off, _ in (read(base + 12 + 16 * i, ">4sIII")
                                                   for i in range(read(base + 4, ">H")[0])) if tag == b"cmap")
            out = set()
            for i in range(read(cmap + 2, ">H")[0]):
                platform, _, off = read(cmap + 4 + 8 * i, ">HHI")
                at = cmap + off
                kind = read(at, ">H")[0]
                if platform not in (0, 3):
                    continue
                if kind == 12:
                    for g in range(read(at + 12, ">I")[0]):
                        first, last, _ = read(at + 16 + 12 * g, ">III")
                        out.update(range(first, last + 1))
                elif kind == 4:
                    n = read(at + 6, ">H")[0] // 2
                    ends = read(at + 14, f">{n}H")
                    starts = read(at + 16 + 2 * n, f">{n}H")
                    for first, last in zip(starts, ends):
                        out.update(range(first, last + 1))
            return frozenset(out - {0xFFFF})
    except (OSError, struct.error, StopIteration):
        return frozenset()


def font_for(cluster, own, fonts):
    """The first font file with every letter of [cluster]: [own], ours beside it in [fonts], the system's.
    [own] when none has them."""
    weight = "600" if "600" in os.path.basename(own) or "black" in own else "400"
    need = {ord(c) for c in cluster}
    for path in (own, *(os.path.join(fonts, m.format(w=weight)) for m in MORE), *SYSTEM):
        if need <= letters(path):
            return path
    return own


def clusters(text):
    """[text] in letters, each with the marks (vowel points, accents) that sit on it."""
    out = []
    for c in text:
        if out and unicodedata.combining(c):
            out[-1] += c
        else:
            out.append(c)
    return out


MIRROR = {a: b for pair in ("()", "[]", "{}", "<>", "«»", "‹›") for a, b in (pair, pair[::-1])}


def visual(text):
    """[text]'s clusters from left to right as they stand on the screen: the Unicode bidirectional
    algorithm (UAX #9) for a line without explicit embeddings. The line runs the way its first letter
    does."""
    cs = clusters(c for c in unicodedata.normalize("NFC", text) if unicodedata.category(c) not in ("Cc", "Cf"))
    kinds = [unicodedata.bidirectional(c[0]) or "L" for c in cs]
    if not any(k in ("R", "AL", "AN") for k in kinds):
        return cs
    base = 0 if next(k for k in kinds if k in ("L", "R", "AL", "AN")) == "L" else 1
    side = "R" if base else "L"
    strong = side
    for i, k in enumerate(kinds):          # W1 to W3, W7: numbers take after the letters before them
        if k in ("L", "R", "AL"):
            strong = k
        elif k == "EN" and strong == "AL":
            kinds[i] = "AN"
        kinds[i] = "R" if kinds[i] == "AL" else kinds[i]
    for i in range(1, len(kinds) - 1):     # W4: a separator inside a number
        a, k, b = kinds[i - 1:i + 2]
        if a == b and (a == "EN" and k in ("ES", "CS") or a == "AN" and k == "CS"):
            kinds[i] = a
    n = len(kinds)
    i = 0
    while i < n:                           # W5: signs beside a number (50%, $5)
        j = i
        while j < n and kinds[j] == "ET":
            j += 1
        if j > i and (i and kinds[i - 1] == "EN" or j < n and kinds[j] == "EN"):
            kinds[i:j] = ["EN"] * (j - i)
        i = max(j, i + 1)
    strong = side
    for i, k in enumerate(kinds):          # W7
        if k in ("L", "R"):
            strong = k
        elif k == "EN" and strong == "L":
            kinds[i] = "L"
    brackets(cs, kinds, side)
    i = 0
    while i < n:                           # N1, N2: spaces and punctuation go with what is round them
        j = i
        while j < n and kinds[j] not in ("L", "R", "EN", "AN"):
            j += 1
        if j > i:
            before = side if i == 0 else "L" if kinds[i - 1] == "L" else "R"
            after = side if j == n else "L" if kinds[j] == "L" else "R"
            kinds[i:j] = [before if before == after else side] * (j - i)
        i = max(j, i + 1)
    levels = [(1 if k == "R" else 2 if base or k != "L" else 0) for k in kinds]   # I1, I2
    cs = [MIRROR.get(c, c) if lv % 2 else c for c, lv in zip(cs, levels)]          # L4
    for level in (2, 1):                   # L2: turn round every run at this level or above
        i = 0
        while i < n:
            j = i
            while j < n and levels[j] >= level:
                j += 1
            cs[i:j] = cs[i:j][::-1]
            levels[i:j] = levels[i:j][::-1]
            i = max(j, i + 1)
    return cs


def brackets(cs, kinds, side):
    """N0: a pair of brackets runs one way, the line's own if anything in it does, else the way of what
    is in it if the text before runs that way too."""
    stack, pairs = [], []
    for i, c in enumerate(cs):
        if c in "([{":
            stack.append(i)
        elif c in ")]}":
            for s in range(len(stack) - 1, -1, -1):
                if MIRROR[cs[stack[s]]] == c:
                    pairs.append((stack[s], i))
                    del stack[s:]
                    break
    way = {"L": "L", "R": "R", "EN": "R", "AN": "R"}
    for a, b in sorted(pairs):
        inside = {way[k] for k in kinds[a + 1:b] if k in way}
        if not inside:
            continue
        if side in inside:
            kinds[a] = kinds[b] = side
        else:
            before = next((way[k] for k in reversed(kinds[:a]) if k in way), side)
            kinds[a] = kinds[b] = before if before != side else side
