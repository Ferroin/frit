# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM database handling for frit.

This package handles parsing DAT files and other ROM databases, and matching ROMs against them. It is an optional
dependency of `frit.core`, `frit.frontend.cli`, and `frit.frontend.mcp`, which are installed with it through their `dat` extras.

Database file formats are registered with `frit.dat.registry.DATABASE_REGISTRY`. Individual databases are subclasses of
`frit.dat.base.ROMDatabase`, and `frit.dat.collection.DatabaseCollection` finds and matches against many databases at once.
'''

from typing import TYPE_CHECKING

# Imported to register the required frit DAT cache format. The other database formats are provided by plugins.
from . import formats

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'formats',
)
