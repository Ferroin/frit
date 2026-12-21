# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared Sydex TeleDisk (TD0) floppy disk image header and sector helpers.'''

import re
import struct

from typing import TYPE_CHECKING, cast

from ...header.core import FixedHeader
from ...header.data import HeaderDataMeta
from ...header.exceptions import BadHeader
from ...header.fields import FieldType, HeaderFieldMeta
from ....util import le_int, read_bounded, skip_bounded
lazy from ....util import file_size, stream_lock

if TYPE_CHECKING:
    from typing import Final, Self

    from ...header.core import BaseHeader
    from ....types.file import ROBinary
    from ....types.info import InfoDict

#: Size in bytes of the TeleDisk file header.
TD0_HEADER_SIZE: Final = 0x0c

#: Minimum valid TeleDisk file size (12-byte header plus at least 1 byte of track/compressed data).
TD0_MIN_SIZE: Final = 0x0d

_TD0_HEADER_STRUCT: Final = struct.Struct('<2sBBBBBBBBH')
_TD0_COMMENT_STRUCT: Final = struct.Struct('<HH6B')


def td0_crc(data: bytes) -> int:
    '''Compute the 16-bit TeleDisk CRC (polynomial 0xA097, initial value 0).'''
    crc = 0
    for value in data:
        crc ^= value << 8
        for _ in range(8):
            crc = ((crc << 1) ^ (0xa097 if crc & 0x8000 else 0)) & 0xffff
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


def read_td0_sectors(source: ROBinary) -> frozendict[tuple[int, int], frozendict[int, bytes]] | None:
    '''Decode tracks and sectors from an ordinary, single-volume TeleDisk (TD0) image.

       Returns ``None`` for advanced LZSS-compressed (``td``) or multi-volume images,
       or if the track/sector records are truncated or malformed.'''
    with stream_lock(source):
        total = file_size(source)
        if total < TD0_MIN_SIZE:
            return None
        source.seek(0)
        raw_hdr = source.read(TD0_HEADER_SIZE)
        if len(raw_hdr) < TD0_HEADER_SIZE:
            return None
        sig, volume, _check_seq, _ver, _rate, _drive, stepping, _dos, sides, crc = _TD0_HEADER_STRUCT.unpack(raw_hdr)
        if sig != b'TD' or volume != 0 or not sides or td0_crc(raw_hdr[:0x0a]) != crc:
            return None
        if stepping & 0x80:
            comment_hdr = source.read(_TD0_COMMENT_STRUCT.size)
            if len(comment_hdr) < _TD0_COMMENT_STRUCT.size:
                return None
            comment_len = int.from_bytes(comment_hdr[0x02:0x04], 'little')
            if source.tell() + comment_len > total:
                return None
            source.seek(comment_len, 1)
        tracks: dict[tuple[int, int], dict[int, bytes]] = {}
        while True:
            count_raw = source.read(1)
            if not count_raw:
                return None
            count = count_raw[0]
            if count == 0xff:
                break
            trk_hdr = source.read(3)
            if len(trk_hdr) < 3:
                return None
            cyl, head, _trk_crc = trk_hdr
            side = head & 1
            track_secs = tracks.setdefault((cyl, side), {})
            for _ in range(count):
                sec_hdr = source.read(6)
                if len(sec_hdr) < 6:
                    return None
                _scyl, _shead, sec_id, size_code, flags, _scrc = sec_hdr
                if size_code > 6 or flags & 0x30:
                    continue
                len_raw = source.read(2)
                if len(len_raw) < 2:
                    return None
                block_len = int.from_bytes(len_raw, 'little')
                if block_len < 1 or source.tell() + block_len > total:
                    return None
                block = source.read(block_len)
                if len(block) < block_len:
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
