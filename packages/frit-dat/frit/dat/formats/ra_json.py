# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''RetroAchievements snapshot files.

   These are the snapshots of the RetroAchievements games for a console
   written by frit.dat.retroachievements.snapshot, which describes their
   layout.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.types.frozen',
    'frit.dat.base',
    'frit.dat.retroachievements.database',
    'frit.dat.retroachievements.snapshot',
    'frit.dat.types',
    're',
    'typing',
)

import re

from typing import TYPE_CHECKING

from frit.core.types.frozen import frozendict
from frit.dat.base import FileDatabase
from frit.dat.retroachievements.database import RetroAchievementsDatabase, game_entry
from frit.dat.retroachievements.snapshot import FORMAT, Snapshot
from frit.dat.types import DatabaseMetadata

if TYPE_CHECKING:
    from typing import Final, Self

    from frit.core.types.file import ROBinary
    from frit.dat.retroachievements.api import Console, Game
    from frit.dat.types import DatabaseEntry

_PROBE: Final = re.compile(rb'\A\s*\{\s*"format"\s*:\s*"' + re.escape(FORMAT.encode('ascii')) + rb'"')


class RetroAchievementsSnapshot(
    FileDatabase,
    RetroAchievementsDatabase,
    name='RetroAchievements snapshot',
    id='frit-ra-json',
    file_extensions=frozenset({'.json'}),
):
    '''A RetroAchievements snapshot file, matching ROMs as described for frit.dat.retroachievements.database.RetroAchievementsDatabase.

       Snapshots are normally zstd-compressed, which is handled by
       frit.core.file.open_file(). The whole snapshot is read when it is
       loaded. The metadata names the database after the console, and holds
       the `console_id` and the time the snapshot was `created` as extra
       metadata.'''
    __slots__ = (
        '__snapshot',
    )

    @classmethod
    def _probe(cls: type[RetroAchievementsSnapshot], head: bytes) -> bool:
        return _PROBE.match(head) is not None

    def _load_metadata(self: Self, file: ROBinary) -> DatabaseMetadata:
        self.__snapshot = Snapshot.from_json(file.read())

        return DatabaseMetadata(
            name=f'RetroAchievements - {self.__snapshot.console.name}',
            homepage='RetroAchievements',
            url='https://retroachievements.org/',
            date=self.__snapshot.created,
            extra=frozendict({'console_id': self.__snapshot.console.id, 'created': self.__snapshot.created}),
        )

    def _load_entries(self: Self, file: ROBinary) -> tuple[DatabaseEntry, ...]:
        '''Return the entries for the games of the snapshot, which was already read when the file was loaded.'''
        return tuple(map(game_entry, self.__snapshot.games))

    @property
    def console(self: Self) -> Console:
        return self.__snapshot.console

    @property
    def _games(self: Self) -> tuple[Game, ...]:
        return self.__snapshot.games

    @property
    def snapshot(self: Self) -> Snapshot:
        '''The snapshot the database was loaded from.'''
        return self.__snapshot


__all__: Final = (
    'RetroAchievementsSnapshot',
)
