#!/usr/bin/env python3
"""Bakes MUCstreamer into the web pages' logos (www/logo.png, logo-c-sharp.png, logo-c-flat.png) in
place of their MUC lettering, the same way the HDMI screen does it (mucstream_display.set_wordmark),
but larger, so it reads at the web pages' logo widths. Run from the repository's top folder; it
rewrites the PNGs. Running it again redraws the same thing.

    python3 tools/logo-wordmark.py
"""
import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
TOP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TOP, "src", "mucstream"))

import pygame  # noqa: E402

import mucstream_display as d  # noqa: E402

WEB_CAP = 100   # PNG px: the capitals at 150 px wide (the web pages' side bar) are about 12 px tall


def main():
    pygame.font.init()
    www = os.path.join(TOP, "www")
    for name in sorted(set(d.LOGOS.values())):
        path = os.path.join(www, name)
        img = pygame.image.load(path)
        d.set_wordmark(pygame, img, WEB_CAP, fonts=os.path.join(www, "fonts"))
        pygame.image.save(img, path)
        print("wrote", path)


if __name__ == "__main__":
    main()
