# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Filesystems in IDEDOS partitions of Spectrum HDF hard disks.'''

from typing import TYPE_CHECKING

from . import _filesystems as fs
from ..amstrad._cpm import CPMGeometry, CPMImage
from ...rom.fs.fat import FATImage
from ...rom.fs.filesystem import _Extent, _Stream
from ...util import le_int, read_bounded

if TYPE_CHECKING:
    from ...rom.base import ROMFSImage
    from ...types.file import ROBinary


def hdf(source: ROBinary) -> tuple[ROMFSImage, ...]:
    '''Mount supported partitions in table order on native and halved-sector HDF images.'''
    end = source.seek(0, 2)
    header = fs._at(source, 0, 128)
    disk = le_int(header, 9)
    sector_size = 256 if header[8] & 1 else 512
    track_size = le_int(header, 34) * sector_size
    table = disk
    for offset in (disk, disk + track_size):
        if offset + 64 <= end:
            system = fs._at(source, offset, 64)
            if system[:17] == b'PLUSIDEDOS      \x01':
                table = offset
                break
    else:
        return ()

    cylinders = le_int(system, 32)
    heads = system[34]
    sectors = system[35]
    if not cylinders or not heads or not sectors:
        return ()
    track_size = sectors * sector_size
    table_tracks = (le_int(system, 20) * heads + system[22]) - (le_int(system, 17) * heads + system[19]) + 1
    count = le_int(system, 38) + 1
    if table_tracks <= 0 or count * 64 > min(table_tracks * track_size, end - table):
        return ()
    source.seek(table)
    directory = read_bounded(source, count * 64)
    filesystems: list[ROMFSImage] = []
    for index in range(1, count):
        entry = directory[index * 64:(index + 1) * 64]
        kind = entry[16]
        if kind not in (3, 0x10, 0x30, 0x31):
            continue
        first_cylinder = le_int(entry, 17)
        last_cylinder = le_int(entry, 20)
        if first_cylinder >= cylinders or last_cylinder >= cylinders or entry[19] >= heads or entry[22] >= heads:
            continue
        first = first_cylinder * heads + entry[19]
        last = last_cylinder * heads + entry[22]
        start = disk + first * track_size
        length = (last + 1 - first) * track_size
        if kind in (0x30, 0x31):
            shift = entry[27] * sector_size
            start += shift
            length = (le_int(entry, 23, 4) + 1) * 512
        if length <= 0 or start + length > end:
            continue
        partition = _Stream(source, (_Extent(start=start, size=length),), '')
        try:
            if kind == 3:
                filesystems.append(_plus3dos(partition, entry))
            elif kind == 0x10:
                filesystems.append(FATImage(partition))
            elif kind == 0x30:
                filesystems.append(fs.trd(partition))
            elif length == 819200:
                filesystems.append(fs.mgt(partition))
        except ValueError:
            continue
    return tuple(filesystems)


def _plus3dos(partition: _Stream, entry: bytes) -> CPMImage:
    shift = entry[34]
    if not 3 <= shift <= 7:
        raise ValueError('Unsupported +3DOS allocation block size')
    block_size = 128 << shift
    blocks = le_int(entry, 37) + 1
    directory_size = (le_int(entry, 39) + 1) * 32
    if blocks * block_size > partition.size:
        raise ValueError('+3DOS allocation exceeds its IDEDOS partition')
    geometry = CPMGeometry(name='+3DOS', tracks=blocks, sectors=1, sector_size=block_size, block_size=block_size,
                           directory_blocks=(directory_size + block_size - 1) // block_size)
    return CPMImage(partition, geometry, name=fs._name(entry[:16]))
