#!/bin/sh
# Build the mucstreamer .deb, from either
#   - a git checkout with its release tags (full history, not shallow): the version is git describe's,
#     and this writes BUILD-INFO (the version and commit the package reports); or
#   - a release source tarball, mucstreamer-X.Y.Z-source.tar.gz from the GitHub release, which has no git
#     but already holds the BUILD-INFO of the tagged build: that version and commit are used as they are.
# GitHub's "Download ZIP" and "Source code" archives have neither, so they can't be built (BUILDING.md).
# Then runs dpkg-buildpackage. The package lands in the parent folder: ../mucstreamer_<version>_all.deb
set -eu
cd "$(dirname "$0")/.."
REPO=https://github.com/mucmaster/mucstreamer
if [ "$(git rev-parse --show-toplevel 2>/dev/null)" = "$(pwd -P)" ]; then
  if [ "$(git rev-parse --is-shallow-repository)" = true ]; then
    echo "This is a shallow clone: its release tags and commit count may be missing." >&2
    echo "Fetch the full history: git fetch --unshallow --tags origin" >&2
    exit 1
  fi
  # git describe only: a BUILD-INFO left by an earlier build must not set this build's version.
  version=$(python3 scripts/version.py --git)
  if [ "$version" = "0+unknown" ]; then
    echo "No annotated release tag vX.Y.Z before this commit (git describe)." >&2
    echo "Fetch the tags (git fetch --tags origin), or tag a release first." >&2
    exit 1
  fi
  commit=$(git rev-parse HEAD)
  branch=$(git rev-parse --abbrev-ref HEAD)
  built=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  printf '{"format": 1, "version": "%s", "commit": "%s", "branch": "%s", "built": "%s"}\n' \
    "$version" "$commit" "$branch" "$built" > BUILD-INFO
elif [ -f BUILD-INFO ]; then
  # No git: a release source tarball. Its BUILD-INFO was written by the tagged CI build; keep it as is.
  info=$(python3 scripts/version.py --check-build-info)
  version=${info% *}
  commit=${info#* }
  echo "No git here: building the version in BUILD-INFO (a release source tarball)."
else
  cat >&2 <<MSG
This copy has no git history and no BUILD-INFO, so its version is unknown and it can't be built.
GitHub's "Download ZIP" and "Source code" archives are like this: they are for reading only.
Build from either:
  - a full clone with tags:  git clone $REPO
  - a release's source tarball, mucstreamer-X.Y.Z-source.tar.gz, from $REPO/releases
MSG
  exit 1
fi
# Qobuz is left out unless this build asks for it: MUCSTREAMER_QOBUZ=1 also makes mucstreamer-qobuz, for your own
# streamers. Never publish that package (BUILDING.md, "Qobuz").
case "${MUCSTREAMER_QOBUZ:-}" in
  ""|0) ;;
  1) export DEB_BUILD_PROFILES="${DEB_BUILD_PROFILES:+$DEB_BUILD_PROFILES }pkg.mucstreamer.qobuz" ;;
  *) echo "MUCSTREAMER_QOBUZ must be 1 or 0, not '$MUCSTREAMER_QOBUZ'" >&2; exit 1 ;;
esac
echo "Building mucstreamer $version ($commit)${MUCSTREAMER_QOBUZ:+, MUCSTREAMER_QOBUZ=$MUCSTREAMER_QOBUZ}"
dpkg-buildpackage -us -uc -b
