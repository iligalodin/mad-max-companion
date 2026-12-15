"""Read settled authored marker eligibility without invoking or mutating game code.

The emitted GUI list is rebuilt in place and its count is incremented BEFORE
entry publication. Even an identical repeated prefix does not prove complete
availability. Instead require every authored ID in the full native registry,
unchanged headers and matching routing-relevant projections across two reads.
This is not an atomic game transaction; loading/unsupported states fail closed.

Native producer RVA 0x1DED730 establishes enabled-or-type-override, removal,
visibility and world-map category gates. +0xC8 is a type override, not simply a
Boolean. Discovery animation is not eligibility. Eligibility is not completion.
Evidence: ev_494d109bdbe040ea60e938b7383d5d380f3987fdbc2eb4bbab52f1e41189fa40,
ev_60cd1d8665f162a875c7fac3608fbf28c1a2fed2a95b1c0fc837b9ed29ea0c75,
ev_f7e5694035786495822159c61686a81e095e7b24a1dcd65b54c998518a9a317e.
"""

import hashlib
import os
import struct
import threading
import time


_MANAGER_RVA = 0x17F7F20
_STRIDE = 0xD0
_SIGNATURES = (
    (0x1DED73A, bytes.fromhex("f6411c01440f294424704c89c6440f28c34889d34889cf750d83b9c4000000000f8c35080000f6411e010f852b080000")),
    (0x1DED7F7, bytes.fromhex("f30f104744f30f59c00f2fc87317f6471c0875110f2f7734730b80c902888fc9000000eb1180bfc800000000750884c00f8458070000")),
    (0x1DED8B0, bytes.fromhex("84c07409440fb6f8eb1424e95c83bfc4000000007c08440fb6bfc4000000")),
    (0x1DEE089, bytes.fromhex("89eb395808762a89d94c8d4424500f28de4889fa4869c9d0000000480308e884f6ffff488b056d9ea0ffffc33b580872d6")),
)


def _registry_projection(data, expected_ids):
    if len(data) != len(expected_ids) * _STRIDE:
        raise ValueError("Onvolledige native locatiegegevens")
    records = {}
    for offset in range(0, len(data), _STRIDE):
        identity = struct.unpack_from("<Q", data, offset + 0x20)[0]
        if identity in records:
            raise ValueError("Native locatielijst wisselt van toestand")
        records[identity] = (data[offset + 0x1C] & 0xC1, data[offset + 0x1E] & 1,
                             data[offset + 0x60], struct.unpack_from("<i", data, offset + 0xC4)[0],
                             data[offset + 0xC8], data[offset + 0xC9] & 2)
    if records.keys() != expected_ids:
        raise ValueError("Native locatielijst nog niet volledig geladen")
    return records


def _eligible(records, renderable_ids, scavenging_ids):
    visible, scavenging = [], []
    for identity, (flags, removed, base_type, override, force_type, is_visible) in records.items():
        if identity not in renderable_ids:
            continue
        if not ((flags & 1 or override >= 0) and not removed
                and (is_visible or force_type) and flags & 0xC0):
            continue
        visible.append(identity)
        effective_type = force_type or (override & 0xFF if override >= 0 else base_type)
        if identity in scavenging_ids and effective_type == 62:
            scavenging.append(identity)
    return sorted(visible), sorted(scavenging)


def _process_start(process):
    if (process / "comm").read_text().strip() != "MadMax.exe":
        raise ValueError("Spelproces gewijzigd")
    return (process / "stat").read_text().rsplit(")", 1)[1].split()[19]


def _id_digest(identities):
    digest = hashlib.sha256()
    for identity in identities:
        digest.update(struct.pack("<Q", identity))
    return digest.hexdigest()


class LiveMapVisibility:
    def __init__(self, live_position, points, exclusions):
        self.live_position = live_position
        self.renderable_ids = frozenset(int(point["source_id"], 16) for point in points
                                        if point["source"] == "mapicons")
        self.expected_ids = self.renderable_ids | frozenset(int(point["source_id"], 16)
            for point in exclusions if point["source"] == "mapicons")
        self.scavenging_ids = frozenset(int(point["source_id"], 16) for point in points
            if point["source"] == "mapicons" and point["type"] == "62")
        self.lock = threading.Lock()
        self.cached = None
        self.cached_at = 0.0
        self.cached_process = None

    def current(self):
        with self.lock:
            self.live_position.current()
            target = self.live_position.process
            if target is None:
                raise ValueError("Spelproces gewijzigd; volgende meting afwachten")
            process, base = target
            process_start = _process_start(process)
            identity = (process, base, process_start)
            if self.cached_process == identity and time.monotonic() - self.cached_at < 0.5:
                return self.cached
            fd = os.open(process / "mem", os.O_RDONLY)
            try:
                def read(address, size):
                    if not 0x10000 <= address < 0x800000000000 or address + size >= 0x800000000000:
                        raise ValueError("Ongeldig native locatieadres")
                    data = os.pread(fd, size, address)
                    if len(data) != size:
                        raise ValueError("Native kaartgeheugen niet beschikbaar")
                    return data

                def snapshot():
                    if read(base + 0x29F7FEB, 4) != bytes.fromhex("a16994da"):
                        raise ValueError("Native kaartstatus nog niet beschikbaar")
                    manager_bytes = read(base + _MANAGER_RVA, 8)
                    manager = struct.unpack("<Q", manager_bytes)[0]
                    header = read(manager, 12)
                    array, count = struct.unpack("<QI", header)
                    if count != len(self.expected_ids) or not 0 < count <= 4096:
                        raise ValueError("Native locatielijst nog niet volledig geladen")
                    records = _registry_projection(read(array, count * _STRIDE), self.expected_ids)
                    if (read(manager, 12) != header or read(base + _MANAGER_RVA, 8) != manager_bytes
                            or read(base + 0x29F7FEB, 4) != bytes.fromhex("a16994da")):
                        raise ValueError("Native locatielijst wordt bijgewerkt")
                    return manager_bytes, header, records

                for rva, signature in _SIGNATURES:
                    if read(base + rva, len(signature)) != signature:
                        raise ValueError("Native kaartcode niet beschikbaar voor deze gameversie")
                settled = None
                for _ in range(3):
                    first = snapshot()
                    time.sleep(0.02)
                    second = snapshot()
                    if first == second:
                        settled = second[2]
                        break
                if settled is None or _process_start(process) != process_start:
                    raise ValueError("Spelwereld wisselt; volgende meting afwachten")
                visible, scavenging = _eligible(settled, self.renderable_ids, self.scavenging_ids)
                result = {"visible_ids": [f"0x{value:016x}" for value in visible],
                          "scavenging_ids": [f"0x{value:016x}" for value in scavenging],
                          "revision": _id_digest(visible), "scavenging_revision": _id_digest(scavenging),
                          "sampled_at": time.time(), "source": "native-map-registry",
                          "registry_count": len(settled)}
                self.cached = result
                self.cached_at = time.monotonic()
                self.cached_process = identity
                return result
            finally:
                os.close(fd)
