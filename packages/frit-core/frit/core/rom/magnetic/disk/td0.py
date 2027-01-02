# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared Sydex TeleDisk (TD0) floppy disk image header and sector helpers.'''

import re
import struct

from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, cast
lazy from bisect import bisect_right
lazy from itertools import islice
lazy from threading import Lock

from ...header.core import FixedHeader
from ...header.data import HeaderDataMeta
from ...header.exceptions import BadHeader
from ...header.fields import FieldType, HeaderFieldMeta
from ....types.file import ROFileBase
from ....util import le_int, read_bounded, skip_bounded
lazy from ....util import file_size, preserve_stream_position, stream_lock

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from typing import Final, Self

    from ...header.core import BaseHeader
    from ....types.file import ROBinary
    from ....types.info import InfoDict

#: Size in bytes of the TeleDisk file header.
TD0_HEADER_SIZE: Final = 0x0c

#: Minimum valid TeleDisk file size (12-byte header plus at least 1 byte of track/compressed data).
TD0_MIN_SIZE: Final = 0x0d

#: Maximum supported size of a TeleDisk file, and of its contents without advanced compression.
TD0_MAX_SIZE: Final = 256 + 255 * 2 * 65535

_TD0_HEADER_STRUCT: Final = struct.Struct('<2sBBBBBBBBH')
_TD0_COMMENT_STRUCT: Final = struct.Struct('<HH6B')


def _crc_entry(value: int) -> int:
    crc = value << 8
    for _ in range(8):
        crc = ((crc << 1) ^ (0xa097 if crc & 0x8000 else 0)) & 0xffff
    return crc


_CRC_TABLE: Final = tuple(map(_crc_entry, range(256)))


def td0_crc(data: bytes) -> int:
    '''Compute the 16-bit TeleDisk CRC (polynomial 0xA097, initial value 0).'''
    crc = 0
    for value in data:
        crc = (crc << 8 & 0xff00) ^ _CRC_TABLE[crc >> 8 ^ value]
    return crc


def decode_td0_sector(encoding: int, data: bytes, expected: int) -> bytes:
    '''Decode a TeleDisk sector payload (method 0 raw, 1 repeated pair, or 2 RLE).'''
    match encoding:
        case 0:
            result = data
        case 1:
            if len(data) != 4:
                raise ValueError('Invalid TeleDisk repeated-pattern sector')
            result = data[2:4] * int.from_bytes(data[:2], 'little')
        case 2:
            output = bytearray()
            pos = 0
            while pos < len(data):
                if pos + 2 > len(data):
                    raise ValueError('Truncated TeleDisk RLE block')
                code = data[pos]
                count = data[pos + 1]
                width = count if not code else 2 * code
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


# Advanced compression is LZSS with a window of 4 KiB, whose symbols use an adaptive Huffman code. It is the same as
# the `-lh1-` method of LHA, apart from the initial contents of the window.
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
        '''Decode a symbol, and update the tree for it.'''
        node = self.children[_ROOT]
        while node < _NODES:
            node = self.children[node + next(bits)]
        self._count(node)
        return node - _NODES

    def encode_symbol(self: Self, symbol: int) -> tuple[int, int]:
        '''Return the code for a symbol as its value and its width in bits, and update the tree for it.'''
        node = self.parents[symbol + _NODES]
        code = width = 0
        while node != _ROOT:
            # Siblings start at even nodes.
            code |= (node & 1) << width
            width += 1
            node = self.parents[node]
        self._count(symbol + _NODES)
        return code, width

    def _count(self: Self, node: int) -> None:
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
                return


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


class _Expander:
    '''Decompressed records of an image with advanced compression, expanded as far as they are read.'''
    __slots__ = ('_data', '_lock', '_stream')

    def __init__(self: Self, compressed: bytes) -> None:
        self._data = bytearray()
        self._stream = islice(_decompress_td0(compressed), TD0_MAX_SIZE)
        self._lock = Lock()

    def size(self: Self) -> int:
        with self._lock:
            self._data.extend(self._stream)
            return len(self._data)

    def read(self: Self, offset: int, size: int) -> bytes:
        with self._lock:
            missing = offset + size - len(self._data)
            if missing > 0:
                self._data.extend(islice(self._stream, missing))
            return bytes(self._data[offset:offset + size])


