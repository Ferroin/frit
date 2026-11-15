# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Microsoft ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'typing',
)

from typing import TYPE_CHECKING

from .msx import MSXCartridge, MSXCartridgeHeader, MSXCassette, MSXCassetteHeader, MSXDisk, MSXHardDisk

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'MSXCartridge',
    'MSXCartridgeHeader',
    'MSXCassette',
    'MSXCassetteHeader',
    'MSXDisk',
    'MSXHardDisk',
)
