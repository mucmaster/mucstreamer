#!/bin/sh
# MUCstreamer first install, for a fresh Raspberry Pi OS 13 "trixie" Lite (64-bit; 32-bit on a Pi 2).
#
#   curl -fsSL https://mucbits.ca/mucstreamer/install.sh | sudo sh
#
# What it does, in order (safe to run again):
#   1. adds the upmpdcli and MUC apt sources, checking each signing key's fingerprint first;
#   2. brings the system up to date (apt-get full-upgrade, keeping any config files you changed);
#   3. installs mucstreamer, which brings muc-archive-keyring;
#   4. reboots once, after a first install (--no-reboot leaves that to you).
# While it runs, the Pi's red and green lights take turns every half second. They go back to normal when it is done;
# if it fails, the red light flashes fast until the Pi restarts.
# After that the streamer keeps itself up to date (README.md, "Software updates").
# The log is /var/log/mucstreamer-install.log.
set -eu

# Signing keys, as published by their owners (README.md, "A new Pi" lists where).
UPMPDCLI_FPR=F8E3347256922A8AE767605B7808CE96D38B9201
MUC_FPRS="575DB4923D28159B53D651537EB931019B5B0423 D608679180205D1D2D7FE2838FD97E2273EA14B8"
UPMPDCLI_KEY_URL=https://www.lesbonscomptes.com/pages/lesbonscomptes.gpg
UPMPDCLI_SOURCES_URL=https://www.lesbonscomptes.com/upmpdcli/pages/upmpdcli-rtrixie.sources
MUC_URL=https://apt.mucbits.ca/

# MUC_ROOT and MUC_OS_RELEASE exist only for the tests (tests/test_install_script.py).
ROOT=${MUC_ROOT:-}
OS_RELEASE=${MUC_OS_RELEASE:-/etc/os-release}
KEYRINGS=$ROOT/usr/share/keyrings
SOURCES=$ROOT/etc/apt/sources.list.d
LOG=$ROOT/var/log/mucstreamer-install.log
LEDS=$ROOT/sys/class/leds

REBOOT=yes
for arg in "$@"; do
    case $arg in
        --no-reboot) REBOOT=no ;;
        *) echo "usage: install.sh [--no-reboot]" >&2; exit 2 ;;
    esac
done

say() { echo "mucstreamer install: $*"; }
die() { say "STOP: $*" >&2; exit 1; }

# The lights. Green is ACT and red is PWR (led0 and led1 on older kernels); a Pi 5 has one light that shows either
# colour. A light that isn't there, or won't take a setting, is skipped: the lights never stop the install.
led() { for n; do [ -e "$LEDS/$n/trigger" ] && { echo "$LEDS/$n"; return 0; }; done; return 0; }
led_put() { [ -z "$1" ] || echo "$3" >"$1/$2" 2>/dev/null || true; }
led_trigger() { [ -z "$1" ] || sed -n 's/.*\[\([^]]*\)\].*/\1/p' "$1/trigger" 2>/dev/null || true; }
led_level() { [ -z "$1" ] || cat "$1/brightness" 2>/dev/null || true; }
# Put one light back: its trigger, or with no trigger ("none") its brightness.
led_restore() { if [ -n "$2" ] && [ "$2" != none ]; then led_put "$1" trigger "$2"; else led_put "$1" trigger none; led_put "$1" brightness "${3:-0}"; fi; }
GREEN=$(led ACT led0)
RED=$(led PWR led1)
BLINK_PID=""

# Installing: red and green take turns every half second, from a background loop. Its output goes nowhere, so it
# never holds the log pipe open. What each light was doing is kept, to put back at the end.
lights_installing() {
    green_was=$(led_trigger "$GREEN"); green_level=$(led_level "$GREEN")
    red_was=$(led_trigger "$RED"); red_level=$(led_level "$RED")
    led_put "$GREEN" trigger none
    led_put "$RED" trigger none
    while :; do
        led_put "$RED" brightness 1; led_put "$GREEN" brightness 0; sleep 0.5
        led_put "$RED" brightness 0; led_put "$GREEN" brightness 1; sleep 0.5
    done >/dev/null 2>&1 &
    BLINK_PID=$!
}

# Done ($1 = 0): each light goes back to what it was doing. Failed: green off, red flashing fast, until a restart.
lights_end() {
    [ -n "$BLINK_PID" ] || return 0
    kill "$BLINK_PID" 2>/dev/null || true
    wait "$BLINK_PID" 2>/dev/null || true
    BLINK_PID=""
    if [ "$1" = 0 ]; then
        led_restore "$GREEN" "$green_was" "$green_level"
        led_restore "$RED" "$red_was" "$red_level"
    else
        led_put "$GREEN" trigger none
        led_put "$GREEN" brightness 0
        led_put "$RED" trigger timer
        led_put "$RED" delay_on 100
        led_put "$RED" delay_off 100
    fi
}