@lru_cache(maxsize=2)
def _expander(compressed: bytes) -> _Expander:
    # Decompression is slow, and identifying and loading an image reads it several times.
    return _Expander(compressed)


class _ExpandedTD0(ROFileBase):
    '''View of an image with advanced compression as an image with normal compression.'''
    __slots__ = ('__weakref__', '_closed', '_expander', '_header', '_position')

    def __init__(self: Self, header: bytes, compressed: bytes) -> None:
        plain = b'TD' + header[2:10]
        self._header = plain + td0_crc(plain).to_bytes(2, 'little')
        self._expander = _expander(compressed)
        self._position = 0
        self._closed = False

    def tell(self: Self) -> int:
        return self._position

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        match whence:
            case 0:
                position = offset
            case 1:
                position = self._position + offset
            case 2:
                position = TD0_HEADER_SIZE + self._expander.size() + offset
            case _:
                raise ValueError(f'Invalid whence: {whence}')
        if position < 0:
            raise ValueError('Negative seek position')
        self._position = position
        return position

    def read(self: Self, size: int = -1) -> bytes:
        start = self._position
        if size < 0:
            size = max(TD0_HEADER_SIZE + self._expander.size() - start, 0)
        data = self._header[start:start + size]
        if len(data) < size:
            data += self._expander.read(max(start - TD0_HEADER_SIZE, 0), size - len(data))
        self._position = start + len(data)
        return data

    def close(self: Self) -> None:
        self._closed = True

    @property
    def closed(self: Self) -> bool:
        return self._closed

    @property
    def name(self: Self) -> str:
        return 'TeleDisk records'


def open_td0(source: ROBinary) -> ROBinary:
    '''Return a view of a TeleDisk image without advanced compression, which is `source` itself if it does not use it.

       The view reads as the same image with normal compression would, and
       has its own position. Data is decompressed as it is read. Raises
       ValueError for images of TeleDisk 1.x, which compresses differently,
       and for ones larger than any valid image.'''
    with stream_lock(source), preserve_stream_position(source):
        size = source.seek(0, 2)
        source.seek(0)
        header = source.read(TD0_HEADER_SIZE)
        if header[:2] not in (b'TD', b'td') or len(header) != TD0_HEADER_SIZE:
            return source
        if size > TD0_MAX_SIZE:
            raise ValueError('TeleDisk image exceeds the supported container size')
        if header[:2] == b'TD':
            return source
        if header[4] < 20:
            raise ValueError('TeleDisk 1.x advanced compression is unsupported')
        return _ExpandedTD0(header, source.read())


_MIN_MATCH: Final = 3
_MAX_CANDIDATES: Final = 32
_POSITION_ENCODING: Final = tuple(
    (code, width) for (width, code), _prefix in sorted(_POSITION_CODES.items(), key=lambda item: item[1])
)


def _find_match(data: bytes, position: int, candidates: Sequence[int]) -> tuple[int, int]:
    '''Return the length and distance of the longest match found in the most recent candidates.'''
    limit = min(_LOOKAHEAD, len(data) - position)
    length = distance = 0
    for start in islice(reversed(candidates), _MAX_CANDIDATES):
        if position - start > _WINDOW - _LOOKAHEAD:
            break
        if data[start + length] != data[position + length]:
            continue
        count = 0
        while count < limit and data[start + count] == data[position + count]:
            count += 1
        if count > length:
            length, distance = count, position - start
            if length == limit:
                break
    return length, distance


def compress_td0(data: bytes) -> bytes:
    '''Compress the data after the header of an image with the advanced compression of TeleDisk 2.x.'''
    tree = _HuffmanTree()
    output = bytearray()
    pending = bits = 0
    recent: dict[bytes, list[int]] = {}
    position = 0
    while position < len(data):
        length, distance = _find_match(data, position, recent.get(data[position:position + _MIN_MATCH], ()))
        if length < _MIN_MATCH:
            length = 1
            code, width = tree.encode_symbol(data[position])
        else:
            code, width = tree.encode_symbol(253 + length)
            prefix, prefix_width = _POSITION_ENCODING[(distance - 1) >> 6]
            code = (code << prefix_width | prefix) << 6 | (distance - 1) & 0x3f
            width += prefix_width + 6
        pending = pending << width | code
        bits += width
        whole, bits = divmod(bits, 8)
        output.extend((pending >> bits).to_bytes(whole))
        pending &= (1 << bits) - 1
        for index in range(position, min(position + length, len(data) - _MIN_MATCH + 1)):
            recent.setdefault(data[index:index + _MIN_MATCH], []).append(index)
        position += length
    if bits:
        output.append(pending << (8 - bits))
    return bytes(output)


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


