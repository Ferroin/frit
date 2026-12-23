# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fallback format classes for file formats shared by ROM formats for several platforms.'''

from typing import TYPE_CHECKING

lazy from .coff import GenericCOFF, GenericCOFFHeader
lazy from .csw import GenericCSW
lazy from .d88 import GenericD88
lazy from .disc import GenericCCD, GenericCHD, GenericCUE, GenericISO9660, GenericISZ, GenericMDS, GenericNRG, GenericTOC, GenericUDF
lazy from .dsk import GenericDSK, GenericExtendedDSK
lazy from .elf import GenericELF, GenericELFHeader
lazy from .mfm import GenericMFM
lazy from .psf import GenericPSF, GenericPSFHeader
lazy from .raw import UnknownRaw
lazy from .td0 import GenericTD0
lazy from .tzx import GenericTZX
lazy from .voc import GenericVOC
lazy from .wav import GenericWAV

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'GenericPSF',
    'GenericPSFHeader',
    'GenericCOFF',
    'GenericCOFFHeader',
    'GenericCSW',
    'GenericD88',
    'GenericDSK',
    'GenericExtendedDSK',
    'GenericELF',
    'GenericELFHeader',
    'GenericMFM',
    'GenericTD0',
    'GenericTZX',
    'GenericVOC',
    'GenericWAV',
    'GenericCHD',
    'GenericCUE',
    'GenericTOC',
    'GenericCCD',
    'GenericMDS',
    'GenericNRG',
    'GenericISO9660',
    'GenericISZ',
    'GenericUDF',
    'UnknownRaw',
)
