# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM database handling for frit.

This package handles parsing DAT files and other ROM databases, and matching ROMs against them. Downloading databases
and querying the RetroAchievements web API require `niquests`, which is installed by the `remote` extra of `frit-core`.

Database file formats are registered with `frit.core.dat.registry.DATABASE_REGISTRY`. Individual databases are subclasses of
`frit.core.dat.base.ROMDatabase`, and `frit.core.dat.collection.DatabaseCollection` finds and matches against many databases at once.
'''

from importlib.util import find_spec
from typing import TYPE_CHECKING

# Imported to register the required frit DAT cache format. The other database formats are provided by plugins.
from . import formats

if TYPE_CHECKING:
    from typing import Final

REMOTE_AVAILABLE: Final = find_spec('niquests') is not None
'''Whether network access to remote databases is available, which requires the niquests package from the `remote` extra.'''

__all__: Final = (
    'REMOTE_AVAILABLE',
    'formats',
)
