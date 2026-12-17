#!/bin/sh
# MUCstreamer first install, for a fresh Raspberry Pi OS 13 "trixie" Lite (64-bit; 32-bit on a Pi 2).
#
#   curl -fsSL https://mucbits.ca/install.sh | sudo sh
#
# What it does, in order (safe to run again):
#   1. adds the upmpdcli and MUC apt sources, checking each signing key's fingerprint first;
#   2. brings the system up to date (apt-get full-upgrade, keeping any config files you changed);
#   3. installs mucstreamer, which brings qobuz-proxy and muc-archive-keyring;
#   4. reboots once, after a first install (--no-reboot leaves that to you).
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

REBOOT=yes
for arg in "$@"; do
    case $arg in
        --no-reboot) REBOOT=no ;;
        *) echo "usage: install.sh [--no-reboot]" >&2; exit 2 ;;
    esac
done

say() { echo "mucstreamer install: $*"; }
die() { say "STOP: $*" >&2; exit 1; }

# Everything runs inside main, near the end. Piped through `curl | sh`, the shell has read main whole before
# it runs, and main's stdin is /dev/null, so no command can swallow the rest of the script. main is called as a
# plain command, never in an && or || list, so that set -e still stops it at the first failure.
main() {
    [ -n "$ROOT" ] || [ "$(id -u)" = 0 ] || die "run it as root: curl -fsSL https://mucbits.ca/install.sh | sudo sh"
    [ -r "$OS_RELEASE" ] || die "no $OS_RELEASE: not Raspberry Pi OS?"
    # shellcheck disable=SC1090
    codename=$(. "$OS_RELEASE" && echo "${VERSION_CODENAME:-}")
    [ "$codename" = trixie ] || die "needs Raspberry Pi OS 13 (trixie); this is '${codename:-unknown}'"
    arch=$(dpkg --print-architecture)
    case $arch in arm64|armhf) ;; *) die "needs arm64 or armhf; this is $arch" ;; esac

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
    trap 'rm -rf "$tmp"' EXIT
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
