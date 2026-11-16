# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM database file formats.

   Importing this package registers the formats with frit.dat.registry.DATABASE_REGISTRY.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'typing',
)

from typing import TYPE_CHECKING

from . import clrmamepro, libretro_rdb

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'clrmamepro',
    'libretro_rdb',
)
