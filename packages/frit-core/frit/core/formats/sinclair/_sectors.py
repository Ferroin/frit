# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Logical sector views of FDI, TeleDisk and UDI floppy images.'''

from typing import TYPE_CHECKING
from zlib import decompressobj, error as ZlibError

from . import _filesystems as fs
from ...rom.fs.filesystem import _Extent, _Stream
from ...rom.header.exceptions import BadHeader
from ...rom.magnetic.disk.mfm import MFMHeader, read_mfm_track_sectors
from ...util import le_int, read_bounded

if TYPE_CHECKING:
    from collections.abc import Iterator

    from ...rom.base import ROMFSImage
    from ...types.file import ROBinary

type _SectorMap = dict[tuple[int, int, int], _Extent]


def _mount(source: ROBinary, sectors: _SectorMap) -> ROMFSImage:
    '''Arrange sectors in the logical order required by a recognized filesystem.'''
    if not sectors:
        raise ValueError('No readable sectors')
    cylinders = 1 + max(key[0] for key in sectors)
    sides = 1 + max(key[1] for key in sectors)
    if cylinders > 86 or sides > 2:
        raise ValueError('Unsupported floppy geometry')

    for count, size, sequential, parser in (
        (16, 256, False, fs.trd),
        (18, 256, True, fs.opus),
        (9, 512, False, fs.mdos),
        (10, 512, False, fs.mgt),
    ):
        if count == 10 and (cylinders, sides) != (80, 2):
            continue
        first = min((key[2] for key, extent in sectors.items() if key[:2] == (0, 0) and extent.size == size), default=-1)
        if first not in (0, 1):
            continue
        tracks = sorted(((cyl, side) for cyl in range(cylinders) for side in range(sides)),
                        key=(lambda key: key[::-1]) if sequential else None)
        extents = [sectors.get((cyl, side, number)) for cyl, side in tracks for number in range(first, first + count)]
        if any(extent is None or extent.size != size for extent in extents):
            continue
        view = _Stream(source, tuple(extent for extent in extents if extent is not None), '')
        try:
            if count == 18:
                return fs.opus(view, fallback=False)
            return parser(view)
        except ValueError:
            continue
    raise ValueError('No recognized filesystem in the sector image')


def fdi(source: ROBinary) -> ROMFSImage:
    '''Mount a standard filesystem from the FDI track and sector table.'''
    source.seek(0)
    header = read_bounded(source, 14)
    cylinders, sides, data_start = le_int(header, 4), le_int(header, 6), le_int(header, 10)
    source.seek(14 + le_int(header, 12))
    sectors: _SectorMap = {}
    for cylinder in range(cylinders):
        for side in range(sides):
            track = read_bounded(source, 7)
            start = data_start + le_int(track, 0, 4)
            for _ in range(track[6]):
                record = read_bounded(source, 7)
                sectors.setdefault((cylinder, side, record[2]), _Extent(start=start + le_int(record, 5), size=128 << record[3]))
    return _mount(source, sectors)


def _td0_sector(data: bytes, expected: int) -> bytes:
    match data[0]:
        case 0:
            result = data[1:]
        case 1:
            if len(data) != 5 or le_int(data, 1) * 2 != expected:
                raise ValueError('Invalid TeleDisk repeated sector')
            result = data[3:5] * le_int(data, 1)
        case 2:
            output = bytearray()
            pos = 1
            while pos < len(data):
                if pos + 2 > len(data):
                    raise ValueError('Truncated TeleDisk sector run')
                code, count = data[pos:pos + 2]
                if code > 13:
                    raise ValueError('Invalid TeleDisk pattern size')
                width = 1 << code if code else count
                pos += 2
                end = pos + width
                copies = count if code else 1
                if end > len(data) or len(output) + width * copies > expected:
                    raise ValueError('Invalid TeleDisk sector run')
                output.extend(data[pos:end] * copies)
                pos = end
            result = bytes(output)
        case _:
            raise ValueError('Unsupported TeleDisk sector encoding')
    if len(result) != expected:
        raise ValueError('Wrong TeleDisk sector length')
    return result


