# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format registry for ROM database files.'''

from typing import TYPE_CHECKING

from frit.core.plugin import PLUGIN_MANAGER, PluginKind
from frit.core.types.format import FormatMatch, LiteAutodetectionRegistry

if TYPE_CHECKING:
    from typing import Any, Final, Self

    from frit.core.file.node import Archive

    from .base import FileDatabase

if TYPE_CHECKING:
    _RegistryBase = LiteAutodetectionRegistry[FileDatabase]
else:
    # FileDatabase cannot be imported at runtime, as it depends on this module.
    _RegistryBase = LiteAutodetectionRegistry

MINIMUM_MATCH: Final = FormatMatch.STRUCTURE_MATCH
'''The weakest format match for which a file is loaded as a ROM database when scanning.'''


class DatabaseRegistry(_RegistryBase):
    '''Autodetection registry for ROM database file formats.'''
    __slots__ = ()

    def best_format(self: Self, *args: Any, **kwargs: Any) -> type[FileDatabase] | None:
        '''Return the format a file is best loaded as, or None if no format matches it at least as well as MINIMUM_MATCH.

           The arguments are passed on to detect_format(). If more than one
           format matches equally well at the same priority, the one with
           the lexically first canonical ID is used, so that the choice
           does not depend on plugin load order.'''
        matches = self.detect_format(*args, **kwargs)

        return min((f for f, _ in matches), key=lambda f: f.META.id) if matches and matches[0][1] >= MINIMUM_MATCH else None

    def scan_archive(self: Self, archive: Archive, /, **kwargs: Any) -> tuple[tuple[str, type[FileDatabase]], ...]:
        '''Find the members of an archive that hold ROM databases.

           Every member that is not a directory is checked with
           best_format(), passing on `kwargs`, and the members that match a
           format are returned with that format, in the order they are
           listed in the archive.'''
        ret = []

        for member in archive.members:
            if member.endswith('/'):
                continue

            fmt = self.best_format(archive.path / member, **kwargs)

            if fmt is not None:
                ret.append((member, fmt))

        return tuple(ret)


DATABASE_REGISTRY: Final = DatabaseRegistry(plugin_kind=PluginKind.DAT)

PLUGIN_MANAGER.add_default_module('frit.dat.formats')

__all__: Final = (
    'DATABASE_REGISTRY',
    'MINIMUM_MATCH',
    'DatabaseRegistry',
)
