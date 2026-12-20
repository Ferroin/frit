# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Commodore platforms.'''

from typing import TYPE_CHECKING

lazy from .amiga import AmigaHunkExecutable, AmigaHunkHeader
lazy from .c64 import C64CRT, COMMODORE_64, C64CRTHeader, C64Raw, C64RawHeader
lazy from .c128 import C128CRT, COMMODORE_128, C128CRTHeader, C128Raw, C128RawHeader
lazy from .cbm2 import CBM2CRT, CBM2CRTHeader
lazy from .cbm8bit import (
    CBMCSW,
    CBMD1M,
    CBMD2M,
    CBMD4M,
    CBMD64,
    CBMD71,
    CBMD80,
    CBMD81,
    CBMD82,
    CBMG64,
    CBMG71,
    CBMNBZ,
    CBMNIB,
    CBMP64,
    CBMT64,
    CBMTAP,
    CBMX64,
    CBMG64Header,
    CBMG71Header,
    CBMNIBHeader,
    CBMP64Header,
    CBMProgram,
    CBMProgramHeader,
    CBMT64Header,
    CBMTAPHeader,
    CBMX64Header,
)
lazy from .plus4 import COMMODORE_PLUS4, Plus4CRT, Plus4CRTHeader, Plus4Raw, Plus4RawHeader
lazy from .vic20 import VIC20CRT, VIC20CRTHeader

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'AmigaHunkExecutable',
    'AmigaHunkHeader',
    'C128CRT',
    'C128CRTHeader',
    'C128Raw',
    'C128RawHeader',
    'C64CRT',
    'C64CRTHeader',
    'C64Raw',
    'C64RawHeader',
    'CBM2CRT',
    'CBM2CRTHeader',
    'CBMCSW',
    'CBMD1M',
    'CBMD2M',
    'CBMD4M',
    'CBMD64',
    'CBMD71',
    'CBMD80',
    'CBMD81',
    'CBMD82',
    'CBMG64',
    'CBMG64Header',
    'CBMG71',
    'CBMG71Header',
    'CBMNBZ',
    'CBMNIB',
    'CBMNIBHeader',
    'CBMP64',
    'CBMP64Header',
    'CBMProgram',
    'CBMProgramHeader',
    'CBMT64',
    'CBMT64Header',
    'CBMTAP',
    'CBMTAPHeader',
    'CBMX64',
    'CBMX64Header',
    'COMMODORE_128',
    'COMMODORE_64',
    'COMMODORE_PLUS4',
    'Plus4CRT',
    'Plus4CRTHeader',
    'Plus4Raw',
    'Plus4RawHeader',
    'VIC20CRT',
    'VIC20CRTHeader',
)