def td0(source: ROBinary) -> ROMFSImage:
    '''Mount a filesystem from an ordinary, single-volume TeleDisk image.'''
    source.seek(0)
    header = read_bounded(source, 12)
    if header[:2] != b'TD' or header[2]:
        raise ValueError('Unsupported TeleDisk compression or volume')
    if header[7] & 0x80:
        comment = read_bounded(source, 10)
        source.seek(le_int(comment, 2), 1)
    sectors: _SectorMap = {}
    while (count := read_bounded(source, 1)[0]) != 255:
        cylinder, head, _ = read_bounded(source, 3)
        side = head & 1
        for _ in range(count):
            record = read_bounded(source, 6)
            if record[3] > 6 or record[4] & 0x30:
                continue
            length = le_int(read_bounded(source, 2), 0)
            offset = source.tell()
            encoded = read_bounded(source, length)
            key = cylinder, side, record[2]
            size = 128 << record[3]
            if key in sectors or record[4] & 2:
                continue
            if encoded[0] == 0 and length == size + 1:
                sectors[key] = _Extent(start=offset + 1, size=size)
            else:
                sectors[key] = _Extent(start=None, size=size, data=_td0_sector(encoded, size))
    return _mount(source, sectors)


def _mfm_sectors(track: bytes, clocks: bytes) -> Iterator[tuple[int, int, int]]:
    '''Yield the sector ID, data offset and size of ordinary MFM sectors.'''
    sync = b'\xa1\xa1\xa1'
    position = 0
    sector_id = size = 0
    while (mark := track.find(sync, position)) >= 0 and mark + 4 <= len(track):
        position = mark + 3
        if not all(clocks[index // 8] & (1 << (index % 8)) for index in range(mark, mark + 3)):
            continue
        tag = track[position]
        position += 1
        if tag == 0xfe and position + 6 <= len(track):
            sector_id = track[position + 2]
            code = track[position + 3]
            size = 128 << code if code <= 6 else 0
            position += 6
        elif tag in (0xf8, 0xfb) and size and position + size + 2 <= len(track):
            yield sector_id, position, size
            position += size + 2
            size = 0


def udi(source: ROBinary) -> ROMFSImage:
    '''Mount a filesystem from UDI tracks with standard MFM sector address marks.'''
    source.seek(0)
    header = read_bounded(source, 16)
    source.seek(le_int(header, 12, 4), 1)
    sectors: _SectorMap = {}
    for cylinder in range(header[9] + 1):
        for side in range(header[10] + 1):
            kind = read_bounded(source, 1)[0]
            length = le_int(read_bounded(source, 2), 0)
            offset = source.tell()
            compressed = kind == 0xf0
            if compressed:
                kind = read_bounded(source, 1)[0]
                encoded_length = length + 1
                length = le_int(read_bounded(source, 2), 0)
            if kind != 0:
                raise ValueError('Unsupported UDI track encoding for filesystem access')
            clock_bytes = (length + 7) // 8
            if compressed:
                decoder = decompressobj()
                try:
                    decoded = decoder.decompress(read_bounded(source, encoded_length), length + clock_bytes + 1)
                except ZlibError as error:
                    raise ValueError('Invalid UDI compressed track') from error
                if not decoder.eof or len(decoded) != length + clock_bytes:
                    raise ValueError('Wrong UDI decompressed track length')
                track, clocks = decoded[:length], decoded[length:]
            else:
                track = read_bounded(source, length)
                clocks = read_bounded(source, clock_bytes)
            for sector, start, size in _mfm_sectors(track, clocks):
                extent = (_Extent(start=None, size=size, data=track[start:start + size]) if compressed
                          else _Extent(start=offset + start, size=size))
                sectors.setdefault((cylinder, side, sector), extent)
    return _mount(source, sectors)


def mfm(source: ROBinary) -> ROMFSImage:
    '''Mount a ZX Spectrum filesystem from an HxC MFM bitstream image.'''
    try:
        header = MFMHeader(source)
    except BadHeader as exc:
        raise ValueError(str(exc)) from exc
    sectors: _SectorMap = {}
    for (cylinder, side), (offset, length) in header.track_table.items():
        for sec_id, data in read_mfm_track_sectors(source, offset, length).items():
            sectors.setdefault((cylinder, side, sec_id), _Extent(start=None, size=len(data), data=data))
    return _mount(source, sectors)
