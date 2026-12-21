# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM support for the NeoSD cartridge image format shared by AES and MVS.'''

import re

from typing import TYPE_CHECKING
lazy import hashlib

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.convert import ROMConverter
from ...rom.flat import FlatROM
from ...rom.hash import FullHash, LibRetroCRC
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
lazy from .._plugin.neosd import catalog_layouts
lazy from ...rom.systems.neogeo import pack
lazy from ...util import file_size

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final, Self

    from ...rom.base import ROM
    from ...rom.header.core import BaseHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary

_HEADER_SIZE: Final = 0x1000
_REGION_FIELDS: Final = ('P ROM Size', 'S ROM Size', 'M ROM Size', 'V1 ROM Size', 'V2 ROM Size', 'C ROM Size')
_INTEGER_FIELDS: Final = _REGION_FIELDS + ('Year', 'Genre', 'Screenshot', 'NGH Number')


def _parse_rom_size(header: BaseHeader) -> int:
    '''Sum the six sequential payload regions.'''
    return sum(header.fields.get_value(int, name) for name in _REGION_FIELDS)


def _validate_rom_size(size: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Check that the regions account for the entire payload.'''
    actual = file_size(file) - _HEADER_SIZE

    if size == actual:
        return (True, '')

    return (False, f'Actual ROM size {actual}')


def _parse_title(header: BaseHeader) -> str:
    '''Decode the null-terminated Latin-1 title.'''
    return header.fields.get_value(bytes, 'Game Title').split(b'\0', 1)[0].decode('latin-1').rstrip(' ')


def _parse_manufacturer(header: BaseHeader) -> str:
    '''Decode the null-terminated Latin-1 manufacturer.'''
    return header.fields.get_value(bytes, 'Manufacturer').split(b'\0', 1)[0].decode('latin-1').rstrip(' ')


class NeoSDHeader(
    FixedHeader,
    name='NeoSD file header',
    regex=re.compile(rb'NEO\x01.{4092}', re.DOTALL),
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.FIXED_STRING, size=3),
        HeaderFieldMeta(name='Version', type=FieldType.INTEGER, size=1),
        *(HeaderFieldMeta(name=name, type=FieldType.INTEGER, size=4, little_endian=True) for name in _INTEGER_FIELDS),
        HeaderFieldMeta(name='Game Title', type=FieldType.FIXED_STRING, size=33),
        HeaderFieldMeta(name='Manufacturer', type=FieldType.FIXED_STRING, size=17),
        HeaderFieldMeta(name='Reserved', type=FieldType.FIXED_STRING, size=0x1000 - 0x5e),
    ),
    data=(
        HeaderDataMeta(name='Magic', validator=validate_via_header_regex, must_validate=True),
        HeaderDataMeta(name='Version', validator=validate_via_header_regex, must_validate=True),
        *(HeaderDataMeta(name=name, type=int) for name in _INTEGER_FIELDS),
        HeaderDataMeta(name='Game Title', parser=_parse_title),
        HeaderDataMeta(name='Manufacturer', parser=_parse_manufacturer),
        HeaderDataMeta(name='ROM Size', parser=_parse_rom_size, validator=_validate_rom_size, size_check=True),
    ),
):
    '''Version 1 NeoSD header, with little-endian sizes and metadata.

       Reserved bytes are retained without constraints. Both V regions
       contribute to the payload size; either may be empty.
    '''
    __slots__ = ()


class NeoSDRAHash(FullHash, name='Custom (MD5 of first 64 MiB after NeoSD header)'):
    '''Hash the payload after the header, capped at 64 MiB as in rcheevos.

       Input comes from an already validated NeoSD ROM.
    '''
    __slots__ = ('__position', '__state')

    def __init__(self: Self) -> None:
        self.__position = 0
        self.__state = hashlib.md5(usedforsecurity=False)

    def update(self: Self, data: bytes) -> None:
        start = max(0, _HEADER_SIZE - self.__position)
        end = max(0, _HEADER_SIZE + 64 * 1024 * 1024 - self.__position)
        self.__state.update(data[start:end])
        self.__position += len(data)

    @property
    def value(self: Self) -> str:
        return self.__state.hexdigest()


def _from_arcade(source: ROM, target: Path) -> None:
    '''Write the Neo Geo arcade ROM set `source` as a NeoSD image, using the layouts of the NeoSD plugin.'''
    pack(source, target, catalog_layouts())


class NeoGeoAESNeoSD(
    FlatROM,
    name='SNK Neo Geo AES Cartridge Dump in NeoSD Format',
    id='snk-neo-geo-aes-neosd',
    aliases=frozenset({'neo-geo-aes-neosd', 'neosd', 'snk-neo-geo-mvs-neosd', 'neo-geo-mvs-neosd'}),
    file_extensions=frozenset({'.neo'}),
    platform=Platform.SNK_NEO_GEO_AES,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=FileSizeConstraint(minimum=_HEADER_SIZE + 1),
    headers=(NeoSDHeader,),
    converter=ROMConverter({'arcade': _from_arcade}),
    ra_hash=NeoSDRAHash,
    lr_crc=LibRetroCRC,
):
    '''NeoSD image with a 4 KiB header and sequential P, S, M, V1, V2, and C regions.

       The format does not distinguish AES cartridges from MVS cartridges.
       Region contents are preserved without interpreting machine code or graphics.
    '''
    __slots__ = ()


#: The formats provided by this module.
FORMATS: Final = (
    NeoGeoAESNeoSD,
)
