# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the paths of the files written for selected games, shared by the frontends.'''

import ctypes
import errno
import os

from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, cast
lazy import struct

lazy from types import SimpleNamespace

import pytest

from frit.frontend._common.output_path import GameSubdir, PathLayout, TargetRules
from frit.frontend._common.path_template import PathToken
from frit.frontend._common.selection import GameKind, SelectedAuxiliary, SelectedFile, SelectedGame, SkipReason, SourceRef
from tests.disc_descriptors import DescriptorTrack
lazy from frit.core.util import set_aside_outputs
lazy from frit.frontend._common import output_path
lazy from frit.frontend._common.output_path import (
    UnsafePath,
    archive_paths,
    auxiliary_path,
    member_paths,
    name_characters,
    output_paths,
    path_key,
    portable_rules,
    probe_target,
    refused_name,
    template_folders,
)
lazy from frit.frontend._common.path_template import PathTemplate
lazy from tests.disc_descriptors import write_ccd, write_companion_cue, write_mds, write_toc
lazy from tests.dolphin_images import build_gamecube_image, build_minimal_wii_disc, write_nfs, write_split_wbfs
lazy from tests.frontend.rom_library import Library
lazy from tests.helpers import require_file_name
lazy from tests.isz_images import build_isz

if TYPE_CHECKING:
    from typing import Any, Final, Self

#: Rules of filesystems, as probe_target() finds them.
EXT4: Final = TargetRules()
EXFAT: Final = TargetRules(unsafe=frozenset('"*:<>?\\|'), wide_names=True)
WINDOWS: Final = TargetRules(unsafe=frozenset('"*:<>?\\|'), windows=True, wide_names=True, path_limit=259, wide_paths=True)

TRACK: Final = DescriptorTrack(number=1, mode='MODE1', data=b'\1' * 2352, lba=0)


def _file(name: str, **fields: Any) -> SelectedFile:
    return SelectedFile(name=name, size=1, sources=(SourceRef(path=Path('source'), format='raw'),), **fields)


def _game(*files: SelectedFile, group: str = 'DAT', name: str = 'Game', kind: GameKind = GameKind.ITEMS, **fields: Any) -> SelectedGame:
    return SelectedGame(group=group, name=name, kind=kind, files=files, **fields)


def _paths(game: SelectedGame, rules: TargetRules = EXT4, **layout: Any) -> list[str]:
    return list(map(str, output_paths(game, rules, PathLayout(**layout))))


@pytest.fixture
def library(tmp_path: Path) -> Library:
    return Library(tmp_path)


@pytest.mark.parametrize(('kind', 'files', 'expected'), (
    (GameKind.ITEMS, (_file('a.nes'),), ['a.nes']),
    (GameKind.ITEMS, (_file('a.bin'), _file('sub/b.bin')), ['Game/a.bin', 'Game/sub/b.bin']),
    # Items with the same name are a single file.
    (GameKind.ITEMS, (_file('a.nes'), _file('a.nes')), ['a.nes', 'a.nes']),
    (GameKind.ITEMS, (_file('disk', disk=True),), ['Game/disk.chd']),
    (GameKind.IMAGE, (_file('x.y.chd', ending='.chd'),), ['Game.chd']),
    (GameKind.IMAGE, (_file('x.wbfs', ending='.wbfs'), _file('x.wbf1', ending='.wbf1')), ['Game/Game.wbfs', 'Game/Game.wbf1']),
    (GameKind.IMAGE, (_file('s/x.cue', ending='.cue'), _file('t/1.bin', fixed=True)), ['Game/s/Game.cue', 'Game/t/1.bin']),
    (GameKind.ROM, (_file('a.nes'),), ['a.nes']),
    (GameKind.ROM, (_file('a.cue'), _file('a.bin', fixed=True)), ['Game/a.cue', 'Game/a.bin']),
    (GameKind.SET, (_file('p/1.p1', fixed=True),), ['Game/p/1.p1']),
))
def test_layout(kind: GameKind, files: tuple[SelectedFile, ...], expected: list[str]) -> None:
    '''Each kind of game MUST be laid out as documented, below the name of its DAT unless that is turned off.'''
    game = _game(*files, kind=kind)

    assert _paths(game) == [f'DAT/{path}' for path in expected]
    assert _paths(game, dat_name=False) == expected


#: A game with a value for every folder that an option adds.
FULL: Final = _game(_file('a.bin'), _file('b.bin'), group='N/M', description='D/E', dat_folder='x/y', source_folder='p/q')


@pytest.mark.parametrize(('layout', 'expected'), (
    ({}, 'N-M/Game'),
    ({'dat_name': False}, 'Game'),
    ({'dat_name': False, 'mirror': True}, 'p/q/Game'),
    ({'dat_name': False, 'dat_mirror': True}, 'x/y/Game'),
    ({'dat_name': False, 'dat_description': True}, 'D-E/Game'),
    ({'dat_name': False, 'letter_count': 1}, 'G/Game'),
    ({'dat_name': False, 'game_subdir': GameSubdir.NEVER}, '.'),
    ({'mirror': True, 'dat_description': True, 'letter_count': 2}, 'p/q/N-M/D-E/GA/Game'),
    ({'dat_mirror': True, 'dat_description': True, 'letter_count': 6}, 'x/y/N-M/D-E/GAMEAA/Game'),
))
def test_folders(layout: dict[str, Any], expected: str) -> None:
    '''Each option MUST add its folder, and all of them MUST be combined in the documented order.'''
    assert _paths(FULL, **layout) == [str(PurePosixPath(expected, name)) for name in ('a.bin', 'b.bin')]


def test_missing_folders() -> None:
    '''A game without a folder or description MUST be written as if the options for them were not given.'''
    game = _game(_file('a'))
    assert _paths(game, mirror=True, dat_description=True) == _paths(game, dat_mirror=True) == ['DAT/a']


