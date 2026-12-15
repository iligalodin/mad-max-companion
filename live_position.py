"""Read Mad Max's map-player position through /proc, without attaching or writing.

Steam executable SHA-256 below. The map renderer calls RVA 0x1e41200,
which follows world -> +0x37a8 -> +0x20, then reads XYZ at +0x208.
The unpacked getter bytes are checked before following that chain.
"""
import hashlib
import math
import os
import struct
import threading
import time
from pathlib import Path


class LivePosition:
    EXECUTABLE_SHA256 = "cd719a721db92575aa32ff01e07a590f47dd34b702b1bcd98ec698a07358bb0d"
    GETTER_RVA = 0x1C91250
    GETTER_BYTES = bytes.fromhex("48 8b 81 a8 37 00 00 48 85 c0 74 05 48 8b 40 20 c3")
    WORLD_RVA = 0x17F5338

    def __init__(self, game_dir):
        self.executable = (Path(game_dir) / "MadMax.exe").resolve()
        with self.executable.open("rb") as source:
            self.supported = hashlib.file_digest(source, "sha256").hexdigest() == self.EXECUTABLE_SHA256
        self.lock = threading.Lock()
        self.process = None
        self.last_search = 0.0

    def _find_process(self):
        now = time.monotonic()
        if now - self.last_search < 2:
            return
        self.last_search = now
        for process in Path('/proc').iterdir():
            if not process.name.isdecimal():
                continue
            try:
                if (process / 'comm').read_text().strip() != 'MadMax.exe':
                    continue
                for line in (process / 'maps').read_text().splitlines():
                    fields = line.split(maxsplit=5)
                    if len(fields) == 6 and fields[5] == str(self.executable) and int(fields[2], 16) == 0:
                        self.process = (process, int(fields[0].split('-')[0], 16))
                        return
            except (OSError, ValueError):
                continue

    def current(self):
        with self.lock:
            if not self.supported:
                raise ValueError('Live-positie niet beschikbaar voor deze gameversie')
            if self.process is None:
                self._find_process()
            if self.process is None:
                raise ValueError('Mad Max draait niet')
            process, base = self.process
            try:
                if (process / 'comm').read_text().strip() != 'MadMax.exe':
                    raise ValueError('Spelproces gewijzigd')
                fd = os.open(process / 'mem', os.O_RDONLY)
                try:
                    def read(address, size):
                        data = os.pread(fd, size, address)
                        if len(data) != size:
                            raise ValueError('Live-geheugen niet beschikbaar')
                        return data

                    def pointer(address):
                        value = struct.unpack('<Q', read(address, 8))[0]
                        if not value:
                            raise ValueError('Speler nog niet geladen')
                        return value

                    if read(base + self.GETTER_RVA, len(self.GETTER_BYTES)) != self.GETTER_BYTES:
                        raise ValueError('Live-positiecode nog niet beschikbaar')
                    world = pointer(base + self.WORLD_RVA)
                    controller = pointer(world + 0x37A8)
                    player = pointer(controller + 0x20)
                    transform = struct.unpack('<16f', read(player + 0x1D8, 64))
                    x, y, z = transform[12:15]
                    if pointer(controller + 0x20) != player:
                        raise ValueError('Speler wisselt; volgende meting afwachten')
                    if not all(math.isfinite(value) for value in (x, y, z)) or not (-16384 <= x <= 16384 and -16384 <= z <= 16384 and -5000 <= y <= 10000):
                        raise ValueError('Live-positie buiten kaartbereik')
                    # The player faces local -Z; observed forward travel aligns with this axis.
                    forward_x, forward_z = -transform[8], -transform[10]
                    heading = None
                    if all(math.isfinite(value) for value in transform[:12]):
                        forward_length = math.hypot(forward_x, forward_z)
                        if 0.1 <= forward_length <= 1.01:
                            heading = math.degrees(math.atan2(forward_x, -forward_z)) % 360
                    return {'x': x, 'y': y, 'z': z, 'heading': heading,
                            'sampled_at': time.time(), 'source': 'game-memory'}
                finally:
                    os.close(fd)
            except (OSError, ValueError):
                if not process.exists():
                    self.process = None
                raise
