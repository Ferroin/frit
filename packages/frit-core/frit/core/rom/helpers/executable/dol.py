# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Parsing of the headers of GameCube and Wii executables in DOL format.

   A DOL header holds the file offsets, load addresses, and sizes of 7 text and 11 data segments, followed by the
   load address and size of the BSS section and the entry point, all as big-endian 32-bit integers, and 28 bytes of
   zero padding.'''

import re
import struct

from typing import TYPE_CHECKING, cast

from ...header.core import FixedHeader
from ...header.data import HeaderDataMeta
from ...header.exceptions import BadHeader
from ...header.fields import FieldType, HeaderFieldMeta
lazy from ....util import file_size, stream_lock

if TYPE_CHECKING:
    from typing import Final, Self

    from ...header.core import BaseHeader
    from ....types.file import ROBinary

#: The size of the part of a DOL header holding the file offsets and sizes of its segments.
_DOL_HEADER_SIZE: Final = 0xd8
#: The number of text and data segments of a DOL executable.
_DOL_SEGMENTS: Final = 18
#: The size of a complete DOL header.
_DOL_FULL_HEADER_SIZE: Final = 0x100
_DOL_HEADER_STRUCT: Final = struct.Struct('>57I28s')
_DOL_RAM_RANGES: Final = ((0x8000_0000, 0x8180_0000), (0x9000_0000, 0x9400_0000))


def _in_dol_ram(addr: int, size: int) -> bool:
    end = addr + size
    return any(start <= addr and end <= limit for start, limit in _DOL_RAM_RANGES)


def _dol_entry_point(header: BaseHeader) -> int:
    return cast(GameCubeDOLHeader, header).entry_point


def _dol_bss_address(header: BaseHeader) -> int:
    return cast(GameCubeDOLHeader, header).bss_address


def _dol_bss_size(header: BaseHeader) -> int:
    return cast(GameCubeDOLHeader, header).bss_size


def _dol_section_count(header: BaseHeader) -> int:
    return cast(GameCubeDOLHeader, header).section_count


class GameCubeDOLHeader(
    FixedHeader,
    name='GameCube / Wii DOL header',
    regex=re.compile(rb'.{228}\x00{28}', re.DOTALL),
    fields=(HeaderFieldMeta(name='DOL header', type=FieldType.FIXED_STRING, size=_DOL_FULL_HEADER_SIZE),),
    data=(
        HeaderDataMeta(name='Entry Point', parser=_dol_entry_point),
        HeaderDataMeta(name='BSS Address', parser=_dol_bss_address),
        HeaderDataMeta(name='BSS Size', parser=_dol_bss_size),
        HeaderDataMeta(name='Section Count', parser=_dol_section_count),
    ),
):
    '''256-byte big-endian header of a GameCube / Wii DOL executable.'''
    __slots__ = ('_entry_point', '_bss_address', '_bss_size', '_section_count')

    @property
    def entry_point(self: Self) -> int:
        '''Executable entry point address.'''
        return self._entry_point

    @property
    def bss_address(self: Self) -> int:
        '''BSS section load address.'''
        return self._bss_address

    @property
    def bss_size(self: Self) -> int:
        '''BSS section size in bytes.'''
        return self._bss_size

    @property
    def section_count(self: Self) -> int:
        '''Number of non-empty text and data sections.'''
        return self._section_count

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)
            total = file_size(file)

        raw = cast(bytes, self.fields['DOL header'])
        *words, padding = _DOL_HEADER_STRUCT.unpack(raw)
        if padding != bytes(28):
            raise BadHeader('DOL header padding is non-zero')

        offsets = words[:_DOL_SEGMENTS]
        addrs = words[_DOL_SEGMENTS:2 * _DOL_SEGMENTS]
        sizes = words[2 * _DOL_SEGMENTS:3 * _DOL_SEGMENTS]
        bss_addr, bss_size, entry = words[54], words[55], words[56]

        if entry % 4:
            raise BadHeader('DOL entry point is not word-aligned')
        if bss_size and not _in_dol_ram(bss_addr, bss_size):
            raise BadHeader('DOL BSS section lies outside GameCube/Wii RAM')

        section_count = 0
        entry_in_text = False
        for index in range(_DOL_SEGMENTS):
            off, addr, size = offsets[index], addrs[index], sizes[index]
            if size == 0:
                if off != 0 or addr != 0:
                    raise BadHeader('Empty DOL section has non-zero offset or address')
                continue
            if off < _DOL_FULL_HEADER_SIZE or off % 4 or off + size > total:
                raise BadHeader('DOL section offset or size is invalid')
            if not _in_dol_ram(addr, size):
                raise BadHeader('DOL section load address lies outside GameCube/Wii RAM')
            section_count += 1
            if index < 7 and addr <= entry < addr + size:
                entry_in_text = True

        if not entry_in_text:
            raise BadHeader('DOL entry point does not fall within a text section')

        self._entry_point = int(entry)
        self._bss_address = int(bss_addr)
        self._bss_size = int(bss_size)
        self._section_count = section_count


def parse_dol_header(data: bytes) -> tuple[tuple[int, int], ...]:
    '''Parse the file offsets and sizes of the 7 text and 11 data segments from the start of a DOL header.'''
    offsets = struct.unpack_from(f'>{_DOL_SEGMENTS}L', data)
    sizes = struct.unpack_from(f'>{_DOL_SEGMENTS}L', data, 0x90)
    return tuple(zip(offsets, sizes, strict=True))
