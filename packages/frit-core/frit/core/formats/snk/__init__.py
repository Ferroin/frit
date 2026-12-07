# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for SNK ROMs.'''

from typing import TYPE_CHECKING

lazy from .neocd import NeoGeoCDCCD, NeoGeoCDCHD, NeoGeoCDCUE, NeoGeoCDDisc, NeoGeoCDMDS, NeoGeoCDNRG, NeoGeoCDTOC
lazy from .neosd import NeoGeoAESNeoSD, NeoSDHeader
lazy from .ngp import NeoGeoPocket, NeoGeoPocketColor, NeoGeoPocketHeader

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'NeoGeoAESNeoSD',
    'NeoSDHeader',
    'NeoGeoPocket',
    'NeoGeoPocketColor',
    'NeoGeoPocketHeader',
    'NeoGeoCDDisc',
    'NeoGeoCDTOC',
    'NeoGeoCDCUE',
    'NeoGeoCDCCD',
    'NeoGeoCDMDS',
    'NeoGeoCDNRG',
    'NeoGeoCDCHD',
)
