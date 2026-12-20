# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Commodore CBM-II cartridges.'''

from typing import TYPE_CHECKING

from ._crt import CBM2_SIGNATURE, CHIP_HEADER_SIZE, HEADER_SIZE, CRTCartridge, header_data, header_fields, header_regex
from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader

if TYPE_CHECKING:
    from typing import Final

PLATFORM: Final = Platform.COMMODORE_CBM2

#: CBM-II CRT hardware types from the CRT chapter of the VICE file formats specification.
CBM2_HARDWARE_TYPES: Final = frozendict({
    0: 'Generic cartridge',
})


class CBM2CRTHeader(
    FixedHeader,
    name='CRT Header',
    regex=header_regex(CBM2_SIGNATURE),
    required=True,
    fields=header_fields(),
    data=header_data(CBM2_HARDWARE_TYPES),
):
    '''Class for the header of CBM-II CRT cartridge images.'''
    __slots__ = ()


class CBM2CRT(
    CRTCartridge,
    name='Commodore CBM-II Cartridge Image in CRT Format',
    id='commodore-cbm2-crt',
    file_extensions=frozenset({
        '.crt',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(CBM2CRTHeader,),
    file_size=FileSizeConstraint(
        minimum=HEADER_SIZE + CHIP_HEADER_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for Commodore CBM-II cartridge images in the VICE CRT format.

       Images start with a header holding the `CBM2 CARTRIDGE` signature and
       the hardware type, followed by CHIP packets holding the ROM for the
       4 KiB block at $1000 and the 8 KiB blocks at $2000, $4000, and $6000.'''
    __slots__ = ()


#: The formats provided by this module.
FORMATS: Final = (
    CBM2CRT,
)
