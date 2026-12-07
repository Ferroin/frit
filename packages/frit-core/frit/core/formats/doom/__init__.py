# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM formats for DOOM engine games and mods.'''

from typing import TYPE_CHECKING

lazy from .doom import BEX, PK3, WAD, DeHackEd, DoomPatchHeader, PK3Header, WADHeader

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'WADHeader',
    'PK3Header',
    'DoomPatchHeader',
    'BEX',
    'DeHackEd',
    'PK3',
    'WAD',
)
