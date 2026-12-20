# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Commodore Plus/4 and C16 cartridges.'''

from typing import TYPE_CHECKING

from ._crt import CHIP_HEADER_SIZE, HEADER_SIZE, PLUS4_SIGNATURE, CRTCartridge, header_data, header_fields, header_regex
from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader

if TYPE_CHECKING:
    from typing import Final

PLATFORM: Final = Platform.COMMODORE_PLUS4

#: Plus/4 CRT hardware types from the CRT chapter of the VICE file formats specification.
PLUS4_HARDWARE_TYPES: Final = frozendict({
    0: 'Generic cartridge',
    1: 'C264 Magic Cart',
    2: 'Plus4 Multi Cart',
    3: '1MB Cartridge',
    4: 'Speedy freezer cartridge',
})


class Plus4CRTHeader(
    FixedHeader,
    name='CRT Header',
    regex=header_regex(PLUS4_SIGNATURE),
    required=True,
    fields=header_fields(),
    data=header_data(PLUS4_HARDWARE_TYPES),
):
    '''Class for the header of Plus/4 CRT cartridge images.'''
    __slots__ = ()


class Plus4CRT(
    CRTCartridge,
    name='Commodore Plus/4 / C16 Cartridge Image in CRT Format',
    id='commodore-plus4-crt',
    file_extensions=frozenset({
        '.crt',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(Plus4CRTHeader,),
    file_size=FileSizeConstraint(
        minimum=HEADER_SIZE + CHIP_HEADER_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for Commodore Plus/4 and C16 cartridge images in the VICE CRT format.

       Images start with a header holding the `PLUS4 CARTRIDGE` signature and
       the hardware type, followed by CHIP packets. Generic cartridges map bank
       0 to the C1 sockets and bank 1 to the C2 sockets, with the low ROM at
       $8000 and the high ROM at $C000.'''
    __slots__ = ()


#: The formats provided by this module.
FORMATS: Final = (
    Plus4CRT,
)
