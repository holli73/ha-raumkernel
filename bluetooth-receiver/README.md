# Bluetooth receiver (Raspberry Pi)

Turns a Raspberry Pi into a Bluetooth speaker without a speaker: whatever a phone
plays is offered as a live FLAC stream, like a Raumfeld line-in. The Sonos bridge
can play it on Raumfeld rooms and Sonos speakers. No sound card or dongle needed.

Used with a Pi Zero 2 W and Raspberry Pi OS Lite 64-bit (Debian 13). That model
only has 2.4 GHz Wi-Fi, which shares its radio with Bluetooth.

## Install

Copy this directory to the Pi and run there, with the name phones should see:

```bash
sudo ./install.sh "Kitchen Music"
```

Run it again to update. It installs packages and two services, changes
`/etc/bluetooth/main.conf` (the original is kept as `main.conf.orig`), disables
`bluealsa-aplay` and turns Wi-Fi power saving off. Give the Pi a fixed address in
your router.

Then open **Settings → Devices & services → Raumkernel → Configure** in Home
Assistant and add a network line-in: `Kitchen Bluetooth = 192.168.1.50`. It is now
a source of all Raumfeld rooms and of the `(Raumfeld)` Sonos players.

## Read-only mode: unplug at any time

```bash
sudo bt-line-in-readonly on    # restarts the Pi
```

Nothing is written to the SD card any more, so pulling the plug cannot corrupt it.
The only exception: when a new phone has been paired, its key is saved within about
10 seconds, and the card is writable for that moment. Do not unplug right after
pairing. All other changes are lost at a restart. To update, switch it off first:

```bash
sudo bt-line-in-readonly off   # restarts the Pi
sudo ./install.sh "Kitchen Music"
sudo bt-line-in-readonly on
```

`install.sh` also turns off the daily package updates; run `sudo apt update && sudo apt
upgrade` by hand now and then, after `install.sh` and before switching it on again.

## HTTP interface (port 8888)

| Request | Purpose |
|---|---|
| `GET /stream.flac` | the sound, silence while nobody plays |
| `GET /status` | connected device, playing, pairing |
| `POST /pairing?minutes=15` | let new devices pair (at most 60 minutes, 0 = stop) |
| `POST /disconnect` | disconnect the phone, it stays paired |

New devices can only pair while pairing is on; paired ones can always connect.
There is **no password**: anyone in your network can use these addresses. Do not
make the port reachable from the internet.

## Guest switch in Home Assistant

[home-assistant.yaml](home-assistant.yaml) adds a "Guests can connect" switch, a
disconnect button and status sensors (including online / offline). Copy it to `/config/bt_receiver.yaml`, set the
address, add this to `configuration.yaml` and restart Home Assistant:

```yaml
homeassistant:
  packages:
    bt_receiver: !include bt_receiver.yaml
```
