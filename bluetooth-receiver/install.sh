#!/bin/bash
# Turns a Raspberry Pi (Raspberry Pi OS Lite, Debian 13) into a Bluetooth
# receiver that offers its sound as http://<pi>:8888/stream.flac
# Usage: sudo ./install.sh "Name shown on phones"
set -euo pipefail
cd "$(dirname "$0")"
NAME="${1:?name missing}"

if grep -q '^overlayroot / ' /proc/mounts; then
  echo "Read-only mode is on, changes would be lost. First: sudo bt-line-in-readonly off" >&2
  exit 1
fi
# Left over from read-only mode; package updates need to write there.
if findmnt -no OPTIONS /boot/firmware | grep -qE '^ro(,|$)'; then
  raspi-config nonint disable_bootro
  mount -o remount,rw /boot/firmware
fi

export DEBIAN_FRONTEND=noninteractive
dpkg -s bluez-alsa-utils flac python3-dbus python3-gi rsync overlayroot >/dev/null 2>&1 || {
  apt-get update -qq
  apt-get install -y --no-install-recommends bluez-alsa-utils flac python3-dbus python3-gi rsync overlayroot
}

# Would play to a local sound card and take the audio away from us.
systemctl disable --now bluealsa-aplay

mkdir -p /etc/systemd/system/bluealsa.service.d
cat > /etc/systemd/system/bluealsa.service.d/bt-line-in.conf <<'EOF'
[Service]
ExecStart=
ExecStart=/usr/bin/bluealsa -S -p a2dp-sink --a2dp-force-audio-cd
EOF

# Shown as a loudspeaker; a phone that forgot us may pair again (while pairing
# is allowed).
mkdir -p /etc/bluetooth
[ -e /etc/bluetooth/main.conf.orig ] || cp /etc/bluetooth/main.conf /etc/bluetooth/main.conf.orig
sed -i -E \
  -e 's/^#?Class *=.*/Class = 0x240414/' \
  -e 's/^#?JustWorksRepairing *=.*/JustWorksRepairing = always/' \
  /etc/bluetooth/main.conf

id btlinein >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin btlinein
usermod -aG audio,bluetooth btlinein

install -m 755 bt_line_in.py /usr/local/bin/bt-line-in
install -m 755 bt_agent.py /usr/local/bin/bt-line-in-agent
install -m 755 bt_keep_pairings.sh /usr/local/bin/bt-line-in-keep-pairings
install -m 755 bt_readonly.sh /usr/local/bin/bt-line-in-readonly
[ -e /etc/default/bt-line-in ] || printf '# HA webhook called when playback starts / stops\nWEBHOOK=\n' > /etc/default/bt-line-in

cat > /etc/systemd/system/bt-agent.service <<'EOF'
[Unit]
Description=Accept Bluetooth pairing without a PIN (only while pairing is on)
After=bluetooth.service
Requires=bluetooth.service
PartOf=bluetooth.service

[Service]
ExecStart=/usr/bin/python3 -u /usr/local/bin/bt-line-in-agent
TimeoutStopSec=5
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/bt-line-in.service <<'EOF'
[Unit]
Description=Bluetooth audio as a network line-in
After=network-online.target bluetooth.service bluealsa.service bt-agent.service
Wants=network-online.target bluealsa.service bt-agent.service

[Service]
User=btlinein
EnvironmentFile=-/etc/default/bt-line-in
ExecStart=/usr/bin/python3 -u /usr/local/bin/bt-line-in
Restart=always
RestartSec=3
Nice=-5
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/bt-keep-pairings.service <<'EOF'
[Unit]
Description=Keep Bluetooth pairings in read-only mode
ConditionPathIsMountPoint=/media/root-ro
After=bluetooth.service

[Service]
ExecStart=/usr/local/bin/bt-line-in-keep-pairings
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF

# Swap in compressed RAM only, no file on the SD card (from the next start on).
mkdir -p /etc/rpi/swap.conf.d
printf '[Main]\nMechanism=zram\n' > /etc/rpi/swap.conf.d/bt-line-in.conf
# No daily package downloads and index rebuilds: they would fill the RAM.
systemctl disable -q --now apt-daily.timer apt-daily-upgrade.timer man-db.timer

# Wi-Fi power saving causes dropouts.
if command -v nmcli >/dev/null; then
  printf '[connection]\nwifi.powersave = 2\n' > /etc/NetworkManager/conf.d/bt-line-in-powersave.conf
fi
iw dev wlan0 set power_save off 2>/dev/null || true

rfkill unblock bluetooth
systemctl daemon-reload
systemctl enable -q bluealsa bt-agent bt-line-in bt-keep-pairings
systemctl restart bluetooth
sleep 2
bluetoothctl power on
bluetoothctl system-alias "$NAME"
systemctl restart bluealsa bt-agent bt-line-in
