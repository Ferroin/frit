# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Nintendo 64 ROMs.

   There are three extant formats for N64 ROM images:

   - Native, commonly referred to as ‘big endian’. Uses the same
     byte ordering that the CPU in the N64 actually sees for the
     cartridge data. Conventionally uses the extension `.z64`, though
     there are a small number of misnamed ROMs in this format with a
     `.n64` extension.
   - 32-bit little-endian, commonly referred to as ‘little
     endian’. Uses the format of the data as presented by some early,
     questionably designed, cartridge dump systems. Conventionally uses
     the `.n64` extension.
   - 16-bit little-endian, commonly referred to as ‘byte
     swapped’. Uses the same byte ordering as the data was typically
     stored on the ROM chips in an N64 cartridge. Conventionally uses
     the `.v64` extension, though No-Intro databases use the `.n64`
     extension instead.

   frit supports all three formats, as do many (but not all) Nintendo
   64 emulators. The few N64 emulators that do not support all formats
   _usually_ only support the native format, and given that this is the
   format that software on the N64 platform itself sees it’s generally
   considered the canonical form of any given ROM.

   This does not apply to 64DD disk images, which are always native (big endian).'''

import re

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Final, Self, cast
lazy import hashlib
lazy import os
lazy import struct
lazy import zlib

lazy from collections import defaultdict
lazy from datetime import datetime
lazy from functools import reduce
lazy from operator import xor
lazy from struct import iter_unpack

from ..platform import Platform
from ...file.patch import DEFAULT_LIMITS
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMFSImage, ROMMedia
from ...rom.convert import ROMConverter, convert_byte_order
from ...rom.flat import FlatROM
from ...rom.fs.filesystem import _Directory, _Extent, _FilesystemFile, _Stream
from ...rom.hash import FullHash, LibRetroCRC, RAFullMD5
from ...rom.header.core import BaseHeader, FixedHeader, VariableHeader
from ...rom.header.data import HeaderDataMeta, ValidationStatus, parse_decode, parse_direct, validate_not_unknown, validate_via_header_regex
from ...rom.header.fields import CompoundFieldMeta, CompoundFieldType, FieldType, HeaderFieldMeta
from ...rom.magnetic.base import MagneticMedia, MagneticROM, _MagneticROMMeta
from ...types.cache import Cache
lazy from ...file import FileObjectInfo, FileSource, file_source, open_file
lazy from ...rom.header.exceptions import BadHeader
lazy from ...struct import CompoundData, byte_order_transform
lazy from ...types.format import FormatMatch
lazy from ...util import file_size, has_extension, stream_lock

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
    from pathlib import Path
    from typing import Any

    from ...file.patch import Patch, PatchLimits
    from ...rom.base import ROMFSDir, ROMFSFile
    from ...types.file import ROBinary

# 64DD disk geometry and Nintendo MultiFileSystem volumes.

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


def _probe_dd_disk(source: ROBinary) -> _Disk | None:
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


_N64_CHECKSUM_CACHE: Final[Cache[tuple[FileSource, N64CIC], int]] = Cache(maxsize=256)

N64_BE_HEADER_REGEX: Final = re.compile(rb'''
\x80...           # PI BSD DOM1 config flags
...[\x0F\x5F\xAF] # Clock rate
.{4}              # Boot address
.{4}              # libultra version
.{8}              # Checksum
.{8}              # Reserved
.{20}             # Game title
.{7}              # Reserved
[NDCEZ]           # Game code: Category code
[A-Za-z0-9]{2}    # Game code: Unique code
[\0A-LNPSUW-Z]    # Game code: Region code
.                 # ROM version
.{4032}           # IPL3 code
''', re.VERBOSE | re.DOTALL)

N64_LE_HEADER_REGEX: Final = re.compile(rb'''
\x40\x12\x37\x80  # PI BSD DOM1 config flags
[\x0F\x5F\xAF]... # Clock rate
.{4}              # Boot address
.{4}              # libultra version
.{8}              # Checksum
.{8}              # Reserved
.{20}             # Game title
.{4}              # Reserved
[NDCEZ]           # Game code: Category code
.{3}              # Reserved
.                 # ROM version
[\0A-LNPSUW-Z]    # Game code: Region code
[A-Za-z0-9]{2}    # Game code: Unique code
.{4032}           # IPL3 code
''', re.VERBOSE | re.DOTALL)

N64_BS_HEADER_REGEX: Final = re.compile(rb'''
\x37\x80\x40\x12  # PI BSD DOM1 config flags
..[\x0F\x5F\xAF]. # Clock rate
.{4}              # Boot address
.{4}              # libultra version
.{8}              # Checksum
.{8}              # Reserved
.{20}             # Game title
.{6}              # Reserved
[NDCEZ]           # Game code: Category code
.                 # Reserved
[A-Za-z0-9]{2}    # Game code: Unique code
.                 # ROM version
[\0A-LNPSUW-Z]    # Game code: Region code
.{4032}           # IPL3 code
''', re.VERBOSE | re.DOTALL)

N64_HEADER_SIZE: Final = 0x40
N64_IPL3_CSUM_START: Final = 0x00001000
N64_IPL3_CSUM_SIZE: Final = 0x00100000
N64_IPL3_CSUM_END: Final = N64_IPL3_CSUM_START + N64_IPL3_CSUM_SIZE
N64_FILE_SIZE: Final = FileSizeConstraint(
    minimum=1024 * 1024,
    maximum=240 * 1024 * 1024,
    alignment=4,
)


class N64CIC(StrEnum):
    '''Enumerable of CIC variants

       The CIC is the chip in an N64 cartridge responsible for region
       lockout and copy protection. Each CIC version corresponds to a
       specific version of the IPL3 boot code.

       DYNAMIC and XPLORE64 are special cases for specific
       debugging/cheating devices.'''
    __slots__ = ()
    CIC6101 = '6101'
    CIC6102 = '6102 / 7101'
    CIC7102 = '7102'
    CIC6103 = '6103 / 7103'
    CIC6105 = '6105 / 7105'
    CIC6106 = '6106 / 7106'
    DYNAMIC = 'Dynamic'
    XPLORE64 = 'Xplore64'
    UNKNOWN = 'Unknown'


class N64MediaType(StrEnum):
    '''Enumerable of media types for Nintendo 64 ROMs.

       The ‘Expandable’ types were part of what amounts to an early
       analog to DLC, the Game Pak would have the base game, and the
       associated 64DD disk would provide additional content. Only one
       game was commercially released that used this (F-Zero X).

       The Aleck64 was an arcade hardware platform based on the N64.'''
    __slots__ = ()
    GAME_PAK = 'Game Pak'
    DISK = '64DD Disk'
    EXPANDABLE_PAK = 'Expandable Game: Game Pak Part'
    EXPANDABLE_DISK = 'Expandable Game: 64DD Disk Part'
    ALECK64 = 'Aleck64 Game Pak'
    UNKNOWN = 'Unknown'


class N64Region(StrEnum):
    '''Enumerable of regions for Nintendo 64 ROMs.'''
    __slots__ = ()
    ALL = 'All'
    AUSTRALIA = 'Australia'
    BRAZIL = 'Brazil'
    CANADA = 'Canada'
    CHINA = 'China'
    EUROPE = 'Europe'
    FRANCE = 'France'
    GATEWAY64_NTSC = 'Gateway64 (NTSC)'
    GATEWAY64_PAL = 'Gateway64 (PAL)'
    GERMANY = 'Germany'
    ITALY = 'Italy'
    JAPAN = 'Japan'
    KOREA = 'Korea'
    NETHERLANDS = 'Netherlands'
    NORTH_AMERICA = 'North America'
    SCANDINAVIA = 'Scandinavia'
    SPAIN = 'Spain'
    UNKNOWN = 'Unknown'


N64_64DD_MEDIA: Final = frozenset({
    N64MediaType.DISK,
    N64MediaType.EXPANDABLE_DISK,
})

N64_IPL3_CSUM_SEED: Final = frozendict({
    N64CIC.CIC6101: 0x3f,
    N64CIC.CIC6102: 0x3f,
    N64CIC.CIC7102: 0x3f,
    N64CIC.CIC6103: 0x78,
    N64CIC.CIC6105: 0x91,
    N64CIC.CIC6106: 0x85,
})

N64_IPL3_CSUM_MAGIC: Final = frozendict({
    N64CIC.CIC6101: 0x5d588b65,
    N64CIC.CIC6102: 0x5d588b65,
    N64CIC.CIC7102: 0x5d588b65,
    N64CIC.CIC6103: 0x6c078965,
    N64CIC.CIC6105: 0x5d588b65,
    N64CIC.CIC6106: 0x6c078965,
})


def __uint32(i: int) -> int:
    '''Mask an integer to 32-bits'''
    return i & 0xffffffff


def n64_ipl3_checksum(cic: N64CIC, data: bytes) -> int:
    '''Compute the IPL3 checksum of the given data based on the specified CIC variant.

       The data must be at least 0x00101000 bytes long. The checksum is
       over the region from 0x00001000 to 0x00101000. The data _must_
       already be in the N64’s native (big-endian) byte order.

       The computation itself is a custom algorithm from Nintendo only
       used for this particular purpose, and produces a 64-bit integer
       as output. The initial state is computed from the combination
       of an 8-bit ‘seed’ provided by the CIC chip, and a ‘magic
       number’ hard-coded in the IPL3 code itself. Additionally, certain
       parts of the algorithm past the initial state vary based on the
       specific IPL3 code being used (and as a result depend directly
       on the particular CIC variant in the cartridge.

       Adapted from http://n64dev.org/n64crc.html, with some sanity
       checks.'''
    if len(data) < N64_IPL3_CSUM_END:
        raise ValueError('Data is too small')

    if len(data) % 4 != 0:
        raise ValueError('Data length must be an exact multiple of 4 bytes')

    seed = N64_IPL3_CSUM_SEED.get(cic, None)
    magic = N64_IPL3_CSUM_MAGIC.get(cic, None)

    if seed is None or magic is None:
        raise ValueError('Unknown CIC variant')

    mask = 0xffffffff
    t1 = t2 = t3 = t4 = t5 = t6 = ((seed * magic) + 1) & mask

    # Converting all words up front, inlining the 32-bit masking and
    # rotation, and reading the CIC 6105 table once avoid per-word
    # function calls and slicing. The loop itself must stay sequential,
    # because the update of t2 depends on its previous value.
    count = N64_IPL3_CSUM_SIZE // 4
    words = struct.unpack(f'>{count}I', data[N64_IPL3_CSUM_START:N64_IPL3_CSUM_END])
    table_start = N64_HEADER_SIZE + 0x0710
    table = struct.unpack('>64I', data[table_start:table_start + 0x100]) if cic == N64CIC.CIC6105 else None

    for index, d in enumerate(words):
        v = (t6 + d) & mask

        if v < t6:
            t4 = (t4 + 1) & mask

        t6 = v
        t3 ^= d
        shift = d & 0x1f
        r = ((d << shift) | (d >> (32 - shift))) & mask
        t5 = (t5 + r) & mask

        if t2 > d:
            t2 ^= r
        else:
            t2 ^= t6 ^ d

        if table is not None:
            t1 = (t1 + (table[index & 0x3f] ^ d)) & mask
        else:
            t1 = (t1 + (t5 ^ d)) & mask

    match cic:
        case N64CIC.CIC6103:
            return (
                __uint32((t6 ^ t4) + t3) << 32
            ) | (
                __uint32((t5 ^ t2) + t1)
            )
        case N64CIC.CIC6106:
            return (
                __uint32(__uint32(t6 * t4) + t3) << 32
            ) | (
                __uint32(__uint32(t5 * t2) + t1)
            )
        case _:
            return (
                __uint32(t6 ^ t4 ^ t3) << 32
            ) | (
                __uint32(t5 ^ t2 ^ t1)
            )


def _parse_clock_rate(header: BaseHeader) -> int:
    '''Parse the clock rate field from a N64 cartridge header.

       This field is used by early versions of the official SDK as
       a constant to translate from the Count register in the CPu to
       real time. The calculation is essentially never actually correct,
       but the value being ‘correct’ is important for some aspects
       of the behavior of games that used those versions of the official
       SDK.'''
    value = header.fields.get_value(int, 'Clock Rate')
    return int((value & 0xfffffff0) * 0.75)


def _parse_boot_address(header: BaseHeader) -> int:
    '''Parse the boot address from a N64 cartridge header.

       As the final step of the N64 boot process, the 1 MiB of ROM data
       starting immediately after the header gets copied to this address
       in system RAM, and then execution jumps to this address.

       The IPL3 code for two specific CIC variants handles this slightly
       differently, using an offset in addition to this value.'''
    value = header.fields.get_value(int, 'Boot Address')

    match header['CIC Variant'].value:
        case N64CIC.CIC6103:
            return value - 0x100000
        case N64CIC.CIC6106:
            return value - 0x200000
        case _:
            return value


def _parse_libultra_version(header: BaseHeader) -> str:
    '''Parse the libultra version out of a N64 cartridge header.'''
    version = header.fields.get_value(int, 'libultra Version')
    rev = header.fields.get_value(bytes, 'libultra Revision')
    v = str(version)

    if len(v) == 2 and rev[0] in range(0x41, 0x5B):
        return f'{v[0]}.{v[1]}{rev.decode("ascii")}'

    return f'Unknown ({version:02x} {rev[0]:02x})'


def _n64_file_checksum(cic: N64CIC, file: ROBinary) -> int:
    '''Compute the IPL3 checksum of a N64 ROM file in any byte order.

       Results are cached based on the source of the file, as described
       for frit.core.file.FileSource, together with the CIC variant, so that
       the checksum of a file opened with open_file() is computed only
       once when it is checked against several formats. Files from other
       sources are never cached.'''
    source = file_source(file)
    key = None if source is None else (source, cic)

    if key is not None and (cached := _N64_CHECKSUM_CACHE.get(key)) is not None:
        return cached

    cur = file.tell()
    file.seek(0, os.SEEK_SET)
    data = file.read(N64_IPL3_CSUM_END)
    file.seek(cur, os.SEEK_SET)

    if data[:0x4] == b'\x40\x12\x37\x80':
        data = byte_order_transform(data, (3, 2, 1, 0))
    elif data[:0x4] == b'\x37\x80\x40\x12':
        data = byte_order_transform(data, (1, 0, 3, 2))

    ret = n64_ipl3_checksum(cic, data)

    if key is not None:
        _N64_CHECKSUM_CACHE[key] = ret

    return ret


def _validate_n64_checksum(expected: int, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the checksum of a N64 ROM.'''
    cic = cast(N64CIC, header['CIC Variant'].value)

    if cic not in N64_IPL3_CSUM_MAGIC.keys():
        return (None, 'Unknown CIC variant')

    actual = _n64_file_checksum(cic, file)

    if actual == expected:
        return (True, '')

    return (False, f'Actual: {actual}')


def _parse_media_type(header: BaseHeader) -> N64MediaType:
    '''Parse the media type from the game code in a N64 header.

       Most documentation refers to this as the ‘Category Code’, but
       it doesn’t officially identify anything but the media type.'''
    match header.fields.get_value(bytes, 'Category Code'):
        case b'N':
            return N64MediaType.GAME_PAK
        case b'D':
            return N64MediaType.DISK
        case b'C':
            return N64MediaType.EXPANDABLE_PAK
        case b'E':
            return N64MediaType.EXPANDABLE_DISK
        case b'Z':
            return N64MediaType.ALECK64
        case _:
            return N64MediaType.UNKNOWN


def _parse_region(header: BaseHeader) -> str:
    '''Parse the region from the game code in a N64 header.'''
    match header.fields.get_value(bytes, 'Destination Code'):
        case b'\0' | b'A':
            return N64Region.ALL
        case b'B':
            return N64Region.BRAZIL
        case b'C':
            return N64Region.CHINA
        case b'D':
            return N64Region.GERMANY
        case b'E':
            return N64Region.NORTH_AMERICA
        case b'F':
            return N64Region.FRANCE
        case b'G':
            return N64Region.GATEWAY64_NTSC
        case b'H':
            return N64Region.NETHERLANDS
        case b'I':
            return N64Region.ITALY
        case b'J':
            return N64Region.JAPAN
        case b'K':
            return N64Region.KOREA
        case b'L':
            return N64Region.GATEWAY64_PAL
        case b'N':
            return N64Region.CANADA
        case b'P' | b'X' | b'Y' | b'Z':
            return N64Region.EUROPE
        case b'S':
            return N64Region.SPAIN
        case b'U':
            return N64Region.AUSTRALIA
        case b'W':
            return N64Region.SCANDINAVIA
        case _:
            return N64Region.UNKNOWN


def _parse_rom_version(header: BaseHeader) -> int:
    '''Parse the ROM version from an N64 header.

       This is nontrivial because a de-facto standard extension to
       the official header that is used by a number of Homebrew games
       repurposes the field that normally stores the ROM version to
       encode information about the actual cartridge hardware.

       If we detect that usage, the ROM version will be reported as 0.'''
    version = header.fields.get_value(CompoundData, 'ROM Version')
    ext_marker = header.fields.get_value(bytes, 'Unique Code')

    if ext_marker == b'ED':
        return 0

    return int(version)


def _parse_save_type(header: BaseHeader) -> str | None:
    '''Parse the save type from an N64 header.

       This is a third-party extension to the header format that uses
       the high four bits of the ROM Version field to encode the save
       type. It originated with the EverDrive64 flashcart, but has since
       been included in the ‘Advanced Homebrew ROM Header’ format
       that the N64 homebrew community has agreed on.

       Normally, this extension usage is indicated by the ‘Unique
       Code’ (the middle two letters of the game code) being
       ‘ED’. However, there are some (rare) cases of ROMs which have
       a save type encoded in the ROM Version but lack this indicator,
       so if the high four bits of the ROM Version decode to a recognized
       save type, that will be reported even if the ‘Unique Code’
       is not ‘ED’'''
    match header.fields.get_value(int, 'ROM Version', 'Save Type'):
        case 0x01:
            return '4K EEPROM'
        case 0x02:
            return '16K EEPROM'
        case 0x03:
            return '256K SRAM'
        case 0x04:
            return '768K SRAM'
        case 0x05:
            return 'Flash RAM'
        case 0x06:
            return '1M SRAM'
        case v:
            if header.fields.get_value(bytes, 'Unique Code') == b'ED':
                if v == 0x00:
                    return 'No Save'

                return f'Unknown ({v})'

            return None


def _parse_advanced_homebrew(field: str, subfield: str) -> Callable[[BaseHeader], int | bool | None]:
    '''Create a parser for Advanced Homebrew specific fields.'''
    def f(header: BaseHeader) -> int | bool | None:
        if header.fields.get_value(bytes, 'Unique Code') == b'ED':
            data = header.fields.get_value(CompoundData, field)
            return data[subfield]

        return None

    return f


def _parse_cic_variant(header: BaseHeader) -> N64CIC:
    '''Infer the CIC variant ID for a N64 header.

       This is done by matching the CRC32 checksum of the IPL3 code in
       the header against a list of known variants.'''
    ipl3 = header.fields.get_value(bytes, 'IPL3')

    match zlib.crc32(ipl3):
        case 0x90BB6CB5:
            return N64CIC.CIC6102
        case 0x0B050EE0:
            return N64CIC.CIC6103
        case 0x98BC2C86:
            return N64CIC.CIC6105
        case 0xACC8580A:
            return N64CIC.CIC6106
        case 0x6170A4A1:
            return N64CIC.CIC6101
        case 0x009E9EA3:
            return N64CIC.CIC7102
        case 0xE8B8467D:
            return N64CIC.DYNAMIC
        case 0x2E46B62B:
            return N64CIC.XPLORE64
        case _:
            return N64CIC.UNKNOWN


N64_HEADER_FIELDS: Final = (
    HeaderFieldMeta(
        name='Reserved 1',
        type=FieldType.FIXED_STRING,
        size=1,
    ),
    HeaderFieldMeta(
        name='PI BSD DOM1 Config',
        type=FieldType.COMPOUND,
        extra=(
            CompoundFieldMeta(
                name='Reserved',
                type=CompoundFieldType.INTEGER,
                size=2,
            ),
            CompoundFieldMeta(
                name='RLS',
                type=CompoundFieldType.INTEGER,
                size=2,
            ),
            CompoundFieldMeta(
                name='PGS',
                type=CompoundFieldType.INTEGER,
                size=4,
            ),
            CompoundFieldMeta(
                name='PWD',
                type=CompoundFieldType.INTEGER,
                size=8,
            ),
            CompoundFieldMeta(
                name='LAT',
                type=CompoundFieldType.INTEGER,
                size=8,
            ),
        ),
    ),
    HeaderFieldMeta(
        name='Clock Rate',
        type=FieldType.INTEGER,
        size=4,
    ),
    HeaderFieldMeta(
        name='Boot Address',
        type=FieldType.INTEGER,
        size=4,
    ),
    HeaderFieldMeta(
        name='Reserved 2',
        type=FieldType.FIXED_STRING,
        size=2,
    ),
    HeaderFieldMeta(
        name='libultra Version',
        type=FieldType.INTEGER,
        size=1,
    ),
    HeaderFieldMeta(
        name='libultra Revision',
        type=FieldType.FIXED_STRING,
        size=1,
    ),
    HeaderFieldMeta(
        name='Checksum',
        type=FieldType.INTEGER,
        size=8,
    ),
    HeaderFieldMeta(
        name='Reserved 3',
        type=FieldType.FIXED_STRING,
        size=8,
    ),
    HeaderFieldMeta(
        name='Game Title',
        type=FieldType.FIXED_STRING,
        size=20,
    ),
    HeaderFieldMeta(
        name='Reserved 4',
        type=FieldType.FIXED_STRING,
        size=7,
    ),
    HeaderFieldMeta(
        name='Category Code',
        type=FieldType.FIXED_STRING,
        size=1,
    ),
    HeaderFieldMeta(
        name='Unique Code',
        type=FieldType.FIXED_STRING,
        size=2,
    ),
    HeaderFieldMeta(
        name='Destination Code',
        type=FieldType.FIXED_STRING,
        size=1,
    ),
    HeaderFieldMeta(
        name='ROM Version',
        type=FieldType.COMPOUND,
        extra=(
            CompoundFieldMeta(
                name='Save Type',
                type=CompoundFieldType.INTEGER,
                size=4,
            ),
            CompoundFieldMeta(
                name='Reserved',
                type=CompoundFieldType.INTEGER,
                size=2,
            ),
            CompoundFieldMeta(
                name='Region Free',
                type=CompoundFieldType.BOOLEAN,
            ),
            CompoundFieldMeta(
                name='Serial RTC',
                type=CompoundFieldType.BOOLEAN,
            ),
        ),
    ),
    HeaderFieldMeta(
        name='IPL3',
        type=FieldType.FIXED_STRING,
        size=4032,
    ),
)

N64_HEADER_DATA: Final[tuple[HeaderDataMeta, ...]] = (
    HeaderDataMeta(
        name='PI BSD DOM1 RLS',
        parser=parse_direct(int, 'PI BSD DOM1 Config', 'RLS'),
        validator=validate_via_header_regex,
    ),
    HeaderDataMeta(
        name='PI BSD DOM1 PGS',
        parser=parse_direct(int, 'PI BSD DOM1 Config', 'PGS'),
        validator=validate_via_header_regex,
    ),
    HeaderDataMeta(
        name='PI BSD DOM1 PWD',
        parser=parse_direct(int, 'PI BSD DOM1 Config', 'PWD'),
        validator=validate_via_header_regex,
    ),
    HeaderDataMeta(
        name='PI BSD DOM1 LAT',
        parser=parse_direct(int, 'PI BSD DOM1 Config', 'LAT'),
        validator=validate_via_header_regex,
    ),
    HeaderDataMeta(
        name='Reported Clock Rate',
        parser=_parse_clock_rate,
    ),
    HeaderDataMeta(
        name='Boot Address',
        parser=_parse_boot_address,
    ),
    HeaderDataMeta(
        name='libultra Version',
        parser=_parse_libultra_version,
    ),
    HeaderDataMeta(
        name='Checksum',
        validator=_validate_n64_checksum,
    ),
    HeaderDataMeta(
        name='Game Title',
        parser=parse_decode('shift_jisx0213', 'Game Title'),
        validator=validate_not_unknown,
    ),
    HeaderDataMeta(
        name='Media Type',
        parser=_parse_media_type,
        validator=validate_not_unknown,
    ),
    HeaderDataMeta(
        name='Region',
        parser=_parse_region,
        validator=validate_not_unknown,
    ),
    HeaderDataMeta(
        name='ROM Version',
        parser=_parse_rom_version,
    ),
    HeaderDataMeta(
        name='Advanced Homebrew Save Type',
        parser=_parse_save_type,
    ),
    HeaderDataMeta(
        name='Advanced Homebrew Region Free',
        parser=_parse_advanced_homebrew('ROM Version', 'Region Free'),
    ),
    HeaderDataMeta(
        name='Advanced Homebrew Serial RTC',
        parser=_parse_advanced_homebrew('ROM Version', 'Serial RTC'),
    ),
    HeaderDataMeta(
        name='CIC Variant',
        parser=_parse_cic_variant,
        validator=validate_not_unknown,
    ),
)


class N64NativeHeader(
    FixedHeader,
    name='Nintendo 64 Cartridge Header (Big Endian)',
    regex=N64_BE_HEADER_REGEX,
    offset=0,
    required=True,
    transform=None,
    fields=N64_HEADER_FIELDS,
    data=N64_HEADER_DATA,
):
    '''ROM header class for Nintendo 64 cartridge dumps in native byte order.'''
    __slots__ = ()


class _N64DDCartridgeHeader(
    N64NativeHeader,
    name='Nintendo 64 Cartridge Header (Big Endian)',
    regex=N64_BE_HEADER_REGEX,
    offset=0,
    required=False,
    transform=None,
    fields=N64_HEADER_FIELDS,
    data=N64_HEADER_DATA,
):
    __slots__ = ()


class N64LittleEndianHeader(
    FixedHeader,
    name='Nintendo 64 Cartridge Header (Little Endian)',
    regex=N64_LE_HEADER_REGEX,
    offset=0,
    required=True,
    transform=(3, 2, 1, 0),
    fields=N64_HEADER_FIELDS,
    data=N64_HEADER_DATA,
):
    '''ROM header class for Nintendo 64 cartridge dumps in little-endian byte order.'''
    __slots__ = ()


class N64BSHeader(
    FixedHeader,
    name='Nintendo 64 Cartridge Header (Byte Swapped)',
    regex=N64_BS_HEADER_REGEX,
    offset=0,
    required=True,
    transform=(1, 0, 3, 2),
    fields=N64_HEADER_FIELDS,
    data=N64_HEADER_DATA,
):
    '''ROM header class for Nintendo 64 cartridge dumps in byte-swapped byte order.'''
    __slots__ = ()


class N64LEMD5(
    FullHash,
    name='Custom (MD5 of big endian ROM)',
):
    __slots__ = (
        '__state',
    )

    def __init__(self: Self) -> None:
        self.__state = hashlib.md5(usedforsecurity=False)

    def update(self: Self, data: bytes) -> None:
        self.__state.update(byte_order_transform(data, (3, 2, 1, 0)))

    @property
    def value(self: Self) -> str:
        return self.__state.digest().hex()


class N64BSMD5(
    FullHash,
    name='Custom (MD5 of big endian ROM)',
):
    __slots__ = (
        '__state',
    )

    def __init__(self: Self) -> None:
        self.__state = hashlib.md5(usedforsecurity=False)

    def update(self: Self, data: bytes) -> None:
        self.__state.update(byte_order_transform(data, (1, 0, 3, 2)))

    @property
    def value(self: Self) -> str:
        return self.__state.digest().hex()


class N64Native(
    FlatROM,
    name='Nintendo 64 Cartridge Dump (Native Format)',
    id='nintendo-64-native',
    aliases=frozenset({
        'n64-native',
        'z64',
    }),
    file_extensions=frozenset({
        '.z64',
        '.n64',
    }),
    preferred_extension='.z64',
    platform=Platform.NINTENDO_64,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        N64NativeHeader,
    ),
    file_size=N64_FILE_SIZE,
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'nintendo-64-little-endian': convert_byte_order((3, 2, 1, 0)),
        'nintendo-64-byte-swapped': convert_byte_order((1, 0, 3, 2)),
    }),
):
    '''Class for N64 ROMs in native (big endian) format.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[N64Native],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        if headers['Nintendo 64 Cartridge Header (Big Endian)']['Media Type'].value in N64_64DD_MEDIA:
            return FormatMatch.BAD_STRUCTURE

        return result


class N64LittleEndian(
    FlatROM,
    name='Nintendo 64 Cartridge Dump (Little Endian)',
    id='nintendo-64-little-endian',
    aliases=frozenset({
        'n64-little-endian',
    }),
    file_extensions=frozenset({
        '.n64',
    }),
    platform=Platform.NINTENDO_64,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        N64LittleEndianHeader,
    ),
    file_size=N64_FILE_SIZE,
    ra_hash=N64LEMD5,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'nintendo-64-native': convert_byte_order((3, 2, 1, 0)),
        'nintendo-64-byte-swapped': convert_byte_order((2, 3, 0, 1)),
    }),
):
    '''Class for N64 ROMs in little endian format.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[N64LittleEndian],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        if headers['Nintendo 64 Cartridge Header (Little Endian)']['Media Type'].value in N64_64DD_MEDIA:
            return FormatMatch.BAD_STRUCTURE

        return result


