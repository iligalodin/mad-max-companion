"""Read the game's English UI string table without external converters."""

from functools import lru_cache
from pathlib import Path
import struct

from scrap_route import Adf, archive_index, extract


@lru_cache(maxsize=4)
def _archive_index(game_dir):
    index = {}
    for folder in ("archives_win64", "patch_win64"):
        directory = Path(game_dir) / folder
        if directory.is_dir():
            index.update(archive_index(directory))
    return index


def load_asset(game_dir, name):
    """Extract a shipped asset, giving patch archives precedence."""
    return extract(_archive_index(str(Path(game_dir).resolve())), name)


@lru_cache(maxsize=4)
def _load_strings(game_dir):
    raw = load_asset(game_dir, "master_gui_eng.stringlookup")
    adf = Adf(raw)
    instances = [item for item in adf.instances if item[0] == "stringlookup"]
    if len(instances) != 1:
        raise ValueError("English localization has no unique stringlookup instance")
    _, type_hash, start, size = instances[0]
    if type_hash != 2629559962:
        raise ValueError(f"Unsupported stringlookup type {type_hash:08X}")
    data = raw[start:start + size]
    if len(data) != size or size < 48:
        raise ValueError("Truncated English stringlookup instance")
    entries, count, text, text_size = struct.unpack_from("<4Q", data)
    if entries + count * 24 > size or text + text_size > size:
        raise ValueError("English stringlookup arrays exceed the instance")
    strings = {}
    for number in range(count):
        key, relative = struct.unpack_from("<II", data, entries + number * 24)
        if relative >= text_size:
            raise ValueError("English stringlookup text offset exceeds its array")
        offset = text + relative
        end = data.find(b"\0", offset, text + text_size)
        if end < 0:
            raise ValueError("English stringlookup contains unterminated text")
        value = data[offset:end].decode("utf-8")
        if key in strings and strings[key] != value:
            raise ValueError(f"Conflicting English string key {key:08X}")
        strings[key] = value
    return strings


def load_strings(game_dir):
    """Return cached ``{Jenkins string hash: English text}``; treat as read-only.

    This is the shipped UI table, not a reconstruction from translated names.
    Empty translations remain empty; a missing key must not be invented by callers.
    """
    return _load_strings(str(Path(game_dir).resolve()))
