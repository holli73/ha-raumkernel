#!/usr/bin/env python3
"""Bluetooth receiver as a network line-in (like a Raumfeld line-in).

GET  /stream.flac         endless live FLAC, silence while nobody plays
GET  /status              JSON: connected device, playing, pairing
POST /pairing?minutes=10  let new devices pair for a while (0 = stop)
POST /disconnect          disconnect the phone (it stays paired)

Audio comes from BlueALSA (`bluealsa-cli open`), always 44.1 kHz / 16 bit.
Only the Python standard library is needed.
"""

import asyncio
import contextlib
import json
import logging
import os
import re
import signal
import urllib.request
from urllib.parse import parse_qs, urlsplit

PORT = int(os.environ.get("PORT", "8888"))
# Called (POST, JSON) when playback starts / stops, e.g. a HA webhook.
WEBHOOK = os.environ.get("WEBHOOK", "")
BTCTL = os.environ.get("BLUEALSA_CLI", "bluealsa-cli")
MAX_PAIRING_MIN = 60

RATE = 44100
FRAME = 4  # bytes: 2 channels, 16 bit
BYTES_PER_S = RATE * FRAME
GAP_S = 0.3  # no audio for this long: fill with silence
STOPPED_S = 5.0  # no audio for this long: playback has stopped
MAX_BACKLOG = 2 * BYTES_PER_S

# Inaudible noise (+-1 bit) instead of digital silence: that compresses to almost
# nothing, gets stuck in buffers on the way and starves the players.
QUIET = b"".join(
    (b"\x00\x00", b"\x01\x00", b"\xff\xff", b"\x00\x00")[b & 3]
    for b in os.urandom(RATE * 2)
)

FLAC = [
    "stdbuf",
    "-o0",
    "flac",
    "--silent",
    "--stdout",
    "--force-raw-format",
    "--endian=little",
    "--sign=signed",
    "--channels=2",
    "--bps=16",
    f"--sample-rate={RATE}",
    "--compression-level-2",
    "--blocksize=1152",
    "-",
]

log = logging.getLogger("bt-line-in")