class N64ByteSwapped(
    FlatROM,
    name='Nintendo 64 Cartridge Dump (Byte Swapped)',
    id='nintendo-64-byte-swapped',
    aliases=frozenset({
        'n64-byte-swapped',
        'v64',
    }),
    file_extensions=frozenset({
        '.v64',
        '.n64',
    }),
    preferred_extension='.v64',
    platform=Platform.NINTENDO_64,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        N64BSHeader,
    ),
    file_size=N64_FILE_SIZE,
    ra_hash=N64BSMD5,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'nintendo-64-native': convert_byte_order((1, 0, 3, 2)),
        'nintendo-64-little-endian': convert_byte_order((2, 3, 0, 1)),
    }),
):
    '''Class for N64 ROMs in byte swapped format.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[N64ByteSwapped],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        if headers['Nintendo 64 Cartridge Header (Byte Swapped)']['Media Type'].value in N64_64DD_MEDIA:
            return FormatMatch.BAD_STRUCTURE

        return result


N64: Final = CompoundROMFormat(
    name='Nintendo 64 Cartridge Dump',
    id='nintendo-64',
    aliases=frozenset({
        'n64',
    }),
    platform=Platform.NINTENDO_64,
    formats=(
        N64Native,
        N64ByteSwapped,
        N64LittleEndian,
    ),
)


class N64DD(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Nintendo 64 64DD Disk Image',
    id='nintendo-64-64dd',
    aliases=frozenset({
        'n64-64dd',
        '64dd',
        'ndd',
    }),
    file_extensions=frozenset({
        '.d64',
        '.ndd',
    }),
    platform=Platform.NINTENDO_64,
    media_types=(MagneticMedia.N64DD,),
    headers=(
        _N64DDCartridgeHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=0x200,
        maximum=0x0435_b0c0,
        alignment=4,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for 64DD disk image ROMs.'''
    __slots__ = ('_filesystems',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        source = self._parts['patched']
        disk = _probe_dd_disk(source)
        if disk is None and not self.headers:
            raise BadHeader
        self._filesystems = tuple(open_mfs(source, disk)) if disk is not None else ()
        for index, filesystem in enumerate(self._filesystems):
            self._parts[f'fs{index}'] = filesystem

    @property
    def filesystems(self: Self) -> tuple[MFSImage, ...]:
        '''The recognized MFS volumes in disk order, with the ROM volume first when present.'''
        return self._filesystems

    @classmethod
    def _match_format(
        cls: type[N64DD],
        file: Path | FileObjectInfo,
        *args: Any,
        patches: Sequence[str | Path | Patch] = (),
        autopatch: bool = False,
        skip_patch_formats: Collection[str] = (),
        skip_container_formats: Collection[str] = (),
        patch_limits: PatchLimits = DEFAULT_LIMITS,
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        result = super()._match_format(
            file, *args, patches=patches, autopatch=autopatch, skip_patch_formats=skip_patch_formats,
            skip_container_formats=skip_container_formats, patch_limits=patch_limits, ignore_extensions=ignore_extensions, **kwargs,
        )
        if result is FormatMatch.UNDETECTABLE or result >= FormatMatch.STRUCTURE_MATCH:
            return result
        if isinstance(file, FileObjectInfo):
            return cls._match_disk(file, result, ignore_extensions)
        with open_file(
            file, patches=patches, autopatch=autopatch, skip_patch_formats=skip_patch_formats,
            skip_container_formats=skip_container_formats, patch_limits=patch_limits,
        ) as opened:
            return cls._match_disk(opened, result, ignore_extensions)

    @classmethod
    def _match_disk(cls: type[N64DD], file: FileObjectInfo, result: FormatMatch, ignore_extensions: bool) -> FormatMatch:
        if _probe_dd_disk(file.file) is None:
            # Preserve the original minimum size and the required cartridge-style header for legacy images.
            with stream_lock(file.file):
                if not 0x10_0000 <= file_size(file.file) <= 0x0400_0000:
                    return FormatMatch.INVALID
            return FormatMatch.BAD_STRUCTURE if result in (FormatMatch.EXTENSION_MATCH, FormatMatch.NO_MATCH) else result
        if not ignore_extensions and has_extension(file.node.file_name, cls.META.file_extensions):
            return FormatMatch.FULL_MATCH
        return FormatMatch.STRUCTURE_MATCH

    @classmethod
    def _extra_match_checks(
        cls: type[N64DD],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        with stream_lock(file.file):
            if not 0x10_0000 <= file_size(file.file) <= 0x0400_0000:
                return FormatMatch.INVALID
        if headers['Nintendo 64 Cartridge Header (Big Endian)']['Media Type'].value not in N64_64DD_MEDIA:
            return FormatMatch.BAD_STRUCTURE

        return result


#: The formats provided by this module.
FORMATS: Final = (
    N64,
    N64DD,
    N64ByteSwapped,
    N64LittleEndian,
    N64Native,
)
