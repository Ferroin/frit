# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Track records and logical sectors in IBM PC TeleDisk images.'''

from dataclasses import dataclass
from itertools import islice
from typing import TYPE_CHECKING

from ._diskette_dsk import MAX_DSK_SIZE
from ._floppy import FloppyGeometry, bpb_geometry
from .._helpers.td0 import TD0_HEADER_SIZE, decode_td0_sector, td0_crc
from ...rom.header.exceptions import BadHeader
lazy from ._diskette_td0_lzh import decompress
lazy from ...util import file_size, preserve_stream_position

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Self

    from .._helpers.td0 import TD0Header
    from ...types.file import ROBinary


@dataclass(frozen=True, slots=True)
class TD0Sector:
    cylinder: int
    head: int
    number: int
    size_code: int
    flags: int
    data: bytes | None


@dataclass(frozen=True, slots=True)
class TD0Track:
    cylinder: int
    head: int
    fm: bool
    sectors: tuple[TD0Sector, ...]


@dataclass(frozen=True, slots=True)
class TD0Disk:
    tracks: tuple[TD0Track, ...]
    sides: int
    comment: str | None
    rate: int
    drive: int
    stepping: int
    dos_only: bool

    def logical_disk(self: Self) -> tuple[FloppyGeometry, bytes] | None:
        '''Return complete 512-byte sectors in logical order when their IDs determine it.'''
        if not self.tracks:
            return None
        cylinders = 1 + max(track.cylinder for track in self.tracks)
        count = len(self.tracks[0].sectors)
        if not count or len(self.tracks) != cylinders * self.sides:
            return None
        tracks = sorted(self.tracks, key=lambda track: (track.cylinder, track.head))
        payloads = []
        for index, track in enumerate(tracks):
            if (track.cylinder, track.head) != divmod(index, self.sides) or len(track.sectors) != count:
                return None
            for number, sector in enumerate(sorted(track.sectors, key=lambda sector: sector.number), start=1):
                if (
                    (sector.cylinder, sector.head, sector.number) != (track.cylinder, track.head, number)
                    or sector.size_code != 2 or sector.data is None
                ):
                    return None
                payloads.append(sector.data)
        return FloppyGeometry(cylinders, self.sides, count), b''.join(payloads)

    def matches_pc(self: Self) -> bool:
        '''Check for a PC BPB or a PC drive type with conventional 512-byte IDs.'''
        if (disk := self.logical_disk()) is not None:
            geometry, data = disk
            if bpb_geometry(data[:512], len(data)) == geometry:
                return True
        return self.drive in (1, 2, 3, 4) and bool(self.tracks) and all(
            not track.fm and all(
                sector.size_code == 2 and sector.number > 0 and (sector.cylinder, sector.head) == (track.cylinder, track.head)
                for sector in track.sectors
            ) for track in self.tracks
        ) and any(track.sectors for track in self.tracks)


def _sector_data(encoding: int, data: bytes, size: int) -> bytes:
    if encoding == 0 or (encoding == 1 and len(data) == 4):
        return decode_td0_sector(encoding, data, size)
    if encoding not in (1, 2):
        raise ValueError('Unsupported TeleDisk sector encoding')
    output = bytearray()
    pos = 0
    while pos < len(data):
        if encoding == 1 and pos + 4 <= len(data):
            count = int.from_bytes(data[pos:pos + 2], 'little')
            width = 2
        elif encoding == 2 and pos + 2 <= len(data):
            code, count = data[pos:pos + 2]
            if code > 13:
                raise ValueError('TeleDisk sector pattern exceeds the maximum sector size')
            width, count = (1 << code, count) if code else (count, 1)
        else:
            raise ValueError('Invalid TeleDisk sector encoding')
        end = pos + 2 + width
        if end > len(data) or len(output) + width * count > size:
            raise ValueError('Invalid TeleDisk sector run')
        output.extend(data[pos + 2:end] * count)
        pos = end
    if len(output) != size:
        raise ValueError('Wrong TeleDisk sector length')
    return bytes(output)


def _read_records(read: Callable[[int], bytes], *, comment: bool, sides: int) -> tuple[str | None, tuple[TD0Track, ...]]:
    remaining = MAX_DSK_SIZE
    data_remaining = MAX_DSK_SIZE

    def exact(size: int) -> bytes:
        nonlocal remaining
        remaining -= size
        if remaining < 0:
            raise BadHeader('TeleDisk image exceeds the supported expanded size')
        block = read(size)
        if len(block) != size:
            raise BadHeader('Truncated TeleDisk records')
        return block

    text = None
    if comment:
        header = exact(10)
        data = exact(int.from_bytes(header[2:4], 'little'))
        if td0_crc(header[2:] + data) != int.from_bytes(header[:2], 'little'):
            raise BadHeader('Invalid TeleDisk comment CRC')
        text = data.rstrip(b'\0').replace(b'\0', b'\n').decode('cp437')
    tracks = []
    addresses = set()
    while (count := exact(1)[0]) != 0xff:
        cylinder, head, crc = exact(3)
        address = (cylinder, head & 0x7f)
        if (head & 0x7f) >= sides or address in addresses or td0_crc(bytes((count, cylinder, head))) & 0xff != crc:
            raise BadHeader('Invalid TeleDisk track address or CRC')
        addresses.add(address)
        sectors = []
        for _ in range(count):
            cyl, side, number, size_code, flags, crc = exact(6)
            payload = None
            if size_code <= 6 and not flags & 0x30:
                size = 128 << size_code
                data_remaining -= size
                if data_remaining < 0:
                    raise BadHeader('TeleDisk image exceeds the supported sector data size')
                block = exact(int.from_bytes(exact(2), 'little'))
                if not block:
                    raise BadHeader('Empty TeleDisk sector block')
                try:
                    payload = _sector_data(block[0], block[1:], size)
                except ValueError as exc:
                    raise BadHeader(str(exc)) from exc
                if td0_crc(payload) & 0xff != crc:
                    raise BadHeader('Invalid TeleDisk sector data CRC')
            sectors.append(TD0Sector(cyl, side, number, size_code, flags, payload))
        tracks.append(TD0Track(*address, bool(head & 0x80), tuple(sectors)))
    return text, tuple(tracks)


def read_disk(source: ROBinary, header: TD0Header) -> TD0Disk:
    '''Read a single first volume, validating the track and sector records.'''
    raw = header.fields['TD0 header']
    if not isinstance(raw, bytes):  # pragma: no cover
        raise TypeError('Expected TeleDisk header bytes')
    if header.volume or header.sides not in (1, 2) or not 10 <= raw[4] <= 21:
        raise BadHeader('Unsupported TeleDisk volume, side count, or version')
    if header.advanced_compression and raw[4] < 20:
        raise BadHeader('TeleDisk 1.x advanced compression is unsupported')
    with preserve_stream_position(source):
        if file_size(source) > MAX_DSK_SIZE:
            raise BadHeader('TeleDisk image exceeds the supported container size')
        source.seek(TD0_HEADER_SIZE)
        if header.advanced_compression:
            stream = decompress(source.read())
            comment, tracks = _read_records(lambda size: bytes(islice(stream, size)), comment=bool(raw[7] & 0x80), sides=header.sides)
        else:
            comment, tracks = _read_records(source.read, comment=bool(raw[7] & 0x80), sides=header.sides)
    return TD0Disk(tracks, header.sides, comment, raw[5], raw[6], raw[7] & 0x7f, bool(raw[8]))