@pytest.mark.parametrize(('kind', 'files', 'never', 'always'), (
    (GameKind.ITEMS, (_file('a.nes'),), ['a.nes'], ['Game/a.nes']),
    (GameKind.ITEMS, (_file('a.bin'), _file('sub/b.bin')), ['a.bin', 'sub/b.bin'], ['Game/a.bin', 'Game/sub/b.bin']),
    # Only the disk needs the folder.
    (GameKind.ITEMS, (_file('a.bin'), _file('disk', disk=True)), ['a.bin', 'Game/disk.chd'], ['Game/a.bin', 'Game/disk.chd']),
    (GameKind.IMAGE, (_file('x.chd', ending='.chd'),), ['Game.chd'], ['Game/Game.chd']),
    (GameKind.IMAGE, (_file('x.cue', ending='.cue'), _file('1.bin', fixed=True)), ['Game.cue', '1.bin'], ['Game/Game.cue', 'Game/1.bin']),
    (GameKind.ROM, (_file('a.cue'), _file('a.bin', fixed=True)), ['a.cue', 'a.bin'], ['Game/a.cue', 'Game/a.bin']),
    (GameKind.SET, (_file('p/1.p1', fixed=True),), ['Game/p/1.p1'], ['Game/p/1.p1']),
))
def test_game_subdir(kind: GameKind, files: tuple[SelectedFile, ...], never: list[str], always: list[str]) -> None:
    '''The folder of the game MUST be left out or added for every kind of game, except that disks and sets always have it.'''
    game = _game(*files, kind=kind)
    assert _paths(game, dat_name=False, game_subdir=GameSubdir.NEVER) == never
    assert _paths(game, dat_name=False, game_subdir=GameSubdir.ALWAYS) == always


def test_image_in_folder() -> None:
    '''Without a game folder, the files of an image MUST stay together in the folders that are part of the name of the game.'''
    game = _game(_file('x.cue', ending='.cue'), _file('1.bin', fixed=True), name='s/Game', kind=GameKind.IMAGE)
    assert _paths(game, game_subdir=GameSubdir.NEVER) == ['DAT/s/Game.cue', 'DAT/s/1.bin']
    assert _paths(game, dat_name=False, letter_count=1, game_subdir=GameSubdir.NEVER) == ['S/s/Game.cue', 'S/s/1.bin']


@pytest.mark.parametrize(('name', 'count', 'expected'), (
    ('zelda.nes', 1, 'Z'),
    ('Zelda.nes', 3, 'ZEL'),
    ('1942.nes', 1, '#'),
    ('1942.nes', 3, '###'),
    ('A 1.nes', 3, 'A##'),
    # The extension is not part of the name, which is filled up.
    ('Go.nes', 4, 'GOAA'),
    ('.nes', 2, '#N'),
    ('\u00c9a.nes', 2, '#A'),
    ('\u3042.nes', 1, '#'),
    ('\u3042.nes', 2, '#A'),
    # The upper case of these characters is one or more of the letters, but they are not letters from A to Z themselves.
    ('\u00df.nes', 1, '#'),
    ('\ufb01n.nes', 2, '#N'),
    ('\u0131.nes', 1, '#'),
    ('\u017f.nes', 1, '#'),
    # Folders in the name are used in place of the file.
    ('sub/b.nes', 1, 'S'),
))
def test_letters(name: str, count: int, expected: str) -> None:
    '''The letter folder MUST have the given number of characters, each of them a letter or `#`, for games without a folder.'''
    assert _paths(_game(_file(name)), dat_name=False, letter_count=count) == [f'{expected}/{name}']


def test_letters_of_folder() -> None:
    '''The letters MUST be those of the game folder if there is one, and otherwise those of each file.'''
    game = _game(_file('a.bin'), _file('b.bin'), _file('c', disk=True), name='Zed. 1')
    assert _paths(game, dat_name=False, letter_count=4) == ['ZED#/Zed. 1/a.bin', 'ZED#/Zed. 1/b.bin', 'ZED#/Zed. 1/c.chd']
    assert _paths(game, dat_name=False, letter_count=1, game_subdir=GameSubdir.NEVER) == ['A/a.bin', 'B/b.bin', 'Z/Zed. 1/c.chd']


@pytest.mark.parametrize(('kind', 'files', 'folder'), (
    (GameKind.ITEMS, (_file('t.bin', fixed=True), _file('d', disk=True), _file('a.cue')), 'A'),
    (GameKind.ITEMS, (_file('t.bin', fixed=True),), 'T'),
    (GameKind.IMAGE, (_file('a.cue', ending='.cue'), _file('t.bin', fixed=True)), 'G'),
    (GameKind.ROM, (_file('a.cue'), _file('t.bin', fixed=True)), 'G'),
))
def test_letters_of_sheet(kind: GameKind, files: tuple[SelectedFile, ...], folder: str) -> None:
    '''Files that find each other by name MUST get the same letter folder, even without a game folder.'''
    paths = _paths(_game(*files, kind=kind), dat_name=False, letter_count=1, game_subdir=GameSubdir.NEVER)
    assert {PurePosixPath(path).parent.as_posix() for path in paths} - {'G/Game'} == {folder}


def test_folder_names() -> None:
    '''The names of all folders MUST be made safe, and MUST be refused if they could leave the target.'''
    game = _game(_file('a'), group='N?', description='D?', source_folder='p?/q', dat_folder='x?')
    assert _paths(game, WINDOWS, mirror=True, dat_description=True) == ['p_/q/N_/D_/a']
    assert _paths(game, WINDOWS, dat_mirror=True) == ['x_/N_/a']
    # The letters can be the name of a device.
    assert _paths(_game(_file('Contra.nes')), WINDOWS, dat_name=False, letter_count=3) == ['CON_/Contra.nes']

    with pytest.raises(UnsafePath):
        _paths(_game(_file('a'), description='..'), dat_description=True)
    with pytest.raises(UnsafePath, match='too long'):
        _paths(_game(_file('a')), letter_count=256)


