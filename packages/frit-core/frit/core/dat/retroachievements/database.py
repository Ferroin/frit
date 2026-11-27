# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM databases identifying games for RetroAchievements.'''

from abc import abstractmethod
from functools import cached_property
from typing import TYPE_CHECKING
lazy from dataclasses import replace
lazy from threading import Lock

from frit.core.dat.base import ROMDatabase
from frit.core.dat.match import DatabaseMatch, ItemMatch, MatchKind, MatchSubject
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.dat.types import DatabaseEntry, DatabaseMetadata, EntryItem, SupportStatus
lazy from frit.core.formats._playlist import retroachievements_target

lazy from .api import Console, Game, GameHash, RetroAchievementsClient
lazy from .consoles import MATCHABLE_CONSOLE_IDS, console_ids

if TYPE_CHECKING:
    from collections.abc import Iterable
    from typing import Final, Self

    from frit.core.rom.base import ROM
    from frit.core.types.info import InfoProp

HASH: Final = 'retroachievements_hash'
'''The name of the identifier of a ROM that RetroAchievements identifies games by.'''


def game_support(game: Game, game_hash: GameHash | None = None) -> SupportStatus:
    '''Determine the support for a game, or for a hash linked to it.

       Games with achievements are SUPPORTED, and those without are
       NO_CONTENT. Hashes that require a patch are UNSUPPORTED for games with
       achievements, since the ROM cannot be used without patching it.'''
    if not game.achievements:
        return SupportStatus.NO_CONTENT

    if game_hash is not None and game_hash.patch_url is not None:
        return SupportStatus.UNSUPPORTED

    return SupportStatus.SUPPORTED


def game_entry(game: Game) -> DatabaseEntry:
    '''Convert a game to a DatabaseEntry.

       Each hash of the game is a file recorded with the hash as its
       `retroachievements_hash` identifier, named after the file name given
       for the hash, if known. The game ID is the `game_id` identifier of the
       entry.'''
    items = tuple(
        EntryItem(
            name=game_hash.name or game_hash.md5,
            hashes=frozendict({HASH: game_hash.md5}),
            support=game_support(game, game_hash),
            extra=frozendict({'labels': game_hash.labels, 'patch_url': game_hash.patch_url}),
        )
        for game_hash in game.hashes
    )

    return DatabaseEntry(
        name=game.title,
        items=items,
        identifiers=frozendict({'game_id': str(game.id)}),
        support=game_support(game),
        extra=frozendict({
            'console_id': game.console_id,
            'achievements': game.achievements,
            'leaderboards': game.leaderboards,
            'points': game.points,
            'modified': game.modified,
        }),
    )


