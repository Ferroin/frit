# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Translate PKWARE ZIP disk addresses for Python's ZIP reader.'''

from typing import TYPE_CHECKING, Final
lazy import struct

lazy from zipfile import BadZipFile

lazy from ._volumes import VolumeFile, numbered_paths
lazy from ...util import open_shared, record_path_dependency

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path
    from zipfile import ZipInfo

_END: Final = b'PK\x05\x06'
_END64: Final = b'PK\x06\x06'
_LOCATOR: Final = b'PK\x06\x07'


def _end_record(path: Path) -> tuple[int, bytes] | None:
    with open_shared(path) as source:
        size = source.seek(0, 2)
        start = max(0, size - 65_535 - 22)
        source.seek(start)
        tail = source.read()
    end = len(tail)
    while (end := tail.rfind(_END, 0, end)) >= 0:
        if len(tail) - end >= 22 and len(tail) - end - 22 == int.from_bytes(tail[end + 20:end + 22], 'little'):
            return start + end, tail[end:]
    return None


def open_volumes(path: Path) -> VolumeFile | None:
    '''Open numbered byte splits or normalize the end records of a spanned ZIP.'''
    if path.name.lower().endswith('.zip.001'):
        return VolumeFile(numbered_paths(path))
    end_record = _end_record(path)
    if end_record is None:
        return None
    end, record = end_record
    disk, cd_disk, _, entries, cd_size, cd_offset = struct.unpack_from('<4H2I', record, 4)
    locator = b''
    if end >= 20:
        with open_shared(path) as source:
            source.seek(end - 20)
            locator = source.read(20)
    if locator.startswith(_LOCATOR):
        end_disk, end_offset, disks = struct.unpack_from('<IQI', locator, 4)
        if disks == 1 and end_disk == 0 and disk in (0, 0xffff):
            return None
        if disks < 2 or disk not in (disks - 1, 0xffff):
            raise BadZipFile('Invalid ZIP64 volume count')
        disk = disks - 1
    elif disk == 0:
        return None

    # The final disk index comes from the archive, but the filenames come only from the supplied path.
    paths = []
    stem = path.stem
    names = {sibling.name.lower(): sibling for sibling in sorted(path.parent.iterdir())}
    for number in range(1, disk + 1):
        name = f'{stem}.z{number:02d}'
        volume = path.with_name(name)
        record_path_dependency(volume)
        if not volume.is_file():
            record_path_dependency(path.parent)
            volume = names.get(name.lower(), volume)
            record_path_dependency(volume)
        if not volume.is_file():
            raise BadZipFile(f'Missing ZIP volume {name}')
        paths.append(volume)
    stream = VolumeFile((*paths, path))
    try:
        starts = stream.starts
        end += starts[-1]
        if locator.startswith(_LOCATOR):
            if end_disk >= len(starts):
                raise BadZipFile('Invalid ZIP64 end record disk')
            location = starts[end_disk] + end_offset
            stream.seek(location)
            raw = stream.read(56)
            if len(raw) != 56 or not raw.startswith(_END64):
                raise BadZipFile('Missing ZIP64 end record')
            length, _, _, last_disk, cd_disk, _, entries, cd_size, cd_offset = struct.unpack_from('<Q2H2I4Q', raw, 4)
            if last_disk != end_disk or location + 12 + length != end - 20:
                raise BadZipFile('Invalid ZIP64 end record')
            end = location
        if cd_disk >= len(starts):
            raise BadZipFile('Invalid ZIP central directory disk')
        directory = starts[cd_disk] + cd_offset
        if (cd_disk < disk and directory >= starts[cd_disk + 1]) or directory + cd_size != end:
            raise BadZipFile('Invalid ZIP central directory offset')
        # Give zipfile a single-disk end record with absolute offsets, then rebase
        # each local header using its own disk number after zipfile reads the directory.
        tail = (
            struct.pack('<4sQ2H2I4Q', _END64, 44, 45, 45, 0, 0, entries, entries, cd_size, directory)
            + struct.pack('<4sIQI', _LOCATOR, 0, end, 1)
            + struct.pack('<4s4H2IH', _END, 0, 0, 0xffff, 0xffff, 0xffff_ffff, 0xffff_ffff, len(record) - 22)
            + record[22:]
        )
        stream.replace_tail(end, tail)
    except BaseException:
        stream.close()
        raise
    return stream


def rebase_members(stream: VolumeFile, entries: Sequence[ZipInfo], directory: int) -> None:
    '''Translate each local header address and restore member overlap checks.'''
    starts = stream.starts
    if any(entry.volume == 0xffff for entry in entries):
        stream.seek(directory)
        for entry in entries:
            header = stream.read(46)
            name_size, extra_size, comment_size = struct.unpack_from('<3H', header, 28)
            stream.seek(name_size + extra_size + comment_size, 1)
            if entry.volume == 0xffff:
                # The disk field follows only the size and offset fields whose 32-bit values overflowed.
                fields = struct.unpack_from('<2I', header, 20) + struct.unpack_from('<I', header, 42)
                entry.volume = _zip64_disk(entry.extra, fields.count(0xffff_ffff) * 8)

    for entry in entries:
        if entry.volume >= len(starts):
            raise BadZipFile('Invalid ZIP member disk')
        start = starts[entry.volume]
        limit = starts[entry.volume + 1] if entry.volume + 1 < len(starts) else directory
        if entry.header_offset >= limit - start:
            raise BadZipFile('Invalid ZIP local header offset')
        entry.header_offset += start

    end = directory
    for entry in sorted(entries, key=lambda item: item.header_offset, reverse=True):
        setattr(entry, '_end_offset', end)
        end = entry.header_offset


def _zip64_disk(extra: bytes, offset: int) -> int:
    while len(extra) >= 4:
        kind, size = struct.unpack_from('<2H', extra)
        if kind == 1 and offset + 4 <= size <= len(extra) - 4:
            return int.from_bytes(extra[4 + offset:8 + offset], 'little')
        extra = extra[4 + size:]
    raise BadZipFile('Missing ZIP64 member disk')
