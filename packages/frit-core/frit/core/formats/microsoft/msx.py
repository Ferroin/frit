# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for MSX cartridge, cassette, floppy disk, and hard disk images.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats._platform',
    'frit.core.formats.microsoft._cas',
    'frit.core.rom.base',
    'frit.core.rom.flat',
    'frit.core.rom.fs.fat',
    'frit.core.rom.hash',
    'frit.core.rom.header.core',
    'frit.core.rom.header.data',
    'frit.core.rom.header.fields',
    'frit.core.rom.magnetic',
    'frit.core.types.frozen',
    're',
    'typing',
)

import re

from typing import TYPE_CHECKING

from ._cas import CASImage
from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMFile, ROMMedia
from ...rom.flat import FlatROM
from ...rom.fs.fat import FATImage
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.magnetic import MagneticMedia, MagneticROM, _MagneticROMMeta
from ...types.frozen import frozendict

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any, Final, Self

    from ...rom.header.core import BaseHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary
    from ...types.info import InfoDict

PLATFORM: Final = Platform.MSX

_SECTOR: Final = 0x200
_MAX_FLOPPY: Final = 1440 * _SECTOR

# Bank switching addresses written by each mapper, as counted by the fMSX and openMSX
# heuristics for cartridges without a known hash. Ties are resolved in this order.
_MAPPER_ADDRESSES: Final = (
    ('ASCII 8', frozenset({0x6000, 0x6800, 0x7000, 0x7800})),
    ('ASCII 16', frozenset({0x6000, 0x7000, 0x77ff})),
    ('Konami SCC', frozenset({0x5000, 0x7000, 0x9000, 0xb000})),
    ('Konami', frozenset({0x4000, 0x6000, 0x8000, 0xa000})),
)
_LD_NN_A: Final = re.compile(rb'\x32(..)', re.DOTALL)

_PARTITION_TYPES: Final = frozenset({0x01, 0x04, 0x06, 0x0e})
_EXTENDED_TYPES: Final = frozenset({0x05, 0x0f})
_MAX_PARTITIONS: Final = 0x80


def _validate_address(value: int) -> ValidationStatus:
    '''Entry point addresses MUST be zero or lie in pages 1 or 2 (0x4000-0xBFFF).'''
    if not value or 0x4000 <= value < 0xc000:
        return (True, '')
    return (False, f'Address {value:#06x} outside cartridge pages 1 and 2')


def _validate_entry(_value: bool, header: BaseHeader, _file: ROBinary) -> ValidationStatus:
    '''At least one of the initialization and BASIC text addresses MUST be set.'''
    if header.fields.get_value(int, 'Init') or header.fields.get_value(int, 'Text'):
        return (True, '')
    return (False, 'Neither an initialization nor a BASIC text address is set')


def _parse_entry(header: BaseHeader) -> bool:
    return bool(header.fields.get_value(int, 'Init') or header.fields.get_value(int, 'Text'))


def guess_mapper(data: bytes) -> str:
    '''Guess the mapper of a MegaROM from the bank switching addresses its code writes to with `LD (nn),A`.

       Returns ‘Unknown’ if no such write is found.'''
    counts = dict.fromkeys((name for name, _ in _MAPPER_ADDRESSES), 0)
    for match in _LD_NN_A.finditer(data):
        address = int.from_bytes(match.group(1), 'little')
        for name, addresses in _MAPPER_ADDRESSES:
            if address in addresses:
                counts[name] += 1
    best = max(counts.values())
    return next(name for name, count in counts.items() if count == best) if best else 'Unknown'


class MSXCartridgeHeader(
    FixedHeader,
    name='MSX Cartridge Header',
    regex=re.compile(rb'AB.{14}', re.DOTALL),
    offset=(0, 0x4000),
    required=True,
    fields=(
        HeaderFieldMeta(name='ID', type=FieldType.FIXED_STRING, size=2),
        HeaderFieldMeta(name='Init', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Statement', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Device', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Text', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Reserved', type=FieldType.FIXED_STRING, size=6),
    ),
    data=(
        HeaderDataMeta(name='ID', type=bytes, validator=validate_via_header_regex, must_validate=True),
        HeaderDataMeta(name='Init', type=int, validator=_validate_address, must_validate=True),
        HeaderDataMeta(name='Statement', type=int, validator=_validate_address, must_validate=True),
        HeaderDataMeta(name='Device', type=int, validator=_validate_address, must_validate=True),
        HeaderDataMeta(name='Text', type=int, validator=_validate_address, must_validate=True),
        HeaderDataMeta(name='Has Entry Point', parser=_parse_entry, validator=_validate_entry, must_validate=True),
    ),
):
    '''Class for the 16-byte header of MSX cartridge ROMs.

       The header consists of the ID ‘AB’, the addresses of the initialization
       routine, the CALL statement handler, the device handler, and the tokenized
       BASIC program text (each 0 if absent, and otherwise within pages 1 and 2),
       and 6 reserved bytes. It is found at the start of the ROM, or 16 KiB into
       it for ROMs that start in page 0.'''
    __slots__ = ()


