#!/bin/bash
# Read-only mode: nothing is written to the SD card, so the Pi can be unplugged
# at any time. Changes other than Bluetooth pairings are lost at a restart.
# Usage: sudo bt-line-in-readonly on|off   (restarts the Pi)
set -euo pipefail
active() { grep -q '^overlayroot / ' /proc/mounts; }
configured() { grep -q overlayroot=tmpfs /boot/firmware/cmdline.txt; }
case "${1:-}" in
  on)
    if active; then echo "already on"; exit; fi
    raspi-config nonint enable_overlayfs
    configured || { echo "failed" >&2; exit 1; }
    raspi-config nonint enable_bootro
    ;;
  off)
    raspi-config nonint disable_overlayfs
    if configured; then echo "failed" >&2; exit 1; fi
    ;;
  *)
    if active; then echo "read-only mode is on"; else echo "read-only mode is off"; fi
    echo "usage: sudo $(basename "$0") on|off"
    exit
    ;;
esac
sync
echo "restarting"
systemctl reboot