def test_slashes() -> None:
    '''A slash MUST separate folders in the names of games and items, but not in those of DATs and platforms.'''
    assert _paths(_game(_file('a/b'), _file('c'), group='Sega / Mega CD', name='x/y')) == ['Sega - Mega CD/x/y/a/b', 'Sega - Mega CD/x/y/c']
    files = (_file('i.wbfs', ending='.wbfs'), _file('i.wbf1', ending='.wbf1'))
    assert _paths(_game(*files, name='x/y', kind=GameKind.IMAGE)) == ['DAT/x/y/y.wbfs', 'DAT/x/y/y.wbf1']
    assert _paths(_game(files[0], name='x/y', kind=GameKind.IMAGE)) == ['DAT/x/y.wbfs']


@pytest.mark.parametrize('name', ('', '.', '..', '../a', 'a/../b', '/a', 'C:\\a', 'C:a', '\\a', 'a\\..\\b', 'a\0b'))
@pytest.mark.parametrize('rules', (EXT4, WINDOWS))
def test_escaping_names(name: str, rules: TargetRules) -> None:
    '''Names that could leave the target on any platform MUST be refused with the reason of the game, wherever they are used.'''
    for game, reason in (
        (_game(_file(name)), SkipReason.CLASH),
        (_game(_file(name, fixed=True)), SkipReason.FIXED_NAME),
        (_game(_file('a'), _file('b'), name=name), SkipReason.CLASH),
    ):
        with pytest.raises(UnsafePath) as caught:
            output_paths(game, rules)
        assert caught.value.reason is reason

    if not name.strip('.'):
        with pytest.raises(UnsafePath):
            output_paths(_game(_file('a'), group=name), rules)


@pytest.mark.parametrize(('rules', 'expected'), (
    (EXT4, ['DAT: 1. /G?/NUL.bin', 'DAT: 1. /G?/aux ']),
    (EXFAT, ['DAT_ 1. /G_/NUL.bin', 'DAT_ 1. /G_/aux ']),
    (WINDOWS, ['DAT_ 1/G_/NUL_.bin', 'DAT_ 1/G_/aux_']),
))
def test_unsafe_characters(rules: TargetRules, expected: list[str]) -> None:
    '''Only what the target cannot store MUST be replaced, in every part of the path.'''
    assert _paths(_game(_file('NUL.bin'), _file('aux '), group='DAT: 1. ', name='G?'), rules) == expected


def test_portable() -> None:
    '''The portable rules MUST give the same paths whatever the target can store.'''
    game = _game(_file('NUL.bin'), _file('ab:\x01c '), group='D*. ', name='G?')
    odd = TargetRules(unsafe=frozenset('\u00e9DG'), name_limit=3)

    assert {tuple(_paths(game, rules.portable())) for rules in (EXT4, EXFAT, WINDOWS, odd)} == {('D_/G_/NUL_.bin', 'D_/G_/ab__c')}


def test_nothing_left() -> None:
    '''A name of which nothing is left MUST be refused instead of removing a folder from the path.'''
    with pytest.raises(UnsafePath, match='Nothing is left'):
        output_paths(_game(_file('a/ . /b')), WINDOWS)


def test_fixed_names() -> None:
    '''A name that has to be kept MUST NOT be changed, while the names of the folders above and of the sheet can.'''
    game = _game(_file('a.bin', fixed=True), _file('b?.cue'), name='G?')
    assert _paths(game, WINDOWS) == ['DAT/G_/a.bin', 'DAT/G_/b_.cue']

    for name in ('a?.bin', 'a?/b.bin', 'aux.bin', 'b.'):
        with pytest.raises(UnsafePath, match='has to be kept') as caught:
            output_paths(_game(_file(name, fixed=True), _file('b.cue')), WINDOWS)
        assert caught.value.reason is SkipReason.FIXED_NAME

    with pytest.raises(UnsafePath, match='not be found') as caught:
        output_paths(_game(_file('a.bin', unmovable=True)), EXT4)
    assert caught.value.reason is SkipReason.FIXED_NAME


def test_lengths() -> None:
    '''Lengths MUST be limited in the unit of the target, for each name and for the whole path with its temporary file.'''
    assert _paths(_game(_file('\u00e9' * 255)), EXFAT)
    assert _paths(_game(_file('\u00e9' * 127)), EXT4)

    for name, rules in (('\u00e9' * 128, EXT4), ('\u00e9' * 256, EXFAT), ('\U0001f600' * 128, EXFAT), ('\u00e9' * 128, WINDOWS.portable())):
        with pytest.raises(UnsafePath, match='too long') as caught:
            output_paths(_game(_file(name)), rules)
        assert caught.value.reason is SkipReason.CLASH

    # `DAT/` is followed by the name of 60 characters, or by that of the temporary file, which has 38.
    assert _paths(_game(_file('a' * 60)), TargetRules(path_limit=64))
    assert _paths(_game(_file('a')), TargetRules(path_limit=42))
    for name, limit, fixed, reason in (('a' * 61, 64, False, SkipReason.CLASH), ('a', 41, True, SkipReason.FIXED_NAME)):
        with pytest.raises(UnsafePath, match='too long') as caught:
            output_paths(_game(_file(name, fixed=fixed)), TargetRules(path_limit=limit))
        assert caught.value.reason is reason

    # Nothing comes before either name for a file that is written directly to the target.
    game = _game(_file('a'))
    assert output_paths(game, TargetRules(path_limit=38), PathLayout(dat_name=False)) == (PurePosixPath('a'),)
    with pytest.raises(UnsafePath, match='too long'):
        output_paths(game, TargetRules(path_limit=37), PathLayout(dat_name=False))


