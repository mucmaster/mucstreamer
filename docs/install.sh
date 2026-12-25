#!/bin/sh
# The MUCstreamer install script moved to https://mucbits.ca/mucstreamer/install.sh. This one stays at the old address
# and runs that one, because SD cards made before the move, and older instructions, still fetch it from here.
set -eu

URL=https://mucbits.ca/mucstreamer/install.sh

# Read whole before it runs, so a cut-off download does nothing.
main() {
    script=$(mktemp)
    trap 'rm -f "$script"' EXIT
    curl -fsSL --retry 10 --retry-delay 10 --retry-all-errors "$URL" -o "$script" \
        || { echo "mucstreamer install: STOP: could not download $URL" >&2; exit 1; }
    sh "$script" "$@"
}

main "$@"
