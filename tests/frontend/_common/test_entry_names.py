# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the names of the entries of generated DATs, shared by the frontends.'''

from itertools import permutations
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

import pytest

from frit.core.dat.types import EntryItem
from frit.frontend._common.entry_names import NamedGame, name_entries

if TYPE_CHECKING:
    from collections.abc import Mapping


def _game(path: str, data: str, *, files: Mapping[str, str] | None = None, whole_set: bool = False) -> NamedGame:
    '''Return a game at a path, with a single file whose hash is `data`, unless `files` gives the hashes of several by name.'''
    pure = PurePosixPath(path)
    return NamedGame(
        name=pure.stem, file_name=pure.name, folders=pure.parts[:-1], path=path, whole_set=whole_set,
        items=tuple(EntryItem(name=name, size=1, hashes=frozendict(crc32=crc)) for name, crc in (files or {pure.name: data}).items()),
    )


def _names(*games: NamedGame) -> dict[str, tuple[str, ...]]:
    '''Return the names of the entry and of its files by the path of each game, which MUST NOT depend on the order of the games.'''
    results = [
        {entry.game.path: (entry.name, *(item.name for item in entry.items)) for entry in name_entries(order)} for order in permutations(games)
    ]
    assert all(result == results[0] for result in results)
    return results[0]


@pytest.mark.parametrize(('paths', 'expected'), (
    # Nothing clashes, although a file has the same name as a folder.
    (('a/x.nes', 'b/y.nes', 'x/z.nes'), {}),
    (('a/game.nes', 'b/game.nes'), {'a/game.nes': 'game - a', 'b/game.nes': 'game - b'}),
    # Case and the Unicode form are ignored.
    (('a/Game.nes', 'b/game.nes'), {'a/Game.nes': 'Game - a', 'b/game.nes': 'game - b'}),
    (('a/\xe9.nes', 'b/e\u0301.nes'), {'a/\xe9.nes': '\xe9 - a', 'b/e\u0301.nes': 'e\u0301 - b'}),
    # A file directly in the source has no folder to add.
    (('game.nes', 'a/game.nes'), {'a/game.nes': 'game - a'}),
    (('a/game.nes', 'a/game.sfc'), {'a/game.nes': 'game.nes', 'a/game.sfc': 'game.sfc'}),
    (('a/game.nes', 'a/game.sfc', 'b/game.nes', 'b/game.sfc'), {
        'a/game.nes': 'game.nes - a', 'a/game.sfc': 'game.sfc - a', 'b/game.nes': 'game.nes - b', 'b/game.sfc': 'game.sfc - b',
    }),
    (('x/a/game.nes', 'y/a/game.nes'), {'x/a/game.nes': 'game - x - a', 'y/a/game.nes': 'game - y - a'}),
    # Folders that only differ in case leave only a number.
    (('A/game.nes', 'a/game.nes'), {'A/game.nes': 'game - A', 'a/game.nes': 'game - a - 2'}),
    # A name that a renamed game would get is already used by a game that has it by itself.
    (('x/a/game.nes', 'x/b/game.nes', 'c/game - a.nes'), {'x/a/game.nes': 'game - x - a', 'x/b/game.nes': 'game - x - b'}),
))
def test_clashes(paths: tuple[str, ...], expected: Mapping[str, str]) -> None:
    '''Games with the same name and different data MUST be renamed step by step until all names differ.'''
    names = {path: name for path, (name, *_) in _names(*(_game(path, str(index)) for index, path in enumerate(paths))).items()}
    assert names == {path: expected.get(path, PurePosixPath(path).stem) for path in paths}


@pytest.mark.parametrize('paths', (
    ('a/game.nes', 'a/game.sfc', 'b/game.gb'),
    ('x/a/game.nes', 'y/a/game.nes', 'b/game.nes'),
    ('Game.nes', 'game.nes'),
    ('a/game.nes', 'b/game.nes', 'c/game - a.nes'),
    ('a/x.nes', 'a - a/x.nes', 'a/x - a.nes', 'b/x - a.nes'),
))
def test_unique(paths: tuple[str, ...]) -> None:
    '''The names MUST be unique without regard to case, however the clashes interact.'''
    names = [name.lower() for name, *_ in _names(*(_game(path, str(index)) for index, path in enumerate(paths))).values()]
    assert len(set(names)) == len(paths)


@pytest.mark.parametrize(('game', 'items'), (
    (_game('a/game.nes', '1'), ('game - a.nes',)),
    # Sheets refer to files by name, and sets need their names.
    (_game('a/game.cue', '', files={'game.cue': '1', 'game.bin': '2'}), ('game.cue', 'game.bin')),
    (_game('a/game.zip', '', files={'rom.bin': '1'}, whole_set=True), ('rom.bin',)),
))
def test_items(game: NamedGame, items: tuple[str, ...]) -> None:
    '''The only file of a renamed game MUST get the same addition as the game, and all other files MUST keep their names.'''
    assert _names(game, _game('b/game.nes', 'other'))[game.path] == ('game - a', *items)


def test_full_file_name_item() -> None:
    '''A file whose game is renamed to the full name of the file MUST keep its own name.'''
    assert _names(_game('game.nes', '1'), _game('game.sfc', '2')) == {
        'game.nes': ('game.nes', 'game.nes'), 'game.sfc': ('game.sfc', 'game.sfc'),
    }


def test_duplicates() -> None:
    '''Only the first of identical games with the same name MUST get an entry, whatever its files are named.'''
    games = (
        _game('b/game.nes', '1'), _game('a/game.bin', '1'), _game('c/GAME.nes', '1'), _game('a/other.nes', '1'),
        _game('d/set', '', files={'x': '1', 'y': '2'}), _game('e/set', '', files={'a': '2', 'b': '1'}),
    )
    for order in permutations(games):
        assert {
            entry.game.path: (entry.name, entry.renamed, [game.path for game in entry.duplicates]) for entry in name_entries(order)
        } == {
            'a/game.bin': ('game', False, ['b/game.nes', 'c/GAME.nes']), 'a/other.nes': ('other', False, []), 'd/set': ('set', False, ['e/set']),
        }


def test_duplicates_and_clash() -> None:
    '''Duplicates MUST be found among games that also have to be renamed.'''
    entries = {
        entry.game.path: entry for entry in name_entries((_game('a/game.nes', '1'), _game('b/game.nes', '2'), _game('c/game.nes', '1')))
    }
    assert {path: (entry.name, entry.renamed, [game.path for game in entry.duplicates]) for path, entry in entries.items()} == {
        'a/game.nes': ('game - a', True, ['c/game.nes']), 'b/game.nes': ('game - b', True, []),
    }


def test_nothing() -> None:
    '''Without games, there MUST be no entries.'''
    assert name_entries(()) == ()