async def run(*cmd: str) -> str:
    """Run a command, return its output ("" on failure)."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), 10)
    except (OSError, TimeoutError) as err:
        log.warning("%s: %s", cmd[0], err)
        return ""
    return out.decode("utf-8", "replace")


class Receiver:
    def __init__(self) -> None:
        self.clients: set[asyncio.StreamWriter] = set()
        self.last_audio = float("-inf")
        self.playing = False
        self.device: str | None = None
        self.pairing_until = 0.0
        self._pairing_timer: asyncio.TimerHandle | None = None
        self._tasks: set[asyncio.Task] = set()

    def spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # ------------------------------------------------------------- audio

    def feed(self, pcm: bytes) -> None:
        for encoder in self.clients:
            # A stalled client must not eat all memory: skip audio for it.
            if encoder.transport.get_write_buffer_size() < MAX_BACKLOG:
                encoder.write(pcm)

    async def read_bluetooth(self) -> None:
        """Follow whichever phone is connected."""
        loop = asyncio.get_running_loop()
        while True:
            pcms = await run(BTCTL, "list-pcms")
            path = next(
                (p for p in pcms.split() if p.endswith("/a2dpsnk/source")), None
            )
            if path is None:
                self.device = None
                await asyncio.sleep(1)
                continue
            self.device = await self._device_name(path)
            log.info("connected: %s", self.device)
            proc = await asyncio.create_subprocess_exec(
                BTCTL,
                "open",
                path,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
            )
            rest = b""
            try:
                while chunk := await proc.stdout.read(8192):
                    chunk = rest + chunk
                    cut = len(chunk) - len(chunk) % FRAME
                    rest = chunk[cut:]
                    self.last_audio = loop.time()
                    self.feed(chunk[:cut])
            finally:
                if proc.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
                await proc.wait()
            log.info("disconnected: %s", self.device)
            self.device = None
            await asyncio.sleep(0.5)

    async def _device_name(self, path: str) -> str:
        match = re.search(r"dev((?:_[0-9A-F]{2}){6})", path)
        if not match:
            return "Bluetooth"
        mac = match[1][1:].replace("_", ":")
        info = await run("bluetoothctl", "info", mac)
        name = re.search(r"^\s*Alias: (.+)$", info, re.M)
        return name[1].strip() if name else mac

    async def fill_silence(self) -> None:
        """Keep the stream running at real time while there is no audio."""
        loop = asyncio.get_running_loop()
        filled_to = None
        while True:
            await asyncio.sleep(0.05)
            now = loop.time()
            if now - self.last_audio < GAP_S:
                filled_to = None
                continue
            if filled_to is None:
                filled_to = max(self.last_audio, now - GAP_S)
            frames = int((now - filled_to) * RATE)
            filled_to += frames / RATE
            size = frames * FRAME
            self.feed((QUIET * (size // len(QUIET) + 1))[:size])

    async def watch_playback(self) -> None:
        loop = asyncio.get_running_loop()
        since = None
        while True:
            await asyncio.sleep(0.25)
            idle = loop.time() - self.last_audio
            if self.playing:
                if idle > STOPPED_S:
                    self.playing = False
                    self.spawn(self.notify())
            elif idle > GAP_S:
                since = None
            elif since is None:
                since = loop.time()
            elif loop.time() - since > 1:  # not just a short beep
                self.playing, since = True, None
                self.spawn(self.notify())

    async def notify(self) -> None:
        log.info("%s", "playing" if self.playing else "stopped")
        if not WEBHOOK:
            return
        request = urllib.request.Request(
            WEBHOOK,
            json.dumps(self.status()).encode(),
            {"Content-Type": "application/json"},
        )
        try:
            await asyncio.to_thread(
                lambda: urllib.request.urlopen(request, timeout=5).close()
            )
        except OSError as err:
            log.warning("webhook failed: %s", err)

    # ----------------------------------------------------------- pairing

    async def set_pairing(self, minutes: float) -> None:
        loop = asyncio.get_running_loop()
        if self._pairing_timer:
            self._pairing_timer.cancel()
            self._pairing_timer = None
        minutes = max(0.0, min(minutes, MAX_PAIRING_MIN))
        state = "on" if minutes else "off"
        await run("bluetoothctl", "discoverable-timeout", "0")
        await run("bluetoothctl", "pairable", state)
        await run("bluetoothctl", "discoverable", state)
        self.pairing_until = loop.time() + minutes * 60
        if minutes:
            self._pairing_timer = loop.call_later(
                minutes * 60, lambda: self.spawn(self.set_pairing(0))
            )
        log.info("pairing %s (%g min)", state, minutes)

    async def disconnect(self) -> None:
        """Disconnect every connected device; they stay paired."""
        connected = await run("bluetoothctl", "devices", "Connected")
        for mac in re.findall(
            r"^Device ((?:[0-9A-F]{2}:){5}[0-9A-F]{2})", connected, re.M
        ):
            await run("bluetoothctl", "disconnect", mac)
            log.info("disconnected on request: %s", mac)
        for _ in range(20):  # until the audio connection is gone, too
            if self.device is None:
                break
            await asyncio.sleep(0.1)

    def status(self) -> dict:
        left = self.pairing_until - asyncio.get_running_loop().time()
        return {
            "device": self.device,
            "playing": self.playing,
            "pairing": left > 0,
            "pairing_seconds_left": max(0, round(left)),
            "listeners": len(self.clients),
        }

    # -------------------------------------------------------------- HTTP

    async def handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
            method, target, _ = head.split(b"\r\n", 1)[0].decode("latin-1").split(" ")
            url = urlsplit(target)
            if url.path == "/stream.flac" and method in ("GET", "HEAD"):
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Type: audio/x-flac\r\n"
                    b"Cache-Control: no-cache\r\nConnection: close\r\n\r\n"
                )
                if method == "GET":
                    await self.stream(reader, writer)
            elif url.path == "/status" and method == "GET":
                self.reply(writer, "200 OK", self.status())
            elif url.path == "/pairing" and method == "POST":
                minutes = float(parse_qs(url.query).get("minutes", ["10"])[0])
                await self.set_pairing(minutes)
                self.reply(writer, "200 OK", self.status())
            elif url.path == "/disconnect" and method == "POST":
                await self.disconnect()
                self.reply(writer, "200 OK", self.status())
            else:
                self.reply(writer, "404 Not Found", {"error": "not found"})
            await writer.drain()
        except ValueError:
            self.reply(writer, "400 Bad Request", {"error": "bad request"})
        except (
            OSError,
            TimeoutError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
        ):
            pass
        finally:
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()

    @staticmethod
    def reply(writer: asyncio.StreamWriter, status: str, body: dict) -> None:
        data = json.dumps(body).encode()
        writer.write(
            f"HTTP/1.1 {status}\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(data)}\r\nConnection: close\r\n\r\n".encode()
            + data
        )

    async def stream(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        peer = writer.get_extra_info("peername")[0]
        proc = await asyncio.create_subprocess_exec(
            *FLAC, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE
        )
        self.clients.add(proc.stdin)
        log.info("listener %s joined", peer)

        async def forward() -> None:
            while chunk := await proc.stdout.read(65536):
                writer.write(chunk)
                await writer.drain()

        # Reading returns as soon as the listener hangs up.
        tasks = {asyncio.create_task(forward()), asyncio.create_task(reader.read())}
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            self.clients.discard(proc.stdin)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
            log.info("listener %s left", peer)


async def main() -> None:
    receiver = Receiver()
    await receiver.set_pairing(0)
    server = await asyncio.start_server(receiver.handle, "0.0.0.0", PORT)
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    tasks = [
        asyncio.create_task(coro)
        for coro in (
            receiver.read_bluetooth(),
            receiver.fill_silence(),
            receiver.watch_playback(),
            stop.wait(),
        )
    ]
    log.info("listening on port %d", PORT)
    # Any task ending is a reason to exit; systemd restarts us.
    done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    server.close()
    for task in tasks:
        task.cancel()
    for task in done:
        task.result()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    asyncio.run(main())
