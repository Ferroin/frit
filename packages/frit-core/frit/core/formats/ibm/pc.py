# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Disk images for IBM PC compatibles.'''

import re
import struct

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, BinaryIO, ClassVar, Final, Self, cast
lazy import os
lazy import sys
lazy import zlib

lazy from array import array
lazy from binascii import crc_hqx
lazy from bisect import bisect_right
lazy from compression.zstd import ZstdDecompressor, ZstdError, compress as zstd_compress
lazy from contextlib import suppress
lazy from functools import partial
lazy from io import BytesIO
lazy from itertools import islice
lazy from pathlib import Path
lazy from urllib.parse import unquote, urlsplit

from ..platform import Platform
from ...rom.base import ROM, FileSizeConstraint, ROMFile, ROMPart
from ...rom.convert import ConversionOption, ROMConverter
from ...rom.fs.filesystem import _Extent, _Stream
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader, VariableHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import HeaderFieldMeta
from ...rom.magnetic.base import MagneticMedia, MagneticROM, _MagneticROMMeta
from ...rom.magnetic.disk.dsk_rom import DSKROM, CPCDSKHeader, CPCExtendedDSKHeader
from ...rom.magnetic.disk.mfm import MFM_HEADER_SIZE, MFMHeader
from ...rom.magnetic.disk.td0 import TD0_MIN_SIZE, TD0Header
from ...struct import FieldType
from ...types.format import PRIORITY_DEFAULT, PRIORITY_HEURISTIC, FormatMatch
lazy from ...file import FileObjectInfo, open_file
lazy from ...file.node import join_sibling
lazy from ...rom.base import ROMMedia
lazy from ...rom.convert import check_compression_level
lazy from ...rom.fs.fat import FATImage
lazy from ...rom.header.exceptions import BadHeader
lazy from ...rom.magnetic.disk.dsk import DSKImage, read_dsk
lazy from ...rom.magnetic.disk.mbr import partitions as mbr_partitions
lazy from ...rom.magnetic.disk.mfm import MFM_HEADER_STRUCT, MFM_TRACK_ENTRY_STRUCT, read_mfm_track_sectors
lazy from ...rom.magnetic.disk.td0 import TD0_HEADER_SIZE, decode_td0_sector, td0_crc
lazy from ...types.exceptions import InvalidPath
lazy from ...util import copy_file_data, file_size, new_output, preserve_stream_position, read_bounded_at

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping

    from ...rom.convert import ConversionOptions
    from ...types.file import ROBinary
    from ...types.info import InfoDict


SECTOR_SIZE: Final = 512
MIN_FLOPPY: Final = 160 * 1024
MAX_FLOPPY: Final = 2880 * 1024


@dataclass(frozen=True, slots=True, kw_only=True)
class FloppyGeometry:
    cylinders: int
    heads: int
    sectors: int

    @property
    def bytes(self: Self) -> int:
        return self.cylinders * self.heads * self.sectors * SECTOR_SIZE

    @property
    def media(self: Self) -> MagneticMedia:
        if self.cylinders <= 42 or self == _HD_525:
            return MagneticMedia.FLOPPY_525
        return MagneticMedia.FLOPPY_35


_HD_525: Final = FloppyGeometry(cylinders=80, heads=2, sectors=15)
_GEOMETRIES: Final = frozendict({
    geometry.bytes: geometry
    for geometry in (
        FloppyGeometry(cylinders=40, heads=1, sectors=8), FloppyGeometry(cylinders=40, heads=1, sectors=9),
        FloppyGeometry(cylinders=40, heads=2, sectors=8), FloppyGeometry(cylinders=40, heads=2, sectors=9),
        FloppyGeometry(cylinders=80, heads=2, sectors=9), _HD_525,
        FloppyGeometry(cylinders=80, heads=2, sectors=18), FloppyGeometry(cylinders=80, heads=2, sectors=36),
    )
})


def bpb_geometry(boot: bytes, size: int) -> FloppyGeometry | None:
    '''Use the BPB geometry when it describes this complete floppy image.'''
    if len(boot) < SECTOR_SIZE or boot[0] not in (0xe9, 0xeb) or boot[0xb:0xd] != b'\x00\x02':
        return None
    sectors = int.from_bytes(boot[0x18:0x1a], 'little')
    heads = int.from_bytes(boot[0x1a:0x1c], 'little')
    total = int.from_bytes(boot[0x13:0x15], 'little') or int.from_bytes(boot[0x20:0x24], 'little')
    if not 1 <= sectors <= 63 or heads not in (1, 2) or total * SECTOR_SIZE != size:
        return None
    cylinders, remainder = divmod(total, heads * sectors)
    if remainder or not 1 <= cylinders <= 128:
        return None
    return FloppyGeometry(cylinders=cylinders, heads=heads, sectors=sectors)


def floppy_geometry(source: ROBinary, size: int) -> FloppyGeometry | None:
    '''Determine the geometry of a raw floppy by its BPB or a standard capacity.'''
    if not MIN_FLOPPY <= size <= MAX_FLOPPY or size % SECTOR_SIZE:
        return None
    with preserve_stream_position(source):
        source.seek(0)
        boot = source.read(SECTOR_SIZE)
    return bpb_geometry(boot, size) or _GEOMETRIES.get(size)


def mfm_bitrate(geometry: FloppyGeometry) -> int:
    '''Return the conventional IBM PC MFM data rate for this sector layout.'''
    if geometry.sectors > 21:
        return 1000
    if geometry.sectors > 9:
        return 500
    return 250


MAX_DSK_SIZE: Final = 256 + 255 * 2 * 65535


def dsk_geometry(dsk: DSKImage) -> FloppyGeometry | None:
    '''Identify a rectangular disk that can be presented in logical order.'''
    track = dsk.track_map.get((0, 0), ())
    if not 1 <= len(track) <= 63 or len(dsk.track_map) != dsk.tracks * dsk.sides:
        return None
    geometry = FloppyGeometry(cylinders=dsk.tracks, heads=dsk.sides, sectors=len(track))
    if not MIN_FLOPPY <= geometry.bytes <= MAX_FLOPPY:
        return None
    records = set(range(1, geometry.sectors + 1))
    for (cylinder, head), sectors in dsk.track_map.items():
        if len(sectors) != geometry.sectors or {sector.record for sector in sectors} != records:
            return None
        if any((sector.cylinder, sector.head, sector.size_code, sector.size) != (cylinder, head, 2, SECTOR_SIZE) for sector in sectors):
            return None
    return geometry


def encode_dsk(geometry: FloppyGeometry, data: bytes) -> bytes:
    '''Encode a regular PC sector image in standard CPCEMU DSK.'''
    cylinders, heads, sectors = geometry.cylinders, geometry.heads, geometry.sectors
    if not 1 <= sectors <= 29 or len(data) != geometry.bytes:
        raise ValueError('Floppy geometry cannot be represented as standard DSK')
    track_bytes = sectors * SECTOR_SIZE
    image = bytearray(256)
    image[:34] = b'MV - CPCEMU Disk-File\r\nDisk-Info\r\n'
    image[0x30:0x34] = bytes((cylinders, heads)) + (256 + track_bytes).to_bytes(2, 'little')
    for track in range(cylinders * heads):
        cylinder, head = divmod(track, heads)
        header = bytearray(256)
        header[:12] = b'Track-Info\r\n'
        header[0x10:0x18] = bytes((cylinder, head, 0, 0, 2, sectors, 0x4e, 0xe5))
        for index in range(sectors):
            offset = 0x18 + index * 8
            header[offset:offset + 8] = bytes((cylinder, head, index + 1, 2, 0, 0, 0, 0))
        start = track * track_bytes
        image.extend(header)
        image.extend(data[start:start + track_bytes])
    return bytes(image)