def encode_td0_disk(disk: TD0Disk, *, advanced: bool = False) -> bytes:
    '''Serialize a disk without a comment using TeleDisk 2.1 records, with advanced compression if `advanced`.'''
    header = (b'td' if advanced else b'TD') + bytes((0, 0, 21, disk.rate, disk.drive, 0, 0, disk.sides))
    header += td0_crc(header).to_bytes(2, 'little')
    output = bytearray()
    for track in disk.tracks:
        if len(track.sectors) >= 0xff:
            raise ValueError('Too many sectors in a track for a TeleDisk image')
        record = bytes((len(track.sectors), track.cylinder, track.head | (0x80 if track.fm else 0)))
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
    return header + (compress_td0(bytes(output)) if advanced else bytes(output))


def read_td0_sectors(source: ROBinary) -> frozendict[tuple[int, int], frozendict[int, bytes]] | None:
    '''Decode tracks and sectors from a single-volume TeleDisk (TD0) image.

       Returns ``None`` for multi-volume images and those with the advanced compression of TeleDisk 1.x,
       or if the track/sector records are truncated or malformed.'''
    try:
        records = open_td0(source)
    except ValueError:
        return None
    with stream_lock(records):
        records.seek(0)
        raw_hdr = records.read(TD0_HEADER_SIZE)
        if len(raw_hdr) < TD0_HEADER_SIZE:
            return None
        sig, volume, _check_seq, _ver, _rate, _drive, stepping, _dos, sides, crc = _TD0_HEADER_STRUCT.unpack(raw_hdr)
        if sig != b'TD' or volume != 0 or not sides or td0_crc(raw_hdr[:0x0a]) != crc:
            return None
        if stepping & 0x80:
            comment_hdr = records.read(_TD0_COMMENT_STRUCT.size)
            if len(comment_hdr) < _TD0_COMMENT_STRUCT.size:
                return None
            comment_len = int.from_bytes(comment_hdr[0x02:0x04], 'little')
            if len(records.read(comment_len)) < comment_len:
                return None
        tracks: dict[tuple[int, int], dict[int, bytes]] = {}
        while True:
            count_raw = records.read(1)
            if not count_raw:
                return None
            count = count_raw[0]
            if count == 0xff:
                break
            trk_hdr = records.read(3)
            if len(trk_hdr) < 3:
                return None
            cyl, head, _trk_crc = trk_hdr
            side = head & 1
            track_secs = tracks.setdefault((cyl, side), {})
            for _ in range(count):
                sec_hdr = records.read(6)
                if len(sec_hdr) < 6:
                    return None
                _scyl, _shead, sec_id, size_code, flags, _scrc = sec_hdr
                if size_code > 6 or flags & 0x30:
                    continue
                len_raw = records.read(2)
                if len(len_raw) < 2:
                    return None
                block_len = int.from_bytes(len_raw, 'little')
                block = records.read(block_len)
                if not block or len(block) < block_len:
                    return None
                try:
                    track_secs[sec_id] = decode_td0_sector(block[0], block[1:], 0x80 << size_code)
                except ValueError:
                    return None
    return frozendict({key: frozendict(secs) for key, secs in tracks.items()})


def _td0_version(header: BaseHeader) -> str:
    return cast(TD0Header, header).version


def _td0_sides(header: BaseHeader) -> int:
    return cast(TD0Header, header).sides


def _td0_advanced(header: BaseHeader) -> bool:
    return cast(TD0Header, header).advanced_compression


