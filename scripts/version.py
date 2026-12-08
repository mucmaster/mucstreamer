#!/usr/bin/env python3
"""Print MUCstreamer's version, for meson.build and anyone who asks.

1. BUILD-INFO at the top of the tree, if a release build wrote one (JSON; its "version" key).
   This is the version the .deb carries.
2. Otherwise git describe on an annotated release tag vX.Y.Z
   (X.Y.Z, X.Y.Z+gitN.g<commit>, +dirty): a developer's build from a checkout.
3. Otherwise 0+unknown (no BUILD-INFO and no git, or no tag).

BUILD-INFO is parsed as JSON, never run.
"""
import json
import os
import re
import subprocess
import sys

TOP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESCRIBE = re.compile(r"^v(\d+\.\d+\.\d+)-(\d+)-g([0-9a-f]+)(-dirty)?$")


def from_build_info(top=TOP):
    try:
        with open(os.path.join(top, "BUILD-INFO"), encoding="utf-8") as f:
            v = json.load(f).get("version")
    except (OSError, ValueError, AttributeError):
        return None
    return v if isinstance(v, str) and v else None


def from_describe(text):
    """'v1.29.0-3-gabc1234-dirty' -> '1.29.0+git3.gabc1234+dirty'."""
    m = DESCRIBE.match(text.strip())
    if not m:
        return None
    version, n, commit, dirty = m.groups()
    if n != "0":
        version += "+git%s.g%s" % (n, commit)
    return version + ("+dirty" if dirty else "")


def from_git(top=TOP):
    try:
        p = subprocess.run(["git", "-C", top, "describe", "--long", "--abbrev=7", "--dirty", "--match", "v[0-9]*"],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return from_describe(p.stdout) if p.returncode == 0 else None


def version(top=TOP):
    return from_build_info(top) or from_git(top) or "0+unknown"


if __name__ == "__main__":
    sys.stdout.write(version() + "\n")
