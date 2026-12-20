# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Commodore 128 cartridges.'''

import re

from typing import TYPE_CHECKING

from ._crt import C128_SIGNATURE, CHIP_HEADER_SIZE, HEADER_SIZE, CRTCartridge, header_data, header_fields, header_regex
from .._platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import FieldType, HeaderFieldMeta

if TYPE_CHECKING:
    from typing import Final

PLATFORM: Final = Platform.COMMODORE_128

#: C128 CRT hardware types from the CRT chapter of the VICE file formats specification.
C128_HARDWARE_TYPES: Final = frozendict({
    0: 'Generic cartridge',
    1: 'Warpspeed128',
    2: 'Partner 128',
    3: 'Comal 80',
    4: 'Magic Desk 128',
    5: 'Gmod2-C128',
})


class C128CRTHeader(
    FixedHeader,
    name='CRT Header',
    regex=header_regex(C128_SIGNATURE),
    required=True,
    fields=header_fields(),
    data=header_data(C128_HARDWARE_TYPES),
):
    '''Class for the header of C128 CRT cartridge images.'''
    __slots__ = ()


class C128CRT(
    CRTCartridge,
    name='Commodore 128 Cartridge Image in CRT Format',
    id='commodore-c128-crt',
    file_extensions=frozenset({
        '.crt',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(C128CRTHeader,),
    file_size=FileSizeConstraint(
        minimum=HEADER_SIZE + CHIP_HEADER_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for Commodore 128 cartridge images in the VICE CRT format.

       Images start with a header holding the `C128 CARTRIDGE` signature and
       the hardware type, followed by CHIP packets holding the ROM of the
       external function ROM sockets or the banks of the cartridge.'''
    __slots__ = ()


#: Size of the smallest function ROM.
_ROM_UNIT: Final = 0x2000

_RAW_HEADER_REGEX: Final = re.compile(rb'.{7}CBM', re.DOTALL)


class C128RawHeader(
    FixedHeader,
    name='Function ROM Header',
    regex=_RAW_HEADER_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(name='Cold Start Entry', type=FieldType.FIXED_STRING, size=3),
        HeaderFieldMeta(name='Warm Start Entry', type=FieldType.FIXED_STRING, size=3),
        HeaderFieldMeta(name='Module ID', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Signature', type=FieldType.FIXED_STRING, size=3),
    ),
    data=(
        HeaderDataMeta(name='Module ID', type=int),
    ),
):
    '''Class for the module header at the start of a C128 function ROM.'''
    __slots__ = ()


class C128Raw(
    FlatROM,
    name='Commodore 128 Raw Function ROM Dump',
    id='commodore-c128-raw',
    file_extensions=frozenset({
        '.bin',
        '.rom',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(C128RawHeader,),
    file_size=FileSizeConstraint(
        minimum=_ROM_UNIT,
        maximum=4 * _ROM_UNIT,
        alignment=_ROM_UNIT,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for headerless dumps of Commodore 128 internal and external function ROMs.

       Dumps of 8 KiB to 32 KiB are mapped from $8000, with any data past
       16 KiB mapped from $C000. They must start with the cold and warm start
       entries, a module ID byte, and the `CBM` module signature.'''
    __slots__ = ()


COMMODORE_128: Final = CompoundROMFormat(
    name='Commodore 128 ROM',
    id='commodore-c128',
    aliases=frozenset(),
    platform=PLATFORM,
    formats=(
        C128CRT,
        C128Raw,
    ),
)

#: The formats provided by this module.
FORMATS: Final = (
    COMMODORE_128,
    C128CRT,
    C128Raw,
)