class MSXCartridge(
    FlatROM,
    name='MSX Cartridge Dump',
    id='microsoft-msx-cartridge',
    aliases=frozenset({
        'msx-cartridge',
    }),
    file_extensions=frozenset({
        '.rom',
        '.mx1',
        '.mx2',
        '.ri',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        MSXCartridgeHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=0x10,
        maximum=0x800000,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for MSX cartridge ROMs.

       ROMs larger than 64 KiB (MegaROMs) need a mapper, which is guessed by
       counting writes to the bank switching addresses of each common mapper.'''
    __slots__ = ('_mapper',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        data = self._parts['patched']
        if data.size > 0x10000:
            data.seek(0)
            self._mapper = guess_mapper(data.read())
        else:
            self._mapper = 'None'

    @property
    def mapper(self: Self) -> str:
        '''The guessed mapper: ‘None’ for ROMs of up to 64 KiB, otherwise a mapper name or ‘Unknown’.'''
        return self._mapper

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {'mapper': self._mapper}


class MSXCassetteHeader(
    FixedHeader,
    name='MSX CAS Block Header',
    regex=re.compile(re.escape(b'\x1f\xa6\xde\xba\xcc\x13\x7d\x74')),
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.FIXED_STRING, size=8),
    ),
    data=(
        HeaderDataMeta(name='Magic', type=bytes, validator=validate_via_header_regex, must_validate=True),
    ),
):
    '''Class for the block header at the start of MSX CAS images.'''
    __slots__ = ()


class MSXCassette(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='MSX Cassette Image (CAS)',
    id='microsoft-msx-cas',
    aliases=frozenset({
        'msx-cas',
    }),
    file_extensions=frozenset({
        '.cas',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    headers=(
        MSXCassetteHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=8,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for MSX cassette images in CAS format.

       The files on the tape are exposed as a filesystem in the `data` part.'''
    __slots__ = ('_filesystem',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._filesystem = CASImage(self._parts['patched'])
        self._parts['data'] = self._filesystem
        self._parts['fs0'] = self._filesystem

    @property
    def filesystem(self: Self) -> CASImage:
        '''The files on the tape.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'files': tuple(self._filesystem.children),
        }


def _fat(source: ROBinary, *, media_fallback: bool) -> FATImage | None:
    try:
        return FATImage(source, media_fallback=media_fallback)
    except ValueError:
        return None


def _fat_info(filesystem: FATImage | None) -> InfoDict:
    if filesystem is None:
        return {'filesystem': None}
    return {
        'filesystem': f'FAT{filesystem.fat_bits}',
        'volume_label': filesystem.name,
        'oem_name': filesystem.oem_name,
        'media_descriptor': filesystem.media,
    }


class MSXDisk(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='MSX Floppy Disk Image',
    id='microsoft-msx-disk',
    aliases=frozenset({
        'msx-disk',
    }),
    file_extensions=frozenset({
        '.dsk',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(
        minimum=320 * _SECTOR,
        maximum=_MAX_FLOPPY,
        alignment=_SECTOR,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
    priority=90,
):
    '''Class for MSX floppy disk images.

       Files are reported as heuristic matches if they hold a FAT volume (always FAT12 at these sizes),
       described either by a BIOS parameter block or, for early MSX-DOS disks,
       by the media descriptor in the FAT. The filesystem is exposed as the
       `data` part when one is found.'''
    __slots__ = ('_filesystem',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._filesystem = _fat(self._parts['patched'], media_fallback=True)
        if self._filesystem is not None:
            self._parts['data'] = self._filesystem
            self._parts['fs0'] = self._filesystem

    @classmethod
    def _heuristic_match(cls: type[MSXDisk], file: ROBinary, size: int) -> bool:
        return _fat(file, media_fallback=True) is not None

    @property
    def filesystem(self: Self) -> FATImage | None:
        '''The FAT filesystem on the disk, or None if none was recognized.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        return super().info | _fat_info(self._filesystem)


def partitions(source: ROBinary) -> tuple[tuple[int, int, int], ...] | None:
    '''Read the partitions of an MBR, as tuples of type, start offset, and size in bytes.

       Logical partitions in extended partitions are included, and extended partitions
       themselves are not. Returns None if the first sector holds no valid MBR.'''
    size = source.seek(0, 2)
    source.seek(0)
    mbr = source.read(_SECTOR)
    if len(mbr) < _SECTOR or mbr[0x1fe:] != b'\x55\xaa':
        return None
    found: list[tuple[int, int, int]] = []

    def entries(sector: bytes) -> list[tuple[int, int, int]]:
        table = []
        for offset in range(0x1be, 0x1fe, 0x10):
            entry = sector[offset:offset + 0x10]
            if entry[0] not in (0, 0x80):
                raise ValueError('Invalid MBR partition status')
            if entry[4]:
                table.append((entry[4], int.from_bytes(entry[8:0xc], 'little'), int.from_bytes(entry[0xc:0x10], 'little')))
        return table

    try:
        primary = entries(mbr)
    except ValueError:
        return None
    if not primary:
        return None
    for kind, start, count in primary:
        if kind not in _EXTENDED_TYPES:
            found.append((kind, start * _SECTOR, count * _SECTOR))
            continue
        ebr, seen = start, set()
        while ebr and ebr not in seen and len(found) < _MAX_PARTITIONS and (ebr + 1) * _SECTOR <= size:
            seen.add(ebr)
            source.seek(ebr * _SECTOR)
            sector = source.read(_SECTOR)
            if sector[0x1fe:] != b'\x55\xaa':
                break
            try:
                table = entries(sector)
            except ValueError:
                break
            following = 0
            for entry_kind, entry_start, entry_count in table[:2]:
                if entry_kind in _EXTENDED_TYPES:
                    following = start + entry_start
                else:
                    found.append((entry_kind, (ebr + entry_start) * _SECTOR, entry_count * _SECTOR))
            ebr = following
    return tuple(found)


def _partition_info(partition: tuple[int, int, int], filesystem: FATImage | None) -> InfoDict:
    info: InfoDict = {'type': partition[0], 'offset': partition[1], 'size': partition[2]}
    return info | _fat_info(filesystem)


class MSXHardDisk(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='MSX Hard Disk Image',
    id='microsoft-msx-hdd',
    aliases=frozenset({
        'msx-hdd',
    }),
    file_extensions=frozenset({
        '.dsk',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.HARD_DISK,),
    file_size=FileSizeConstraint(
        minimum=_MAX_FLOPPY + _SECTOR,
        maximum=0x100000000,
        alignment=_SECTOR,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for MSX hard disk images, as used with Nextor and MSX-DOS 2.

       Images hold either a single FAT12 or FAT16 volume, or an MBR whose primary
       and logical partitions hold such volumes. Files are reported as heuristic
       matches if a FAT volume is found. Each partition is exposed as a part
       named `partitionNN`, numbered from 1, holding its filesystem if one is
       recognized, and the first filesystem found is the `data` part.'''
    __slots__ = ('_filesystems', '_partitions')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._partitions, self._filesystems = self._open(self._parts['patched'])
        for index, ((_kind, start, size), filesystem) in enumerate(zip(self._partitions, self._filesystems), 1):
            self._parts[f'partition{index:02}'] = filesystem or ROMFile(file=self._parts['patched'], name=f'Partition {index}',
                                                                        start=start, size=size)
        self._parts.update((f'fs{index}', fs) for index, fs in enumerate(fs for fs in self._filesystems if fs is not None))
        first = next((fs for fs in self._filesystems if fs is not None), None)
        if first is not None:
            self._parts['data'] = first

    @staticmethod
    def _open(source: ROBinary) -> tuple[tuple[tuple[int, int, int], ...], tuple[FATImage | None, ...]]:
        whole = _fat(source, media_fallback=False)
        size = source.seek(0, 2)
        if whole is not None:
            return ((0, 0, size),), (whole,)
        table = partitions(source) or ()
        table = tuple(p for p in table if p[1] + p[2] <= size and p[2])
        filesystems = tuple(
            _fat(ROMFile(file=source, name='', start=start, size=length), media_fallback=False) if kind in _PARTITION_TYPES else None
            for kind, start, length in table
        )
        return table, filesystems

    @classmethod
    def _heuristic_match(cls: type[MSXHardDisk], file: ROBinary, size: int) -> bool:
        return any(fs is not None for fs in cls._open(file)[1])

    @property
    def filesystems(self: Self) -> tuple[FATImage | None, ...]:
        '''The filesystem of each partition, or None for partitions without a recognized filesystem.'''
        return self._filesystems

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'partitions': tuple(
                frozendict(_partition_info(partition, fs)) for partition, fs in zip(self._partitions, self._filesystems)
            ),
        }