# Everything runs inside main, near the end. Piped through `curl | sh`, the shell has read main whole before
# it runs, and main's stdin is /dev/null, so no command can swallow the rest of the script. main is called as a
# plain command, never in an && or || list, so that set -e still stops it at the first failure.
main() {
    [ -n "$ROOT" ] || [ "$(id -u)" = 0 ] || die "run it as root: curl -fsSL https://mucbits.ca/mucstreamer/install.sh | sudo sh"
    [ -r "$OS_RELEASE" ] || die "no $OS_RELEASE: not Raspberry Pi OS?"
    # shellcheck disable=SC1090
    codename=$(. "$OS_RELEASE" && echo "${VERSION_CODENAME:-}")
    [ "$codename" = trixie ] || die "needs Raspberry Pi OS 13 (trixie); this is '${codename:-unknown}'"
    arch=$(dpkg --print-architecture)
    case $arch in arm64|armhf) ;; *) die "needs arm64 or armhf; this is $arch" ;; esac

    tmp=""
    # shellcheck disable=SC2329  # called from the trap below
    on_exit() { [ -z "$tmp" ] || rm -rf "$tmp"; lights_end "$1"; }
    trap 'on_exit $?' EXIT
    trap 'exit 130' INT TERM HUP
    lights_installing
    say "started $(date -u +%Y-%m-%dT%H:%M:%SZ) on $(hostname), $arch"

    export DEBIAN_FRONTEND=noninteractive
    APT_OPTS="-y -o DPkg::Lock::Timeout=600 -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold"

    # Fingerprints of the primary keys in a keyring file, one per line.
    fingerprints() { gpg --show-keys --with-colons "$1" 2>/dev/null | awk -F: '$1 == "pub" { p = 1; next } p && $1 == "fpr" { print $10; p = 0 }'; }

    # curl and gpg (a fresh Lite usually has both; install them if not).
    if ! command -v curl >/dev/null || ! command -v gpg >/dev/null; then
        say "installing curl and gnupg"
        apt-get update
        # shellcheck disable=SC2086
        apt-get install $APT_OPTS --no-install-recommends curl gnupg ca-certificates
    fi

    tmp=$(mktemp -d)
    mkdir -p "$KEYRINGS" "$SOURCES"

    # 1a. upmpdcli (lesbonscomptes): its key, checked, then its own sources file.
    curl -fsSL "$UPMPDCLI_KEY_URL" -o "$tmp/lesbonscomptes.gpg" || die "could not download $UPMPDCLI_KEY_URL"
    [ "$(fingerprints "$tmp/lesbonscomptes.gpg")" = "$UPMPDCLI_FPR" ] \
        || die "the upmpdcli key's fingerprint is not $UPMPDCLI_FPR"
    curl -fsSL "$UPMPDCLI_SOURCES_URL" -o "$tmp/upmpdcli-rtrixie.sources" || die "could not download $UPMPDCLI_SOURCES_URL"
    install -m 644 "$tmp/lesbonscomptes.gpg" "$KEYRINGS/lesbonscomptes.gpg"
    install -m 644 "$tmp/upmpdcli-rtrixie.sources" "$SOURCES/upmpdcli-rtrixie.sources"
    say "upmpdcli source added (key $UPMPDCLI_FPR)"

    # 1b. MUC: its keyring must hold exactly our two keys. The muc-archive-keyring package takes over both files
    # when it installs (same content, so dpkg doesn't ask), and keeps them current from then on.
    curl -fsSL "${MUC_URL}muc-archive-keyring.pgp" -o "$tmp/muc-archive-keyring.pgp" || die "could not download ${MUC_URL}muc-archive-keyring.pgp"
    got=$(fingerprints "$tmp/muc-archive-keyring.pgp" | sort | tr '\n' ' ')
    want=$(echo "$MUC_FPRS" | tr ' ' '\n' | sort | tr '\n' ' ')
    [ "$got" = "$want" ] || die "the MUC keyring holds '$got', expected '$want'"
    install -m 644 "$tmp/muc-archive-keyring.pgp" "$KEYRINGS/muc-archive-keyring.pgp"
    printf 'Types: deb\nURIs: %s\nSuites: trixie\nComponents: main\nSigned-By: /usr/share/keyrings/muc-archive-keyring.pgp\n' \
        "$MUC_URL" >"$tmp/muc.sources"
    install -m 644 "$tmp/muc.sources" "$SOURCES/muc.sources"
    say "MUC source added (keys $MUC_FPRS)"

    # 2-3. Up to date, then MUCstreamer.
    first=yes
    dpkg-query -W -f='${Status}' mucstreamer 2>/dev/null | grep -q "ok installed" && first=no
    apt-get update -o DPkg::Lock::Timeout=600
    # shellcheck disable=SC2086
    apt-get $APT_OPTS full-upgrade
    # shellcheck disable=SC2086
    apt-get $APT_OPTS install mucstreamer
    apt-get clean
    say "installed: $(dpkg-query -W -f='mucstreamer ${Version}' mucstreamer)"

    lights_end 0

    # 4. Reboot once after the first install: the package's boot settings (sound card, mpd) take effect then.
    if [ "$first" = yes ] && [ "$REBOOT" = yes ]; then
        say "first install done; rebooting"
        systemctl reboot
    else
        say "done"
    fi
}

mkdir -p "$(dirname "$LOG")"
rc=$(mktemp)
{ main "$@" </dev/null; echo 0 >"$rc"; } 2>&1 | tee -a "$LOG"
ok=$(cat "$rc"); rm -f "$rc"
[ "$ok" = 0 ] || { echo "mucstreamer install: failed; the log is $LOG" >&2; exit 1; }
