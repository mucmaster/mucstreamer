#!/bin/sh
# SPDX-FileCopyrightText: 2026 MUC
# SPDX-License-Identifier: GPL-2.0-or-later
#
# install.sh: turns a Raspberry Pi 4 or 5 with a fresh Raspberry Pi OS Lite (64-bit, Debian 13 "trixie") into a
# MUCrouter. Download it, read it, then run it:
#
#   sudo sh install.sh                 the whole setup; asks before it installs, and again before the network changes
#   sh install.sh --check              only look whether this Pi will do
#   sudo sh install.sh --no-reset      install the packages, leave the network alone
#   sudo sh install.sh --deb FILE...   the same from packages you copied here yourself, not from MUC's repository
#
# What it does: adds MUC's package repository, updates the system, installs the mucrouter package, then runs
# MUCrouter's factory reset, which takes over the network and reboots. Everything else is done by the package and the
# web page. Safe to run again: it carries on where it stopped, and it never touches a Pi that is already a router.
# By hand: the User Manual, "Installing MUCrouter".
set -eu

# Where the packages come from. The keyring holds the public keys the repository is signed with; apt checks every
# package against it. Its checksum is here so that whoever controls the web server alone can't replace the keys.
REPO_URL=https://apt.mucbits.ca/
KEYRING_URL=${REPO_URL}muc-archive-keyring.pgp
KEYRING_SHA256=ea72aa513cb81cfa1bed933e88f27c6a5c0072bbf1957177e2f5800ea57c9888
SUITE=trixie

KEYRING=/usr/share/keyrings/muc-archive-keyring.pgp   # the paths the muc-archive-keyring package uses too
SOURCES=/etc/apt/sources.list.d/muc.sources
T=${MUCROUTER_TEST_ROOT:-}                            # tests: another place to read the system's facts from

say() { printf '%s\n' "$*"; }
die() { printf '\ninstall.sh: %s\n' "$*" >&2; exit 1; }

# ask QUESTION: only the word "yes", typed at the terminal, goes on.
ask() {
  (: < /dev/tty) 2> /dev/null || die "this needs a terminal to ask you questions"
  printf '\n%s Type yes to go on: ' "$1" > /dev/tty
  read -r answer < /dev/tty || answer=
  [ "$answer" = yes ]
}

apt_get() {
  DEBIAN_FRONTEND=noninteractive apt-get -y -o DPkg::Lock::Timeout=300 -o Dpkg::Options::=--force-confdef \
    -o Dpkg::Options::=--force-confold "$@"
}

installed() { [ "$(dpkg-query -W -f '${db:Status-Status}' "$1" 2> /dev/null)" = installed ]; }

# Every reason why this Pi won't do, not only the first.
check() {
  bad=0
  no() { say "  - $*"; bad=1; }
  say "Checking this machine:"
  model=$(tr -d '\0' 2> /dev/null < "$T/proc/device-tree/model") || model=
  case $model in
  "Raspberry Pi 4"*|"Raspberry Pi 5"*|"Raspberry Pi Compute Module 4"*|"Raspberry Pi Compute Module 5"*) ;;
  *) no "MUCrouter needs a Raspberry Pi 4 or 5; this is: ${model:-not a Raspberry Pi}" ;;
  esac
  codename=$(sed -n 's/^VERSION_CODENAME=//p' "$T/etc/os-release" 2> /dev/null) || codename=
  [ "$codename" = "$SUITE" ] || no "it needs Raspberry Pi OS based on Debian 13 ($SUITE); this is: ${codename:-unknown}"
  arch=$(dpkg --print-architecture 2> /dev/null) || arch=
  [ "$arch" = arm64 ] || no "it needs the 64-bit system (arm64); this is: ${arch:-not Debian}"
  # Raspberry Pi's image builder names its last stage there: stage2 is Lite, stage4 and stage5 have the desktop.
  case $(cat "$T/etc/rpi-issue" 2> /dev/null) in
  *stage2*) ;;
  *stage*) no "it needs Raspberry Pi OS Lite, without the desktop" ;;
  *) no "this isn't an official Raspberry Pi OS image (no /etc/rpi-issue)" ;;
  esac
  free=$(df -Pk "$T/" | awk 'NR == 2 { print $4 }')
  [ "${free:-0}" -ge 1500000 ] || no "it needs 1.5 GB of free space on the card or SSD"
  # A web or DNS server that isn't MUCrouter's: this Pi has another job already.
  if ! installed mucrouter && [ -n "$(ss -Hltn 'sport = :443 or sport = :53' 2> /dev/null)" ]; then
    no "something here already serves web pages or DNS; use a freshly written card"
  fi
  [ "$bad" = 0 ] || return 1
  say "  $model, Raspberry Pi OS Lite, 64-bit, $SUITE: fine."
}