def test_backup_length(tmp_path: Path) -> None:
    '''The shorter name of an old file that is set aside, which is only done for games with several files, MUST fit as well.'''
    old = tmp_path / ('a' * 255)
    old.write_bytes(b'old')
    with set_aside_outputs() as set_aside:
        assert set_aside(old)
        backup, = tmp_path.iterdir()
    length = len(backup.name)

    # `Game/` comes before the name.
    game = _game(_file('a'), _file('b'))
    assert output_paths(game, TargetRules(path_limit=length + 5, name_limit=length), PathLayout(dat_name=False))
    for rules in (TargetRules(path_limit=length + 4), TargetRules(name_limit=length - 1)):
        with pytest.raises(UnsafePath, match='too long') as caught:
            output_paths(game, rules, PathLayout(dat_name=False))
        assert caught.value.reason is SkipReason.CLASH

    # A single file is replaced directly.
    assert output_paths(_game(_file('a')), TargetRules(path_limit=length - 1, name_limit=length - 1), PathLayout(dat_name=False))


def test_path_key() -> None:
    '''Paths MUST have the same key if they differ only in case or in the form of their Unicode characters.'''
    assert path_key(PurePosixPath('Pok\u00e9mon/A')) == path_key(PurePosixPath('POKE\u0301MON/a'))
    assert path_key(PurePosixPath('stra\u00dfe')) == path_key(PurePosixPath('STRASSE'))
    assert path_key(PurePosixPath('a/b')) != path_key(PurePosixPath('a-b'))


def _detected(library: Library, rules: TargetRules = EXT4) -> list[str]:
    game, = library.detect().games
    return sorted(_paths(game, rules, dat_name=False))


def test_split_images(library: Library) -> None:
    '''The files of a split image MUST keep their endings, and MUST be renamed if the target cannot store their names.'''
    first, second = build_isz(build_gamecube_image(), split=True)
    library.write('G!.part01.isz', first)
    library.write('G!.part02.isz', second)

    assert _detected(library) == ['G!/G!.part01.isz', 'G!/G!.part02.isz']
    assert _detected(library, TargetRules(unsafe=frozenset('!'))) == ['G_/G_.part01.isz', 'G_/G_.part02.isz']


def test_split_wbfs(library: Library) -> None:
    '''The parts of a split WBFS image MUST share the name of the game.'''
    write_split_wbfs(library.roms, 'My Game')
    assert _detected(library) == ['My Game/My Game.wbf1', 'My Game/My Game.wbf2', 'My Game/My Game.wbfs']


def test_nfs(library: Library) -> None:
    '''The files of a Wii NFS image MUST keep their folders and names.'''
    write_nfs(library.roms / 'title', build_minimal_wii_disc())

    assert _detected(library) == ['hif_000000/code/htk.bin', 'hif_000000/content/hif_000000.nfs']
    with pytest.raises(UnsafePath) as caught:
        _detected(library, TargetRules(unsafe=frozenset('.')))
    assert caught.value.reason is SkipReason.FIXED_NAME


@pytest.mark.parametrize(('sheet', 'renamed', 'fixed'), (
    ('cue', ('_disc.cue', '_disc.sbi'), ('disc.bin', 'disc.cdt')),
    ('ccd', ('_disc.ccd', '_disc.img', '_disc.sub'), ()),
    ('mds', ('_disc.mds', '_disc.mdf'), ()),
    ('mds-named', ('_disc.mds',), ('data.mdf',)),
    ('toc', ('_disc.toc',), ('disc.bin',)),
))
def test_sheets(sheet: str, renamed: tuple[str, ...], fixed: tuple[str, ...], library: Library) -> None:
    '''Only the files whose names a sheet does not hold MUST be renamed, and a name that it holds MUST be kept or refused.'''
    match sheet:
        case 'cue':
            write_companion_cue(library.roms)
            for extension in ('cue', 'sbi'):
                (library.roms / f'disc.{extension}').rename(library.roms / f'!disc.{extension}')
        case 'ccd':
            write_ccd(library.roms, (TRACK,), name='!disc', sub=bytes(96))
        case 'mds':
            write_mds(library.roms, (TRACK,), name='!disc')
        case 'mds-named':
            write_mds(library.roms, (TRACK,), name='!disc', data_file='data.mdf')
        case 'toc':
            write_toc(library.roms, (TRACK,)).rename(library.roms / '!disc.toc')

    assert _detected(library, TargetRules(unsafe=frozenset('!'))) == sorted(f'_disc/{name}' for name in (*renamed, *fixed))

    if fixed:
        with pytest.raises(UnsafePath) as caught:
            _detected(library, TargetRules(unsafe=frozenset('.')))
        assert caught.value.reason is SkipReason.FIXED_NAME


@pytest.mark.parametrize(('reference', 'expected'), (
    ('sub/1.bin', ['disc/disc.cue', 'disc/sub/1.bin']),
    ('../1.bin', ['disc/1.bin', 'disc/sheet/disc.cue']),
    ('1?.bin', None),
    # Stands for the absolute path of the file.
    ('', None),
    ('../sheet/1.bin', None),
))
def test_sheet_references(reference: str, expected: list[str] | None, library: Library) -> None:
    '''Files in other folders MUST keep them, and names that cannot be kept or are absolute MUST be refused.'''
    folder = library.roms / 'sheet'
    folder.mkdir()
    require_file_name(folder, reference.rpartition('/')[2] or '1.bin')
    path = (folder / (reference or '1.bin')).resolve()
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(b'\1' * 2352)
    text = f'FILE "{reference or path}" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'
    (folder / 'disc.cue').write_text(text, encoding='utf-8')

    if expected is not None:
        assert _detected(library, WINDOWS) == expected
        return

    with pytest.raises(UnsafePath) as caught:
        _detected(library, WINDOWS)
    assert caught.value.reason is SkipReason.FIXED_NAME


