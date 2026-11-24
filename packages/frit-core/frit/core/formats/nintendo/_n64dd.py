# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''64DD disk geometry and Nintendo MultiFileSystem volumes.'''

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Self
lazy from collections import defaultdict
lazy from datetime import datetime
lazy from functools import reduce
lazy from operator import xor
lazy from struct import iter_unpack

from ...rom.base import ROMFSImage
from ...rom.fs._filesystem import _Directory, _Extent, _FilesystemFile, _Stream
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping

    from ...rom.base import ROMFSDir, ROMFSFile
    from ...types.file import ROBinary

_SYSTEM_BLOCKS: Final = 24
_SYSTEM_BLOCK_SIZE: Final = 232 * 85
_SDK_SIZE: Final = 0x03de_c800
_MAME_SIZE: Final = 0x0435_b0c0
_D64_DATA: Final = 0x200
# Disk-type zone order and physical geometry follow Mupen64Plus's 64DD disk definitions.
_ZONES: Final = (
    (0, 1, 2, 9, 8, 3, 4, 5, 6, 7, 15, 14, 13, 12, 11, 10),
    (0, 1, 2, 3, 10, 9, 8, 4, 5, 6, 7, 15, 14, 13, 12, 11),
    (0, 1, 2, 3, 4, 11, 10, 9, 8, 5, 6, 7, 15, 14, 13, 12),
    (0, 1, 2, 3, 4, 5, 12, 11, 10, 9, 8, 6, 7, 15, 14, 13),
    (0, 1, 2, 3, 4, 5, 6, 13, 12, 11, 10, 9, 8, 7, 15, 14),
    (0, 1, 2, 3, 4, 5, 6, 7, 14, 13, 12, 11, 10, 9, 8, 15),
    (0, 1, 2, 3, 4, 5, 6, 7, 15, 14, 13, 12, 11, 10, 9, 8),
)
_TRACKS: Final = (158, 158, 149, 149, 149, 149, 149, 114) * 2
_BLOCK_SIZES: Final = tuple(size * 85 for size in (232, 216, 208, 192, 176, 160, 144, 128, 216, 208, 192, 176, 160, 144, 128, 112))
_RAM_START: Final = (1418, 1966, 2514, 3062, 3610, 4088, 4292)
_BLOCK_COUNT: Final = 4292

_ENTRY_SIZE: Final = 0x30
_RAM_FAT: Final = 0x3c
_RAM_DIRECTORY: Final = 0x16b0
_DIRECTORY: Final = 0x8000
_FILE: Final = 0x4000
_ENCODED: Final = 0x0400


def _u16(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset:offset + 2], 'big')


@dataclass(frozen=True, slots=True, kw_only=True)
class _Disk:
    size: int
    system: bytes
    kind: int
    rom_end: int  # Exclusive user LBA bounds.
    ram_end: int

    @property
    def ram_start(self: Self) -> int:
        return _RAM_START[self.kind]

    def blocks(self: Self) -> tuple[_Extent | None, ...]:
        '''Map user LBAs to their physical extents, leaving omitted D64 blocks absent.'''
        blocks: list[_Extent | None] = []
        offset = 0 if self.size in (_SDK_SIZE, _MAME_SIZE) else _D64_DATA
        lba = -_SYSTEM_BLOCKS
        zone_offsets = [0]
        for tracks, size in zip(_TRACKS, _BLOCK_SIZES, strict=True):
            zone_offsets.append(zone_offsets[-1] + tracks * 2 * size)
        defects = b''
        for zone in _ZONES[self.kind]:
            size = _BLOCK_SIZES[zone]
            tracks = _TRACKS[zone] - 12
            if self.size == _MAME_SIZE:
                first = self.system[0x07 + zone] if zone else 0
                end = self.system[0x08 + zone]
                defects = self.system[0x20 + first:0x20 + end]
            for block in range(tracks * 2):
                if self.size == _MAME_SIZE:
                    track = block // 2 if zone < 8 else tracks - 1 - block // 2
                    for defect in defects:
                        if defect > track:
                            break
                        track += 1
                    if track >= _TRACKS[zone]:
                        raise ValueError('64DD track outside its physical zone')
                    side = int((lba + _SYSTEM_BLOCKS) % 4 in (1, 2))
                    offset = zone_offsets[zone] + (track * 2 + side) * size
                present = lba >= 0 and (lba < self.rom_end or self.ram_start <= lba < self.ram_end)
                if lba >= 0:
                    blocks.append(_Extent(start=offset, size=size) if present else None)
                if self.size == _SDK_SIZE or (self.size != _MAME_SIZE and present):
                    offset += size
                lba += 1
        return tuple(blocks)


def _block_bytes(kind: int, start: int, end: int) -> int:
    '''Return the byte length of a user LBA range in logical order.'''
    total = 0
    zone_start = -_SYSTEM_BLOCKS
    for zone in _ZONES[kind]:
        zone_end = zone_start + 2 * (_TRACKS[zone] - 12)
        total += max(0, min(end, zone_end) - max(start, zone_start)) * _BLOCK_SIZES[zone]
        zone_start = zone_end
    return total


