# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Partition tables of CMD FD-2000 and FD-4000 disk images.

   This follows the D1M, D2M, and D4M handling of VICE. An image is a
   sequence of 256-byte sectors ending with the system partition, whose sixth
   sector holds the `CMD FD SERIES` signature at offset $F0 and the default
   partition number at offset $E2. The partition table follows in the four
   sectors starting with the ninth sector of the system partition, as 32
   entries of 32 bytes. Entry 0 describes the system partition itself, and
   each other entry in use holds the partition type at offset 2, the name at
   offset 5, and the start and size of the partition in 512-byte blocks as
   24-bit big-endian values at offsets $15 and $1D.'''

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ._cbmdos import D64_35, D71, D81, SECTOR_SIZE, Geometry, name

if TYPE_CHECKING:
    from typing import Final, Self

    from ...types.file import ROBinary

#: Signature of the system partition of CMD FD images.
FD_MAGIC: Final = b'CMD FD SERIES   '

#: Number of sectors at the end of an image that hold the system partition, by the number of sectors in the image.
SYSTEM_SECTORS: Final = frozendict({
    3240: 40,
    6480: 80,
    12960: 160,
})

#: Names of the partition types.
PARTITION_TYPES: Final = frozendict({
    1: 'Native',
    2: '1541 emulation',
    3: '1571 emulation',
    4: '1581 emulation',
    5: '1581 CP/M emulation',
})

_BLOCK_SIZE: Final = 0x200
_ENTRY_SIZE: Final = 0x20
_ENTRIES: Final = 32
_HEADER_SECTOR: Final = 5
_TABLE_SECTOR: Final = 8
_SYSTEM_TYPE: Final = 0xff


def native(tracks: int) -> Geometry:
    '''Return the geometry of a native partition holding `tracks` tracks of 256 sectors.'''
    return Geometry(
        drive='CMD native', tracks=(0x100,) * tracks, header=(1, 1),
        name_offset=0x04, id_offset=0x16, dos_type_offset=0x19, directory=(1, 0x22),
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class Partition:
    '''A partition of a CMD FD image, located by its byte offset and size in the image.'''
    number: int
    kind: int
    name: str
    offset: int
    size: int

    @property
    def type_name(self: Self) -> str:
        '''The name of the partition type.'''
        return PARTITION_TYPES.get(self.kind, f'Unknown ({self.kind})')

    @property
    def geometry(self: Self) -> Geometry | None:
        '''The layout of the Commodore DOS disk in the partition, or None if it holds none that fits.'''
        match self.kind:
            case 1:
                geometry = native(self.size // (0x100 * SECTOR_SIZE))
            case 2:
                geometry = D64_35
            case 3:
                geometry = D71
            case 4:
                geometry = D81
            case _:
                return None
        return geometry if 0 < geometry.size <= self.size else None


def _read(source: ROBinary, offset: int, size: int) -> bytes:
    source.seek(offset)
    data = source.read(size)
    if len(data) != size:
        raise ValueError('Truncated CMD FD image')
    return data


def system_offset(sectors: int) -> int:
    '''Return the byte offset of the system partition of an image of `sectors` sectors.'''
    return (sectors - SYSTEM_SECTORS[sectors]) * SECTOR_SIZE


def probe(source: ROBinary, sectors: int) -> bool:
    '''Return whether an image of `sectors` sectors holds a CMD FD system partition.'''
    try:
        header = _read(source, system_offset(sectors) + _HEADER_SECTOR * SECTOR_SIZE, SECTOR_SIZE)
    except ValueError:
        return False
    return header[0xf0:0x100] == FD_MAGIC


def read_table(source: ROBinary, sectors: int) -> tuple[int, tuple[Partition, ...]]:
    '''Return the default partition number and the partitions of an image of `sectors` sectors.

       Partitions that extend into the system partition are left out.'''
    system = system_offset(sectors)
    header = _read(source, system + _HEADER_SECTOR * SECTOR_SIZE, SECTOR_SIZE)
    table = _read(source, system + _TABLE_SECTOR * SECTOR_SIZE, _ENTRIES * _ENTRY_SIZE)
    partitions = []
    for number in range(1, _ENTRIES):
        entry = table[number * _ENTRY_SIZE:(number + 1) * _ENTRY_SIZE]
        kind = entry[2]
        if kind in (0, _SYSTEM_TYPE):
            continue
        offset = int.from_bytes(entry[0x15:0x18], 'big') * _BLOCK_SIZE
        size = int.from_bytes(entry[0x1d:0x20], 'big') * _BLOCK_SIZE
        if not size or offset + size > system:
            continue
        partitions.append(Partition(number=number, kind=kind, name=name(entry[5:0x15]), offset=offset, size=size))
    return header[0xe2], tuple(partitions)
