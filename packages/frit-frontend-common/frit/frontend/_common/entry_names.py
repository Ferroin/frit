# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Names for the entries of a DAT made from the files of a collection, shared by the frontends.

   name_entries() finds games that are identical, and gives other games with
   the same name different ones. The names only depend on the paths and the
   data of the games, not on the order in which they are given. Nothing in
   this module uses the filesystem.'''

from collections import defaultdict
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING
lazy from itertools import chain, count
lazy from pathlib import PurePath, PurePosixPath

lazy from .output_path import path_key

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from typing import Final, Self

    from frit.core.dat.types import EntryItem


@dataclass(frozen=True, slots=True, kw_only=True)
class NamedGame:
    '''A game to name.

       `name` is the name that it has by itself, and `file_name` the full
       name of its primary file, or of the folder or archive that holds a
       whole set. `folders` are the folders and archives that hold that
       file, from the outermost to the closest. `path` is the path of the
       file, which identifies the game and decides the order of games.
       `items` are its files, with the hashes that decide whether games are
       identical. `whole_set` is True for a whole set, whose files always
       keep their names.'''
    name: str
    file_name: str
    folders: tuple[str, ...]
    path: str
    items: tuple[EntryItem, ...]
    whole_set: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class NamedEntry:
    '''A game with its final name, and its files with theirs. `duplicates` are identical games, which get no entry of their own.'''
    game: NamedGame
    name: str
    items: tuple[EntryItem, ...]
    duplicates: tuple[NamedGame, ...] = ()

    @property
    def renamed(self: Self) -> bool:
        return self.name != self.game.name


def _key(name: str, /) -> str:
    return path_key(PurePosixPath(name))


def _contents(game: NamedGame, /) -> tuple[object, ...]:
    '''Return a value that is equal for games whose files have the same data, whatever their names are.'''
    return tuple(sorted((item.size or 0, tuple(sorted(item.hashes.items()))) for item in game.items))


class _Group:
    '''Games with the same name but different data, which are renamed together.

       At level 0, they have their own names. At level 1, those in the same
       folder have their full file names, and each further level adds one
       more folder. `numbered` is set when there are no more folders to add.'''
    __slots__ = ('__bases', '__deepest', 'games', 'level', 'numbered')

    def __init__(self: Self, games: Sequence[NamedGame]) -> None:
        folders = [game.folders for game in games]
        self.__bases = tuple(game.file_name if folders.count(game.folders) > 1 else game.name for game in games)
        self.__deepest = max(map(len, folders))
        self.games = games
        self.level = 0
        self.numbered = False

    def raise_level(self: Self) -> None:
        if self.level > self.__deepest:
            self.numbered = True
        else:
            self.level += 1

    def names(self: Self) -> tuple[tuple[str, str], ...]:
        '''Return the name of each game, and what was added to it after its own name or full file name.'''
        if not self.level:
            return tuple((game.name, '') for game in self.games)

        additions = tuple(''.join(f' - {folder}' for folder in game.folders[max(0, len(game.folders) - self.level + 1):]) for game in self.games)
        return tuple((base + addition, addition) for base, addition in zip(self.__bases, additions, strict=True))


def _rename_items(game: NamedGame, addition: str, /) -> tuple[EntryItem, ...]:
    '''Return the files of a game, adding the addition to its name to that of its only file, before the extension.

       A game with a single file gets no folder when it is copied, so the
       names of these files have to be different as well.'''
    if not addition or game.whole_set or len(game.items) != 1:
        return game.items

    item = game.items[0]
    stem = game.name if item.name.startswith(game.name) else PurePath(item.name).stem
    return (replace(item, name=f'{stem}{addition}{item.name[len(stem):]}'),)


def _resolve(groups: Sequence[_Group], /) -> None:
    '''Raise the levels of groups until the names of all games are unique, except for those of the numbered groups.'''
    while True:
        users: defaultdict[str, list[_Group]] = defaultdict(list)

        for group in groups:
            if not group.numbered:
                for name, _ in group.names():
                    users[_key(name)].append(group)

        clashing = {id(group): group for found in users.values() if len(found) > 1 for group in found}

        if not clashing:
            return

        # A game that has its name by itself keeps it if the names of renamed games can be changed instead.
        renamed = [group for group in clashing.values() if group.level]
        for group in renamed or clashing.values():
            group.raise_level()


def name_entries(games: Iterable[NamedGame], /) -> tuple[NamedEntry, ...]:
    '''Return the entries for games, ordered by the paths of the games, with names that are all different.

       Names are compared without regard to case and Unicode composition.
       Of games with the same name whose files have equal sizes and hashes,
       only the one whose path sorts first gets an entry. If any others
       remain, all of the games with that name are renamed. Those in the
       same folder get their full file name. If that is not enough, the
       names of the folders are added, starting with the closest one, and
       finally a number.'''
    named: defaultdict[str, list[NamedGame]] = defaultdict(list)

    for game in sorted(games, key=lambda game: game.path):
        named[_key(game.name)].append(game)

    groups: list[_Group] = []
    duplicates: dict[str, tuple[NamedGame, ...]] = {}

    for same_name in named.values():
        same_data: defaultdict[tuple[object, ...], list[NamedGame]] = defaultdict(list)

        for game in same_name:
            same_data[_contents(game)].append(game)

        duplicates.update((first.path, tuple(others)) for first, *others in same_data.values())
        groups.append(_Group(tuple(first for first, *_ in same_data.values())))

    _resolve(groups)
    names: dict[str, tuple[NamedGame, str, str]] = {}
    used: set[str] = set()
    numbered: list[tuple[NamedGame, str, str]] = []

    for group in groups:
        for game, (name, addition) in zip(group.games, group.names(), strict=True):
            if group.numbered:
                numbered.append((game, name, addition))
            else:
                names[game.path] = game, name, addition
                used.add(_key(name))

    for game, name, addition in sorted(numbered, key=lambda item: item[0].path):
        endings = chain(('',), (f' - {number}' for number in count(2)))
        ending = next(ending for ending in endings if _key(name + ending) not in used)
        names[game.path] = game, name + ending, addition + ending
        used.add(_key(name + ending))

    return tuple(
        NamedEntry(game=game, name=name, items=_rename_items(game, addition), duplicates=duplicates[path])
        for path, (game, name, addition) in sorted(names.items())
    )


__all__: Final = (
    'NamedEntry',
    'NamedGame',
    'name_entries',
)