def _probe(source: ROBinary) -> _Disk | None:
    '''Identify SDK, MAME, and compact D64 layouts by their system data and image size.'''
    with stream_lock(source):
        position = source.tell()
        try:
            size = source.seek(0, 2)
            full = size in (_SDK_SIZE, _MAME_SIZE)
            for index in (0, 1, 2, 3, 8, 9, 10, 11) if full else (0,):
                source.seek(index * _SYSTEM_BLOCK_SIZE)
                sector_size = 192 if index in (2, 3, 10, 11) else 232
                system = source.read(sector_size * 85 if full else 232)
                if len(system) < 232 or system[:4] not in (b'\xe8\x48\xd3\x16', b'\x22\x63\xee\x56', bytes(4)):
                    continue
                kind = system[5] & 0x0f
                load_blocks = _u16(system, 6)
                load_address = int.from_bytes(system[0x1c:0x20], 'big')
                if system[5] & 0xe0 or kind >= len(_ZONES) or not 0 < load_blocks <= _BLOCK_COUNT:
                    continue
                if not 0x8000_0000 <= load_address < 0x8080_0000:
                    continue
                ram_start = _RAM_START[kind]
                if full:
                    if system != system[:sector_size] * 85:
                        continue
                    ends = system[0x08:0x18]
                    if size == _MAME_SIZE and (ends[-1] > 192 or ends != bytes(sorted(ends))):
                        continue
                    return _Disk(size=size, system=system, kind=kind, rom_end=ram_start, ram_end=_BLOCK_COUNT)
                rom_end = _u16(system, 0xe0) + 1
                first_ram, last_ram = _u16(system, 0xe2), _u16(system, 0xe4)
                if not load_blocks <= rom_end <= ram_start:
                    continue
                if first_ram == last_ram == 0xffff:
                    ram_end = ram_start
                elif first_ram == ram_start <= last_ram < _BLOCK_COUNT:
                    ram_end = last_ram + 1
                else:
                    continue
                expected = _D64_DATA + _block_bytes(kind, 0, rom_end) + _block_bytes(kind, ram_start, ram_end)
                if size == expected:
                    return _Disk(size=size, system=system, kind=kind, rom_end=rom_end, ram_end=ram_end)
            return None
        finally:
            source.seek(position)


def _entries(data: bytes, start: int) -> Iterator[bytes]:
    for offset in range(start, len(data) - _ENTRY_SIZE + 1, _ENTRY_SIZE):
        yield data[offset:offset + _ENTRY_SIZE]


def _decode(data: bytes, encoding: str = 'shift_jis') -> str:
    return data.split(b'\0', 1)[0].decode(encoding, errors='replace')


def _created(entry: bytes) -> dict[str, object]:
    value = int.from_bytes(entry[0x2c:0x30], 'big')
    year = value >> 25
    second = (value & 31) * 2
    if year > 99 or second > 59:
        return {}
    try:
        timestamp = datetime(1996 + year, (value >> 21) & 15, (value >> 16) & 31, (value >> 11) & 31, (value >> 5) & 63, second)
    except ValueError:
        return {}
    return {'created': timestamp.isoformat()}


