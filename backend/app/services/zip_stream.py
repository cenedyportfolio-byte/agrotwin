"""One ZIP of files that are already on disk (or small ones from memory), made while it is sent.

Nothing is written to the server's disk, the download starts at once, and its
size is known beforehand, so the browser can show how far it is. (Python's
zipfile can write to a connection too, but then leaves sizes and checksums out
of the files' headers, and the size of the whole is not known.)

The files are stored, not compressed: map GeoTIFFs are compressed already.
Each one is read twice, first for the checksum its header needs. Sizes and
positions from 4 GB on, and more than 65,534 files, go into ZIP64 fields, which
every current unzip reads.
"""

from __future__ import annotations

import io
import struct
import time
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

CHUNK_BYTES = 1 << 20
LIMIT = 0xFFFFFFFF  # a size or position from here on needs a ZIP64 field
IN_ZIP64_FIELD = 0xFFFFFFFF  # what the 32-bit field holds then
MANY = 0xFFFF  # as many files need one too
UTF8_NAMES = 1 << 11
PLAIN, ZIP64 = 20, 45  # the ZIP version needed to read an entry
UNIX = 3 << 8  # "made on": Linux's unzip garbles the UTF-8 names of a ZIP made on MS-DOS (0)
FILE_MODE = 0o100644 << 16  # a file everybody may read: what a ZIP made on Unix says of each entry


@dataclass
class _Entry:
    name: bytes
    path: Path | None  # None: it is not on the disk
    file: BinaryIO | None  # None: opened each time it is read
    size: int
    stamp: tuple[int, int]  # time and date, as MS-DOS packs them
    position: int = 0  # of its header in the ZIP
    checksum: int = 0

    def blocks(self) -> Iterator[bytes]:
        if self.file is not None:
            yield from self._read(self.file)
        else:
            with self.path.open("rb") as file:
                yield from self._read(file)

    def _read(self, file: BinaryIO) -> Iterator[bytes]:
        file.seek(0)
        left = self.size
        while left:
            block = file.read(min(CHUNK_BYTES, left))
            if not block:
                raise OSError(f"{self.name.decode()} became shorter while it was being sent")
            left -= len(block)
            yield block


def _dos_stamp(mtime: float) -> tuple[int, int]:
    t = time.localtime(mtime)
    if not 1980 <= t.tm_year <= 2107:  # all the format can hold
        return 0, 0x21
    return t.tm_hour << 11 | t.tm_min << 5 | t.tm_sec // 2, (t.tm_year - 1980) << 9 | t.tm_mon << 5 | t.tm_mday


def _short(value: int) -> int:
    return value if value < LIMIT else IN_ZIP64_FIELD


def _zip64_field(*values: int) -> bytes:
    """With those of the values that do not fit in 32 bits; nothing if all do."""
    long = [v for v in values if v >= LIMIT]
    return struct.pack(f"<2H{len(long)}Q", 1, 8 * len(long), *long) if long else b""


def _header(e: _Entry) -> bytes:
    """In front of the file's data."""
    extra = _zip64_field(e.size, e.size)  # unpacked and packed: the same, as nothing is compressed
    return struct.pack("<4s5H3L2H", b"PK\3\4", ZIP64 if extra else PLAIN, UTF8_NAMES, 0, *e.stamp,
                       e.checksum, _short(e.size), _short(e.size), len(e.name), len(extra)) + e.name + extra


def _directory(entries: list[_Entry], start: int) -> bytes:
    """After the last file, at `start`: the list of them all, which is what unzip programs read."""
    rows = []
    for e in entries:
        extra = _zip64_field(e.size, e.size, e.position)
        rows.append(struct.pack("<4s6H3L5H2L", b"PK\1\2", UNIX | ZIP64, ZIP64 if extra else PLAIN, UTF8_NAMES, 0,
                                *e.stamp, e.checksum, _short(e.size), _short(e.size), len(e.name), len(extra), 0, 0, 0,
                                FILE_MODE, _short(e.position)) + e.name + extra)
    listing, count = b"".join(rows), len(entries)
    end = b""
    if start >= LIMIT or count >= MANY:
        end = struct.pack("<4sQ2H2L4Q", b"PK\6\6", 44, UNIX | ZIP64, ZIP64, 0, 0, count, count, len(listing), start)
        end += struct.pack("<4sLQL", b"PK\6\7", 0, start + len(listing), 1)
    end += struct.pack("<4s4H2LH", b"PK\5\6", 0, 0, min(count, MANY), min(count, MANY), len(listing), _short(start), 0)
    return listing + end


class ZipStream:
    """Iterate over it (once) for the ZIP's bytes, `size` of them in all.
    `files`: the name in the ZIP and the file, or its content. They are opened
    now, so a file that is replaced while the ZIP is being sent is still sent as it was.
    `hold_open` False: for thousands of files (a program may only have so many
    open) that are not replaced."""

    def __init__(self, files: list[tuple[str, Path | bytes]], hold_open: bool = True):
        self._entries: list[_Entry] = []
        position = 0
        now = time.time()
        for name, path in files:
            if isinstance(path, bytes):
                entry = _Entry(name.encode(), None, io.BytesIO(path), len(path), _dos_stamp(now), position)
            else:
                file = path.open("rb") if hold_open else None
                size = file.seek(0, 2) if file else path.stat().st_size
                entry = _Entry(name.encode(), path, file, size, _dos_stamp(path.stat().st_mtime), position)
            self._entries.append(entry)
            position += len(_header(entry)) + entry.size
        self._directory_start = position
        self.size = position + len(_directory(self._entries, position))

    def __iter__(self) -> Iterator[bytes]:
        try:
            for e in self._entries:
                for block in e.blocks():
                    e.checksum = zlib.crc32(block, e.checksum)
                yield _header(e)
                yield from e.blocks()
            yield _directory(self._entries, self._directory_start)
        finally:
            for e in self._entries:
                if e.file is not None:
                    e.file.close()
