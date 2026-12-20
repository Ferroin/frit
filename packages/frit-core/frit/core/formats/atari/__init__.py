# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Atari ROMs.'''

from typing import TYPE_CHECKING

lazy from .a8bit import (
    ATARI_8BIT,
    Atari8BitATR,
    Atari8BitATRHeader,
    Atari8BitATX,
    Atari8BitATXHeader,
    Atari8BitBAS,
    Atari8BitCAR,
    Atari8BitCARHeader,
    Atari8BitCAS,
    Atari8BitCASHeader,
    Atari8BitDCM,
    Atari8BitDCMHeader,
    Atari8BitXEX,
    Atari8BitXEXHeader,
)
lazy from .a2600 import Atari2600
lazy from .a5200 import Atari5200
lazy from .a7800 import A78Header, Atari7800, Atari7800Headered, Atari7800Headerless
lazy from .jaguar import ATARI_JAGUAR, AtariJaguarDRI, AtariJaguarJ64, AtariJaguarServer, JaguarCartHeader, JaguarDRIHeader, JaguarServerHeader
lazy from .jaguarcd import (
    ATARI_JAGUAR_CD,
    AtariJaguarCDCCD,
    AtariJaguarCDCDI,
    AtariJaguarCDCHD,
    AtariJaguarCDCUE,
    AtariJaguarCDDisc,
    AtariJaguarCDMDS,
    AtariJaguarCDNRG,
    AtariJaguarCDTOC,
)
lazy from .lynx import ATARI_LYNX, AtariLynxHeadered, AtariLynxHeaderless, LNXHeader
lazy from .st import (
    ATARI_ST,
    ATARI_ST_CART,
    AtariSTCartHeader,
    AtariSTCartRaw,
    AtariSTCartSTC,
    AtariSTCartSTCDummyHeader,
    AtariSTCartSTCMagicHeader,
    AtariSTDIM,
    AtariSTDIMHeader,
    AtariSTDisk,
    AtariSTGEMDOS,
    AtariSTGEMDOSHeader,
    AtariSTMSA,
    AtariSTMSAHeader,
    AtariSTSTX,
    AtariSTSTXHeader,
    AtariSTTOS,
    AtariSTTOSHeader,
)

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'ATARI_8BIT',
    'ATARI_JAGUAR',
    'ATARI_JAGUAR_CD',
    'ATARI_LYNX',
    'ATARI_ST',
    'ATARI_ST_CART',
    'Atari2600',
    'Atari5200',
    'Atari7800',
    'Atari8BitATR',
    'Atari8BitATRHeader',
    'Atari8BitATX',
    'Atari8BitATXHeader',
    'Atari8BitBAS',
    'Atari8BitCAR',
    'Atari8BitCARHeader',
    'Atari8BitCAS',
    'Atari8BitCASHeader',
    'Atari8BitDCM',
    'Atari8BitDCMHeader',
    'Atari8BitXEX',
    'Atari8BitXEXHeader',
    'A78Header',
    'AtariJaguarCDCDI',
    'AtariJaguarCDCHD',
    'AtariJaguarCDCUE',
    'AtariJaguarCDTOC',
    'AtariJaguarCDCCD',
    'AtariJaguarCDMDS',
    'AtariJaguarCDNRG',
    'AtariJaguarCDDisc',
    'AtariJaguarDRI',
    'AtariJaguarJ64',
    'AtariJaguarServer',
    'AtariLynxHeadered',
    'AtariLynxHeaderless',
    'AtariSTCartHeader',
    'AtariSTCartRaw',
    'AtariSTCartSTC',
    'AtariSTCartSTCDummyHeader',
    'AtariSTCartSTCMagicHeader',
    'AtariSTDIM',
    'AtariSTDIMHeader',
    'AtariSTDisk',
    'AtariSTGEMDOS',
    'AtariSTGEMDOSHeader',
    'AtariSTMSA',
    'AtariSTMSAHeader',
    'AtariSTSTX',
    'AtariSTSTXHeader',
    'AtariSTTOS',
    'AtariSTTOSHeader',
    'JaguarCartHeader',
    'JaguarDRIHeader',
    'JaguarServerHeader',
    'LNXHeader',
    'Atari7800Headered',
    'Atari7800Headerless',
)