class RetroAchievementsDatabase(ROMDatabase):
    '''Base class for databases of the RetroAchievements games for a console.

       ROMs are matched if their format maps to the console, as given by
       frit.core.dat.retroachievements.consoles.console_ids(), and are matched by
       their RetroAchievements hash, so all matches are IDENTIFIER matches.
       The support of a match is that of the matched hash, as described for
       game_support(), and its `details` hold the `game_id`, `achievements`,
       `leaderboards`, and `points` of the game, along with the `hash_name`,
       `labels`, and `patch_url` of the matched hash and whether a patch is
       required in `patch_required`.

       Subclasses must implement `console` and `_games`, and may override
       _hash_details() to provide details of hashes that the games do not
       include. Subclasses whose entries do not correspond one to one with
       `_games` must override _game_for().'''
    __slots__ = ()

    @property
    @abstractmethod
    def console(self: Self) -> Console:
        '''The console the games are for.'''

    @property
    @abstractmethod
    def _games(self: Self) -> tuple[Game, ...]:
        '''The games for the console, in the order of the entries.'''

    @property
    def games(self: Self) -> tuple[Game, ...]:
        '''The games for the console, in the order of the entries.'''
        return self._games

    @property
    def metadata(self: Self) -> DatabaseMetadata:
        return DatabaseMetadata(
            name=f'RetroAchievements - {self.console.name}',
            homepage='RetroAchievements',
            url='https://retroachievements.org/',
            extra=frozendict({'console_id': self.console.id}),
        )

    @cached_property
    def _entries(self: Self) -> tuple[DatabaseEntry, ...]:
        return tuple(map(game_entry, self._games))

    @property
    def _fallback_name(self: Self) -> str:
        return f'RetroAchievements - {self.console.name}'

    def _hash_details(self: Self, game: Game, md5: str) -> GameHash:
        '''Return the details of a hash of a game.

           The default implementation returns the hash as recorded for the game.'''
        return next(game_hash for game_hash in game.hashes if game_hash.md5 == md5)

    def _game_for(self: Self, index: int) -> Game:
        '''Return the game of the entry at an index.

           The default implementation returns the game at the same index in `_games`.'''
        return self._games[index]

    def _target_subject(self: Self, subject: MatchSubject) -> MatchSubject | None:
        '''Resolve a playlist target and retain the subject for ordinary ROMs.'''
        target = retroachievements_target(subject.rom)
        if target is None or not self._for_console(target):
            return None

        return subject if target is subject.rom else MatchSubject(target)

    def _for_console(self: Self, rom: ROM) -> bool:
        '''Return True if the platform of a ROM maps to the console of the database.'''
        return self.console.id in console_ids(rom.META.platform, format_id=rom.META.id)

    def match_subject(self: Self, subject: MatchSubject, /, *, minimum: MatchKind = MatchKind.IDENTIFIER) -> tuple[DatabaseMatch, ...]:
        target = self._target_subject(subject)
        if target is None:
            return ()

        return tuple(map(self._with_details, super().match_subject(target, minimum=minimum)))

    def match_hash(self: Self, md5: str, /) -> tuple[DatabaseMatch, ...]:
        '''Match a RetroAchievements hash for this console, in database order.'''
        items: dict[int, list[ItemMatch]] = {}

        for index, position in self._index.locations(HASH, md5.lower()):
            item = ItemMatch(item=self._entry(index).items[position], view=None, matched=frozenset({HASH}))
            items.setdefault(index, []).append(item)

        return tuple(self._with_details(DatabaseMatch(
            database=self,
            entry=self._entry(index),
            index=index,
            kind=MatchKind.IDENTIFIER,
            items=tuple(matched),
            identifiers=frozenset({HASH}),
        )) for index, matched in items.items())

    def _with_details(self: Self, match: DatabaseMatch) -> DatabaseMatch:
        '''Set the support and details of a match, as described for the class.'''
        game = self._game_for(match.index)
        md5 = next((item.item.hashes[HASH] for item in match.items if HASH in item.item.hashes), None)
        game_hash = None if md5 is None else self._hash_details(game, md5)
        details: dict[str, InfoProp] = {
            'game_id': game.id,
            'achievements': game.achievements,
            'leaderboards': game.leaderboards,
            'points': game.points,
        }

        if game_hash is not None:
            details |= {
                'hash_name': game_hash.name,
                'labels': game_hash.labels,
                'patch_url': game_hash.patch_url,
                'patch_required': game_hash.patch_url is not None,
            }

        return replace(match, support=game_support(game, game_hash), details=frozendict(details))


class RetroAchievementsLive(RetroAchievementsDatabase):
    '''The RetroAchievements games for a console, read from the web API.

       The games and their supported hashes are requested with `client` the
       first time they are needed. The details of the hashes of a game,
       including whether they require a patch, are requested the first time
       a ROM matches the game. Only games with achievements are included if
       `achievements_only` is True.'''
    __slots__ = (
        '__achievements_only',
        '__client',
        '__console',
        '__details',
        '__games',
        '__lock',
    )

    def __init__(self: Self, client: RetroAchievementsClient, console: Console, /, *, achievements_only: bool = False) -> None:
        self.__client = client
        self.__console = console
        self.__achievements_only = achievements_only
        self.__details: dict[int, frozendict[str, GameHash]] = {}
        self.__games: tuple[Game, ...] | None = None
        self.__lock = Lock()

    @classmethod
    def collection(
        cls: type[RetroAchievementsLive],
        client: RetroAchievementsClient,
        /, *,
        consoles: Iterable[Console] | None = None,
        achievements_only: bool = False,
    ) -> DatabaseCollection:
        '''Create a collection of live databases for the given consoles.

           By default, the collection covers every console requested from
           the API that a frit platform maps to.'''
        if consoles is None:
            consoles = (console for console in client.consoles() if console.id in MATCHABLE_CONSOLE_IDS)

        return DatabaseCollection(cls(client, console, achievements_only=achievements_only) for console in consoles)

    @property
    def console(self: Self) -> Console:
        return self.__console

    @property
    def _games(self: Self) -> tuple[Game, ...]:
        games = self.__games

        if games is not None:
            return games

        with self.__lock:
            if self.__games is None:
                self.__games = self.__client.games(self.__console.id, achievements_only=self.__achievements_only)

            return self.__games

    def _hash_details(self: Self, game: Game, md5: str) -> GameHash:
        '''Return the details of a hash of a game, requesting the details of the hashes of the game if they are not yet known.'''
        details = self.__details.get(game.id)

        if details is None:
            with self.__lock:
                details = self.__details.get(game.id)

                if details is None:
                    details = frozendict({game_hash.md5: game_hash for game_hash in self.__client.game_hashes(game.id)})
                    self.__details[game.id] = details

        return details.get(md5) or super()._hash_details(game, md5)


__all__: Final = (
    'HASH',
    'RetroAchievementsDatabase',
    'RetroAchievementsLive',
    'game_entry',
    'game_support',
)
