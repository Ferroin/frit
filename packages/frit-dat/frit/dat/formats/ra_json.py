# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''RetroAchievements snapshots.

   These are the snapshots of the RetroAchievements games for a console
   written by frit.dat.retroachievements.snapshot, which describes their
   layout. A snapshot is loaded from its `index.json` file.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'bisect',
    'dataclasses',
    'frit.core.file',
    'frit.core.types.frozen',
    'frit.dat.base',
    'frit.dat.match',
    'frit.dat.retroachievements.database',
    'frit.dat.retroachievements.snapshot',
    'frit.dat.types',
    'functools',
    'itertools',
    're',
    'typing',
)

import re

from bisect import bisect_right
from dataclasses import replace
from functools import cached_property
from itertools import accumulate
from typing import TYPE_CHECKING, overload

from frit.core.file import open_file
from frit.core.types.frozen import frozendict
from frit.dat.base import FileDatabase
from frit.dat.match import DatabaseMatch, ItemMatch, MatchKind, MatchSubject
from frit.dat.retroachievements.database import HASH, RetroAchievementsDatabase, game_entry
from frit.dat.retroachievements.snapshot import FORMAT, InvalidSnapshot, SnapshotEntry, SnapshotIndex, decode_chunk
from frit.dat.types import DatabaseEntry, DatabaseMetadata

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Final, Self

    from frit.core.types.file import ROBinary
    from frit.dat.retroachievements.api import Console, Game

_PROBE: Final = re.compile(rb'\A\s*\{\s*"format"\s*:\s*"' + re.escape(FORMAT.encode('ascii')) + rb'"')


class RetroAchievementsSnapshot(
    FileDatabase,
    RetroAchievementsDatabase,
    name='RetroAchievements snapshot',
    id='frit-ra-json',
    file_extensions=frozenset({'.json'}),
):
    '''A RetroAchievements snapshot, loaded from its index and matching ROMs as described for RetroAchievementsDatabase.

       Each entry of the database is one entry of the snapshot, so a game
       with several hashes has one entry for each of them, with that hash
       as its only file. Entries are in the order of the snapshot.

       Only the index is read when the snapshot is loaded. Chunk files are
       read from the directory of the index the first time an entry in them
       is needed, and are then kept. Matching a ROM by its RetroAchievements
       hash only reads the chunks whose range of hashes covers it.

       The metadata names the database after the console, and holds the
       `console_id` and the time the snapshot was `created` as extra
       metadata.'''
    __slots__ = (
        '__chunks',
        '__index',
        '__offsets',
    )

    @classmethod
    def _probe(cls: type[RetroAchievementsSnapshot], head: bytes) -> bool:
        return _PROBE.match(head) is not None

    def _load_metadata(self: Self, file: ROBinary) -> DatabaseMetadata:
        self.__index = SnapshotIndex.from_json(file.read())
        self.__offsets = (0, *accumulate(f.count for f in self.__index.files))
        self.__chunks: dict[int, tuple[SnapshotEntry, ...]] = {}

        return DatabaseMetadata(
            name=f'RetroAchievements - {self.__index.console.name}',
            homepage='RetroAchievements',
            url='https://retroachievements.org/',
            date=self.__index.created,
            extra=frozendict({'console_id': self.__index.console.id, 'created': self.__index.created}),
        )

    def __chunk(self: Self, number: int) -> tuple[SnapshotEntry, ...]:
        '''Return the entries of a chunk, reading the chunk file if it has not been read.'''
        if number not in self.__chunks:
            file = self.__index.files[number]

            with open_file(self.path.parent / file.name, skip_container_formats=self.skip_container_formats) as info:
                entries = decode_chunk(info.file.read(), self.__index.console.id)

            if len(entries) != file.count or any(not file.covers(entry.hash.md5) for entry in entries):
                raise InvalidSnapshot(f'Chunk {file.name} does not match the snapshot index')

            self.__chunks[number] = entries

        return self.__chunks[number]

    def __locate(self: Self, index: int) -> tuple[int, int]:
        '''Return the chunk holding the entry at an index, and the position of the entry in it.'''
        number = bisect_right(self.__offsets, index) - 1
        return number, index - self.__offsets[number]

    def __record(self: Self, index: int) -> SnapshotEntry:
        if not 0 <= index < len(self):
            raise IndexError(index)

        number, position = self.__locate(index)
        return self.__chunk(number)[position]

    def __len__(self: Self) -> int:
        return self.__offsets[-1]

    @overload
    def __getitem__(self: Self, index: int) -> DatabaseEntry: ...

    @overload
    def __getitem__(self: Self, index: slice) -> tuple[DatabaseEntry, ...]: ...

    def __getitem__(self: Self, index: int | slice) -> DatabaseEntry | tuple[DatabaseEntry, ...]:
        if isinstance(index, slice):
            return tuple(self[i] for i in range(*index.indices(len(self))))

        return game_entry(self.__record(index + len(self) if index < 0 else index).game)

    def __iter__(self: Self) -> Iterator[DatabaseEntry]:
        for number in range(len(self.__index.files)):
            yield from map(game_entry, (entry.game for entry in self.__chunk(number)))

    @cached_property
    def _entries(self: Self) -> tuple[DatabaseEntry, ...]:
        return tuple(self)

    def _load_entries(self: Self, file: ROBinary) -> tuple[DatabaseEntry, ...]:
        '''Return all entries, reading every chunk. The index file itself is not needed.'''
        return tuple(self)

    @property
    def console(self: Self) -> Console:
        return self.__index.console

    @property
    def snapshot_index(self: Self) -> SnapshotIndex:
        '''The index of the snapshot.'''
        return self.__index

    @property
    def _games(self: Self) -> tuple[Game, ...]:
        '''The games of the snapshot with all of their hashes, in the order their first entries appear. This reads every chunk.'''
        games: dict[int, Game] = {}

        for number in range(len(self.__index.files)):
            for entry in self.__chunk(number):
                existing = games.get(entry.game.id)
                games[entry.game.id] = entry.game if existing is None else replace(existing, hashes=existing.hashes + entry.game.hashes)

        return tuple(games.values())

    def _game_for(self: Self, index: int) -> Game:
        return self.__record(index).game

    def match_subject(self: Self, subject: MatchSubject, /, *, minimum: MatchKind = MatchKind.IDENTIFIER) -> tuple[DatabaseMatch, ...]:
        '''Match a ROM by its RetroAchievements hash, reading only the chunks that may hold it.

           NAME matches are only possible by reading every chunk, which is
           done only if `minimum` allows them.'''
        if minimum <= MatchKind.NAME:
            return super().match_subject(subject, minimum=minimum)

        if minimum > MatchKind.IDENTIFIER or not self._for_console(subject):
            return ()

        md5 = subject.identifier(HASH)

        if md5 is None:
            return ()

        md5 = md5.lower()
        ret = []

        for number in self.__index.files_for(md5):
            for position, record in enumerate(self.__chunk(number)):
                if record.hash.md5 != md5:
                    continue

                entry = game_entry(record.game)
                ret.append(self._with_details(DatabaseMatch(
                    database=self,
                    entry=entry,
                    index=self.__offsets[number] + position,
                    kind=MatchKind.IDENTIFIER,
                    items=(ItemMatch(item=entry.items[0], view=None, matched=frozenset({HASH})),),
                    identifiers=frozenset({HASH}),
                )))

        return tuple(ret)


__all__: Final = (
    'RetroAchievementsSnapshot',
)