def test_backing_file(library: Library) -> None:
    '''A disk image that gives its backing file by an absolute path MUST be refused, as its copy would use the original file.'''
    folder = library.roms.resolve()
    library.write('base.raw', bytes(1024))

    for name in ('base.raw', f'{folder.as_posix()}/../{folder.name}/base.raw'):
        # A QCOW image without any data of its own, followed by the name.
        header = struct.pack('>4sIQIIQBBHIQ', b'QFI\xfb', 1, 512, len(name.encode()), 0, 1024, 9, 6, 0, 0, 128)
        library.write('disk.qcow', header.ljust(512, b'\0') + name.encode())

        if name == 'base.raw':
            assert _detected(library) == ['disk/base.raw', 'disk/disk.qcow']
        else:
            with pytest.raises(UnsafePath, match='not be found') as caught:
                _detected(library)
            assert caught.value.reason is SkipReason.FIXED_NAME

    # The backing file belongs to the image, so it is not listed as a file that was not recognized.
    assert library.detect().skipped == {}


def test_probe_target(tmp_path: Path) -> None:
    '''The rules found by writing files MUST hold for the target, which MUST be left as it was.'''
    rules = probe_target(tmp_path, '\u00e9\u3042/\0')

    assert list(tmp_path.iterdir()) == []
    assert rules.windows or os.name != 'nt'
    assert rules.path_limit > 0
    for character in '"*:<>?\\|\x01\u00e9\u3042':
        assert output_path._can_store(tmp_path, f'a{character}a') is (character not in rules.unsafe)
    assert output_path._can_store(tmp_path, 'a' * min(rules.name_limit, 100))