add_repository() {
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  curl -fsS --proto '=https' --max-time 60 -o "$tmp/keyring" "$KEYRING_URL" || die "can't download $KEYRING_URL"
  echo "$KEYRING_SHA256  $tmp/keyring" | sha256sum -c --quiet - > /dev/null 2>&1 ||
    die "the signing keys from $KEYRING_URL are not the expected ones.
  Get the newest install.sh. If that says the same, don't install, and tell MUC."
  install -m 0644 "$tmp/keyring" "$KEYRING"
  if [ ! -e "$SOURCES" ]; then
    cat > "$tmp/sources" << SRC
Types: deb
URIs: $REPO_URL
Suites: $SUITE
Components: main
Signed-By: $KEYRING
SRC
    install -m 0644 "$tmp/sources" "$SOURCES"
  fi
}

main() {
  only_check=0 reset=1 debs=0
  while [ $# -gt 0 ]; do
    case $1 in
    --check) only_check=1; shift ;;
    --no-reset) reset=0; shift ;;
    --deb)
      shift
      [ $# -gt 0 ] || die "--deb needs the package files"
      for f; do
        case $f in
        *.deb) [ -r "$f" ] || die "can't read $f" ;;
        *) die "--deb comes last, followed only by .deb files; not: $f" ;;
        esac
      done
      debs=1
      break
      ;;
    *) sed -n '5,17s/^# \{0,1\}//p' "$0" 2> /dev/null; die "unknown option: $1" ;;
    esac
  done
  # From here on "$@" is the list of .deb files.

  if [ -e "$T/var/lib/mucrouter/reset.json" ]; then
    die "a factory reset is prepared but not finished: reboot, and it finishes by itself"
  fi
  if [ -e "$T/etc/mucrouter/config.json" ]; then
    say "This Pi is already a MUCrouter; nothing to do. To see its setup steps: sudo mucrouter-setup status"
    exit 0
  fi
  check || die "nothing was changed."
  [ "$only_check" = 0 ] || exit 0
  [ "$(id -u)" = 0 ] || die "run it with sudo: sudo sh install.sh"

  say ""
  say "What happens now:"
  [ "$debs" = 1 ] || say "  - MUC's package repository is added: $REPO_URL"
  say "  - Raspberry Pi OS is updated (apt full-upgrade), which can take a while."
  if [ "$debs" = 1 ]; then say "  - These packages are installed: $*"; else say "  - The mucrouter package is installed."; fi
  if [ "$reset" = 1 ]; then
    say "Until here the network stays as it is. Then you are asked again, and this Pi becomes a router: MUCrouter takes over its network and reboots it."
  else
    say "The network stays as it is."
  fi
  ask "Install MUCrouter?" || die "stopped; nothing was changed."

  [ "$debs" = 1 ] || add_repository
  apt_get update || die "apt can't read the package lists (see above). Is the Pi online, and its clock right?"
  apt_get full-upgrade || die "the system update failed (see above). Run this script again once it is fixed."
  if [ "$debs" = 1 ]; then
    for f; do
      shift
      case $f in /*) ;; *) f=./$f ;; esac     # apt takes a name without a slash for a package in the repository
      set -- "$@" "$f"
    done
    apt_get install "$@" || die "the installation failed (see above)."
  else
    # muc-archive-keyring keeps the repository's keys current from now on.
    apt_get install mucrouter muc-archive-keyring || die "the installation failed (see above)."
  fi
  installed mucrouter || die "the mucrouter package isn't installed: is it among the files you gave?"

  say ""
  if [ "$reset" = 0 ]; then
    say "MUCrouter is installed; this Pi is not a router yet. When you are ready:"
    say "  sudo mucrouter-setup ready && sudo mucrouterctl factory-reset --yes"
    exit 0
  fi
  mucrouter-setup ready || die "MUCrouter is installed and the network wasn't changed. Fix this, then run the script again."
  say ""
  say "Write these addresses down: this connection ends when the Pi reboots. Open the page within a few minutes and"
  say "choose the admin password, because the first visitor sets it."
  ask "Turn this Pi into a router and reboot?" || die "MUCrouter is installed; the network wasn't changed. Run this
  script again when you are ready."
  mucrouterctl factory-reset --yes
}

main "$@"   # the last line, so that half a download does nothing
