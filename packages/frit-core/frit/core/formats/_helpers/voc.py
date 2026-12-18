# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Structural parsing shared by Creative Voice File formats.'''

import re
import struct

from typing import TYPE_CHECKING, cast

from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.exceptions import BadHeader
from ...rom.header.fields import FieldType, HeaderFieldMeta
lazy from ...util import file_size, stream_lock

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Final, Self

    from ...rom.header.core import BaseHeader
    from ...types.file import ROBinary

VOC_HEADER_SIZE: Final = 0x1a
_VOC_HEADER_STRUCT: Final = struct.Struct('<20sHHH')
_MINIMUM_BLOCK_SIZES: Final = frozendict({1: 2, 3: 3, 4: 2, 6: 2, 8: 4, 9: 12})


def _voc_version(header: BaseHeader) -> tuple[int, int]:
    return cast(VOCHeader, header).version


def _voc_data_offset(header: BaseHeader) -> int:
    return cast(VOCHeader, header).data_offset


class VOCHeader(
    FixedHeader,
    name='Creative Voice File header',
    regex=re.compile(rb'Creative Voice File\x1a.{6}', re.DOTALL),
    fields=(HeaderFieldMeta(name='VOC header', type=FieldType.FIXED_STRING, size=VOC_HEADER_SIZE),),
    data=(
        HeaderDataMeta(name='Version', parser=_voc_version),
        HeaderDataMeta(name='Data Offset', parser=_voc_data_offset),
    ),
):
    '''26-byte header of a Creative Voice File cassette recording.'''
    __slots__ = ('_version', '_data_offset')

    @property
    def version(self: Self) -> tuple[int, int]:
        '''Format version as (major, minor).'''
        return self._version

    @property
    def data_offset(self: Self) -> int:
        '''Byte offset where audio data blocks begin.'''
        return self._data_offset

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)
            total = file_size(file)
        raw = cast(bytes, self.fields['VOC header'])
        _magic, data_offset, version, check = _VOC_HEADER_STRUCT.unpack(raw)
        if check != ((~version + 0x1234) & 0xffff):
            raise BadHeader('Invalid Creative Voice File version checksum')
        if data_offset < VOC_HEADER_SIZE or data_offset > total:
            raise BadHeader('Creative Voice File data offset is out of range')
        self._version = (int(version >> 8), int(version & 0xff))
        self._data_offset = int(data_offset)



def voc_blocks(source: ROBinary, start: int, end: int) -> Iterator[tuple[int, int]]:
    '''Yield each block type and length with the stream positioned at its payload.'''
    source.seek(start)
    while source.tell() < end:
        kind = source.read(1)
        if not kind:
            raise ValueError('Truncated VOC block type')
        tag = kind[0]
        if not tag:
            return
        prefix = source.read(3)
        if len(prefix) != 3:
            raise ValueError('Truncated VOC block header')
        length = int.from_bytes(prefix, 'little')
        following = source.tell() + length
        if length < _MINIMUM_BLOCK_SIZES.get(tag, 0) or following > end:
            raise ValueError('Invalid VOC block size')
        yield tag, length
        source.seek(following)