def transcode_dsk(data: bytes, *, extended: bool) -> bytes:
    '''Translate a validated DSK container without changing recorded sector contents or status.'''
    header = bytearray(data[:256])
    tracks = header[0x30] * header[0x31]
    if not tracks:
        raise ValueError('DSK image has no tracks')
    if tracks > 256 - 0x34:
        raise ValueError('Track count cannot be represented as extended DSK')
    if extended:
        sizes = (int.from_bytes(header[0x32:0x34], 'little'),) * tracks
        padded = -(-sizes[0] // 256) * 256
        if padded > 255 * 256:
            raise ValueError('Track allocation cannot be represented as extended DSK')
        block_sizes = bytes((padded // 256,)) * tracks
        if any(header[0x34:0x34 + tracks]) and header[0x34:0x34 + tracks] != block_sizes:
            raise ValueError('Conversion would overwrite reserved DSK header data')
        header[:34] = b'EXTENDED CPC DSK File\r\nDisk-Info\r\n'
        header[0x32:0x34] = bytes(2)
        header[0x34:0x34 + tracks] = block_sizes
    else:
        sizes = tuple(blocks * 256 for blocks in header[0x34:0x34 + tracks])
        if not all(sizes):
            raise ValueError('Standard DSK cannot represent an unformatted extended track')
        padded = max(sizes)
        track_size = padded.to_bytes(2, 'little')
        if any(header[0x32:0x34]) and header[0x32:0x34] != track_size:
            raise ValueError('Conversion would overwrite reserved extended DSK header data')
        header[:34] = b'MV - CPCEMU Disk-File\r\nDisk-Info\r\n'
        header[0x32:0x34] = track_size
        header[0x34:0x34 + tracks] = bytes(tracks)

    position = 256
    image = bytearray(header)
    for size in sizes:
        track = bytearray(data[position:position + size])
        count = track[0x15]
        if track[0x14] > 6:
            raise ValueError('Unsupported DSK track sector size')
        expected = (128 << track[0x14]).to_bytes(2, 'little')
        for index in range(count):
            offset = 0x1e + 8 * index
            recorded = track[offset:offset + 2]
            if extended:
                if any(recorded) and recorded != expected:
                    raise ValueError('Conversion would overwrite reserved DSK sector data')
                track[offset:offset + 2] = expected
            else:
                if recorded != expected:
                    raise ValueError('Standard DSK cannot represent the extended sector lengths')
                track[offset:offset + 2] = bytes(2)
        image.extend(track.ljust(padded, b'\0'))
        position += size
    if any(data[position:]):
        raise ValueError('Conversion would discard DSK trailing metadata')
    image.extend(data[position:])
    return bytes(image)


def mfm_timing(header: MFMHeader) -> tuple[int, int, int]:
    '''Return revolution speed, bitrate in kbit/s, and interface type.'''
    _magic, _tracks, _sides, rpm, rate, interface, _table = MFM_HEADER_STRUCT.unpack(cast(bytes, header.fields['MFM header']))
    return rpm, rate, interface


def _track(source: ROBinary, header: MFMHeader, cylinder: int, head: int) -> frozendict[int, bytes]:
    offset, size = header.track_table.get((cylinder, head), (0, 0))
    if not 0 < size <= 0x20000:
        return frozendict()
    return read_mfm_track_sectors(source, offset, size)


def _regular_track(sectors: frozendict[int, bytes], count: int) -> bool:
    return set(sectors) == set(range(1, count + 1)) and all(len(data) == SECTOR_SIZE for data in sectors.values())


def _geometry(header: MFMHeader, first: frozendict[int, bytes]) -> FloppyGeometry | None:
    geometry = FloppyGeometry(cylinders=header.tracks, heads=header.sides, sectors=len(first))
    if not 1 <= header.tracks <= 128 or not MIN_FLOPPY <= geometry.bytes <= MAX_FLOPPY:
        return None
    if not 1 <= geometry.sectors <= 63 or not _regular_track(first, geometry.sectors):
        return None
    return geometry


def matches_pc_mfm(source: ROBinary, header: MFMHeader) -> bool:
    '''Identify PC sector geometry and compatible HxC interface settings.'''
    _rpm, _rate, interface = mfm_timing(header)
    if interface not in (0, 1, 7, 0xff):
        return False
    with preserve_stream_position(source):
        first = _track(source, header, 0, 0)
    geometry = _geometry(header, first)
    if geometry is None:
        return False
    return interface in (0, 1) or bpb_geometry(first[1], geometry.bytes) == geometry


def decode_mfm_disk(source: ROBinary, header: MFMHeader) -> tuple[FloppyGeometry, bytes] | None:
    '''Decode a complete rectangular 512-byte layout when one is present.'''
    with preserve_stream_position(source):
        first = _track(source, header, 0, 0)
        geometry = _geometry(header, first)
        if geometry is None or len(header.track_table) != header.tracks * header.sides:
            return None
        data = bytearray()
        for cylinder in range(geometry.cylinders):
            for head in range(geometry.heads):
                sectors = first if (cylinder, head) == (0, 0) else _track(source, header, cylinder, head)
                if not _regular_track(sectors, geometry.sectors):
                    return None
                for record in range(1, geometry.sectors + 1):
                    data.extend(sectors[record])
    return geometry, bytes(data)


def _mfm_word(value: int, previous: int) -> bytes:
    word = 0
    for index in range(7, -1, -1):
        bit = (value >> index) & 1
        clock = 1 - (bit | previous)
        word = (word << 2) | (clock << 1) | bit
        previous = bit
    return word.to_bytes(2, 'big')


_WORDS: Final = tuple(tuple(_mfm_word(value, bit) for value in range(256)) for bit in (0, 1))


def _encode_track(cylinder: int, head: int, data: bytes, length: int, *, data_gap: int) -> bytes:
    encoded = bytearray()
    previous = 0

    def put(values: bytes) -> None:
        nonlocal previous
        for value in values:
            encoded.extend(_WORDS[previous][value])
            previous = value & 1

    def address_mark(value: bytes) -> None:
        nonlocal previous
        put(bytes(12))
        encoded.extend(b'\x44\x89' * 3)
        previous = 1
        checksum = crc_hqx(b'\xa1' * 3 + value, 0xffff).to_bytes(2, 'big')
        put(value + checksum)

    put(b'\x4e' * 80 + bytes(12))
    encoded.extend(b'\x52\x24' * 3)
    previous = 0
    put(b'\xfc' + b'\x4e' * 50)
    for offset in range(0, len(data), SECTOR_SIZE):
        address_mark(bytes((0xfe, cylinder, head, offset // SECTOR_SIZE + 1, 2)))
        put(b'\x4e' * 22)
        address_mark(b'\xfb' + data[offset:offset + SECTOR_SIZE])
        put(b'\x4e' * data_gap)
    if len(encoded) > length:
        raise ValueError('Floppy sectors do not fit in one HxC MFM track revolution')
    put(b'\x4e' * ((length - len(encoded)) // 2))
    return bytes(encoded)


def encode_mfm_disk(geometry: FloppyGeometry, data: bytes) -> bytes:
    '''Encode complete IBM PC sectors into one standard MFM revolution per track.'''
    if len(data) != geometry.bytes:
        raise ValueError('Sector image size does not match its geometry')
    rate = mfm_bitrate(geometry)
    data_gap = 12 if rate == 500 and geometry.sectors > 18 else 0x4e
    rpm = 360 if geometry == _HD_525 else 300
    length = 2 * (rate * 1000 * 60 // (rpm * 8))
    count = geometry.cylinders * geometry.heads
    header = MFM_HEADER_STRUCT.pack(
        b'HXCMFM\0', geometry.cylinders, geometry.heads, rpm, rate, int(rate >= 500), MFM_HEADER_SIZE,
    )
    table = bytearray()
    tracks = bytearray()
    start = len(header) + count * MFM_TRACK_ENTRY_STRUCT.size
    track_size = geometry.sectors * SECTOR_SIZE
    for index in range(count):
        cylinder, head = divmod(index, geometry.heads)
        track = _encode_track(cylinder, head, data[index * track_size:(index + 1) * track_size], length, data_gap=data_gap)
        table.extend(MFM_TRACK_ENTRY_STRUCT.pack(cylinder, head, len(track), start + len(tracks)))
        tracks.extend(track)
    return header + bytes(table) + bytes(tracks)


_WINDOW: Final = 4096
_LOOKAHEAD: Final = 60
_SYMBOLS: Final = 256 + _LOOKAHEAD - 2
_NODES: Final = _SYMBOLS * 2 - 1
_ROOT: Final = _NODES - 1
_FREQUENCY_LIMIT: Final = 0x8000


def _position_codes() -> frozendict[tuple[int, int], int]:
    codes = {}
    code = 0
    symbol = 0
    for width, count in enumerate((1, 3, 8, 12, 24, 16), start=3):
        for _ in range(count):
            codes[width, code] = symbol
            code += 1
            symbol += 1
        code <<= 1
    return frozendict(codes)


_POSITION_CODES: Final = _position_codes()


class _HuffmanTree:
    '''Frequency-ordered nodes, with siblings stored in adjacent slots.'''
    __slots__ = ('frequencies', 'children', 'parents')

    def __init__(self: Self) -> None:
        self.frequencies = [1] * _SYMBOLS + [0] * (_SYMBOLS - 1) + [0xffff]
        self.children = list(range(_NODES, _NODES + _SYMBOLS)) + list(range(0, _ROOT, 2))
        self.parents = [0] * (_NODES + _SYMBOLS)
        for node in range(_SYMBOLS, _NODES):
            left = self.children[node]
            self.frequencies[node] = self.frequencies[left] + self.frequencies[left + 1]
        for node in range(_NODES):
            self._link_children(node)

    def _link_children(self: Self, node: int) -> None:
        left = self.children[node]
        self.parents[left] = node
        if left < _NODES:
            self.parents[left + 1] = node

    def _rescale(self: Self) -> None:
        frequencies = self.frequencies
        children = self.children
        leaves = [((frequencies[node] + 1) // 2, child) for node, child in enumerate(children) if child >= _NODES]
        frequencies[:_SYMBOLS] = [frequency for frequency, _ in leaves]
        children[:_SYMBOLS] = [child for _, child in leaves]
        for node, left in enumerate(range(0, _ROOT, 2), start=_SYMBOLS):
            frequency = frequencies[left] + frequencies[left + 1]
            position = bisect_right(frequencies, frequency, left + 2, node)
            frequencies[position + 1:node + 1] = frequencies[position:node]
            children[position + 1:node + 1] = children[position:node]
            frequencies[position] = frequency
            children[position] = left
        for node in range(_NODES):
            self._link_children(node)

    def read_symbol(self: Self, bits: Iterator[int]) -> int:
        node = self.children[_ROOT]
        while node < _NODES:
            node = self.children[node + next(bits)]
        symbol = node - _NODES

        if self.frequencies[_ROOT] == _FREQUENCY_LIMIT:
            self._rescale()
        node = self.parents[node]
        while True:
            frequency = self.frequencies[node] + 1
            self.frequencies[node] = frequency
            if frequency > self.frequencies[node + 1]:
                end = bisect_right(self.frequencies, frequency - 1, node + 1) - 1
                self.frequencies[node], self.frequencies[end] = self.frequencies[end], frequency
                self.children[node], self.children[end] = self.children[end], self.children[node]
                self._link_children(node)
                self._link_children(end)
                node = end
            node = self.parents[node]
            if not node:
                return symbol


def _read_position(bits: Iterator[int]) -> int:
    # Every eight-bit prefix has a position code. An incomplete code ends at EOF.
    code = 0
    width = 0
    while True:
        width += 1
        code = (code << 1) | next(bits)
        prefix = _POSITION_CODES.get((width, code))
        if prefix is not None:
            for _ in range(6):
                prefix = (prefix << 1) | next(bits)
            return prefix


def _decompress_td0(data: bytes) -> Iterator[int]:
    '''Yield bytes until the caller finds the end marker or the bitstream runs out.'''
    bits = (value >> shift & 1 for value in data for shift in range(7, -1, -1))
    tree = _HuffmanTree()
    window = bytearray(b' ' * (_WINDOW - _LOOKAHEAD) + bytes(_LOOKAHEAD))
    position = _WINDOW - _LOOKAHEAD
    try:
        while True:
            symbol = tree.read_symbol(bits)
            if symbol < 256:
                window[position] = symbol
                position = (position + 1) % _WINDOW
                yield symbol
            else:
                start = position - _read_position(bits) - 1
                for offset in range(symbol - 253):
                    value = window[(start + offset) % _WINDOW]
                    window[position] = value
                    position = (position + 1) % _WINDOW
                    yield value
    except StopIteration:
        return


@dataclass(frozen=True, slots=True, kw_only=True)
class TD0Sector:
    cylinder: int
    head: int
    number: int
    size_code: int
    flags: int
    data: bytes | None


@dataclass(frozen=True, slots=True, kw_only=True)
class TD0Track:
    cylinder: int
    head: int
    fm: bool
    sectors: tuple[TD0Sector, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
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
        return FloppyGeometry(cylinders=cylinders, heads=self.sides, sectors=count), b''.join(payloads)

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
            sectors.append(TD0Sector(cylinder=cyl, head=side, number=number, size_code=size_code, flags=flags, data=payload))
        tracks.append(TD0Track(cylinder=cylinder, head=address[1], fm=bool(head & 0x80), sectors=tuple(sectors)))
    return text, tuple(tracks)


def read_td0_disk(source: ROBinary, header: TD0Header) -> TD0Disk:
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
            stream = _decompress_td0(source.read())
            comment, tracks = _read_records(lambda size: bytes(islice(stream, size)), comment=bool(raw[7] & 0x80), sides=header.sides)
        else:
            comment, tracks = _read_records(source.read, comment=bool(raw[7] & 0x80), sides=header.sides)
    return TD0Disk(tracks=tracks, sides=header.sides, comment=comment, rate=raw[5], drive=raw[6], stepping=raw[7] & 0x7f, dos_only=bool(raw[8]))


def _timing(geometry: FloppyGeometry) -> tuple[int, int]:
    rate = mfm_bitrate(geometry)
    if rate == 1000:
        raise ValueError('TeleDisk cannot represent the 1000 kbit/s floppy data rate')
    if geometry.media is MagneticMedia.FLOPPY_525:
        drive = 1 if rate == 250 else 2
    else:
        drive = 3 if rate == 250 else 4
    return (0 if rate == 250 else 2), drive


def _export_geometry(disk: TD0Disk) -> tuple[FloppyGeometry, bytes]:
    logical = disk.logical_disk()
    if logical is None:
        raise ValueError('Conversion requires a complete rectangular TeleDisk sector layout')
    geometry, data = logical
    if disk.comment is not None or disk.dos_only or disk.stepping or any(track.fm for track in disk.tracks):
        raise ValueError('Conversion would discard TeleDisk capture information')
    if (disk.rate, disk.drive) != _timing(geometry):
        raise ValueError('Conversion would discard TeleDisk drive or timing information')
    return geometry, data


def export_td0_sectors(disk: TD0Disk) -> tuple[FloppyGeometry, bytes]:
    '''Return logical sectors when recording order and status are implicit in the layout.'''
    geometry, data = _export_geometry(disk)
    for track in disk.tracks:
        if any(sector.flags or sector.number != index for index, sector in enumerate(track.sectors, start=1)):
            raise ValueError('Conversion would discard TeleDisk sector status or physical order')
    return geometry, data


def td0_from_sectors(geometry: FloppyGeometry, data: bytes) -> TD0Disk:
    '''Build a TeleDisk image of an ordinary IBM PC diskette.'''
    rate, drive = _timing(geometry)
    tracks = []
    for cylinder in range(geometry.cylinders):
        for head in range(geometry.heads):
            base = (cylinder * geometry.heads + head) * geometry.sectors * SECTOR_SIZE
            sectors = tuple(
                TD0Sector(cylinder=cylinder, head=head, number=index + 1, size_code=2, flags=0, data=data[offset:offset + SECTOR_SIZE])
                for index, offset in enumerate(range(base, base + geometry.sectors * SECTOR_SIZE, SECTOR_SIZE))
            )
            tracks.append(TD0Track(cylinder=cylinder, head=head, fm=False, sectors=sectors))
    return TD0Disk(tracks=tuple(tracks), sides=geometry.heads, comment=None, rate=rate, drive=drive, stepping=0, dos_only=False)


# 765 ST1/ST2 data error bits and ST2 control-mark bit.
_DSK_STATUS: Final = frozendict({0: (0, 0), 2: (0x20, 0x20), 4: (0, 0x40), 6: (0x20, 0x60)})
_TD0_FLAGS: Final = frozendict({status: flags for flags, status in _DSK_STATUS.items()})


def dsk_from_td0(disk: TD0Disk, *, extended: bool) -> bytes:
    '''Write DSK sectors with equivalent physical ordering and status flags.'''
    geometry, data = _export_geometry(disk)
    image = bytearray(encode_dsk(geometry, data))
    track_size = 256 + geometry.sectors * SECTOR_SIZE
    for track in disk.tracks:
        base = 256 + (track.cylinder * geometry.heads + track.head) * track_size
        for index, sector in enumerate(track.sectors):
            status = _DSK_STATUS.get(sector.flags)
            if status is None or sector.data is None:
                raise ValueError('DSK cannot represent this TeleDisk sector status')
            entry = base + 0x18 + index * 8
            image[entry + 2:entry + 6] = bytes((sector.number, sector.size_code, *status))
            offset = base + 256 + index * SECTOR_SIZE
            image[offset:offset + SECTOR_SIZE] = sector.data
    return transcode_dsk(bytes(image), extended=True) if extended else bytes(image)


def td0_from_dsk(geometry: FloppyGeometry, source: bytes) -> TD0Disk:
    '''Translate DSK status and ordering, rejecting other non-reconstructible fields.'''
    rate, drive = _timing(geometry)
    image = read_dsk(BytesIO(source))
    tracks = []
    for (cylinder, head), original in image.track_map.items():
        sectors = []
        for sector in original:
            flags = _TD0_FLAGS.get((sector.status1, sector.status2))
            if flags is None:
                raise ValueError('TeleDisk cannot represent this DSK sector status')
            payload = source[sector.offset:sector.offset + sector.size]
            sectors.append(TD0Sector(
                cylinder=sector.cylinder, head=sector.head, number=sector.record,
                size_code=sector.size_code, flags=flags, data=payload,
            ))
        tracks.append(TD0Track(cylinder=cylinder, head=head, fm=False, sectors=tuple(sectors)))
    disk = TD0Disk(tracks=tuple(tracks), sides=geometry.heads, comment=None, rate=rate, drive=drive, stepping=0, dos_only=False)
    if dsk_from_td0(disk, extended=image.extended) != source:
        raise ValueError('Conversion would discard DSK header or track information')
    return disk


def encode_td0_disk(disk: TD0Disk) -> bytes:
    '''Serialize a convertible disk using ordinary TeleDisk 2.1 records.'''
    header = b'TD' + bytes((0, 0, 21, disk.rate, disk.drive, 0, 0, disk.sides))
    output = bytearray(header + td0_crc(header).to_bytes(2, 'little'))
    for track in disk.tracks:
        record = bytes((len(track.sectors), track.cylinder, track.head))
        output.extend(record + bytes((td0_crc(record) & 0xff,)))
        for sector in track.sectors:
            data = sector.data
            if data is None:
                raise ValueError('Cannot write a TeleDisk sector without data')
            output.extend(bytes((sector.cylinder, sector.head, sector.number, sector.size_code, sector.flags, td0_crc(data) & 0xff)))
            output.extend((len(data) + 1).to_bytes(2, 'little'))
            output.append(0)
            output.extend(data)
    output.extend(b'\xff')
    return bytes(output)


QCOW_MAGIC: Final = b'QFI\xfb'
_QCOW2_HEADER: Final = struct.Struct('>4sIQIIQIIQQIIQ')
_V3_HEADER: Final = struct.Struct('>QQQII')
_EXTENSION: Final = struct.Struct('>II')
_U64: Final = struct.Struct('>Q')

_EXTERNAL_DATA: Final = 1 << 2
_OTHER_COMPRESSION: Final = 1 << 3
_EXTENDED_L2: Final = 1 << 4
_OFFSET_MASK: Final = 0x00ff_ffff_ffff_fe00
_COMPRESSED: Final = 1 << 62
_COPIED: Final = 1 << 63
_ZERO: Final = 1

QCOW2_CLUSTER_SIZE: Final = 64 * 1024


def _name(raw: bytes) -> str:
    if not raw or b'\0' in raw:
        raise ValueError('Invalid QCOW2 file name')
    return raw.decode('utf-8', errors='surrogateescape')


@dataclass(frozen=True, slots=True, kw_only=True)
class QCOW2Layout:
    version: int
    host_size: int
    cluster_bits: int
    guest_size: int
    encryption: int
    l1_offset: int
    refcount_offset: int
    refcount_clusters: int
    snapshots: int
    incompatible: int
    compression: int
    backing_name: str | None
    backing_format: str | None
    data_name: str | None

    @property
    def cluster_size(self: Self) -> int:
        return 1 << self.cluster_bits

    @property
    def l2_entry_size(self: Self) -> int:
        return 16 if self.incompatible & _EXTENDED_L2 else 8


def read_qcow2(source: ROBinary) -> QCOW2Layout:
    '''Read and validate the QCOW2 container metadata.'''
    host_size = file_size(source)
    (magic, version, backing_offset, backing_length, bits, size, encryption, l1_size, l1_offset,
     refcount_offset, refcount_count, snapshots, snapshot_offset) = _QCOW2_HEADER.unpack(read_bounded_at(source, 0, _QCOW2_HEADER.size, host_size))
    if magic != QCOW_MAGIC or version not in (2, 3) or not 9 <= bits <= 21:
        raise ValueError('Invalid QCOW2 signature, version, or cluster size')
    cluster = 1 << bits

    header_size, incompatible, compression = _QCOW2_HEADER.size, 0, 0
    if version == 3:
        incompatible, _compatible, _autoclear, refcount_order, header_size = _V3_HEADER.unpack(
            read_bounded_at(source, _QCOW2_HEADER.size, _V3_HEADER.size, host_size),
        )
        if refcount_order > 6 or not 104 <= header_size <= cluster or header_size % 8:
            raise ValueError('Invalid QCOW2 v3 header length or refcount order')
        if header_size > 104:
            compression = read_bounded_at(source, 104, 1, host_size)[0]

    entry_size = 16 if incompatible & _EXTENDED_L2 else 8
    l1_span = cluster * (cluster // entry_size)
    if (
        (incompatible & _EXTENDED_L2 and bits < 14)
        or l1_size * l1_span < size
        or l1_size * 8 > 32 * 1024 * 1024
        or (l1_size and (l1_offset < cluster or l1_offset % cluster or l1_offset + l1_size * 8 > host_size))
        or (refcount_count and (refcount_offset < cluster or refcount_offset % cluster
                               or refcount_offset + refcount_count * cluster > host_size))
        or (snapshots and (snapshot_offset < cluster or snapshot_offset % cluster or snapshot_offset >= host_size))
    ):
        raise ValueError('Invalid QCOW2 allocation table geometry')

    backing_name = None
    if backing_offset:
        if not 1 <= backing_length <= 1023 or not header_size <= backing_offset <= cluster - backing_length:
            raise ValueError('Invalid QCOW2 backing file name extent')
        backing_name = _name(read_bounded_at(source, backing_offset, backing_length, host_size))

    extensions_end = backing_offset or min(cluster, host_size)
    extensions = read_bounded_at(source, header_size, extensions_end - header_size, host_size)
    backing_format, data_name = None, None
    position = 0
    while position + _EXTENSION.size <= len(extensions):
        kind, length = _EXTENSION.unpack_from(extensions, position)
        if not kind:
            break
        position += _EXTENSION.size
        if position + length > len(extensions):
            raise ValueError('Invalid QCOW2 header extension extent')
        if kind in (0xe2792aca, 0x44415441):
            value = _name(extensions[position:position + length])
            if kind == 0xe2792aca:
                backing_format = value
            else:
                data_name = value
        position += (length + 7) & ~7

    return QCOW2Layout(
        version=version, host_size=host_size, cluster_bits=bits, guest_size=size, encryption=encryption,
        l1_offset=l1_offset, refcount_offset=refcount_offset, refcount_clusters=refcount_count,
        snapshots=snapshots, incompatible=incompatible, compression=compression,
        backing_name=backing_name, backing_format=backing_format, data_name=data_name,
    )


class QCOW2Disk(_Stream):
    '''Seekable stream of guest sectors for an unencrypted QCOW2 image.

       Each stream has one cursor. Callers sharing it across threads must hold its stream lock.'''

    __slots__ = ('_layout', '_backing', '_external', '_l2', '_compressed')
    FORMAT: ClassVar[str] = 'QCOW2'

    def __init__(
        self: Self, source: ROBinary, layout: QCOW2Layout, backing: ROMPart | None, external: ROMPart | None,
    ) -> None:
        super().__init__(source, (_Extent(start=0, size=layout.guest_size),), 'Logical disk')
        self._layout = layout
        self._backing = backing
        self._external = external
        self._l2: tuple[int, bytes] = (0, b'')
        self._compressed: tuple[int, bytes] = (0, b'')

    def _decompress(self: Self, descriptor: int) -> bytes:
        if self._compressed[0] == descriptor:
            return self._compressed[1]
        layout = self._layout
        shift = 62 - (layout.cluster_bits - 8)
        offset = descriptor & ((1 << shift) - 1)
        sector_count = ((descriptor & (_COMPRESSED - 1)) >> shift) + 1
        if offset < layout.cluster_size or offset >> 56:
            raise ValueError('Invalid compressed QCOW2 cluster offset')
        size = min(sector_count * 512 - offset % 512, layout.host_size - offset)
        compressed = read_bounded_at(self._source, offset, size, layout.host_size)
        try:
            if layout.compression:
                data = ZstdDecompressor().decompress(compressed, layout.cluster_size + 1)
            else:
                data = zlib.decompressobj(-zlib.MAX_WBITS).decompress(compressed, layout.cluster_size + 1)
        except (zlib.error, ZstdError) as error:
            raise ValueError('Invalid compressed QCOW2 cluster') from error
        if len(data) != layout.cluster_size:
            raise ValueError('Invalid expanded QCOW2 cluster size')
        self._compressed = (descriptor, data)
        return data

    def _read_extent(self: Self, extent: _Extent, offset: int, count: int) -> bytes:
        layout = self._layout
        cluster = layout.cluster_size
        guest_cluster, within = divmod(offset, cluster)
        count = min(count, cluster - within)
        l1, l2 = divmod(guest_cluster, cluster // layout.l2_entry_size)
        address = _U64.unpack(read_bounded_at(self._source, layout.l1_offset + 8 * l1, 8, layout.host_size))[0]
        l2_offset = address & _OFFSET_MASK
        if address & ~(_OFFSET_MASK | _COPIED) or l2_offset % cluster:
            raise ValueError('Invalid QCOW2 L2 table offset')
        if not l2_offset:
            return _backing_data(self._backing, offset, count)
        if self._l2[0] != l2_offset:
            self._l2 = (l2_offset, read_bounded_at(self._source, l2_offset, cluster, layout.host_size))
        table = self._l2[1]
        entry = l2 * layout.l2_entry_size
        descriptor = _U64.unpack_from(table, entry)[0]
        if descriptor & _COMPRESSED:
            if self._external is not None:
                raise ValueError('External QCOW2 clusters cannot be compressed')
            return self._decompress(descriptor)[within:within + count]

        host = descriptor & _OFFSET_MASK
        if descriptor & ~(_OFFSET_MASK | _COPIED | _ZERO) or host % cluster:
            raise ValueError('Invalid QCOW2 data cluster offset')
        allocated = bool(host or (self._external is not None and descriptor & _COPIED))
        if layout.l2_entry_size == 16:
            bitmap = _U64.unpack_from(table, entry + 8)[0]
            subcluster, relative = divmod(within, cluster // 32)
            count = min(count, cluster // 32 - relative)
            data_bit, zero_bit = 1 << subcluster, 1 << (subcluster + 32)
            if descriptor & _ZERO or (bitmap & data_bit and (not allocated or bitmap & zero_bit)):
                raise ValueError('Invalid QCOW2 subcluster allocation')
            if bitmap & zero_bit:
                return bytes(count)
            allocated = bool(bitmap & data_bit)
        elif descriptor & _ZERO:
            if layout.version == 2:
                raise ValueError('Unexpected zero descriptor in QCOW2 v2 image')
            return bytes(count)
        if not allocated:
            return _backing_data(self._backing, offset, count)
        if self._external is not None:
            if host != guest_cluster * cluster:
                raise ValueError('Invalid QCOW2 external data offset')
            return read_bounded_at(self._external, host + within, count, self._external.size)
        return read_bounded_at(self._source, host + within, count, layout.host_size)


def _backing_data(backing: ROMPart | None, offset: int, count: int) -> bytes:
    if backing is None or offset >= backing.size:
        return bytes(count)
    occupied = min(count, backing.size - offset)
    return read_bounded_at(backing, offset, occupied, backing.size) + bytes(count - occupied)


def _open_part(path: Path, *, skip_container_formats: frozenset[str]) -> ROMFile:
    return ROMFile(file=open_file(path, skip_container_formats=skip_container_formats).file, name=path.name)


#: A file that a disk image needs, the image that refers to it, and the names that the image gives it.
#: There are no names if the file was given by the caller instead.
type _Reference = tuple[Path, Path, tuple[str, ...]]


def _referenced_path(path: Path, name: str | Path, *, skip_container_formats: frozenset[str]) -> Path:
    '''The path of the file that the image at `path` refers to as `name`.

       A name given as a Path was not read from the image, and may refer to
       any file. Names in images within archives only refer to members of
       the archive, as described for frit.core.file.node.join_sibling().

       `.` and `..` components are resolved lexically, so that the path is
       the one the file is found at when the directory holding it is listed,
       unless this gives another file because of a symbolic link.'''
    found = path.parent / name if isinstance(name, Path) else join_sibling(path.parent, name, skip_container_formats)
    normal = Path(os.path.normpath(found))

    if normal != found:
        try:
            if not found.samefile(normal):
                return found
        except (OSError, ValueError):
            # One of them is missing, such as for the members of archives, which are not in the filesystem.
            if found.exists():
                return found

    return normal


def _open_backing(
    path: Path, format_id: str | None, ancestors: frozenset[Path], *,
    references: list[_Reference], skip_container_formats: frozenset[str] = frozenset(),
) -> ROMPart:
    part = _open_part(path, skip_container_formats=skip_container_formats)
    if format_id is None:
        signature = read_bounded_at(part, 0, min(part.size, 8), part.size)
        if signature[:4] == QCOW_MAGIC:
            format_id = 'qcow' if signature[4:] == b'\0\0\0\x01' else 'qcow2'
        else:
            footer_offset = part.size - (511 if part.size % 512 == 511 else 512)
            footer = read_bounded_at(part, footer_offset, 8, part.size) if footer_offset >= 0 else b''
            format_id = 'vpc' if footer == VHD_MAGIC else 'raw'
    if format_id == 'raw':
        return part
    if format_id == 'qcow':
        return open_qcow(
            part, read_qcow(part), path, ancestors=ancestors, references=references,
            skip_container_formats=skip_container_formats,
        )
    if format_id == 'qcow2':
        return open_qcow2(
            part, read_qcow2(part), path, ancestors=ancestors, references=references,
            skip_container_formats=skip_container_formats,
        )
    if format_id in ('vpc', 'vhd'):
        return open_vhd(
            part, read_vhd(part), path, ancestors=ancestors, references=references,
            skip_container_formats=skip_container_formats,
        )
    raise ValueError(f'Unsupported QCOW backing format {format_id!r}')


def open_qcow2(
    source: ROBinary, layout: QCOW2Layout, path: Path, *,
    data_file: Path | None = None, ancestors: frozenset[Path] = frozenset(), references: list[_Reference],
    skip_container_formats: frozenset[str] = frozenset(),
) -> QCOW2Disk:
    '''Open a QCOW2 disk and the local files named by its header.'''
    if layout.encryption:
        raise ValueError('Encrypted QCOW2 disk payloads are unsupported')
    if layout.incompatible & ~(_EXTERNAL_DATA | _OTHER_COMPRESSION | _EXTENDED_L2):
        raise ValueError('QCOW2 image has unsupported incompatible features')
    if layout.compression != bool(layout.incompatible & _OTHER_COMPRESSION):
        raise ValueError('Unsupported QCOW2 compression type')
    resolved = path.resolve()
    if resolved in ancestors or len(ancestors) >= 64:
        raise ValueError('QCOW2 backing chain is cyclic or too deep')
    ancestors = ancestors | {resolved}

    external = None
    if layout.incompatible & _EXTERNAL_DATA:
        if layout.snapshots:
            raise ValueError('External QCOW2 data files cannot have internal snapshots')
        if data_file is None and layout.data_name is None:
            raise ValueError('QCOW2 external data file is required')
        external_path = _referenced_path(path, data_file or layout.data_name or '', skip_container_formats=skip_container_formats)
        external = _open_part(external_path, skip_container_formats=skip_container_formats)
        references.append((external_path, path, (layout.data_name,) if data_file is None and layout.data_name is not None else ()))

    backing = None
    if layout.backing_name is not None:
        backing_path = _referenced_path(path, layout.backing_name, skip_container_formats=skip_container_formats)
        references.append((backing_path, path, (layout.backing_name,)))
        backing = _open_backing(
            backing_path, layout.backing_format, ancestors,
            references=references, skip_container_formats=skip_container_formats,
        )

    return QCOW2Disk(source, layout, backing, external)


def _qcow2_compressor(compression: str, level: int | None) -> Callable[[bytes], bytes] | None:
    '''Return the function that compresses a cluster, or None for uncompressed images.'''
    match compression:
        case 'none':
            return None
        case 'zlib':
            def deflate(data: bytes) -> bytes:
                # QEMU only accepts a window of up to 4 KiB.
                compressor = zlib.compressobj(zlib.Z_DEFAULT_COMPRESSION if level is None else level, zlib.DEFLATED, -12)
                return compressor.compress(data) + compressor.flush()
            return deflate
        case 'zstd':
            return partial(zstd_compress, level=level)
        case _:
            raise ValueError(f'Unknown QCOW2 compression: {compression!r}')


class _ClusterAllocator:
    '''Allocates the clusters of a QCOW2 image that is being written.

       Clusters are only counted until the first compressed data is added, as all refcounts are 1 in images without any.'''
    __slots__ = ('_bits', '_refcounts', '_tail', 'count')

    def __init__(self: Self, bits: int, count: int) -> None:
        self._bits = bits
        self._refcounts: array[int] | None = None
        self._tail = 0
        self.count = count

    def cluster(self: Self) -> int:
        '''Allocate a whole cluster, and return its offset.'''
        offset = self.count << self._bits
        self.count += 1
        if self._refcounts is not None:
            self._refcounts.append(1)
        return offset

    def compressed(self: Self, size: int) -> int:
        '''Allocate space for compressed data smaller than a cluster, and return its offset.

           The data shares clusters with that allocated before it, and may span two of them.'''
        bits = self._bits
        if self._refcounts is None:
            self._refcounts = array('H', (1,)) * self.count
        refcounts = self._refcounts
        cluster = 1 << bits
        free = -self._tail % cluster
        if size > free and (not free or (self._tail >> bits) + 1 != self.count):
            # The next cluster is used for something else, or there is no partially filled one.
            self._tail = self.count << bits
        offset = self._tail
        self._tail += size
        for index in range(offset >> bits, ((self._tail - 1) >> bits) + 1):
            if index == self.count:
                refcounts.append(0)
                self.count += 1
            refcounts[index] += 1
        return offset

    def refcounts(self: Self, start: int, count: int) -> bytes:
        '''Return `count` refcounts in the form stored in the image, where clusters past those allocated here have one of 1.'''
        if self._refcounts is None:
            return b'\x00\x01' * count
        known = self._refcounts[start:start + count]
        if sys.byteorder == 'little':
            known.byteswap()
        return known.tobytes() + b'\x00\x01' * (count - len(known))


def write_qcow2(
    source: ROMPart, target: BinaryIO, *, compression: str = 'zstd', level: int | None = None, cluster_size: int = QCOW2_CLUSTER_SIZE,
) -> None:
    '''Write a standalone QCOW2 v3 image with 16-bit refcounts.

       `compression` is `none`, `zlib`, or `zstd`, with a `level` of None for the default of the algorithm. `cluster_size` is a
       power of two from 512 bytes to 2 MiB. Clusters that compression does not make smaller are stored uncompressed.'''
    bits = cluster_size.bit_length() - 1
    if not 9 <= bits <= 21 or cluster_size != 1 << bits:
        raise ValueError('Invalid QCOW2 cluster size')
    compress = _qcow2_compressor(compression, level)
    cluster = cluster_size
    table_entries = cluster // _U64.size
    guest_clusters = -(-source.size // cluster)
    l1_entries = -(-guest_clusters // table_entries)
    if l1_entries * _U64.size > 32 * 1024 * 1024:
        raise ValueError(f'Disk is too large for a QCOW2 image with a cluster size of {cluster} bytes')
    l1 = bytearray(l1_entries * _U64.size)
    allocator = _ClusterAllocator(bits, 1 + -(-len(l1) // cluster))
    offset_bits = 62 - (bits - 8)
    with preserve_stream_position(source):
        source.seek(0)
        for l1_index in range(l1_entries):
            l2_offset = 0
            table = bytearray(cluster)
            guest_start = l1_index * table_entries
            for l2_index in range(min(table_entries, guest_clusters - guest_start)):
                count = min(cluster, source.size - (guest_start + l2_index) * cluster)
                data = source.read(count)
                if len(data) != count:
                    raise ValueError('Truncated source disk')
                if data.count(0) == count:
                    continue
                if not l2_offset:
                    l2_offset = allocator.cluster()
                data = data.ljust(cluster, b'\0')
                packed = None if compress is None else compress(data)
                if packed is not None and len(packed) < cluster:
                    host_offset = allocator.compressed(len(packed))
                    sectors = (host_offset + len(packed) - 1) // 512 - host_offset // 512
                    descriptor = _COMPRESSED | sectors << offset_bits | host_offset
                    data = packed
                else:
                    host_offset = allocator.cluster()
                    descriptor = _COPIED | host_offset
                target.seek(host_offset)
                target.write(data)
                _U64.pack_into(table, l2_index * _U64.size, descriptor)
            if l2_offset:
                target.seek(l2_offset)
                target.write(table)
                _U64.pack_into(l1, l1_index * _U64.size, _COPIED | l2_offset)

    # Refcounts cover every allocated cluster, including their own table and blocks.
    allocated = allocator.count
    table_clusters, refcount_blocks = 0, 0
    refs_per_block = cluster // 2
    while True:
        count = allocated + table_clusters + refcount_blocks
        blocks = -(-count // refs_per_block)
        tables = -(-blocks // table_entries)
        if (tables, blocks) == (table_clusters, refcount_blocks):
            break
        table_clusters, refcount_blocks = tables, blocks

    refcount_offset = allocated * cluster
    first_refcount_block = allocated + table_clusters
    target.seek(refcount_offset)
    refs = b''.join(_U64.pack((first_refcount_block + index) * cluster) for index in range(refcount_blocks))
    target.write(refs.ljust(table_clusters * cluster, b'\0'))
    for index in range(refcount_blocks):
        entries = min(refs_per_block, count - index * refs_per_block)
        target.write(allocator.refcounts(index * refs_per_block, entries).ljust(cluster, b'\0'))

    target.seek(cluster)
    target.write(l1)
    target.seek(0)
    target.write(_QCOW2_HEADER.pack(
        QCOW_MAGIC, 3, 0, 0, bits, source.size, 0, l1_entries, cluster,
        refcount_offset, table_clusters, 0, 0,
    ))
    header_size = _QCOW2_HEADER.size + _V3_HEADER.size
    if compression == 'zstd':
        # The compression type is stored in the first byte of an additional header field of 8 bytes.
        target.write(_V3_HEADER.pack(_OTHER_COMPRESSION, 0, 0, 4, header_size + 8))
        target.write(b'\x01'.ljust(8, b'\0'))
    else:
        target.write(_V3_HEADER.pack(0, 0, 0, 4, header_size))


_QCOW_HEADER: Final = struct.Struct('>4sIQIIQBBHIQ')
_QCOW_COMPRESSED: Final = 1 << 63


@dataclass(frozen=True, slots=True, kw_only=True)
class QCOWLayout:
    host_size: int
    guest_size: int
    cluster_bits: int
    l2_bits: int
    l1_offset: int
    encryption: int
    backing_name: str | None

    @property
    def cluster_size(self: Self) -> int:
        return 1 << self.cluster_bits


def read_qcow(source: ROBinary) -> QCOWLayout:
    '''Read the QCOW v1 header without opening the guest disk.'''
    host_size = file_size(source)
    (signature, version, backing_offset, backing_length, _mtime, guest_size, bits,
     l2_bits, _padding, encryption, l1_offset) = _QCOW_HEADER.unpack(read_bounded_at(source, 0, _QCOW_HEADER.size, host_size))
    if signature != QCOW_MAGIC or version != 1 or not 9 <= bits <= 16 or not 6 <= l2_bits <= 13 or guest_size < 2:
        raise ValueError('Invalid QCOW signature, version, or disk geometry')
    l1_span = 1 << (bits + l2_bits)
    l1_size = -(-guest_size // l1_span) * _U64.size
    if l1_offset < _QCOW_HEADER.size or l1_offset % 8 or l1_offset + l1_size > host_size:
        raise ValueError('Invalid QCOW L1 table extent')

    backing = None
    if backing_offset:
        if backing_offset < _QCOW_HEADER.size or not 1 <= backing_length <= 1023:
            raise ValueError('Invalid QCOW backing file name extent')
        backing = _name(read_bounded_at(source, backing_offset, backing_length, host_size))
    return QCOWLayout(
        host_size=host_size, guest_size=guest_size, cluster_bits=bits, l2_bits=l2_bits,
        l1_offset=l1_offset, encryption=encryption, backing_name=backing,
    )


class QCOWDisk(_Stream):
    '''Seekable view of an unencrypted QCOW v1 guest disk.

       Each stream has one cursor. Callers sharing it across threads must hold its stream lock.'''

    __slots__ = ('_layout', '_parent', '_table', '_compressed')
    FORMAT: ClassVar[str] = 'QCOW'

    def __init__(self: Self, source: ROBinary, layout: QCOWLayout, parent: ROMPart | None) -> None:
        super().__init__(source, (_Extent(start=0, size=layout.guest_size),), 'Logical disk')
        self._layout, self._parent = layout, parent
        self._table: tuple[int, bytes] = (0, b'')
        self._compressed: tuple[int, bytes] = (0, b'')

    def _unpack_cluster(self: Self, descriptor: int) -> bytes:
        if self._compressed[0] != descriptor:
            layout = self._layout
            shift = 63 - layout.cluster_bits
            start = descriptor & ((1 << shift) - 1)
            count = (descriptor & (_QCOW_COMPRESSED - 1)) >> shift
            if start < _QCOW_HEADER.size or count == 0:
                raise ValueError('Invalid compressed QCOW cluster extent')
            block = read_bounded_at(self._source, start, count, layout.host_size)
            try:
                data = zlib.decompressobj(-zlib.MAX_WBITS).decompress(block, layout.cluster_size + 1)
            except zlib.error as error:
                raise ValueError('Invalid compressed QCOW cluster') from error
            if len(data) != layout.cluster_size:
                raise ValueError('Invalid expanded QCOW cluster size')
            self._compressed = (descriptor, data)
        return self._compressed[1]

    def _read_extent(self: Self, extent: _Extent, offset: int, count: int) -> bytes:
        layout = self._layout
        cluster = layout.cluster_size
        guest_cluster, within = divmod(offset, cluster)
        count = min(count, cluster - within)
        entries = 1 << layout.l2_bits
        l1, l2 = divmod(guest_cluster, entries)
        table_offset = _U64.unpack(read_bounded_at(self._source, layout.l1_offset + _U64.size * l1, _U64.size, layout.host_size))[0]
        if not table_offset:
            return _backing_data(self._parent, offset, count)
        if table_offset < _QCOW_HEADER.size or table_offset % SECTOR_SIZE:
            raise ValueError('Invalid QCOW L2 table offset')
        if self._table[0] != table_offset:
            self._table = (table_offset, read_bounded_at(self._source, table_offset, entries * _U64.size, layout.host_size))
        descriptor = _U64.unpack_from(self._table[1], l2 * _U64.size)[0]
        if descriptor & _QCOW_COMPRESSED:
            return self._unpack_cluster(descriptor)[within:within + count]
        if not descriptor:
            return _backing_data(self._parent, offset, count)
        if descriptor < _QCOW_HEADER.size or descriptor % SECTOR_SIZE:
            raise ValueError('Invalid QCOW data cluster offset')
        return read_bounded_at(self._source, descriptor + within, count, layout.host_size)


def open_qcow(
    source: ROBinary, layout: QCOWLayout, path: Path, *,
    ancestors: frozenset[Path] = frozenset(), references: list[_Reference], skip_container_formats: frozenset[str] = frozenset(),
) -> QCOWDisk:
    '''Open the guest disk, following local backing images when present.'''
    if layout.encryption:
        raise ValueError('Encrypted QCOW disk payloads are unsupported')
    resolved = path.resolve()
    if resolved in ancestors or len(ancestors) >= 64:
        raise ValueError('QCOW backing chain is cyclic or too deep')
    parent = None
    if layout.backing_name is not None:
        parent_path = _referenced_path(path, layout.backing_name, skip_container_formats=skip_container_formats)
        references.append((parent_path, path, (layout.backing_name,)))
        parent = _open_backing(
            parent_path, None, ancestors | {resolved},
            references=references, skip_container_formats=skip_container_formats,
        )
    return QCOWDisk(source, layout, parent)


VHD_MAGIC: Final = b'conectix'
_VHD_VERSION: Final = 0x10000
_UNALLOCATED: Final = 0xffff_ffff
_FIXED: Final = 2
_DYNAMIC: Final = 3
_DIFFERENCING: Final = 4
_U32: Final = struct.Struct('>I')
_LOCATOR: Final = struct.Struct('>4sIIIQ')
_SPARSE_HEADER: Final = struct.Struct('>8sQQIIII16s')


@dataclass(frozen=True, slots=True, kw_only=True)
class _SparseLayout:
    table_offset: int
    metadata_end: int
    block_size: int
    bitmap_size: int
    parent_id: bytes
    parent_paths: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class VHDLayout:
    footer_offset: int
    guest_size: int
    disk_type: int
    identifier: bytes
    sparse: _SparseLayout | None


def _valid_checksum(data: bytes, offset: int) -> bool:
    field = data[offset:offset + 4]
    checksum = ~(sum(data) - sum(field)) & 0xffff_ffff
    return checksum == int.from_bytes(field, 'big')


def _parent_paths(source: ROBinary, header: bytes, limit: int) -> tuple[str, ...]:
    relative: list[str] = []
    absolute: list[str] = []
    for offset in range(0x240, 0x300, _LOCATOR.size):
        platform, space, length, _reserved, location = _LOCATOR.unpack_from(header, offset)
        if platform not in (b'W2ru', b'W2ku', b'MacX') or not 1 <= length <= min(space * SECTOR_SIZE, 65536):
            continue
        if location % SECTOR_SIZE or location < SECTOR_SIZE or location + length > limit:
            continue
        data = read_bounded_at(source, location, length, limit)
        if platform == b'MacX':
            url = urlsplit(data.decode('utf-8', errors='replace').split('\0', 1)[0])
            if url.scheme == 'file' and url.netloc in ('', 'localhost') and url.path:
                absolute.append(unquote(url.path))
            continue
        if length % 2:
            continue
        name = data.decode('utf-16-le', errors='surrogatepass').split('\0', 1)[0].replace('\\', '/')
        if name:
            (relative if platform == b'W2ru' else absolute).append(name)
    recorded = header[0x40:0x240].decode('utf-16-be', errors='surrogatepass').split('\0', 1)[0].replace('\\', '/')
    fallback = (recorded.rsplit('/', 1)[-1],) if recorded else ()
    return tuple(dict.fromkeys((*relative, *absolute, *fallback)))


def _read_sparse(source: ROBinary, offset: int, limit: int, size: int, disk_type: int) -> _SparseLayout:
    if offset < SECTOR_SIZE or offset % SECTOR_SIZE:
        raise ValueError('Invalid VHD dynamic header offset')
    header = read_bounded_at(source, offset, 1024, limit)
    signature, _next, table, version, entries, block, _checksum, parent = _SPARSE_HEADER.unpack_from(header)
    if signature != b'cxsparse' or version != _VHD_VERSION or not _valid_checksum(header, 0x24):
        raise ValueError('Invalid VHD dynamic header')
    metadata_end = table + -(-(entries * 4) // SECTOR_SIZE) * SECTOR_SIZE
    if (
        block < SECTOR_SIZE or block & (block - 1)
        or entries * block < size or table < offset + len(header)
        or table % SECTOR_SIZE or metadata_end > limit
    ):
        raise ValueError('Invalid VHD block allocation geometry')
    bitmap = -(-(block // SECTOR_SIZE) // (8 * SECTOR_SIZE)) * SECTOR_SIZE
    paths = _parent_paths(source, header, limit) if disk_type == _DIFFERENCING else ()
    return _SparseLayout(table_offset=table, metadata_end=metadata_end, block_size=block, bitmap_size=bitmap, parent_id=parent, parent_paths=paths)


def read_vhd(source: ROBinary) -> VHDLayout:
    '''Validate the VHD footer and optional dynamic disk header.'''
    host_size = file_size(source)
    footer_size = 511 if host_size % SECTOR_SIZE == 511 else SECTOR_SIZE
    footer_offset = host_size - footer_size
    footer = read_bounded_at(source, footer_offset, footer_size, host_size)
    if footer[:8] != VHD_MAGIC or not _valid_checksum(footer, 0x40):
        raise ValueError('Invalid VHD footer signature or checksum')
    version, offset = struct.unpack_from('>IQ', footer, 0xc)
    size, disk_type = struct.unpack_from('>Q4xI', footer, 0x30)
    if version != _VHD_VERSION or not size or size % SECTOR_SIZE or disk_type not in (_FIXED, _DYNAMIC, _DIFFERENCING):
        raise ValueError('Invalid VHD version, type, or virtual size')
    sparse = None
    if disk_type == _FIXED:
        if size != footer_offset:
            raise ValueError('VHD fixed disk size does not match its footer')
    else:
        sparse = _read_sparse(source, offset, footer_offset, size, disk_type)
    return VHDLayout(footer_offset=footer_offset, guest_size=size, disk_type=disk_type, identifier=footer[0x44:0x54], sparse=sparse)


class _SparseDisk(_Stream):
    '''Seekable view of a sparse VHD.

       Each stream has one cursor. Callers sharing it across threads must hold its stream lock.'''
    __slots__ = ('_layout', '_sparse', '_parent', '_bitmap')
    FORMAT: ClassVar[str] = 'VHD'

    def __init__(self: Self, source: ROBinary, layout: VHDLayout, sparse: _SparseLayout, parent: ROMPart | None) -> None:
        super().__init__(source, (_Extent(start=0, size=layout.guest_size),), 'Logical disk')
        self._layout, self._sparse, self._parent = layout, sparse, parent
        self._bitmap: tuple[int, bytes] = (0, b'')

    def _read_extent(self: Self, extent: _Extent, offset: int, count: int) -> bytes:
        layout, sparse = self._layout, self._sparse
        block, within = divmod(offset, sparse.block_size)
        count = min(count, sparse.block_size - within)
        entry = _U32.unpack(read_bounded_at(self._source, sparse.table_offset + 4 * block, 4, layout.footer_offset))[0]
        if entry == _UNALLOCATED:
            return _backing_data(self._parent, offset, count)
        start = entry * SECTOR_SIZE
        if start < sparse.metadata_end or start + sparse.bitmap_size + sparse.block_size > layout.footer_offset:
            raise ValueError('Invalid VHD block extent')
        if self._bitmap[0] != start:
            self._bitmap = (start, read_bounded_at(self._source, start, sparse.bitmap_size, layout.footer_offset))
        bitmap = self._bitmap[1]
        sector = within // SECTOR_SIZE
        allocated = bool(bitmap[sector // 8] & (0x80 >> (sector % 8)))
        end = within + count
        for next_sector in range(sector + 1, -(-end // SECTOR_SIZE)):
            if bool(bitmap[next_sector // 8] & (0x80 >> (next_sector % 8))) != allocated:
                count = next_sector * SECTOR_SIZE - within
                break
        if not allocated:
            return _backing_data(self._parent, offset, count)
        return read_bounded_at(self._source, start + sparse.bitmap_size + within, count, layout.footer_offset)


def open_vhd(
    source: ROBinary, layout: VHDLayout, path: Path, *,
    ancestors: frozenset[Path] = frozenset(), references: list[_Reference], skip_container_formats: frozenset[str] = frozenset(),
) -> ROMPart:
    '''Open VHD guest sectors, validating any required differencing parent.'''
    resolved = path.resolve()
    if resolved in ancestors or len(ancestors) >= 64:
        raise ValueError('VHD parent chain is cyclic or too deep')
    sparse = layout.sparse
    if sparse is None:
        return ROMFile(file=source, name='Logical disk', size=layout.guest_size)
    parent = None
    if layout.disk_type == _DIFFERENCING:
        candidates: dict[str, Path] = {}

        for name in sparse.parent_paths:
            # Names that cannot be used, such as absolute paths in archives, are left out.
            with suppress(InvalidPath, OSError, ValueError):
                candidates[name] = _referenced_path(path, name, skip_container_formats=skip_container_formats)

        for parent_path in candidates.values():
            try:
                part = _open_part(parent_path, skip_container_formats=skip_container_formats)
                parent_layout = read_vhd(part)
            except (InvalidPath, OSError, ValueError):
                continue
            if parent_layout.identifier == sparse.parent_id and parent_layout.guest_size == layout.guest_size:
                # The names that are tried later may also find the same file.
                names = tuple(name for name, candidate in candidates.items() if candidate == parent_path)
                references.append((parent_path, path, names))
                parent = open_vhd(
                    part, parent_layout, parent_path, ancestors=ancestors | {resolved},
                    references=references, skip_container_formats=skip_container_formats,
                )
                break
        if parent is None:
            raise ValueError('Cannot find a VHD parent with the recorded identifier and size')
    return _SparseDisk(source, layout, sparse, parent)


_RAW_SIZE: Final = FileSizeConstraint(minimum=SECTOR_SIZE, alignment=SECTOR_SIZE)

type Partition = tuple[int, int, int]


def _primary_partitions(source: ROBinary, size: int) -> tuple[Partition, ...]:
    '''Return valid MBR entries as type, byte offset, and byte size.'''
    with preserve_stream_position(source):
        source.seek(0)
        sector = source.read(SECTOR_SIZE)
    if sector[0x1fe:] != b'\x55\xaa':
        return ()

    partitions = []
    for offset in range(0x1be, 0x1fe, 0x10):
        entry = sector[offset:offset + 0x10]
        if entry[0] not in (0, 0x80):
            return ()
        if not entry[4]:
            continue
        start = int.from_bytes(entry[8:0xc], 'little') * SECTOR_SIZE
        length = int.from_bytes(entry[0xc:0x10], 'little') * SECTOR_SIZE
        if not start or not length or start + length > size:
            return ()
        partitions.append((entry[4], start, length))

    return tuple(partitions)


def _read_fat(source: ROBinary, *, media_fallback: bool = False) -> FATImage | None:
    try:
        with preserve_stream_position(source):
            return FATImage(source, media_fallback=media_fallback)
    except ValueError:
        return None


class _PCHardDisk(MagneticROM, meta=_MagneticROMMeta, base=True):
    '''Common partition and filesystem views over the logical disk sectors.'''
    __slots__ = ('_partition_info', '_references')

    def _set_disk(self: Self, disk: ROMPart, *, references: Iterable[_Reference] = ()) -> None:
        # Keep the exposed cursor independent from the source shared by the filesystem and partition views.
        self._parts['disk'] = self._parts['data'] = ROMFile(file=disk, name=disk.name, size=disk.size)
        self._references = tuple(reference for reference in references if reference[0] != self.primary_path)
        partition_info: list[InfoDict] = []
        filesystems: list[FATImage] = []

        with preserve_stream_position(disk):
            if _primary_partitions(disk, disk.size):
                table = mbr_partitions(disk) or ()
                for kind, offset, size in table:
                    if not offset or not size or offset + size > disk.size:
                        continue
                    index = len(partition_info) + 1
                    part = ROMFile(file=disk, name=f'Partition {index}', start=offset, size=size)
                    fs = _read_fat(part)
                    self._parts[f'partition{index:02}'] = fs or part
                    partition_info.append({'type': kind, 'offset': offset, 'size': size})
                    if fs is not None:
                        filesystems.append(fs)
            else:
                fs = _read_fat(disk)
                if fs is not None:
                    filesystems.append(fs)

        self._partition_info = tuple(frozendict(partition) for partition in partition_info)
        self._parts.update((f'fs{index}', fs) for index, fs in enumerate(filesystems))
        if filesystems:
            self._parts['data'] = filesystems[0]

    @property
    def secondary_paths(self: Self) -> tuple[Path, ...]:
        '''Required backing, parent, and external data files in discovery order.'''
        return tuple(dict.fromkeys(path for path, _, _ in self._references))

    @property
    def unmovable_paths(self: Self) -> frozenset[Path]:
        return self._unmovable_files(self._references)

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {'partitions': self._partition_info}


def _convert_to_raw(rom: ROM, target: Path) -> None:
    disk = rom['disk']
    if disk.size not in _RAW_SIZE:
        raise ValueError('Raw hard disk output requires a positive multiple of 512 bytes')
    with new_output(target) as output:
        copy_file_data(disk, output)


def _convert_to_qcow2(rom: ROM, target: Path, options: ConversionOptions) -> None:
    with new_output(target) as output:
        write_qcow2(
            rom['disk'], output, compression=cast(str, options['compression']),
            level=cast('int | None', options.get('compression-level')), cluster_size=cast(int, options['cluster-size']),
        )


def _check_qcow2_options(options: ConversionOptions) -> None:
    check_compression_level(options, {'zlib': (1, 9), 'zstd': (1, 22)})
    size = cast(int, options['cluster-size'])
    if not 512 <= size <= 2 * 1024 * 1024 or size & (size - 1):
        raise ValueError(f'The QCOW2 cluster size must be a power of two from 512 to 2097152 bytes, not {size}')


_QCOW2_OPTIONS: Final = frozendict({
    'compression': ConversionOption(
        type=str,
        default='zstd',
        doc='Compression algorithm. Images using `zstd` need QEMU 5.1 or later.',
        choices=('none', 'zlib', 'zstd'),
    ),
    'compression-level': ConversionOption(
        type=int,
        doc=(
            'Compression level, from 1 to 9 for `zlib`, or 1 to 22 for `zstd`. Cannot be used without compression. Defaults to 6 '
            'for `zlib`, and 3 for `zstd`.'
        ),
    ),
    'cluster-size': ConversionOption(
        type=int,
        default=QCOW2_CLUSTER_SIZE,
        doc=(
            'Size in bytes of the parts of the disk that are stored and compressed independently, which must be a power of two '
            'from 512 bytes to 2 MiB.'
        ),
    ),
})


class RawHardDisk(
    _PCHardDisk,
    meta=_MagneticROMMeta,
    name='IBM PC Raw Hard Disk Image',
    id='ibm-pc-hd-raw',
    converter=ROMConverter({'ibm-pc-qcow': _convert_to_raw, 'ibm-pc-qcow2': _convert_to_raw, 'ibm-pc-vhd': _convert_to_raw}),
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({'.hdd', '.img', '.raw'}),
    preferred_extension='.img',
    platform=Platform.IBM_PC,
    media_types=(MagneticMedia.HARD_DISK,),
    headers=(),
    file_size=_RAW_SIZE,
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''An image containing the disk's logical sectors in order.'''
    __slots__ = ()

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        disk = self._parts['data']
        if disk.size not in _RAW_SIZE:
            raise BadHeader('Raw hard disk size must be a positive multiple of 512 bytes')
        self._set_disk(disk)

    @classmethod
    def _match_headerless(cls: type[RawHardDisk], file: ROBinary, size: int, extension: FormatMatch) -> FormatMatch:
        if extension == FormatMatch.EXTENSION_MATCH and _primary_partitions(file, size):
            return FormatMatch.HEURISTIC_MATCH
        return FormatMatch.NO_MATCH

class QCOW2Header(
    FixedHeader,
    name='QCOW2 header',
    regex=re.compile(rb'QFI\xfb\x00\x00\x00[\x02\x03]'),
    fields=(
        HeaderFieldMeta(name='Signature', type=FieldType.FIXED_STRING, size=4),
        HeaderFieldMeta(name='Version', type=FieldType.INTEGER, size=4),
    ),
    data=(HeaderDataMeta(name='Version', type=int),),
):
    '''QCOW2 version and active guest disk allocation metadata.'''
    __slots__ = ('layout',)
    layout: QCOW2Layout

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        try:
            self.layout = read_qcow2(file)
        except ValueError as error:
            raise BadHeader(str(error)) from error


class QCOW2(
    _PCHardDisk,
    meta=_MagneticROMMeta,
    name='IBM PC Virtual Hard Disk Image (QCOW2)',
    id='ibm-pc-qcow2',
    converter=ROMConverter(
        {'ibm-pc-hd-raw': _convert_to_qcow2, 'ibm-pc-qcow': _convert_to_qcow2, 'ibm-pc-vhd': _convert_to_qcow2},
        _QCOW2_OPTIONS,
        _check_qcow2_options,
    ),
    priority=PRIORITY_DEFAULT,
    file_extensions=frozenset({'.qcow2'}),
    platform=Platform.IBM_PC,
    media_types=(MagneticMedia.HARD_DISK,),
    headers=(QCOW2Header,),
    file_size=FileSizeConstraint(minimum=72),
    supports_softpatching=False,
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A QCOW2 disk exposing the active unencrypted guest disk.'''
    __slots__ = ('_layout',)

    def __init__(self: Self, path: Path, /, *, data_file: Path | None = None, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._layout = cast('QCOW2Header', self.headers['QCOW2 header']).layout
        references: list[_Reference] = []
        try:
            disk = open_qcow2(
                self._parts['data'], self._layout, path, data_file=data_file, references=references,
                skip_container_formats=self.skip_container_formats,
            )
        except (InvalidPath, OSError, ValueError) as error:
            raise BadHeader(str(error) or 'Cannot open a QCOW2 companion file') from error
        self._set_disk(disk, references=references)

    @classmethod
    def _probe_structure(cls: type[QCOW2], file: ROBinary, size: int) -> bool:
        signature = file.read(8)
        return signature[:4] == QCOW_MAGIC and signature[4:] in (b'\0\0\0\x02', b'\0\0\0\x03')

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'virtual_size': self._layout.guest_size,
            'cluster_size': self._layout.cluster_size,
            'snapshot_count': self._layout.snapshots,
            'backing_file': self._layout.backing_name,
            'external_data_file': self._layout.data_name,
        }


class QCOWHeader(
    FixedHeader,
    name='QCOW header',
    regex=re.compile(rb'QFI\xfb\x00\x00\x00\x01'),
    fields=(
        HeaderFieldMeta(name='Signature', type=FieldType.FIXED_STRING, size=4),
        HeaderFieldMeta(name='Version', type=FieldType.INTEGER, size=4),
    ),
    data=(HeaderDataMeta(name='Version', type=int),),
):
    '''QCOW v1 header, including allocation metadata and encryption method.'''
    __slots__ = ('layout',)
    layout: QCOWLayout

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        try:
            self.layout = read_qcow(file)
        except ValueError as error:
            raise BadHeader(str(error)) from error


class QCOW(
    _PCHardDisk,
    meta=_MagneticROMMeta,
    name='IBM PC Virtual Hard Disk Image (QCOW)',
    id='ibm-pc-qcow',
    priority=PRIORITY_DEFAULT,
    file_extensions=frozenset({'.qcow'}),
    platform=Platform.IBM_PC,
    media_types=(MagneticMedia.HARD_DISK,),
    headers=(QCOWHeader,),
    file_size=FileSizeConstraint(minimum=48),
    supports_softpatching=False,
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''QCOW v1 disk image with a seekable unencrypted guest view.'''
    __slots__ = ('_layout',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._layout = cast('QCOWHeader', self.headers['QCOW header']).layout
        references: list[_Reference] = []
        try:
            disk = open_qcow(
                self._parts['data'], self._layout, path, references=references,
                skip_container_formats=self.skip_container_formats,
            )
        except (InvalidPath, OSError, ValueError) as error:
            raise BadHeader(str(error) or 'Cannot open a QCOW backing file') from error
        self._set_disk(disk, references=references)

    @classmethod
    def _probe_structure(cls: type[QCOW], file: ROBinary, size: int) -> bool:
        return file.read(8) == QCOW_MAGIC + b'\0\0\0\x01'

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'virtual_size': self._layout.guest_size,
            'cluster_size': self._layout.cluster_size,
            'backing_file': self._layout.backing_name,
        }


class VHDFooter(
    FixedHeader,
    name='VHD footer',
    regex=re.compile(rb'conectix'),
    offset=(-512, -511),
    fields=(HeaderFieldMeta(name='Signature', type=FieldType.FIXED_STRING, size=8),),
    data=(HeaderDataMeta(name='Signature', type=bytes),),
):
    '''Validated VHD footer and optional sparse disk layout.'''
    __slots__ = ('layout',)
    layout: VHDLayout

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        try:
            self.layout = read_vhd(file)
        except ValueError as error:
            raise BadHeader(str(error)) from error


class VHD(
    _PCHardDisk,
    meta=_MagneticROMMeta,
    name='IBM PC Virtual Hard Disk Image (VHD)',
    id='ibm-pc-vhd',
    priority=PRIORITY_DEFAULT,
    file_extensions=frozenset({'.vhd'}),
    platform=Platform.IBM_PC,
    media_types=(MagneticMedia.HARD_DISK,),
    headers=(VHDFooter,),
    file_size=FileSizeConstraint(minimum=1023),
    supports_softpatching=False,
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Fixed, dynamic, or differencing Microsoft VHD disk image.'''
    __slots__ = ('_layout',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._layout = cast('VHDFooter', self.headers['VHD footer']).layout
        references: list[_Reference] = []
        try:
            disk = open_vhd(
                self._parts['data'], self._layout, path, references=references,
                skip_container_formats=self.skip_container_formats,
            )
        except (InvalidPath, OSError, ValueError) as error:
            raise BadHeader(str(error) or 'Cannot open a VHD parent file') from error
        self._set_disk(disk, references=references)

    @classmethod
    def _probe_structure(cls: type[VHD], file: ROBinary, size: int) -> bool:
        file.seek(size - (511 if size % 512 == 511 else 512))
        return file.read(8) == VHD_MAGIC

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'virtual_size': self._layout.guest_size,
            'disk_type': {2: 'fixed', 3: 'dynamic', 4: 'differencing'}[self._layout.disk_type],
            'disk_id': self._layout.identifier.hex(),
        }


def _part_bytes(part: ROMPart, *, limit: int = MAX_DSK_SIZE) -> bytes:
    if part.size > limit:
        raise ValueError('Floppy image exceeds the supported container size')
    with preserve_stream_position(part):
        part.seek(0)
        data = part.read()
    if len(data) != part.size:
        raise ValueError('Truncated floppy disk image')
    return data


def _sector_floppy(rom: ROM) -> tuple[FloppyGeometry, bytes]:
    if isinstance(rom, RawFloppy):
        return rom.geometry, _part_bytes(rom['disk'])
    if isinstance(rom, _PCDSK) and (geometry := rom.geometry) is not None:
        data = _part_bytes(rom['disk'])
        canonical = encode_dsk(geometry, data)
        if isinstance(rom, PCExtendedDSK):
            canonical = transcode_dsk(canonical, extended=True)
        source = rom['patched']
        if source.size == len(canonical) and canonical == _part_bytes(source):
            return geometry, data
    if isinstance(rom, PCMFMDisk) and (geometry := rom.geometry) is not None:
        data = _part_bytes(rom['disk'])
        canonical = encode_mfm_disk(geometry, data)
        source = rom['patched']
        if source.size == len(canonical) and canonical == _part_bytes(source):
            return geometry, data
    if isinstance(rom, PCTeleDisk):
        return export_td0_sectors(rom._td0)
    raise ValueError('Conversion would discard floppy track or sector information')


def _convert_to_raw_floppy(rom: ROM, target: Path) -> None:
    geometry, data = _sector_floppy(rom)
    if floppy_geometry(BytesIO(data), len(data)) != geometry:
        raise ValueError('Raw output cannot retain this floppy geometry')
    with new_output(target) as output:
        output.write(data)


def _convert_to_standard_dsk(rom: ROM, target: Path) -> None:
    if isinstance(rom, PCTeleDisk):
        encoded = dsk_from_td0(rom._td0, extended=False)
    elif isinstance(rom, PCExtendedDSK):
        encoded = transcode_dsk(_part_bytes(rom['patched']), extended=False)
    else:
        geometry, data = _sector_floppy(rom)
        encoded = encode_dsk(geometry, data)
    with new_output(target) as output:
        output.write(encoded)


def _convert_to_extended_dsk(rom: ROM, target: Path) -> None:
    if isinstance(rom, PCTeleDisk):
        encoded = dsk_from_td0(rom._td0, extended=True)
    else:
        if isinstance(rom, PCStandardDSK):
            source = _part_bytes(rom['patched'])
        else:
            geometry, data = _sector_floppy(rom)
            source = encode_dsk(geometry, data)
        encoded = transcode_dsk(source, extended=True)
    with new_output(target) as output:
        output.write(encoded)


def _convert_to_mfm(rom: ROM, target: Path) -> None:
    geometry, data = _sector_floppy(rom)
    encoded = encode_mfm_disk(geometry, data)
    with new_output(target) as output:
        output.write(encoded)


def _convert_to_td0(rom: ROM, target: Path) -> None:
    if isinstance(rom, _PCDSK) and (geometry := rom.geometry) is not None:
        disk = td0_from_dsk(geometry, _part_bytes(rom['patched']))
    else:
        geometry, data = _sector_floppy(rom)
        disk = td0_from_sectors(geometry, data)
    encoded = encode_td0_disk(disk)
    with new_output(target) as output:
        output.write(encoded)


class RawFloppy(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='IBM PC Raw Floppy Disk Image',
    id='ibm-pc-floppy',
    converter=ROMConverter({
        'ibm-pc-dsk': _convert_to_raw_floppy,
        'ibm-pc-edsk': _convert_to_raw_floppy,
        'ibm-pc-mfm': _convert_to_raw_floppy,
        'ibm-pc-td0': _convert_to_raw_floppy,
    }),
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({'.flp', '.ima', '.img', '.vfd'}),
    preferred_extension='.img',
    platform=Platform.IBM_PC,
    media_types=(MagneticMedia.FLOPPY_525, MagneticMedia.FLOPPY_35),
    headers=(),
    file_size=FileSizeConstraint(minimum=MIN_FLOPPY, maximum=MAX_FLOPPY, alignment=SECTOR_SIZE),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''An IBM PC diskette stored as consecutive 512-byte sectors.'''
    __slots__ = ('_geometry',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        disk = self._parts['data']
        geometry = floppy_geometry(disk, disk.size)
        if geometry is None:
            raise BadHeader('Unrecognized IBM PC raw floppy geometry')
        self._geometry = geometry
        self._parts['disk'] = self._parts['data'] = ROMFile(file=disk, name=disk.name)
        filesystem = _read_fat(disk, media_fallback=True)
        if filesystem is not None:
            self._parts['fs0'] = self._parts['data'] = filesystem

    @classmethod
    def _match_headerless(cls: type[RawFloppy], file: ROBinary, size: int, extension: FormatMatch) -> FormatMatch:
        if extension != FormatMatch.EXTENSION_MATCH:
            return FormatMatch.NO_MATCH
        boot = file.read(SECTOR_SIZE)
        if bpb_geometry(boot, size) is not None:
            return FormatMatch.HEURISTIC_MATCH
        return extension if floppy_geometry(file, size) is not None else FormatMatch.NO_MATCH

    @property
    def geometry(self: Self) -> FloppyGeometry:
        '''Cylinder, head, and sector layout of this diskette.'''
        return self._geometry

    @property
    def media(self: Self) -> MagneticMedia:
        return self._geometry.media

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'cylinders': self._geometry.cylinders,
            'heads': self._geometry.heads,
            'sectors_per_track': self._geometry.sectors,
        }


class _PCDSK(DSKROM['FATImage'], meta=_MagneticROMMeta, base=True):
    '''IBM PC DSK track structure and logical sector view.'''
    __slots__ = ('_geometry',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        dsk = self.dsk
        if dsk is None:
            raise BadHeader('Invalid DSK track layout')
        self._geometry = dsk_geometry(dsk)
        if self._geometry is not None:
            source = self._parts['patched']
            self._parts['disk'] = dsk.stream(
                source, sidedness=dsk.sides - 1, first=1, sectors=self._geometry.sectors, sector_size=SECTOR_SIZE,
            )

    @property
    def geometry(self: Self) -> FloppyGeometry | None:
        '''Logical sector geometry when the disk has a complete regular layout.'''
        return self._geometry

    @property
    def media(self: Self) -> str:
        if self._geometry is not None:
            return self._geometry.media
        return ROMMedia.UNKNOWN

    @classmethod
    def _extra_match_checks(
        cls: type[_PCDSK], headers: Mapping[str, FixedHeader | VariableHeader], file: FileObjectInfo, result: FormatMatch,
    ) -> FormatMatch:
        with preserve_stream_position(file.file):
            try:
                dsk = read_dsk(file.file)
            except ValueError:
                return FormatMatch.BAD_STRUCTURE
            geometry = dsk_geometry(dsk)
            if geometry is None:
                return FormatMatch.NO_MATCH
            first_sector = next(sector for sector in dsk.track_map[(0, 0)] if sector.record == 1)
            file.file.seek(first_sector.offset)
            if bpb_geometry(file.file.read(SECTOR_SIZE), geometry.bytes) == geometry:
                return FormatMatch.HEURISTIC_MATCH
            return FormatMatch.NO_MATCH


def _fat_from_dsk(disk: DSKImage, source: ROBinary) -> FATImage | None:
    geometry = dsk_geometry(disk)
    if geometry is None:
        return None
    stream = disk.stream(source, sidedness=disk.sides - 1, first=1, sectors=geometry.sectors, sector_size=SECTOR_SIZE)
    return _read_fat(stream, media_fallback=True)


class PCStandardDSK(
    _PCDSK,
    meta=_MagneticROMMeta,
    name='IBM PC Floppy Disk Image (DSK)',
    id='ibm-pc-dsk',
    converter=ROMConverter({
        'ibm-pc-edsk': _convert_to_standard_dsk,
        'ibm-pc-floppy': _convert_to_standard_dsk,
        'ibm-pc-mfm': _convert_to_standard_dsk,
        'ibm-pc-td0': _convert_to_standard_dsk,
    }),
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({'.dsk'}),
    platform=Platform.IBM_PC,
    media_types=(MagneticMedia.FLOPPY_525, MagneticMedia.FLOPPY_35),
    headers=(CPCDSKHeader,),
    file_size=FileSizeConstraint(minimum=0x100),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Standard CPCEMU DSK holding an IBM PC floppy diskette.'''
    __slots__ = ()

    @classmethod
    def _open_filesystem(cls: type[PCStandardDSK], disk: DSKImage, source: ROBinary) -> FATImage | None:
        return _fat_from_dsk(disk, source)


class PCExtendedDSK(
    _PCDSK,
    meta=_MagneticROMMeta,
    name='IBM PC Floppy Disk Image (Extended DSK)',
    id='ibm-pc-edsk',
    converter=ROMConverter({
        'ibm-pc-dsk': _convert_to_extended_dsk,
        'ibm-pc-floppy': _convert_to_extended_dsk,
        'ibm-pc-mfm': _convert_to_extended_dsk,
        'ibm-pc-td0': _convert_to_extended_dsk,
    }),
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({'.dsk'}),
    platform=Platform.IBM_PC,
    media_types=(MagneticMedia.FLOPPY_525, MagneticMedia.FLOPPY_35),
    headers=(CPCExtendedDSKHeader,),
    file_size=FileSizeConstraint(minimum=0x100),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Extended CPCEMU DSK holding an IBM PC floppy diskette.'''
    __slots__ = ()


    @classmethod
    def _open_filesystem(cls: type[PCExtendedDSK], disk: DSKImage, source: ROBinary) -> FATImage | None:
        return _fat_from_dsk(disk, source)


class PCMFMDisk(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='IBM PC Floppy Disk Image (HxC MFM)',
    id='ibm-pc-mfm',
    converter=ROMConverter({
        'ibm-pc-dsk': _convert_to_mfm,
        'ibm-pc-edsk': _convert_to_mfm,
        'ibm-pc-floppy': _convert_to_mfm,
        'ibm-pc-td0': _convert_to_mfm,
    }),
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({'.mfm'}),
    platform=Platform.IBM_PC,
    media_types=(MagneticMedia.FLOPPY_525, MagneticMedia.FLOPPY_35),
    headers=(MFMHeader,),
    file_size=FileSizeConstraint(minimum=MFM_HEADER_SIZE),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''IBM PC HxC MFM track bitstreams.'''
    __slots__ = ('_mfm', '_geometry')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._mfm = cast(MFMHeader, self.headers[MFMHeader.META.name])
        result = decode_mfm_disk(self._parts['patched'], self._mfm)
        self._geometry: FloppyGeometry | None = None
        if result is not None:
            self._geometry, data = result
            disk = ROMFile(file=BytesIO(data), name='Logical floppy sectors')
            self._parts['disk'] = ROMFile(file=disk, name=disk.name)
            filesystem = _read_fat(disk, media_fallback=True)
            if filesystem is not None:
                self._parts['fs0'] = self._parts['data'] = filesystem

    @classmethod
    def _extra_match_checks(
        cls: type[PCMFMDisk], headers: Mapping[str, FixedHeader | VariableHeader], file: FileObjectInfo, result: FormatMatch,
    ) -> FormatMatch:
        header = cast(MFMHeader, headers[MFMHeader.META.name])
        return FormatMatch.HEURISTIC_MATCH if matches_pc_mfm(file.file, header) else FormatMatch.NO_MATCH

    @property
    def geometry(self: Self) -> FloppyGeometry | None:
        '''Geometry if the tracks contain a complete rectangular sector layout.'''
        return self._geometry

    @property
    def media(self: Self) -> str:
        return self._geometry.media if self._geometry is not None else ROMMedia.UNKNOWN

    @property
    def info(self: Self) -> InfoDict:
        _rpm, bitrate, interface = mfm_timing(self._mfm)
        return super().info | {'bitrate': bitrate, 'interface_type': interface}


class PCTeleDisk(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='IBM PC Floppy Disk Image (TeleDisk)',
    id='ibm-pc-td0',
    converter=ROMConverter({
        'ibm-pc-dsk': _convert_to_td0,
        'ibm-pc-edsk': _convert_to_td0,
        'ibm-pc-floppy': _convert_to_td0,
        'ibm-pc-mfm': _convert_to_td0,
    }),
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({'.td0'}),
    platform=Platform.IBM_PC,
    media_types=(MagneticMedia.FLOPPY_525, MagneticMedia.FLOPPY_35),
    headers=(TD0Header,),
    file_size=FileSizeConstraint(minimum=TD0_MIN_SIZE),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''IBM PC Sydex TeleDisk track and sector records.'''
    __slots__ = ('_td0', '_geometry')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        header = cast(TD0Header, self.headers[TD0Header.META.name])
        self._td0 = read_td0_disk(self._parts['patched'], header)
        self._geometry: FloppyGeometry | None = None
        if (disk := self._td0.logical_disk()) is not None:
            self._geometry, data = disk
            sector_disk = ROMFile(file=BytesIO(data), name='Logical floppy sectors')
            self._parts['disk'] = ROMFile(file=sector_disk, name=sector_disk.name)
            filesystem = _read_fat(sector_disk, media_fallback=True)
            if filesystem is not None:
                self._parts['fs0'] = self._parts['data'] = filesystem

    @classmethod
    def _extra_match_checks(
        cls: type[PCTeleDisk], headers: Mapping[str, FixedHeader | VariableHeader], file: FileObjectInfo, result: FormatMatch,
    ) -> FormatMatch:
        header = cast(TD0Header, headers[TD0Header.META.name])
        try:
            disk = read_td0_disk(file.file, header)
        except BadHeader:
            return FormatMatch.NO_MATCH
        return FormatMatch.HEURISTIC_MATCH if disk.matches_pc() else FormatMatch.NO_MATCH

    @property
    def geometry(self: Self) -> FloppyGeometry | None:
        '''Geometry when the image exposes a complete rectangular sector layout.'''
        return self._geometry

    @property
    def media(self: Self) -> str:
        return self._geometry.media if self._geometry is not None else ROMMedia.UNKNOWN

    @property
    def info(self: Self) -> InfoDict:
        info = super().info | {'data_rate_code': self._td0.rate, 'drive_type': self._td0.drive}
        if self._td0.comment is not None:
            info['comment'] = self._td0.comment
        return info


FORMATS: Final = (PCExtendedDSK, PCMFMDisk, PCStandardDSK, PCTeleDisk, QCOW, QCOW2, RawFloppy, RawHardDisk, VHD)
