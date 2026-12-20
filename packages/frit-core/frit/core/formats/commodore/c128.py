# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Commodore 128 cartridges.'''

from typing import TYPE_CHECKING

from ._crt import C128_SIGNATURE, CHIP_HEADER_SIZE, HEADER_SIZE, CRTCartridge, header_data, header_fields, header_regex
from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader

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


#: The formats provided by this module.
FORMATS: Final = (
    C128CRT,
)
