# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM formats for Palm OS.'''

from typing import TYPE_CHECKING

lazy from .palmos import PDB, PRC, PDBHeader, PRCHeader

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'PDBHeader',
    'PRCHeader',
    'PDB',
    'PRC',
)
