# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the paths of the files written for selected games, shared by the frontends.'''

import ctypes
import errno
import os

from pathlib import Path
from typing import TYPE_CHECKING, cast
lazy import struct

lazy from pathlib import PurePosixPath
lazy from types import SimpleNamespace

import pytest

from frit.frontend._common.output_path import TargetRules
from frit.frontend._common.selection import GameKind, SelectedFile, SelectedGame, SkipReason, SourceRef
from tests.disc_descriptors import DescriptorTrack
lazy from frit.core.util import set_aside_outputs
lazy from frit.frontend._common import output_path
lazy from frit.frontend._common.output_path import UnsafePath, output_paths, path_key, portable_rules, probe_target
lazy from tests.disc_descriptors import write_ccd, write_companion_cue, write_mds, write_toc
lazy from tests.dolphin_images import build_gamecube_image, build_minimal_wii_disc, write_nfs, write_split_wbfs
lazy from tests.frontend.rom_library import Library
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


def _game(*files: SelectedFile, group: str = 'DAT', name: str = 'Game', kind: GameKind = GameKind.ITEMS) -> SelectedGame:
    return SelectedGame(group=group, name=name, kind=kind, files=files)


def _paths(game: SelectedGame, rules: TargetRules = EXT4, *, dat_name: bool = True) -> list[str]:
    return list(map(str, output_paths(game, rules, dat_name=dat_name)))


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
    assert output_paths(game, TargetRules(path_limit=38), dat_name=False) == (PurePosixPath('a'),)
    with pytest.raises(UnsafePath, match='too long'):
        output_paths(game, TargetRules(path_limit=37), dat_name=False)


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
    assert output_paths(game, TargetRules(path_limit=length + 5, name_limit=length), dat_name=False)
    for rules in (TargetRules(path_limit=length + 4), TargetRules(name_limit=length - 1)):
        with pytest.raises(UnsafePath, match='too long') as caught:
            output_paths(game, rules, dat_name=False)
        assert caught.value.reason is SkipReason.CLASH

    # A single file is replaced directly.
    assert output_paths(_game(_file('a')), TargetRules(path_limit=length - 1, name_limit=length - 1), dat_name=False)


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


@pytest.mark.filterwarnings('ignore:.* is not the first file of a split WBFS image:UserWarning')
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
    pytest.param('1?.bin', None, marks=pytest.mark.skipif(os.name == 'nt', reason='The name cannot be stored on Windows')),
    # Stands for the absolute path of the file.
    ('', None),
    ('../sheet/1.bin', None),
))
def test_sheet_references(reference: str, expected: list[str] | None, library: Library) -> None:
    '''Files in other folders MUST keep them, and names that cannot be kept or are absolute MUST be refused.'''
    folder = library.roms / 'sheet'
    folder.mkdir()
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
