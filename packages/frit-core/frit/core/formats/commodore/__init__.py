# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Commodore platforms.'''

from typing import TYPE_CHECKING

lazy from .amiga import AmigaHunkExecutable, AmigaHunkHeader
lazy from .c64 import C64CRT, COMMODORE_64, C64CRTHeader, C64Raw, C64RawHeader
lazy from .c128 import C128CRT, C128CRTHeader

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'AmigaHunkExecutable',
    'AmigaHunkHeader',
    'C128CRT',
    'C128CRTHeader',
    'C64CRT',
    'C64CRTHeader',
    'C64Raw',
    'C64RawHeader',
    'COMMODORE_64',
)
