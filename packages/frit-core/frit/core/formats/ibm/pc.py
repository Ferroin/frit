# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Disk images for IBM PC compatibles.'''

from typing import TYPE_CHECKING

from .._platform import Platform
from ...rom.base import FileSizeConstraint
from ...rom.hash import RANotSupported
from ...rom.magnetic import MagneticMedia, MagneticROM, _MagneticROMMeta
from ...types.format import PRIORITY_HEURISTIC, FormatMatch
lazy from ...rom.header.exceptions import BadHeader
lazy from ...util import preserve_stream_position

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any, Final, Self

    from ...types.file import ROBinary
    from ...types.info import InfoDict

_SECTOR_SIZE: Final = 0x200
_RAW_SIZE: Final = FileSizeConstraint(minimum=_SECTOR_SIZE, alignment=_SECTOR_SIZE)

type Partition = tuple[int, int, int]


def _primary_partitions(source: ROBinary, size: int) -> tuple[Partition, ...]:
    '''Return valid MBR entries as type, byte offset, and byte size.'''
    with preserve_stream_position(source):
        source.seek(0)
        sector = source.read(_SECTOR_SIZE)
    if sector[0x1fe:] != b'\x55\xaa':
        return ()

    partitions = []
    for offset in range(0x1be, 0x1fe, 0x10):
        entry = sector[offset:offset + 0x10]
        if entry[0] not in (0, 0x80):
            return ()
        if not entry[4]:
            continue
        start = int.from_bytes(entry[8:0xc], 'little') * _SECTOR_SIZE
        length = int.from_bytes(entry[0xc:0x10], 'little') * _SECTOR_SIZE
        if not start or not length or start + length > size:
            return ()
        partitions.append((entry[4], start, length))

    return tuple(partitions)


def _partition_info(partition: Partition) -> InfoDict:
    kind, offset, size = partition
    return {'type': kind, 'offset': offset, 'size': size}


class RawHardDisk(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='IBM PC Raw Hard Disk Image',
    id='ibm-pc-hd-raw',
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({'.hdd', '.img', '.raw'}),
    platform=Platform.IBM_PC,
    media_types=(MagneticMedia.HARD_DISK,),
    headers=(),
    file_size=_RAW_SIZE,
    ra_hash=RANotSupported,
    lr_crc=RANotSupported,
):
    '''An image containing the disk's logical sectors in order.'''
    __slots__ = ('_partitions',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        disk = self._parts['data']
        if disk.size not in _RAW_SIZE:
            raise BadHeader('Raw hard disk size must be a positive multiple of 512 bytes')
        self._parts['disk'] = disk
        self._partitions = _primary_partitions(disk, disk.size)

    @classmethod
    def _match_headerless(cls: type[RawHardDisk], file: ROBinary, size: int, extension: FormatMatch) -> FormatMatch:
        if extension == FormatMatch.EXTENSION_MATCH and _primary_partitions(file, size):
            return FormatMatch.HEURISTIC_MATCH
        return FormatMatch.NO_MATCH

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'partitions': tuple(frozendict(_partition_info(partition)) for partition in self._partitions),
        }


FORMATS: Final = (RawHardDisk,)
