#!/usr/bin/env python3
"""What this MUCstreamer build is: its version and the commit it was built from.

A release build may write BUILD-INFO (JSON: version, commit, branch, build time) at the top of the tree
before the package is built; the package installs it next to this module. A plain VERSION file next to
the module is read when there is no BUILD-INFO.

    mucstream_buildinfo.py [DIR]               print the version (DIR: where BUILD-INFO/VERSION are)
    mucstream_buildinfo.py --deb-version DIR   print BUILD-INFO's version, or nothing without BUILD-INFO

Version strings look like 1.29.0 (a release tag v1.29.0) or 1.29.0+git3.gabc1234 (3 commits after it);
two-part versions such as 1.2 are accepted too. Standard library only; Python >= 3.9.
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# Accepted names for each BUILD-INFO key.
KEYS = {"version": ("version",), "commit": ("commit", "commit_full"), "branch": ("branch", "ref"),
        "built": ("build_time", "built", "built_at")}
VERSION_RE = re.compile(r"^(\d+)\.(\d+)(?:\.(\d+))?(?:\+git(\d+)\.g[0-9a-f]+)?")


def _build_info(d):
    try:
        with open(os.path.join(d, "BUILD-INFO"), encoding="utf-8") as f:
            j = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(j, dict):
        return None
    out = {}
    for key, names in KEYS.items():
        v = next((j[n] for n in names if isinstance(j.get(n), str) and j[n]), "")
        out[key] = v
    return out if out["version"] else None


def read(d=HERE):
    """{"version", "commit", "branch", "built", "source"}; empty strings for what isn't known."""
    info = _build_info(d)
    if info is not None:
        return dict(info, source="BUILD-INFO")
    try:
        with open(os.path.join(d, "VERSION"), encoding="utf-8") as f:
            v = f.read().strip()
    except OSError:
        v = ""
    return {"version": v, "commit": "", "branch": "", "built": "", "source": "VERSION" if v else ""}


def version_key(v):
    """(major, minor, patch, commits after the tag) for ordering; None if v isn't a MUC version."""
    m = VERSION_RE.match(v or "")
    if not m:
        return None
    return tuple(int(x or 0) for x in m.groups())


def main(argv):
    if argv[:1] == ["--deb-version"]:
        info = _build_info(argv[1] if len(argv) > 1 else ".")
        if info:
            print(info["version"])
        return 0
    print(read(argv[0] if argv else HERE)["version"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
