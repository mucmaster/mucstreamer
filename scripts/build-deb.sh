#!/bin/sh
# Build the mucstreamer .deb from a git checkout with its release tags.
# Writes BUILD-INFO (the version and commit the package reports), then runs dpkg-buildpackage.
# The package lands in the parent folder: ../mucstreamer_<version>_all.deb
set -eu
cd "$(dirname "$0")/.."
version=$(python3 scripts/version.py)
if [ "$version" = "0+unknown" ]; then
  echo "No annotated release tag vX.Y.Z found (git describe). Clone with tags, or tag a release first." >&2
  exit 1
fi
commit=$(git rev-parse HEAD)
branch=$(git rev-parse --abbrev-ref HEAD)
built=$(date -u +%Y-%m-%dT%H:%M:%SZ)
printf '{"format": 1, "version": "%s", "commit": "%s", "branch": "%s", "built": "%s"}\n' \
  "$version" "$commit" "$branch" "$built" > BUILD-INFO
echo "Building mucstreamer $version ($commit)"
dpkg-buildpackage -us -uc -b
