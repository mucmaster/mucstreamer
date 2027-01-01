#!/usr/bin/env python3
"""Print MUCstreamer's version, for meson.build, scripts/build-deb.sh and anyone who asks.

    version.py                     the version meson uses (below)
    version.py --git               git describe only (scripts/build-deb.sh in a git checkout)
    version.py --check-build-info  "VERSION COMMIT" from a release BUILD-INFO, or a message and exit 1
                                   (scripts/build-deb.sh in a copy with no git: a release source tarball)

The version meson uses:
1. BUILD-INFO at the top of the tree, if a release build wrote one (JSON; its "version" key).
   This is the version the .deb carries.
2. Otherwise git describe on an annotated release tag vX.Y.Z
   (X.Y.Z, X.Y.Z+gitN.g<commit>, +dirty): a developer's build from a checkout.
   Only when the top of the tree is itself a git checkout, never a folder above it.
3. Otherwise 0+unknown (no BUILD-INFO and no git, or no tag).

Nothing here makes a version up: it comes from a release tag, or from the BUILD-INFO a tagged build wrote.
BUILD-INFO is parsed as JSON, never run.
"""
import json
import os
import re
import subprocess
import sys

TOP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESCRIBE = re.compile(r"^v(\d+\.\d+\.\d+)-(\d+)-g([0-9a-f]+)(-dirty)?$")
# The forms from_describe() writes (and muc-builder's mucbuild writes the same).
VERSION = re.compile(r"^\d+\.\d+\.\d+(\+git\d+\.g[0-9a-f]{7,40})?(\+dirty)?$")
COMMIT = re.compile(r"^[0-9a-f]{7,40}$")


def read_build_info(top=TOP):
    """BUILD-INFO as a dict, or None if it is missing or not a JSON object."""
    try:
        with open(os.path.join(top, "BUILD-INFO"), encoding="utf-8") as f:
            info = json.load(f)
    except (OSError, ValueError):
        return None
    return info if isinstance(info, dict) else None


def from_build_info(top=TOP):
    v = (read_build_info(top) or {}).get("version")
    return v if isinstance(v, str) and v else None


def check_build_info(top=TOP):
    """(version, commit) from a release BUILD-INFO; ValueError saying what is wrong otherwise."""
    info = read_build_info(top)
    if info is None:
        raise ValueError("BUILD-INFO is missing or is not JSON")
    v, c = info.get("version"), info.get("commit_full") or info.get("commit")
    if not (isinstance(v, str) and VERSION.match(v)):
        raise ValueError("BUILD-INFO's version %r is not X.Y.Z[+gitN.g<commit>][+dirty]" % (v,))
    if not (isinstance(c, str) and COMMIT.match(c)):
        raise ValueError("BUILD-INFO's commit %r is not a git commit id" % (c,))
    return v, c


def from_describe(text):
    """'v1.29.0-3-gabc1234-dirty' -> '1.29.0+git3.gabc1234+dirty'."""
    m = DESCRIBE.match(text.strip())
    if not m:
        return None
    version, n, commit, dirty = m.groups()
    if n != "0":
        version += "+git%s.g%s" % (n, commit)
    return version + ("+dirty" if dirty else "")


def git(top, *args):
    try:
        p = subprocess.run(["git", "-C", top, *args], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return p.stdout.strip() if p.returncode == 0 else None


def is_checkout(top=TOP):
    """True if top is the top of a git work tree (not a copy unpacked inside some other repository)."""
    t = git(top, "rev-parse", "--show-toplevel")
    return bool(t) and os.path.realpath(t) == os.path.realpath(top)


def from_git(top=TOP):
    if not is_checkout(top):
        return None
    d = git(top, "describe", "--long", "--abbrev=7", "--dirty", "--match", "v[0-9]*")
    return from_describe(d) if d else None


def version(top=TOP):
    return from_build_info(top) or from_git(top) or "0+unknown"


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if arg == "--git":
        sys.stdout.write((from_git() or "0+unknown") + "\n")
    elif arg == "--check-build-info":
        try:
            sys.stdout.write("%s %s\n" % check_build_info())
        except ValueError as e:
            sys.stderr.write("%s\n" % e)
            sys.exit(1)
    elif arg:
        sys.stderr.write(__doc__)
        sys.exit(2)
    else:
        sys.stdout.write(version() + "\n")