class TD0Header(
    FixedHeader,
    name='TeleDisk floppy header',
    regex=re.compile(rb'(?:TD|td).{10}', re.DOTALL),
    fields=(HeaderFieldMeta(name='TD0 header', type=FieldType.FIXED_STRING, size=TD0_HEADER_SIZE),),
    data=(
        HeaderDataMeta(name='Version', parser=_td0_version),
        HeaderDataMeta(name='Sides', parser=_td0_sides),
        HeaderDataMeta(name='Advanced Compression', parser=_td0_advanced),
    ),
):
    '''12-byte Sydex TeleDisk (TD0) floppy image header.'''
    __slots__ = (
        '_version',
        '_volume',
        '_data_rate_code',
        '_drive_type',
        '_sides',
        '_advanced_compression',
        '_comment',
    )

    @property
    def version(self: Self) -> str:
        '''TeleDisk version string (for example ``'2.1'``).'''
        return self._version

    @property
    def volume(self: Self) -> int:
        '''Volume sequence number (0 for single-volume or first volume).'''
        return self._volume

    @property
    def data_rate_code(self: Self) -> int:
        '''Data rate code from the TD0 header.'''
        return self._data_rate_code

    @property
    def drive_type(self: Self) -> int:
        '''Source drive type code from the TD0 header.'''
        return self._drive_type

    @property
    def sides(self: Self) -> int:
        '''Number of disk sides (1 or 2).'''
        return self._sides

    @property
    def advanced_compression(self: Self) -> bool:
        '''Whether the image uses LZSS advanced compression (``td`` signature).'''
        return self._advanced_compression

    @property
    def comment(self: Self) -> str | None:
        '''Optional comment string for uncompressed TD0 images, or ``None``.'''
        return self._comment

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)
            total = file_size(file)
            raw = cast(bytes, self.fields['TD0 header'])
            sig, volume, _seq, ver, rate, drive, stepping, _dos, sides, crc = _TD0_HEADER_STRUCT.unpack(raw)
            if sig not in (b'TD', b'td') or not sides or td0_crc(raw[:0x0a]) != crc:
                raise BadHeader('Invalid TeleDisk header or CRC')
            advanced = bool(sig == b'td')
            if total <= TD0_HEADER_SIZE:
                raise BadHeader('Truncated TeleDisk image')
            comment: str | None = None
            if not advanced and stepping & 0x80:
                file.seek(TD0_HEADER_SIZE)
                chdr = file.read(_TD0_COMMENT_STRUCT.size)
                if len(chdr) < _TD0_COMMENT_STRUCT.size:
                    raise BadHeader('Truncated TeleDisk comment header')
                comment_len = int.from_bytes(chdr[0x02:0x04], 'little')
                if file.tell() + comment_len > total:
                    raise BadHeader('Truncated TeleDisk comment payload')
                comment = file.read(comment_len).rstrip(b'\0').replace(b'\0', b'\n').decode('cp437')
        major, minor = divmod(ver, 10)
        self._version = f'{major}.{minor}'
        self._volume = int(volume)
        self._data_rate_code = int(rate)
        self._drive_type = int(drive)
        self._sides = int(sides)
        self._advanced_compression = advanced
        self._comment = comment


def td0_info(source: ROBinary, size: int) -> InfoDict:
    '''Read the metadata of a TeleDisk image and check the record structure of images with normal compression.

       Raises ValueError if the header or the record structure is invalid.'''
    header = read_bounded(source, 12)
    if header[:2] not in (b'TD', b'td') or not header[9] or td0_crc(header[:10]) != le_int(header, 10):
        raise ValueError('Invalid TeleDisk header')
    major, minor = divmod(header[4], 10)
    advanced = header[:2] == b'td'
    metadata: InfoDict = {'version': f'{major}.{minor}', 'volume': header[2], 'data_rate_code': header[5],
                          'drive_type': header[6], 'sides': header[9], 'advanced_compression': advanced}
    if advanced:
        if size <= 12:
            raise ValueError('Empty TeleDisk compressed stream')
        return metadata
    if header[7] & 0x80:
        comment = read_bounded(source, 10)
        metadata['comment'] = read_bounded(source, le_int(comment, 2)).rstrip(b'\0').replace(b'\0', b'\n').decode('cp437')
    tracks = sectors = 0
    while (count := read_bounded(source, 1)[0]) != 0xff:
        read_bounded(source, 3)
        tracks += 1
        sectors += count
        for _ in range(count):
            sector = read_bounded(source, 6)
            if sector[3] <= 6 and not sector[4] & 0x30:
                length = le_int(read_bounded(source, 2), 0)
                if not length or read_bounded(source, 1)[0] > 2:
                    raise ValueError('Invalid TeleDisk sector encoding')
                skip_bounded(source, length - 1, size)
    return metadata | {'tracks': tracks, 'sectors': sectors}
