# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Commodore VIC-20 cartridges.'''

from typing import TYPE_CHECKING

from ._crt import CHIP_HEADER_SIZE, HEADER_SIZE, VIC20_SIGNATURE, CRTCartridge, header_data, header_fields, header_regex
from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader

if TYPE_CHECKING:
    from typing import Final

PLATFORM: Final = Platform.COMMODORE_VIC20

#: VIC-20 CRT hardware types from the CRT chapter of the VICE file formats specification.
VIC20_HARDWARE_TYPES: Final = frozendict({
    0: 'Generic cartridge',
    1: 'Mega-Cart',
    2: 'Behr Bonz',
    3: 'Vic Flash Plugin',
    4: 'UltiMem',
    5: 'Final Expansion',
    6: 'Rabbit tape turbo',
    7: 'Super Expander',
    8: 'Mikro Assembler',
    9: 'Write Now',
})


class VIC20CRTHeader(
    FixedHeader,
    name='CRT Header',
    regex=header_regex(VIC20_SIGNATURE),
    required=True,
    fields=header_fields(),
    data=header_data(VIC20_HARDWARE_TYPES),
):
    '''Class for the header of VIC-20 CRT cartridge images.'''
    __slots__ = ()


class VIC20CRT(
    CRTCartridge,
    name='Commodore VIC-20 Cartridge Image in CRT Format',
    id='commodore-vic20-crt',
    file_extensions=frozenset({
        '.crt',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(VIC20CRTHeader,),
    file_size=FileSizeConstraint(
        minimum=HEADER_SIZE + CHIP_HEADER_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for Commodore VIC-20 cartridge images in the VICE CRT format.

       Images start with a header holding the `VIC20 CARTRIDGE` signature and
       the hardware type, followed by CHIP packets. Generic cartridges place
       each block at its load address in the $0400, $2000, $4000, $6000, and
       $A000 expansion areas.'''
    __slots__ = ()


#: The formats provided by this module.
FORMATS: Final = (
    VIC20CRT,
)
