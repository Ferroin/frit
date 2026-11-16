# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM database file formats.

   Importing this package registers the formats with frit.dat.registry.DATABASE_REGISTRY.
   Formats that require optional dependencies are only imported and registered when those dependencies are installed.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'importlib',
    'importlib.util',
    'typing',
)

from importlib import import_module
from importlib.util import find_spec
from typing import TYPE_CHECKING

from . import clrmamepro, logiqx, ra_json

if TYPE_CHECKING:
    from typing import Final

LIBRETRO_RDB_AVAILABLE: Final = find_spec('msgpack') is not None
'''Whether the libretro RDB format is available, which requires the msgpack package from the `libretro` extra.'''

if LIBRETRO_RDB_AVAILABLE:
    # Imported to register the format, which cannot be imported without msgpack.
    import_module(f'{__name__}.libretro_rdb')

__all__: Final = (
    'LIBRETRO_RDB_AVAILABLE',
    'clrmamepro',
    'logiqx',
    'ra_json',
)