@pytest.mark.skipif(os.name == 'nt', reason='The rules of Windows are not probed')
@pytest.mark.parametrize('rules', (EXT4, EXFAT, WINDOWS, TargetRules(name_limit=143, unsafe=frozenset('\u00e8'))))
def test_probe_finds_rules(rules: TargetRules, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Each limit of a target MUST be found.'''
    def can_store(_directory: Path, name: str, /) -> bool:
        fits = output_path._length(name, rules.wide_names) <= rules.name_limit
        return fits and rules.unsafe.isdisjoint(name) and not (rules.windows and name.endswith('.'))

    monkeypatch.setattr(output_path, '_can_store', can_store)
    found = probe_target(tmp_path, '\u00e8\u00e9')

    assert (found.unsafe, found.windows, found.name_limit, found.wide_names) == (rules.unsafe, rules.windows, rules.name_limit, rules.wide_names)


def test_can_store_changed_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A name that is stored in another form MUST only count as stored if it is the same after normalization.'''
    listing = Path.iterdir
    monkeypatch.setattr(Path, 'iterdir', lambda self: (path.rename(path.with_name('e\u0301')) for path in tuple(listing(self))))

    assert output_path._can_store(tmp_path, '\u00e9')
    assert not output_path._can_store(tmp_path, 'other')


@pytest.mark.parametrize('code', (errno.ENOSPC, errno.EROFS))
def test_probe_unwritable(code: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A target that cannot be written to MUST be an error, rather than one that stores no names.'''
    def fail(*_: object) -> None:
        raise OSError(code, 'Failed')

    monkeypatch.setattr(output_path, 'open', fail, raising=False)
    with pytest.raises(OSError, match='Failed'):
        probe_target(tmp_path)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(os.name == 'nt', reason='The limit of Windows does not depend on the target')
@pytest.mark.parametrize('limit', (-1, None))
def test_unknown_path_limit(limit: int | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A target without a known limit for paths MUST get that of the system calls.'''
    def pathconf(*_: object) -> int:
        if limit is None:
            raise OSError(errno.EINVAL, 'Invalid')
        return limit

    monkeypatch.setattr(os, 'pathconf', pathconf)
    assert portable_rules(tmp_path).path_limit == 4095 - len(os.fsencode(tmp_path)) - 1


@pytest.mark.parametrize(('result', 'limit'), ((0x5a00, 259), (0x5a01, 32_766)))
def test_windows_path_limit(result: int, limit: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Only the lowest byte of the result of RtlAreLongPathsEnabled() MUST be used, as the function leaves the others undefined.'''
    class Function:
        restype: Any = ctypes.c_int

        def __call__(self: Self) -> int:
            return cast('int', self.restype(result).value)

    with monkeypatch.context() as patch:
        patch.setattr(os, 'name', 'nt')
        patch.setattr(ctypes, 'WinDLL', lambda _name: SimpleNamespace(RtlAreLongPathsEnabled=Function()), raising=False)
        found = output_path._path_limit(tmp_path)

    assert found == (limit - len(str(tmp_path)) - 1, True)


def test_name_characters() -> None:
    '''Only characters outside of ASCII, which are not tested otherwise, MUST be listed.'''
    game = _game(_file('\u3042b'), group='\u00c9', name='\u00fc:')
    assert output_path.name_characters((game,)) == {'\u3042', '\u00c9', '\u00fc'}


def test_name_characters_of_folders() -> None:
    '''The characters of folders MUST be listed only if the layout uses the folders.'''
    game = _game(_file('a'), group='\u00c9', description='\u00c8', dat_folder='\u00e8', source_folder='\u00e9')
    for layout, expected in (
        (PathLayout(dat_name=False), ''),
        (PathLayout(mirror=True), '\u00c9\u00e9'),
        (PathLayout(dat_mirror=True, dat_description=True), '\u00c9\u00c8\u00e8'),
    ):
        assert output_path.name_characters((game,), layout) == set(expected)


DISK: Final = _file('disk', disk=True)


@pytest.mark.parametrize(('game', 'layout', 'archive', 'disk'), (
    (_game(_file('a')), {}, 'DAT/Game.zip', None),
    (_game(_file('a'), _file('b')), {'game_subdir': GameSubdir.NEVER}, 'DAT/Game.zip', None),
    (_game(_file('a')), {'game_subdir': GameSubdir.ALWAYS}, 'DAT/Game/Game.zip', None),
    (_game(_file('a'), DISK), {'game_subdir': GameSubdir.NEVER}, 'DAT/Game.zip', 'DAT/Game/disk.chd'),
    (_game(_file('a'), DISK), {}, 'DAT/Game.zip', 'DAT/Game/disk.chd'),
    (_game(_file('a'), DISK), {'game_subdir': GameSubdir.ALWAYS}, 'DAT/Game/Game.zip', 'DAT/Game/disk.chd'),
    (_game(_file('p/1', fixed=True), kind=GameKind.SET), {}, 'DAT/Game.zip', None),
    (_game(_file('a'), name='Sub/Game 1.0'), {'dat_name': False}, 'Sub/Game 1.0.zip', None),
    (_game(_file('a'), name='Sub/Game'), {'game_subdir': GameSubdir.ALWAYS}, 'DAT/Sub/Game/Game.zip', None),
    # The letters are those of the game, whatever its files are named.
    (_game(_file('x'), DISK), {'letter_count': 1}, 'DAT/G/Game.zip', 'DAT/G/Game/disk.chd'),
    (_game(_file('x'), name='Sub/Game'), {'letter_count': 2}, 'DAT/SU/Sub/Game.zip', None),
    (_game(_file('x'), DISK, source_folder='s'), {'mirror': True}, 's/DAT/Game.zip', 's/DAT/Game/disk.chd'),
))
def test_archive_paths(game: SelectedGame, layout: dict[str, Any], archive: str, disk: str | None) -> None:
    '''An archive MUST be named after the game, and MUST only get a folder with `always`, unlike the MAME disks beside it.'''
    path, disks = archive_paths(game, EXT4, '.zip', PathLayout(**layout))
    assert str(path) == archive
    assert [None if item is None else str(item) for item in disks] == [None, disk][:len(game.files)]


def test_archive_path_default_layout() -> None:
    '''The default layout MUST be used if none is given.'''
    assert archive_paths(_game(_file('a')), EXT4, '.7z') == (PurePosixPath('DAT/Game.7z'), (None,))


def test_member_paths() -> None:
    '''The names in an archive MUST be those that the files have in the folder of the game, without a backslash.'''
    image = _game(_file('s/x.cue', ending='.cue'), _file('t/1.bin', fixed=True), kind=GameKind.IMAGE)
    assert list(map(str, member_paths(image, EXT4))) == ['s/Game.cue', 't/1.bin']
    assert member_paths(_game(_file('ab:c\\d'), DISK), EXFAT) == (PurePosixPath('ab_c_d'), None)
    assert member_paths(_game(_file('ab:c\\d'), DISK), EXT4) == (PurePosixPath('ab:c_d'), None)


@pytest.mark.parametrize(('file', 'reason'), (
    (_file('../a'), SkipReason.CLASH),
    (_file('a:b', fixed=True), SkipReason.FIXED_NAME),
    (_file('a', unmovable=True), SkipReason.FIXED_NAME),
))
def test_bad_member_paths(file: SelectedFile, reason: SkipReason) -> None:
    '''Files MUST have the same limits in an archive as without one.'''
    with pytest.raises(UnsafePath) as caught:
        member_paths(_game(file), EXFAT)
    assert caught.value.reason is reason


@pytest.mark.parametrize('name', ('..', '../Game', '/Game', '', 'a/..'))
def test_bad_archive_paths(name: str) -> None:
    '''The extension MUST NOT hide that the name of a game is not valid.'''
    with pytest.raises(UnsafePath):
        archive_paths(_game(_file('a'), name=name), EXT4, '.zip')


@pytest.mark.parametrize('files', ((_file('a'),), (_file('a'), DISK)))
def test_archive_lengths(files: tuple[SelectedFile, ...]) -> None:
    '''The path of the archive, and what is written beside it, MUST fit, while names in it do not count towards its path.'''
    game = _game(_file('n' * 200), *files[1:], name='g' * 251)
    assert len(archive_paths(game, EXT4, '.zip')[0].name) == 255
    with pytest.raises(UnsafePath, match='too long'):
        archive_paths(_game(*files, name='g' * 252), EXT4, '.zip')

    # The backup of the disk, in the folder of the game, is the longest path if there is one.
    needed = len(f'DAT/.frit-{"0" * 32}/new.zip') if len(files) == 1 else len(f'DAT/g/.frit-backup-{"0" * 32}')
    short = _game(*files, name='g')
    archive_paths(short, TargetRules(path_limit=needed), '.zip')
    with pytest.raises(UnsafePath, match='too long'):
        archive_paths(short, TargetRules(path_limit=needed - 1), '.zip')


def _converted(name: str, ending: str = '.new') -> SelectedFile:
    return _file(name, convert='new', ending=ending, originals=(_file('a.old'),))


def test_converted_paths() -> None:
    '''A converted ROM MUST be named after the game if it is all there is, and otherwise by its own name.'''
    alone = _game(_converted('item.new'), kind=GameKind.IMAGE)
    assert _paths(alone) == ['DAT/Game.new']
    assert _paths(alone, game_subdir=GameSubdir.ALWAYS) == ['DAT/Game/Game.new']
    assert _paths(_game(_converted('item.new'), _file('b'))) == ['DAT/Game/item.new', 'DAT/Game/b']


@pytest.mark.parametrize('archive', (False, True))
def test_converted_path_limit(archive: bool) -> None:
    '''The path limit MUST leave space for the temporary directory that a ROM is converted in.'''
    def fits(file: SelectedFile, limit: int) -> bool:
        game, rules = _game(file, kind=GameKind.IMAGE, name='x' * 60), replace(WINDOWS, path_limit=limit)
        try:
            if archive:
                archive_paths(game, rules, '.zip')
            else:
                output_paths(game, rules)
        except UnsafePath:
            return False
        return True

    plain, converted = (
        next(limit for limit in range(300) if fits(file, limit)) for file in (_file('a.new', ending='.new'), _converted('a.new'))
    )
    # The directory has 14 characters, and in an archive, there is another one for the ROM.
    assert converted > plain


def _main(game: SelectedGame, extension: str | None = None) -> str:
    '''Return the values of the tokens for the main file of a game, separated by `|`.'''
    layout = PathLayout(template=PathTemplate.parse('{outputBasename}|{outputName}|{outputExt}'))
    ((folder,),) = template_folders(game, layout, extension)
    return folder


@pytest.mark.parametrize(('game', 'extension', 'expected'), (
    (_game(_file('sub/a.b.nes')), None, 'a.b.nes|a.b|nes'),
    (_game(_file('a')), None, 'a|a|-'),
    (_game(_file('t.bin', fixed=True), _file('g.cue'), _file('u.bin', fixed=True)), None, 'g.cue|g|cue'),
    (_game(_file('t.img'), _file('g.CCD')), None, 'g.CCD|g|CCD'),
    # The primary file of a ROM is always the first one.
    (_game(_file('x.iso', ending='.iso'), _file('x.cue'), kind=GameKind.IMAGE), None, 'Game.iso|Game|iso'),
    (_game(_file('d', disk=True)), None, 'd.chd|d|chd'),
    (_game(_file('x.new', ending='.new', convert='new'), kind=GameKind.IMAGE), None, 'Game.new|Game|new'),
    (_game(_file('a.nes'), name='in/G 1.0'), '.zip', 'G 1.0.zip|G 1.0|zip'),
))
def test_main_file(game: SelectedGame, extension: str | None, expected: str) -> None:
    '''The tokens for the output MUST have the same values for all files of a game, which are those of its main file.'''
    assert _main(game, extension) == expected


def test_template_folders() -> None:
    '''The folders of the template MUST come before all others, for loose files, archives, and MAME disks.'''
    layout = PathLayout(template=PathTemplate.parse('{datName}/{region}/{inputDirname}'), dat_name=True, letter_count=1)
    game = _game(
        _file('a'), _file('d', disk=True), group='A/B', source_folder='in/put',
        token_values=frozendict({PathToken.REGION: ('USA', 'EUR')}),
    )
    folders = template_folders(game, layout)
    assert folders == (('A-B', 'USA', 'in', 'put'), ('A-B', 'EUR', 'in', 'put'))
    assert list(map(str, output_paths(game, EXT4, layout, folders[1]))) == ['A-B/EUR/in/put/A-B/G/Game/a', 'A-B/EUR/in/put/A-B/G/Game/d.chd']
    archive, disks = archive_paths(game, EXT4, '.zip', layout, folders[0])
    assert (str(archive), str(disks[1])) == ('A-B/USA/in/put/A-B/G/Game.zip', 'A-B/USA/in/put/A-B/G/Game/d.chd')
    assert template_folders(game, PathLayout()) == ((),)


def test_template_names() -> None:
    '''The folders of the template MUST be made safe for the target, and their characters MUST be tested on it.'''
    game = _game(_file('a'), group='xy:é', token_values=frozendict({PathToken.CATEGORY: ('ü',)}))
    layout = PathLayout(template=PathTemplate.parse('ö/{datName}/{category}'), dat_name=False)
    (folders,) = template_folders(game, layout)
    assert str(output_paths(game, WINDOWS, layout, folders)[0]) == 'ö/xy_é/ü/a'
    assert output_path.name_characters([game], layout) == {'ö', 'é', 'ü'}

    for name in ('..', 'x' * 256):
        with pytest.raises(UnsafePath):
            output_paths(game, EXT4, layout, (name,))


def _auxiliary(name: str, *, renamed: bool = False, folder: str = '', owner: int | None = None) -> SelectedAuxiliary:
    '''Return an auxiliary file, which has the name of its ROM if `renamed` is True.'''
    return SelectedAuxiliary(
        source=SourceRef(path=Path(folder, name), format='raw'), size=1, rel_dir=PurePosixPath(folder), source_name=name,
        matches_rom_stem=renamed, extension=PurePosixPath(name).suffix, owner_file_index=owner,
    )


NOTES: Final = _auxiliary('notes.txt', owner=0)


@pytest.mark.parametrize(('kind', 'files', 'auxiliaries', 'expected'), (
    (GameKind.ITEMS, (_file('a.nes'),), (), 'a.nes'),
    (GameKind.ITEMS, (_file('a.nes'),), (NOTES,), 'Game/a.nes'),
    (GameKind.IMAGE, (_file('x.chd', ending='.chd'),), (), 'Game.chd'),
    (GameKind.IMAGE, (_file('x.chd', ending='.chd'),), (_auxiliary('notes.txt'),), 'Game/Game.chd'),
    (GameKind.SET, (_file('a.p1', fixed=True),), (), 'Game/a.p1'),
    (GameKind.ITEMS, (_file('disk', disk=True),), (), 'Game/disk.chd'),
))
def test_auxiliary_subdir(kind: GameKind, files: tuple[SelectedFile, ...], auxiliaries: tuple[SelectedAuxiliary, ...], expected: str) -> None:
    '''Auxiliary files MUST only count for the folder of a game if this is selected.'''
    game = _game(*files, kind=kind, auxiliary_files=auxiliaries)
    assert _paths(game, dat_name=False, game_subdir=GameSubdir.MULTI_AUX) == [expected]
    without = replace(game, auxiliary_files=())
    assert _paths(game, dat_name=False) == _paths(without, dat_name=False)


def test_auxiliary_subdir_of_archive() -> None:
    '''The archive of a game MUST only get a folder for auxiliary files if this is selected, in which its MAME disks are as well.'''
    game = _game(_file('a.p1'), _file('disk', disk=True), auxiliary_files=(NOTES,))
    layout = PathLayout(dat_name=False, game_subdir=GameSubdir.MULTI_AUX)
    disk = PurePosixPath('Game/disk.chd')

    assert archive_paths(game, EXT4, '.zip', layout) == (PurePosixPath('Game/Game.zip'), (None, disk))
    assert archive_paths(game, EXT4, '.zip', PathLayout(dat_name=False)) == (PurePosixPath('Game.zip'), (None, disk))
    without = replace(game, auxiliary_files=())
    assert archive_paths(without, EXT4, '.zip', layout) == (PurePosixPath('Game.zip'), (None, disk))


ITEMS: Final = _game(_file('One (v1.0).nes'), _file('sub/Two.nes'))
IMAGE: Final = _game(_file('code/x.bin', ending='.bin'), _file('content/y.bin', fixed=True), kind=GameKind.IMAGE, name='A/Game v1.0')


@pytest.mark.parametrize(('game', 'auxiliary', 'expected'), (
    (ITEMS, _auxiliary('x.ips1', renamed=True, owner=0), 'Game/One (v1.0).ips1'),
    (ITEMS, _auxiliary('x.dosc', renamed=True, owner=1), 'Game/sub/Two.dosc'),
    (ITEMS, _auxiliary('x.txt', owner=1, folder='docs/more'), 'Game/sub/docs/more/x.txt'),
    (_game(_file('One.nes')), _auxiliary('x.dosc', renamed=True, owner=0), 'One.dosc'),
    (IMAGE, _auxiliary('x.ips', renamed=True), 'A/Game v1.0/Game v1.0.ips'),
    (IMAGE, _auxiliary('x.txt', folder='docs'), 'A/Game v1.0/docs/x.txt'),
    (_game(_file('x.chd', ending='.chd'), kind=GameKind.IMAGE), _auxiliary('x.ips', renamed=True), 'Game.ips'),
    (_game(_file('x.nes'), kind=GameKind.ROM, name='x'), _auxiliary('X.ips', renamed=True), 'x.ips'),
    (_game(_file('p/1.p1', fixed=True), kind=GameKind.SET), _auxiliary('set.txt', renamed=True), 'Game/Game.txt'),
))
def test_auxiliary_path(game: SelectedGame, auxiliary: SelectedAuxiliary, expected: str) -> None:
    '''An auxiliary file MUST be written beside the files of its ROM, with the same name if it had the same name before.'''
    paths = output_paths(game, EXT4, PathLayout(dat_name=False))
    assert str(auxiliary_path(game, auxiliary, EXT4, paths)) == expected


@pytest.mark.parametrize(('game', 'auxiliary', 'expected'), (
    (_game(_file('One.nes')), _auxiliary('x.dosc', renamed=True, owner=0), 'Game.dosc'),
    (ITEMS, _auxiliary('x.dosc', renamed=True, owner=1), 'Two.dosc'),
    (ITEMS, _auxiliary('x.txt', owner=1, folder='docs'), 'docs/x.txt'),
    (IMAGE, _auxiliary('x.ips', renamed=True), 'A/Game v1.0.ips'),
    (_game(_file('a.p1'), _file('disk', disk=True)), _auxiliary('d.txt', renamed=True, owner=1), 'Game/disk.txt'),
    (_game(_file('a.p1'), _file('disk', disk=True)), _auxiliary('d.txt', owner=0), 'd.txt'),
))
def test_auxiliary_path_of_archive(game: SelectedGame, auxiliary: SelectedAuxiliary, expected: str) -> None:
    '''An auxiliary file of a packed game MUST be written beside the archive, or beside the MAME disk it belongs to.'''
    archive, disks = archive_paths(game, EXT4, '.zip', PathLayout(dat_name=False))
    paths = tuple(cast('PurePosixPath', member or disk) for member, disk in zip(member_paths(game, EXT4), disks, strict=True))
    assert str(auxiliary_path(game, auxiliary, EXT4, paths, archive_path=archive)) == expected


def test_auxiliary_path_rules() -> None:
    '''The names of auxiliary files MUST be changed for the target, and lengths limited with the temporary file.'''
    game = _game(_file('a'))
    paths = (PurePosixPath('a'),)
    assert str(auxiliary_path(game, _auxiliary('a:b?.txt', folder='xx:y', owner=0), EXFAT, paths)) == 'xx_y/a_b_.txt'
    for name, rules in (('b' * 60, TargetRules(name_limit=59)), ('b' * 60, TargetRules(path_limit=59)), ('b', TargetRules(path_limit=35))):
        with pytest.raises(UnsafePath, match='too long'):
            auxiliary_path(game, _auxiliary(name, owner=0), rules, paths)
    with pytest.raises(UnsafePath):
        auxiliary_path(game, _auxiliary('b', folder='..', owner=0), EXT4, paths)


def test_name_characters_of_auxiliary_files() -> None:
    '''The characters in the names and folders of auxiliary files MUST be tested as well.'''
    game = _game(_file('a'), auxiliary_files=(_auxiliary('\u00e9.txt', folder='\u00fc/x'),))
    assert {'\u00e9', '\u00fc'} <= set(name_characters((game,), PathLayout()))


@pytest.mark.parametrize(('names', 'refused'), (
    (('a',), False),
    # The name of the only file can be changed, but not those that a sheet refers to.
    (('ab:c',), False),
    (('disc.cue', 'ab:c.bin'), True),
    (('disc.cue', 'NUL.bin'), True),
    (('b' * 300,), True),
))
def test_refused_name(names: tuple[str, ...], refused: bool) -> None:
    '''A name that some system cannot store MUST be found on every system, unless it can be changed.'''
    assert (refused_name(_game(*(_file(name, fixed=len(names) > 1) for name in names))) is not None) is refused
