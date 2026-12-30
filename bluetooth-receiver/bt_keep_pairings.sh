#!/bin/bash
# Read-only mode only: phones paired since the start live in RAM. Copy them to
# the SD card, which is writable just for that moment.
set -u
CARD="${CARD:-/media/root-ro}"
LIVE="${LIVE:-/var/lib/bluetooth}"
SAVED="$CARD/var/lib/bluetooth"

# Other files there change all the time; only the pairing keys matter.
keys() { (cd "$1" 2>/dev/null && grep -rH --include=info '^Key=' . | sort); }

save() {
  mount -o remount,rw "$CARD" || return 1
  rsync -a --delete "$LIVE/" "$SAVED/"
  local result=$?
  sync
  mount -o remount,ro "$CARD" || { echo "SD card is still writable" >&2; return 1; }
  return $result
}

check() {
  local live
  live="$(keys "$LIVE")"
  [ -n "$live" ] && [ "$live" != "$(keys "$SAVED")" ] || return 0
  if save; then echo "pairings saved"; else echo "saving pairings failed" >&2; fi
}

if [ "${1:-}" = once ]; then check; exit; fi
while sleep 10; do check; done