class MFSImage(_Stream, ROMFSImage):
    '''A read-only Nintendo 64DD MultiFileSystem volume.

       Read individual entries through their own streams. The position of each
       stream belongs to its caller, while reads from different streams share
       the underlying image safely.
    '''
    __slots__ = ('_root', '_records', '_blocks', '_start', '_end', '_fat')

    FORMAT = '64DD MFS'

    def __init__(
        self: Self, source: ROBinary, blocks: tuple[_Extent | None, ...], start: int, end: int,
        data_start: int, data_end: int, header: bytes, records: Iterable[bytes], fat: tuple[int, ...] = (),
    ) -> None:
        super().__init__(source, tuple(block for block in blocks[start:end] if block is not None), '')
        self._blocks = blocks
        self._start = data_start
        self._end = data_end
        self._fat = fat
        entries = iter(records)
        root = next(entries, b'')
        if not _valid_root(root):
            raise ValueError('Invalid 64DD MFS root directory')
        grouped: dict[int, list[tuple[int, bytes]]] = defaultdict(list)
        ids = {0}
        for index, entry in enumerate(entries, 1):
            attribute = _u16(entry, 0) & (_DIRECTORY | _FILE)
            if attribute == _DIRECTORY:
                directory = _u16(entry, 0x0a)
                if directory in ids or directory >= 0xfffe:
                    continue
                ids.add(directory)
            elif attribute != _FILE:
                continue
            grouped[_u16(entry, 2)].append((index, entry))
        self._records = frozendict({key: tuple(value) for key, value in grouped.items()})
        self._root = _Directory(self, self._children(0), '')
        self._stat_metadata.update(
            partition='ram' if fat else 'rom', volume_name=_decode(header[0x10:0x24]), **_created(root),
        )

    @property
    def fs_image(self: Self) -> Self:
        return self

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._root.children

    def _children(self: Self, parent: int) -> Iterator[tuple[str, ROMFSDir | ROMFSFile]]:
        names: set[str] = set()
        for index, entry in self._records.get(parent, ()):
            attr = _u16(entry, 0)
            name = _decode(entry[0x10:0x24])
            if attr & _FILE:
                extension = _decode(entry[0x24:0x29], 'ascii')
                if extension:
                    name = f'{name}.{extension}'
            name = name.replace('/', '_').replace('\\', '_').replace(':', '_')
            if name in ('', '.', '..'):
                name = f'entry{index}'
            while name in names:
                name = f'{name}~{index}'
            child: _Directory[Self] | _FilesystemFile[Self]
            if attr & _DIRECTORY:
                child = _Directory(self, self._children(_u16(entry, 0x0a)), name)
            else:
                try:
                    extents = self._file_extents(entry)
                except ValueError:
                    continue
                child = _FilesystemFile(self._source, self, extents, name)
            child._stat_metadata.update(attributes=attr, **_created(entry))
            if attr & _FILE and attr & _ENCODED:
                child._stat_metadata['encoded'] = True
            names.add(name)
            yield name, child

    def _file_extents(self: Self, entry: bytes) -> tuple[_Extent, ...]:
        lba = _u16(entry, 0x0a)
        remaining = int.from_bytes(entry[0x0c:0x10], 'big')
        offset = 0 if self._fat else _u16(entry, 0x2a)
        if self._fat:
            lba += self._start - 6
        extents = []
        seen: set[int] = set()
        while remaining:
            if not self._start <= lba < self._end or lba in seen:
                raise ValueError('Invalid 64DD MFS file block or FAT cycle')
            block = self._blocks[lba]
            if block is None or block.start is None or offset >= block.size:
                raise ValueError('Invalid 64DD MFS file offset')
            seen.add(lba)
            size = min(remaining, block.size - offset)
            extents.append(_Extent(start=block.start + offset, size=size))
            remaining -= size
            offset = 0
            if self._fat:
                ram_start = self._start - 6
                next_block = self._fat[lba - ram_start]
                if not remaining and next_block != 0xffff:
                    raise ValueError('64DD MFS FAT chain exceeds file size')
                lba = ram_start + next_block
            else:
                lba += 1
        return tuple(extents)


def _valid_root(entry: bytes) -> bool:
    return (
        len(entry) == _ENTRY_SIZE
        and _u16(entry, 0) & (_DIRECTORY | _FILE) == _DIRECTORY
        and _u16(entry, 2) == 0xfffe
        and _u16(entry, 0x0a) == 0
    )


def open_mfs(source: ROBinary, disk: _Disk) -> Iterator[MFSImage]:
    '''Yield valid ROM and RAM MFS volumes in disk order.'''
    try:
        blocks = disk.blocks()
    except ValueError:
        return
    image = _Stream(source, (_Extent(start=0, size=disk.size),), '')

    def read_block(lba: int) -> bytes:
        block = blocks[lba]
        if block is None or block.start is None:
            raise ValueError('Missing 64DD MFS block')
        return image._at(block.start, block.size)

    def rom_records(last: bytes, start: int) -> Iterator[bytes]:
        yield from _entries(last, _ENTRY_SIZE)
        for lba in range(disk.rom_end - 2, start - 1, -1):
            yield from _entries(read_block(lba), 0)

    try:
        last = read_block(disk.rom_end - 1)
        count = _u16(last, 0x28)
        if last.startswith(b'64dd-Multi0201') and last[0x0f] == disk.kind and 0 < count <= disk.rom_end:
            yield MFSImage(source, blocks, 0, disk.rom_end, 0, disk.rom_end - count, last, rom_records(last, disk.rom_end - count))
    except ValueError:
        pass

    candidates = []
    for start in (disk.ram_start, disk.ram_start + 3):
        if start + 3 > disk.ram_end:
            continue
        try:
            table = b''.join(read_block(lba) for lba in range(start, start + 3))
        except ValueError:
            continue
        if table.startswith(b'64dd-Multi0101') and table[0x0f] == disk.kind and _valid_root(table[_RAM_DIRECTORY:_RAM_DIRECTORY + _ENTRY_SIZE]):
            valid_checksum = reduce(xor, (word for word, in iter_unpack('>I', table)), 0) == 0
            candidates.append((valid_checksum, _u16(table, 0x28), table))
    if candidates:
        best = candidates[0]
        for candidate in candidates[1:]:
            if candidate[0] > best[0] or candidate[0] == best[0] and 0 < (candidate[1] - best[1]) % 0x1_0000 < 0x8000:
                best = candidate
        table = best[2]
        fat = tuple(value for value, in iter_unpack('>H', table[_RAM_FAT:_RAM_DIRECTORY]))
        yield MFSImage(
            source, blocks, disk.ram_start, disk.ram_end, disk.ram_start + 6, disk.ram_end, table, _entries(table, _RAM_DIRECTORY), fat,
        )
