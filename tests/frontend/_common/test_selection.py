# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the selection of the games to copy, shared by the frontends.'''

from typing import TYPE_CHECKING, cast
lazy import gzip
lazy import hashlib
lazy import os
lazy import pickle
lazy import shutil

lazy from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
lazy from dataclasses import replace
lazy from io import BytesIO
lazy from pathlib import Path, PurePosixPath
lazy from zipfile import ZipFile

import pytest

lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROM, AuxiliaryFile, AuxiliaryRole
lazy from frit.core.rom.cartridge.rom_weaver import Footer
lazy from frit.core.rom.convert import ROMConverter
lazy from frit.core.types.exceptions import FRITException
lazy from frit.core.util import path_dependencies_unchanged
lazy from frit.frontend._common import selection
lazy from frit.frontend._common.archive_output import CopyContainers, Packer, archive_format
lazy from frit.frontend._common.auxiliary import AuxiliaryFilter, parse_auxiliary_files
lazy from frit.frontend._common.dat_filter import build_filter
lazy from frit.frontend._common.dat_load import DatSources
lazy from frit.frontend._common.path_template import PathToken
lazy from frit.frontend._common.selection import GameKind, SkipReason, TrimResult
lazy from tests.disc_descriptors import DescriptorTrack, write_ccd, write_companion_cue
lazy from tests.dolphin_images import build_gamecube_image
lazy from tests.frontend.rom_library import Library, never_choose, small_3ds_cartridges, write_zcci
lazy from tests.helpers import (
    require_named_pipes,
    require_permissions,
    require_symlinks,
    synthetic_cci,
    synthetic_gb_rom,
    synthetic_gba_rom,
    synthetic_n64_rom,
    wait_for_new_timestamp,
    write_dreamcast_sheet,
)
lazy from tests.isz_images import build_isz

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any, Final


#: Names that make a directory or archive an arcade ROM set.
ARCADE: Final = ('201-p1.p1', '201-c1.c1', '201-m1.m1')
TIED: Final = bytes(0x4000)
'''Data that several formats match equally well in a file with the extension `.bin`.'''


@pytest.fixture
def library(tmp_path: Path) -> Library:
    return Library(tmp_path)


def _read(source: selection.SourceRef) -> bytes:
    '''Read the data of a source as described for SourceRef.'''
    from frit.core.file.node import FileBase, get_node

    assert path_dependencies_unchanged(source.fingerprints)
    if source.part is None:
        node = get_node(source.path)
        assert isinstance(node, FileBase)
        if node.path.is_file():
            return node.path.read_bytes()
        with node.open('r') as stream:
            return stream.read()

    fmt = cast('Callable[..., ROM]', FORMAT_REGISTRY[source.format])
    return fmt(source.path, patches=source.patches)[source.part].read()


def test_items(library: Library) -> None:
    '''Games MUST be put together from several files, in the order of the DATs and their entries, and list what matched.'''
    library.dat('b', {'Last': {'x': b'x'}})
    library.dat('a', {'Two': {'sub/one': b'one', 'two': b'two'}, 'First': {'two': b'two'}, 'Partial': {'x': b'x', 'gone': b'gone', 'lost': b'lost'}})
    one, two, x = library.write('d/1.dat', b'one'), library.write('2.dat', b'two'), library.write('x.dat', b'x')
    extra = library.write('extra', b'extra')
    result = library.select()

    assert [(game.group, game.name, game.kind) for game in result.games] == [
        ('a', 'Two', GameKind.ITEMS), ('a', 'First', GameKind.ITEMS), ('b', 'Last', GameKind.ITEMS),
    ]
    assert [(file.name, file.size, [source.path for source in file.sources]) for file in result.games[0].files] == [
        ('sub/one', 3, [one]), ('two', 3, [two]),
    ]
    assert result.games[2].files[0].sources[0].path == x
    assert all(file.matched == {'sha1'} and file.ending is None and not file.disk for game in result.games for file in game.files)
    assert result.incomplete == (selection.UnselectedGame(group='a', name='Partial', missing=('gone', 'lost')),)
    assert result.skipped == {SkipReason.UNMATCHED: (extra,)}
    assert result.errors == ()


def test_items_of_sheet(library: Library) -> None:
    '''The tracks that a DAT lists beside a sheet that names them MUST be fixed, but not those of a sheet that does not.'''
    library.dat('dat', {name: {f'{name}.{sheet}': sheet.encode(), f'{name}.bin': name.encode()} for name, sheet in (('A', 'cue'), ('B', 'ccd'))})
    for name in ('cue', 'ccd', 'A', 'B'):
        library.write(name, name.encode())
    games = library.select().games

    assert {file.name: file.fixed for game in games for file in game.files} == {'A.cue': False, 'A.bin': True, 'B.ccd': False, 'B.bin': False}


@pytest.mark.parametrize('relative', (True, False))
@pytest.mark.parametrize('detour', ('', '../roms'))
def test_references_of_sheet(detour: str, relative: bool, library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The files that a sheet names MUST be fixed, and those that it gives by their absolute path MUST be marked, whatever its form.'''
    folder = library.roms.resolve() / detour
    if relative:
        # The source may be given by a relative path, unlike the file in the sheet.
        monkeypatch.chdir(library.roms.parent)
        library.roms = Path(library.roms.name)
    for name in ('a.bin', 'b.bin'):
        library.write(name, b'\1' * 2352)
    library.write('disc.cue', ''.join(
        f'FILE "{name}" BINARY\n  TRACK {track:02} MODE1/2352\n    INDEX 01 00:00:00\n' for track, name in enumerate(('a.bin', folder / 'b.bin'), 1)
    ).encode())
    result = library.detect()
    game, = (game for game in result.games if game.name == 'disc')
    assert result.errors == ()

    assert {file.name: (file.fixed, file.unmovable) for file in game.files} == {
        'disc.cue': (False, False), 'a.bin': (True, False), 'b.bin': (True, True),
    }


def test_known_hashes(library: Library, get_test_data: Callable[[str], Path]) -> None:
    '''The hashes of the data MUST be given with their values, but not for a disk whose header holds the hash.'''
    sha1 = bytes.fromhex('6c96e06d b071f85d a8bb601b e46c1e67 974a65c5').hex()
    library.dat('dat', {'Game': {'file': b'x', 'disk': sha1}})
    path = library.write('x', b'x')
    disk = library.roms / 'disk.chd'
    shutil.copyfile(get_test_data('chd-raw.chd'), disk)
    game, = library.select().games

    assert {file.name: file.digests for file in game.files} == {
        'file': {'sha1': hashlib.sha1(b'x', usedforsecurity=False).hexdigest()}, 'disk': {},
    }
    assert set(game.paths) == {path, disk}


def test_source_data(library: Library, get_test_data: Callable[[str], Path]) -> None:
    '''The data described by a source MUST be the data that matched, whichever container or patch it comes from.'''
    original = get_test_data('240pee.nes').read_bytes()
    patched = original[:-1] + b'?'
    contents = {'plain': b'plain', 'zipped': b'zipped', 'gz': b'compressed', 'patched': patched}
    library.dat('dat', {name: {name: data} for name, data in contents.items()})
    library.write('plain', contents['plain'])
    library.zip('archive.zip', {'zipped': contents['zipped'], 'other': b'other'})
    library.write('game.gz', gzip.compress(contents['gz']))
    library.write('hack.nes', original)
    library.write('hack.ips', IPSPatch.generate(BytesIO(original), BytesIO(patched)))
    result = library.select()

    assert {game.name: library.files(game) for game in result.games} == {
        'plain': {'plain': 'plain'}, 'zipped': {'zipped': 'archive.zip/zipped'}, 'gz': {'gz': 'game.gz#raw'},
        'patched': {'patched': 'hack.nes#patched'},
    }
    assert {game.name: _read(game.files[0].sources[0]) for game in result.games} == contents
    assert {game.name: game.files[0].size for game in result.games} == {name: len(data) for name, data in contents.items()}
    assert {game.name: game.files[0].sources[0].contained for game in result.games} == {
        'plain': False, 'zipped': True, 'gz': True, 'patched': False,
    }
    # The patch is used for a game, so it is not skipped.
    assert library.skipped(result) == {'unmatched': ['archive.zip/other']}
    source = result.games[-1].files[0].sources[0]
    assert source.patches == (library.roms / 'hack.ips',)
    assert {library.roms / 'hack.nes', library.roms / 'hack.ips'} <= {path for path, _ in source.fingerprints}


def test_choice_of_source(library: Library) -> None:
    '''Files on disk MUST be preferred to members of containers, and then the lowest path by its components.'''
    library.dat('dat', {'Game': {'item': b'item'}})
    library.zip('0.zip', {'0': b'item', 'other': b'other'})
    library.write('0.gz', gzip.compress(b'item'))
    # Compared as strings, `a-b/x` would sort before `a/x`.
    for name in ('a-b/x', 'a/x', 'b'):
        library.write(name, b'item')
    result = library.select()

    assert [source.path.relative_to(library.roms).as_posix() for source in result.games[0].files[0].sources] == [
        'a/x', 'a-b/x', 'b', '0.gz', '0.zip/0',
    ]
    assert library.skipped(result) == {'duplicate': ['0.gz', '0.zip/0', 'a-b/x', 'b'], 'unmatched': ['0.zip/other']}


def _write_disc(directory: Path, *, name: str = 'disc') -> dict[str, bytes]:
    '''Write a CloneCD image with one track and subchannel data, returning its files by extension.'''
    directory.mkdir(parents=True, exist_ok=True)
    write_ccd(directory, (DescriptorTrack(number=1, mode='MODE1', data=b'\x01' * 2352, lba=0),), name=name, sub=bytes(96))
    return {ending: (directory / f'{name}{ending}').read_bytes() for ending in ('.ccd', '.img', '.sub')}


def test_sheet_preference(library: Library) -> None:
    '''A ROM whose sheet matches MUST be preferred to one whose sheet does not, even if it is in a container.'''
    disc = _write_disc(library.roms / 'z')
    library.zip('z.zip', {f'disc{ending}': data for ending, data in disc.items()})
    library.dat('dat', {'Game': {f'Game{ending}': data for ending, data in disc.items()}})
    (library.roms / 'z' / 'disc.ccd').write_bytes(disc['.ccd'] + b'\n')
    result = library.select()

    assert [game.kind for game in result.games] == [GameKind.ITEMS]
    assert library.files(result.games[0])['Game.ccd'] == 'z.zip/disc.ccd'


def test_other_sheet(library: Library) -> None:
    '''A ROM whose sheet does not match MUST be copied whole, with the names its files can be given.'''
    disc = _write_disc(library.roms / 'b')
    _write_disc(library.roms / 'a' / 'x')
    for directory in ('b', 'a/x'):
        (library.roms / directory / 'disc.ccd').write_bytes(disc['.ccd'] + b'\n')
    library.dat('dat', {'Game': {f'Game{ending}': data for ending, data in disc.items()}})
    result = library.select()

    assert [(game.name, game.kind, library.files(game)) for game in result.games] == [
        ('Game', GameKind.IMAGE, {f'disc{ending}': f'a/x/disc{ending}' for ending in disc}),
    ]
    assert [(file.ending, file.matched) for file in result.games[0].files] == [(ending, {'sha1'}) for ending in disc]
    assert library.skipped(result) == {'duplicate': [f'b/disc{ending}' for ending in disc]}


def test_named_tracks(library: Library) -> None:
    '''Files that a sheet names MUST keep their names in a game that is copied whole.'''
    write_companion_cue(library.roms)
    library.dat('dat', {'Game': {
        'Game.cue': b'other', **{name: (library.roms / name).read_bytes() for name in ('disc.bin', 'disc.cdt', 'disc.sbi')},
    }})
    game, = library.select().games

    assert {file.name: file.ending for file in game.files} == {'disc.cue': '.cue', 'disc.bin': None, 'disc.cdt': None, 'disc.sbi': '.sbi'}


def test_disc_image(library: Library, get_test_data: Callable[[str], Path]) -> None:
    '''A disc image MUST be copied whole if it supplies a game, and MUST NOT be used if it lacks a file.'''
    chd = library.roms / 'image.chd'
    shutil.copyfile(get_test_data('dreamcast-synthetic.chd'), chd)
    views = [view for view in cast('Callable[[Path], ROM]', FORMAT_REGISTRY['sega-dreamcast-chd'])(chd).match_views if view.derivations]
    tracks = {f'track{index}.bin': view.data.read() for index, view in enumerate(views, 1)}
    assert len(tracks) > 1
    library.dat('dat', {'Lacking': {**tracks, 'more.bin': b'more'}, 'Game': {**tracks, 'Game.gdi': b'sheet'}})
    result = library.select()

    assert [(game.name, game.kind, library.files(game)) for game in result.games] == [('Game', GameKind.IMAGE, {'image.chd': 'image.chd'})]
    assert (result.games[0].files[0].ending, result.games[0].files[0].size) == ('.chd', chd.stat().st_size)
    assert result.skipped == {}
    assert result.incomplete == (selection.UnselectedGame(group='dat', name='Lacking', missing=('more.bin',)),)

    library.dat('dat', {'Lacking': {**tracks, 'more.bin': b'more'}})
    assert library.skipped(library.select()) == {'incomplete': ['image.chd']}


def test_unneeded_files_of_image_game(library: Library, get_test_data: Callable[[str], Path]) -> None:
    '''Files that cannot complete a game which only a disc image supplies MUST NOT be reported as duplicates.'''
    chd = library.roms / 'image.chd'
    shutil.copyfile(get_test_data('dreamcast-synthetic.chd'), chd)
    views = [view for view in cast('Callable[[Path], ROM]', FORMAT_REGISTRY['sega-dreamcast-chd'])(chd).match_views if view.derivations]
    tracks = {f'track{index}.bin': view.data.read() for index, view in enumerate(views, 1)}
    library.write('loose.bin', tracks['track1.bin'])
    library.dat('dat', {'Game': {**tracks, 'Game.gdi': b'sheet'}})
    result = library.select()

    assert [(game.name, game.kind, library.files(game)) for game in result.games] == [('Game', GameKind.IMAGE, {'image.chd': 'image.chd'})]
    assert library.skipped(result) == {'incomplete': ['loose.bin']}


def test_disk(library: Library, get_test_data: Callable[[str], Path]) -> None:
    '''A MAME disk MUST be marked as a disk that matched only by its header.'''
    disk = library.roms / 'disk.chd'
    shutil.copyfile(get_test_data('chd-raw.chd'), disk)
    library.dat('dat', {'Game': {'disk': bytes.fromhex('6c96e06d b071f85d a8bb601b e46c1e67 974a65c5').hex()}})
    file, = library.select().games[0].files

    assert (file.name, file.size, file.disk, file.header_only) == ('disk', disk.stat().st_size, True, True)
    assert (file.sources[0].path, file.sources[0].part) == (disk, None)


def test_skip_reasons(library: Library, get_test_data: Callable[[str], Path]) -> None:
    '''Each skipped file MUST be counted once, for the first reason that applies.'''
    nes = get_test_data('240pee.nes').read_bytes()
    patched = nes[:-1] + b'?'
    contents = {
        'duplicate/1': b'full', 'duplicate/2': b'full', 'filtered': b'filtered', 'incomplete': b'part', 'header.nes': nes,
        'patched.sfc': b'?' * 0x8000, 'unmatched': b'nothing', 'both': b'both',
    }
    for name, data in contents.items():
        library.write(name, data)
    library.write('patched.ips', IPSPatch.generate(BytesIO(contents['patched.sfc']), BytesIO(b'!' + contents['patched.sfc'][1:])))
    library.dat('dat', {
        'Full': {'full': b'full'}, 'Out': {'filtered': b'filtered', 'both': b'both'}, 'Partial': {'part': b'part', 'both': b'both', 'gone': b'gone'},
        'Headerless': {'headerless': nes[16:]}, 'Unpatched': {'unpatched': contents['patched.sfc']},
        'Headerless Out': {'headerless': patched[16:]},
    })
    library.write('header-out.nes', patched)
    result = library.select(entry_filter=build_filter(filter_regex_exclude=['Out']))

    assert [game.name for game in result.games] == ['Full']
    assert library.skipped(result) == {
        'duplicate': ['duplicate/2'], 'filtered': ['both', 'filtered'], 'incomplete': ['incomplete'], 'header': ['header-out.nes', 'header.nes'],
        'patched': ['patched.sfc'], 'unmatched': ['patched.ips', 'unmatched'],
    }
    assert list(result.skipped) == sorted(result.skipped, key=list(SkipReason).index)

    # Without the final fallback format, files that no format recognizes are not matched at all.
    assert set(library.skipped(library.select(last_resort=False))['unrecognized']) >= {'filtered', 'unmatched'}


def test_unsupported(library: Library, get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Derived data that a format does not explain, as those of plugins may, MUST NOT be used.'''
    from dataclasses import replace

    nes = get_test_data('240pee.nes').read_bytes()
    library.write('game.nes', nes)
    library.dat('dat', {'Game': {'headerless': nes[16:]}})
    describe = selection.match_records
    monkeypatch.setattr(selection, 'match_records', lambda *args: tuple(replace(x, derivations=frozenset()) for x in describe(*args)))
    result = library.select()

    assert result.games == ()
    assert library.skipped(result) == {'unsupported': ['game.nes']}


def test_unreadable_record(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Data that cannot be read again because it is neither a file nor a part MUST NOT be used.'''
    from dataclasses import replace

    library.write('game', b'game')
    library.dat('dat', {'Game': {'game': b'game'}})
    describe = selection.match_records
    monkeypatch.setattr(selection, 'match_records', lambda *args: tuple(replace(x, path=None, part=None) for x in describe(*args)))
    result = library.select()

    assert result.games == ()
    assert library.skipped(result) == {'unmatched': ['game']}


def test_compressed_track(library: Library) -> None:
    '''A compressed track that a sheet names MUST be decompressed for its item, and only its own file MUST count as used.'''
    track = b'\x01' * 2352
    library.write('disc.bin.gz', gzip.compress(track))
    library.write('disc.cue', b'FILE "disc.bin.gz" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n')
    library.dat('dat', {'Game': {'track': track, 'second': b'second'}})
    library.write('second', b'second')
    result = library.select()

    assert [library.files(game) for game in result.games] == [{'track': 'disc.cue#file01', 'second': 'second'}]
    assert result.games[0].files[0].sources[0].contained
    assert _read(result.games[0].files[0].sources[0]) == track
    assert library.skipped(result) == {'unmatched': ['disc.cue']}


def test_archive_with_unrecognized_member(library: Library, get_test_data: Callable[[str], Path]) -> None:
    '''The members of an archive MUST each be counted, and archives in it MUST NOT be opened.'''
    nested = BytesIO()
    with ZipFile(nested, 'w') as archive:
        archive.writestr('game.nes', get_test_data('240pee.nes').read_bytes())
        archive.writestr('inner', b'inner')
    library.zip('outer.zip', {'nested.zip': nested.getvalue(), 'game.gb': synthetic_gb_rom(0), 'readme.txt': b'text'})
    library.dat('dat', {'Inner': {'inner': b'inner'}, 'Nested': {'nested.zip': nested.getvalue()}, 'Game': {'game.gb': synthetic_gb_rom(0)}})

    result = library.select()
    assert [library.files(game) for game in result.games] == [{'nested.zip': 'outer.zip/nested.zip'}, {'game.gb': 'outer.zip/game.gb'}]
    assert library.skipped(result) == {'unmatched': ['outer.zip/readme.txt']}

    detected = library.detect()
    assert [(game.group, game.name, library.files(game)) for game in detected.games] == [
        ('Nintendo Game Boy', 'game', {'game.gb': 'outer.zip/game.gb'}),
    ]
    assert library.skipped(detected) == {'unrecognized': ['outer.zip/nested.zip', 'outer.zip/readme.txt']}


def test_arcade_set_with_dat(library: Library) -> None:
    '''The files of an arcade set MUST be usable one by one for clones and parents, wherever the set is.'''
    parent = {name: name.encode() for name in ARCADE}
    library.dat('dat', {'parent': parent, 'clone': parent | {'extra.p1': b'extra'}})
    library.zip('set.zip', parent | {'unused': b'unused'})
    library.write('other/extra', b'extra')
    result = library.select()

    assert [library.files(game) for game in result.games] == [
        {name: f'set.zip/{name}' for name in ARCADE}, {name: f'set.zip/{name}' for name in ARCADE} | {'extra.p1': 'other/extra'},
    ]
    assert library.skipped(result) == {'unmatched': ['set.zip/unused']}


@pytest.mark.parametrize('archive', (False, True))
def test_detected_arcade_set(archive: bool, library: Library) -> None:
    '''An arcade set MUST be one game with all of its files, named after its directory or archive.'''
    members = {name: name.encode() for name in (*ARCADE, 'sub/extra.txt')}
    if archive:
        library.zip('mslug.v1.zip', members)
    else:
        for name, data in members.items():
            library.write(f'mslug.v1/{name}', data)
    game, = library.detect().games

    root = 'mslug.v1.zip' if archive else 'mslug.v1'
    assert (game.group, game.name, game.kind) == ('Arcade', 'mslug.v1', GameKind.SET)
    assert library.files(game) == {name: f'{root}/{name}' for name in members}
    assert {file.name: (_read(file.sources[0]), file.size, file.matched) for file in game.files} == {
        name: (data, len(data), frozenset()) for name, data in members.items()
    }


def test_source_folders(library: Library, tmp_path: Path) -> None:
    '''The folder of a game MUST be that of its first file, or of its set, on disk, so archives MUST NOT be part of it.'''
    rom = synthetic_gb_rom(0)
    for name in ('top.gb', 'a/b/loose.gb'):
        library.write(name, rom)
    library.write('a/packed.gb.gz', gzip.compress(rom))
    library.zip('a/zipped.zip', {'inner/zipped.gb': rom})
    members = {name: name.encode() for name in ARCADE}
    library.zip('a/b/archived.zip', members)
    library.zip('a/wrapped.zip', {f'wrapper/{name}': data for name, data in members.items()})
    for name, data in members.items():
        library.write(f'sets/directory/{name}', data)

    folders = {game.name: game.source_folder for game in library.detect().games}
    assert folders == {
        'top': '', 'loose': 'a/b', 'packed': 'a', 'zipped': 'a', 'archived': 'a/b', 'wrapped': 'a', 'directory': 'sets',
    }

    library.write('z/1', b'1')
    library.write('y/2', b'2')
    # The track is outside of the directory that is scanned.
    track = b'\1' * 2352
    (tmp_path / 'track.bin').write_bytes(track)
    sheet = b'FILE "../../track.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'
    library.write('z/disc.cue', sheet)
    library.dat('DAT', {
        'Order': {'first': b'1', 'second': b'2'}, 'Reverse': {'first': b'2', 'second': b'1'},
        # The sheet of the second disc does not match, so it is copied whole and its first file is the sheet.
        'Disc': {'track.bin': track, 'disc.cue': sheet}, 'Whole': {'track.bin': track, 'disc.cue': b'?'},
    })
    assert {game.name: game.source_folder for game in library.select().games} == {'Order': 'z', 'Reverse': 'y', 'Disc': '', 'Whole': 'z'}


def test_disk_folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Folders MUST be relative to the root, however it is given, and paths that leave it MUST have none.'''
    (tmp_path / 'root' / 'a' / 'b').mkdir(parents=True)
    (tmp_path / 'root' / 'a' / 'file').touch()
    (tmp_path / 'other').mkdir()
    monkeypatch.chdir(tmp_path / 'root')

    for root in (tmp_path / 'root', Path(), Path('../root')):
        folder = selection.disk_folders(root)
        names = ('x', 'a/x', 'a/b/x', 'a/file/b/x', 'a/../a/b/x', '../other/x')
        assert [folder(root / name) for name in names] == ['', 'a', 'a/b', 'a', 'a/b', '']
        assert folder(tmp_path / 'other' / 'x') == ''


def test_dat_fields(library: Library) -> None:
    '''A game MUST have the description of its DAT, and the folder that is given for it.'''
    library.write('a', b'a')
    library.dat('One', {'A': {'a': b'a'}}, description='The first')
    library.dat('Two', {'A': {'a': b'a'}})
    assert [(game.description, game.dat_folder) for game in library.select().games] == [('The first', ''), (None, '')]

    collection, sources = library.collection()
    result = selection.select_with_dats(
        collection, options=library.options(last_resort=True), sources=sources, choose_format=never_choose, dat_folders=('x', 'y/z'),
    )
    assert [game.dat_folder for game in result.games] == ['x', 'y/z']


def test_detected_root_set(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A set in the scanned directory itself MUST have the name of the directory, even if that is given without its name.'''
    for name in ARCADE:
        library.write(name, name.encode())
    (library.roms / 'sub').mkdir()

    for directory, root in ((library.roms, Path()), (library.roms / 'sub', Path('..'))):
        monkeypatch.chdir(directory)
        library.roms = root
        assert [game.name for game in library.detect().games] == ['roms']


def test_detected_member_without_path(library: Library) -> None:
    '''A member of a set MUST be read as a part of the set if its path refers to another member.'''
    path = library.zip('set.zip', {name: name.encode() for name in (*ARCADE, 'evil.p1', './evil.p1')})
    game, = library.detect().games
    source = next(file.sources[0] for file in game.files if file.name == './evil.p1')

    assert (source.path, source.part, _read(source)) == (path, './evil.p1', b'./evil.p1')


def test_described_set_folder(library: Library) -> None:
    '''A set in a folder of an archive MUST be described by the paths of its files, without repeated slashes.'''
    path = library.zip('set.zip', dict.fromkeys((*(f'sub/{name}' for name in ARCADE), 'sub//extra'), b'data'))
    formats = (cast('type[ROM]', FORMAT_REGISTRY['arcade']),)
    loaded = selection._load(path / 'sub', formats, library.options(last_resort=False), None, AuxiliaryFilter())
    found = selection._describe(loaded, whole=True)

    assert {file.name for file in found.files} == {*ARCADE, 'extra'}


def test_set_member_names(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The names of the members of a set MUST NOT be changed, even if they start with `./`.'''
    from dataclasses import replace

    library.zip('set.zip', {name: name.encode() for name in ARCADE})
    fmt = cast('type[ROM]', FORMAT_REGISTRY['arcade'])
    views = cast('property', fmt.match_views).fget
    assert views is not None
    monkeypatch.setattr(fmt, 'match_views', property(lambda self: tuple(replace(view, name=f'./{view.name}') for view in views(self))))
    game, = library.detect().games

    assert {file.name for file in game.files} == {f'./{name}' for name in ARCADE}


def test_detected_game_folders(library: Library, get_test_data: Callable[[str], Path]) -> None:
    '''Each SNES game folder MUST be a game named after the folder, although their files have the same names.'''
    program = get_test_data('240pSuite.sfc').read_bytes()
    manifest = b'game\n  name: Test Game\n  board: TEST\n'
    for name in ('B Game', 'A Game'):
        library.write(f'{name}/manifest.bml', manifest)
        library.write(f'{name}/program.rom', program)
    library.zip('C Game.zip', {'manifest.bml': manifest, 'program.rom': program})
    result = library.detect()

    assert [(game.name, game.kind, library.files(game)) for game in result.games] == [
        (name.removesuffix('.zip'), GameKind.SET, {file: f'{name}/{file}' for file in ('manifest.bml', 'program.rom')})
        for name in ('A Game', 'B Game', 'C Game.zip')
    ]


@pytest.mark.parametrize('extension', ('.part01.isz', '.isz'))
def test_detected_split_image(extension: str, library: Library) -> None:
    '''A split image MUST be one game named after the part of the names that its files share.'''
    first, second = build_isz(build_gamecube_image(), split=True)
    other = '.part02.isz' if extension.startswith('.part') else '.i01'
    library.write(f'Game (USA){extension}', first)
    library.write(f'Game (USA){other}', second)
    result = library.detect()

    assert [(game.group, game.name, library.files(game)) for game in result.games] == [
        ('Nintendo GameCube', 'Game (USA)', {f'Game (USA){name}': f'Game (USA){name}' for name in (extension, other)}),
    ]
    assert result.skipped == {}


def test_detected_folders(library: Library) -> None:
    '''The files of a ROM MUST keep their folders relative to the closest folder that holds all of them.'''
    library.write('Game/tracks/1.bin', b'\x01' * 2352)
    library.write('Game/sheet/disc.cue', b'FILE "../tracks/1.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n')
    game, = library.detect().games

    assert (game.group, game.name) == ('Unknown', 'disc')
    assert library.files(game) == {'sheet/disc.cue': 'Game/sheet/disc.cue', 'tracks/1.bin': 'Game/tracks/1.bin'}


@pytest.mark.parametrize('folder', ('', 'x:/', 'dir/'))
def test_detected_drive_letters(folder: str, library: Library) -> None:
    '''Members of archives with names that look like they start with a drive letter MUST be selected with their names.'''
    names = [f'{folder}x:y.cue', f'{folder}x:y.bin']
    library.zip('Game.zip', {
        names[0]: b'FILE "x:y.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n', names[1]: b'\x01' * 2352,
    })
    game, = library.detect().games

    assert [file.name for file in game.files] == ['x:y.cue', 'x:y.bin']
    assert [file.sources[0].path for file in game.files] == [Path(f'{library.roms}/Game.zip/{name}') for name in names]


def test_detected_set_drive_letters(library: Library) -> None:
    '''Files of whole sets with names that look like they start with a drive letter MUST be selected with their names.'''
    library.zip('set.zip', dict.fromkeys((*(f'x:/{name}' for name in ARCADE), 'x:/x:extra'), b'data'))
    game, = library.detect().games

    assert {file.name: file.sources[0].path for file in game.files} == {
        name: Path(f'{library.roms}/set.zip/{name}') for name in (*(f'x:/{name}' for name in ARCADE), 'x:/x:extra')
    }


@pytest.mark.parametrize('patched', (False, True))
def test_detected_compressed(patched: bool, library: Library, get_test_data: Callable[[str], Path]) -> None:
    '''Compressed data MUST be written decompressed and patched data patched, both under the source name.'''
    data = expected = get_test_data('240pee.nes').read_bytes()
    for name, contents in (('Game v1.0.nes.gz', gzip.compress(data)), ('Plain.nes', data)):
        library.write(name, contents)
    if patched:
        expected = data[:-1] + b'?'
        for name in ('Game v1.0.ips', 'Plain.ips'):
            library.write(name, IPSPatch.generate(BytesIO(data), BytesIO(expected)))
    result = library.detect()

    part = '#patched' if patched else ''
    assert [(game.name, game.kind, library.files(game)) for game in result.games] == [
        ('Game v1.0', GameKind.ROM, {'Game v1.0.nes': f'Game v1.0.nes.gz{part or "#raw"}'}),
        ('Plain', GameKind.ROM, {'Plain.nes': f'Plain.nes{part}'}),
    ]
    assert all((_read(game.files[0].sources[0]), game.files[0].size) == (expected, len(data)) for game in result.games)
    assert result.skipped == {}


def test_compressed_sheet(library: Library) -> None:
    '''A compressed sheet MUST be decompressed, and named without the extension of the compression.'''
    library.write('disc.bin', b'\x01' * 2352)
    library.write('disc.cue.gz', gzip.compress(b'FILE "disc.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'))
    library.dat('dat', {'Game': {'Game.cue': b'other', 'Game.bin': b'\x01' * 2352}})
    game, = library.select().games

    assert library.files(game) == {'disc.cue': 'disc.cue.gz#raw', 'disc.bin': 'disc.bin'}
    # Only the sheet has to be decompressed, although the ROM was loaded from a compressed file.
    assert [file.sources[0].contained for file in game.files] == [True, False]
    assert [file.ending for file in game.files] == ['.cue', None]
    assert library.detect().games[0].name == 'disc'


def test_loose_track_of_compressed_sheet(library: Library) -> None:
    '''A file on disk MUST be preferred to a member of an archive, even if a compressed sheet refers to it.'''
    track = b'\x01' * 2352
    library.write('z.bin', track)
    library.write('z.cue.gz', gzip.compress(b'FILE "z.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'))
    library.zip('a.zip', {'track': track, 'other': b'other'})
    library.dat('dat', {'Game': {'track': track, 'second': b'second'}})
    library.write('second', b'second')
    game, = library.select().games

    assert [(source.path.name, source.contained) for source in game.files[0].sources] == [('z.bin', False), ('track', True)]


def test_detected_order(library: Library, get_test_data: Callable[[str], Path]) -> None:
    '''Games MUST be ordered by the components of the paths of their primary files, and grouped by platform.'''
    nes = get_test_data('240pee.nes').read_bytes()
    for name in ('b.nes', 'a/z.nes', 'a-b/a.nes'):
        library.write(name, nes)
    library.write('c.gb', synthetic_gb_rom(0))
    result = library.detect()

    assert [(game.group, game.name) for game in result.games] == [
        ('Nintendo Entertainment System / Family Computer', 'z'), ('Nintendo Entertainment System / Family Computer', 'a'),
        ('Nintendo Entertainment System / Family Computer', 'b'),
        ('Nintendo Game Boy', 'c'),
    ]


def test_detected_filters(library: Library) -> None:
    '''Filters MUST be applied to the names of the games.'''
    for name in ('Game (USA).gb', 'Game (Japan).gb', 'Game (USA) (Beta).gb'):
        library.write(name, synthetic_gb_rom(0))
    result = library.detect(entry_filter=build_filter(filter_region=['USA'], no=['beta']))

    assert [game.name for game in result.games] == ['Game (USA)']
    assert library.skipped(result) == {'filtered': ['Game (Japan).gb', 'Game (USA) (Beta).gb']}


def test_detected_unrecognized(library: Library) -> None:
    '''Unrecognized files MUST only be games if the final fallback format is on, and have no known platform then.'''
    library.write('notes.txt', b'notes')

    assert library.skipped(library.detect()) == {'unrecognized': ['notes.txt']}
    assert [(game.group, game.name) for game in library.detect(last_resort=True).games] == [('Unknown', 'notes')]


def test_detection_does_not_hash(library: Library, get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''No data MUST be hashed without a DAT.'''
    library.write('game.nes', get_test_data('240pee.nes').read_bytes())
    write_companion_cue(library.roms)
    for name in ('frit.core.rom.hash._hash_stream', 'frit.core.dat.match.hash_data'):
        monkeypatch.setattr(name, lambda *_args: pytest.fail('Data was hashed'))
    monkeypatch.setattr(ROM, 'hashes', property(lambda self: pytest.fail('Hashes were requested')))

    assert len(library.detect().games) == 2


def test_playlists(library: Library, tmp_path: Path) -> None:
    '''Playlists MUST be skipped without a DAT and matched with one, and MUST NOT add the files they name.'''
    outside = tmp_path / 'outside.gb'
    outside.write_bytes(synthetic_gb_rom(0))
    library.write('inside.gb', synthetic_gb_rom(0xc0))
    playlist = library.write('games.m3u', b'inside.gb\n../outside.gb\n').read_bytes()
    detected = library.detect()

    assert [library.files(game) for game in detected.games] == [{'inside.gb': 'inside.gb'}]
    assert library.skipped(detected) == {'playlist': ['games.m3u']}

    library.dat('dat', {'List': {'list.m3u': playlist}, 'Outside': {'outside.gb': synthetic_gb_rom(0)}})
    result = library.select()

    assert [library.files(game) for game in result.games] == [{'list.m3u': 'games.m3u'}]
    assert library.skipped(result) == {'unmatched': ['inside.gb']}


def _tied_formats(library: Library) -> tuple[str, ...]:
    '''Return the IDs of the formats that TIED matches equally well.'''
    formats: list[tuple[str, ...]] = []

    def choose(path: Path, tied: tuple[str, ...], /) -> str:
        formats.append(tied)
        return tied[0]

    library.write('tied.bin', TIED)
    assert len(library.detect(choose_format=choose).games) == 1
    assert len(formats) == 1 and len(formats[0]) > 1
    return formats[0]


def test_tied_equal(library: Library) -> None:
    '''No format MUST be asked for if the matches are the same in all of them, whether or not there are any.'''
    first = _tied_formats(library)[0]
    library.dat('dat', {'Other': {'other': b'other'}})
    assert library.skipped(library.select()) == {'unmatched': ['tied.bin']}

    library.dat('dat', {'Game': {'item': TIED}})
    assert [file.sources[0].format for game in library.select().games for file in game.files] == [first]


def test_tied_detected(library: Library) -> None:
    '''Without a DAT, a format MUST always be asked for, as it decides the platform.'''
    formats = _tied_formats(library)
    groups = {library.detect(choose_format=lambda path, tied, fmt=fmt: fmt).games[0].group for fmt in formats}

    assert len(groups) > 1


@pytest.mark.parametrize('chosen', (0, 1))
@pytest.mark.parametrize('difference', ('records', 'claims'))
def test_tied_different(difference: str, chosen: int, library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A format MUST be asked for if the matches or the claimed files differ, and only its claims MUST count.'''
    formats = _tied_formats(library)
    extra = library.write('extra.dat', b'extra')
    library.dat('dat', {'Extra': {'extra': b'extra'}, 'Game': {'item': TIED}})
    fmt = FORMAT_REGISTRY[formats[1]]
    if difference == 'claims':
        monkeypatch.setattr(fmt, 'secondary_paths', property(lambda self: (extra,)))
    else:
        monkeypatch.setattr(fmt, 'match_views', property(lambda self: ()))
    asked = []

    def choose(path: Path, tied: tuple[str, ...], /) -> str:
        asked.append((path.name, tied))
        return tied[chosen]

    result = library.select(choose_format=choose)

    assert asked == [('tied.bin', formats)]
    names = {('records', 0): ['Extra', 'Game'], ('records', 1): ['Extra'], ('claims', 0): ['Extra', 'Game'], ('claims', 1): ['Game']}
    assert [game.name for game in result.games] == names[difference, chosen]
    assert library.skipped(result) == ({'unmatched': ['extra.dat' if difference == 'claims' else 'tied.bin']} if chosen else {})


def test_tied_not_chosen(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A file for which no format can be chosen MUST be an error.'''
    monkeypatch.setattr(FORMAT_REGISTRY[_tied_formats(library)[1]], 'match_views', property(lambda self: ()))
    library.dat('dat', {'Game': {'item': TIED}})

    def refuse(path: Path, formats: tuple[str, ...], /) -> str:
        raise FRITException('no choice')

    result = library.select(choose_format=refuse)
    assert [(failure.path.name, failure.error) for failure in result.errors] == [('tied.bin', 'no choice')]
    assert (result.games, result.skipped) == ((), {})


@pytest.mark.parametrize('broken', (1, None))
def test_tied_unusable(broken: int | None, library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Tied formats that a file cannot be loaded in MUST NOT be chosen from, unless there are no others.'''
    def fail(self: ROM) -> tuple[Path, ...]:
        raise FRITException('broken')

    formats = _tied_formats(library)
    for fmt in formats[:broken]:
        monkeypatch.setattr(FORMAT_REGISTRY[fmt], 'secondary_paths', property(fail))
    library.dat('dat', {'Game': {'item': TIED}})
    result = library.select(last_resort=False)

    assert [game.files[0].sources[0].format for game in result.games] == ([formats[1]] if broken else [])
    assert [failure.error for failure in result.errors] == ([] if broken else ['broken'])


def test_errors(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A ROM that cannot be matched or described MUST be an error without affecting the others.'''
    library.write('a', b'a')
    library.write('b', b'b')
    library.dat('dat', {'A': {'a': b'a'}, 'B': {'b': b'b'}})
    match = DatabaseCollection.match_subject_filtered

    def one(self: DatabaseCollection, subject: Any, /, **kwargs: Any) -> Any:
        if subject.rom.path.name == 'a':
            raise OSError('unreadable')
        return match(self, subject, **kwargs)

    def batch(*_args: object, **_kwargs: object) -> None:
        raise OSError('unreadable')

    monkeypatch.setattr(DatabaseCollection, 'match_subject_filtered', one)
    monkeypatch.setattr(DatabaseCollection, 'match_subjects_filtered', batch)
    result = library.select()

    assert [game.name for game in result.games] == ['B']
    assert [(failure.path.name, failure.error) for failure in result.errors] == [('a', 'unreadable')]
    assert result.skipped == {}

    monkeypatch.setattr(selection, '_stored_size', batch)
    assert [failure.path.name for failure in library.detect(last_resort=True).errors] == ['a', 'b']


@pytest.mark.parametrize('dat', (True, False))
def test_damaged_archive(dat: bool, library: Library) -> None:
    '''A member with damaged data MUST be an error without affecting other files.'''
    data = synthetic_gb_rom(0)
    archive = library.zip('damaged.zip', {'game.gb': data})
    content = bytearray(archive.read_bytes())
    # Members are not compressed, so this only makes the checksum wrong.
    content[len(content) // 2] ^= 0xff
    archive.write_bytes(content)
    good = library.write('good.gb', data)
    library.dat('dat', {'Game': {'game.gb': data}})
    result = library.select() if dat else library.detect()

    assert [game.paths for game in result.games] == [(good,)]
    assert [(failure.path, 'Bad CRC-32' in failure.error) for failure in result.errors] == [(archive / 'game.gb', True)]


def test_unreadable_track(library: Library) -> None:
    '''A ROM of several files MUST be an error as a whole if one of them cannot be read, and MUST NOT supply the others.'''
    tracks = {f'disc{number}.bin': bytes((number,)) * 2352 for number in (1, 2)}
    sheet = ''.join(
        f'FILE "{name}" BINARY\n  TRACK 0{number} MODE1/2352\n    INDEX 01 00:00:00\n' for number, name in enumerate(tracks, 1)
    ).encode()
    archive = library.zip('disc.zip', {'disc.cue': sheet, **tracks})
    content = bytearray(archive.read_bytes())
    # Members are not compressed, so this only makes the checksum of the second track wrong.
    content[content.index(tracks['disc2.bin'])] ^= 0xff
    archive.write_bytes(content)
    library.dat('dat', {'First': {'first': tracks['disc1.bin']}, 'Disc': {'Disc.cue': sheet, **tracks}})
    result = library.select()

    assert result.games == ()
    assert [(failure.path, 'Bad CRC-32' in failure.error) for failure in result.errors] == [(archive, True)]
    assert result.skipped == {}


def test_unreadable_file_of_set(library: Library) -> None:
    '''A set of files MUST be an error as a whole if one of them cannot be read, and MUST NOT supply the others.'''
    require_permissions(library.roms)
    for name in ARCADE:
        library.write(name, name.encode())
    library.dat('dat', {'Set': {name: name.encode() for name in ARCADE}, 'First': {'first': ARCADE[0].encode()}})
    (library.roms / ARCADE[1]).chmod(0)
    result = library.select()

    assert result.games == ()
    assert [(failure.path, 'Permission denied' in failure.error) for failure in result.errors] == [(library.roms, True)]


def test_member_without_recorded_size(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The size of an archive member MUST be determined from its data if the archive does not record it.'''
    data = synthetic_gb_rom(0)
    library.zip('games.zip', {'game.gb': data, 'readme.txt': b'text'})
    monkeypatch.setattr('frit.core.file.node.ArchiveMemberFile.recorded_size', lambda self: None)

    assert library.detect().games[0].files[0].size == len(data)


def test_later_part_found_first() -> None:
    '''A ROM that was loaded from two of its files MUST be one game, and prefer the one loaded from its primary file.'''
    reference = selection.SourceRef(path=Path('b'), format='x')
    first, primary = (
        selection.FoundROM(
            path=Path(path), source=Path('b'), location=Path('b'), paths=(), reference=reference, group='', name='', kind=GameKind.ROM,
        ) for path in ('a', 'b')
    )

    assert selection._unique_roms((first, primary)) == selection._unique_roms((primary, first)) == (primary,)


def test_dat_changed_before_scan(library: Library) -> None:
    '''A DAT that changed after it was loaded MUST stop the run.'''
    library.write('game', b'game')
    path = library.dat('dat', {'Game': {'item': b'game'}})
    collection, sources = library.collection()
    wait_for_new_timestamp(path)
    library.dat('dat', {'Another': {'item': b'another'}, 'Game': {'item': b'game'}})

    with pytest.raises(selection.DatChanged, match=r'dat\.dat changed during the scan') as info:
        selection.select_with_dats(collection, options=library.options(last_resort=True), sources=sources, choose_format=never_choose)

    assert info.value.path == path
    copy = pickle.loads(pickle.dumps(info.value))
    assert (type(copy), copy.path, str(copy)) == (selection.DatChanged, path, str(info.value))


@pytest.mark.parametrize('stage', ('match', 'assembly', 'unrelated'))
def test_dat_changed_during_scan(stage: str, library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A DAT that changes while ROMs are matched or games are assembled MUST stop the run, however it is noticed.'''
    from frit.core.dat.assembly import GameAssembler
    from frit.core.dat.base import SourceChanged

    library.write('game', b'game')
    path = library.dat('dat', {'Game': {'item': b'game'}})

    def change(*_args: object, **_kwargs: object) -> None:
        if stage != 'unrelated':
            wait_for_new_timestamp(path)
            library.dat('dat', {'Another': {}})
        raise SourceChanged('changed')

    if stage == 'match':
        for name in ('match_subject_filtered', 'match_subjects_filtered'):
            monkeypatch.setattr(DatabaseCollection, name, change)
    else:
        monkeypatch.setattr(GameAssembler, 'games', change)

    with pytest.raises(SourceChanged if stage == 'unrelated' else selection.DatChanged):
        library.select()


def test_unloadable_dats(library: Library) -> None:
    '''DATs that a worker cannot load MUST be an error for each ROM, but not for files that are skipped anyway.'''
    library.write('game.gb', synthetic_gb_rom(0))
    library.write('notes.txt', b'notes')
    path = library.dat('dat', {'Game': {'item': synthetic_gb_rom(0)}})
    collection, _ = library.collection()
    missing = DatSources(databases=((path.with_name('gone.dat'), 'logiqx-xml'),), skip_container_formats=(), mem_entries=None, disk_cache=None)

    with ThreadPoolExecutor(1) as executor:
        result = selection.select_with_dats(
            collection, options=library.options(last_resort=False), sources=missing, choose_format=never_choose, executor=executor,
        )

    assert [failure.path.name for failure in result.errors] == ['game.gb']
    assert library.skipped(result) == {'unrecognized': ['notes.txt']}


@pytest.mark.sandbox_unsafe
def test_workers(library: Library, get_test_data: Callable[[str], Path]) -> None:
    '''The result MUST be the same with worker processes, which MUST notice DATs that changed.'''
    nes = get_test_data('240pee.nes').read_bytes()
    disc = _write_disc(library.roms / 'disc')
    for index in range(20):
        library.write(f'{index:02}.dat', str(index % 7).encode())
    library.write('game.nes', nes)
    library.write('tied.bin', TIED)
    library.zip('set.zip', {name: name.encode() for name in ARCADE})
    path = library.dat('dat', {
        **{f'Game {index}': {'a': str(index).encode(), 'b': str(index + 1).encode()} for index in range(9)},
        'Headerless': {'a': nes[16:]}, 'Tied': {'tied': TIED}, 'Set': {name: name.encode() for name in ARCADE},
        'Disc': {f'Disc{ending}': data for ending, data in disc.items()} | {'Disc.ccd': b'other'},
    })

    def choose(path: Path, formats: tuple[str, ...], /) -> str:
        return formats[0]

    alone, detected = library.select(), library.detect(choose_format=choose)
    assert [game.kind for game in alone.games][-1] is GameKind.IMAGE
    assert len(alone.games) == 9
    assert set(alone.skipped) == {SkipReason.DUPLICATE, SkipReason.HEADER}

    with ProcessPoolExecutor(2) as executor:
        assert library.select(executor=executor) == alone
        assert library.detect(executor=executor, choose_format=choose) == detected

        collection, sources = library.collection()
        wait_for_new_timestamp(path)
        os.utime(path)

        with pytest.raises(selection.DatChanged):
            selection.select_with_dats(
                collection, options=library.options(last_resort=True), sources=sources, choose_format=choose, executor=executor,
            )


def test_archive_preference(library: Library) -> None:
    '''The files of an archive that can be copied MUST be preferred to files on disk, also for the files that are not skipped.'''
    library.dat('dat', {'Game': {'a': b'a', 'b': b'b'}})
    library.write('a', b'a')
    library.write('b', b'b')
    first = library.zip('1.zip', {'a': b'a', 'b': b'b'})
    second = library.zip('sub.zip', {'a': b'a', 'b': b'b'})
    seen: list[selection.SelectedGame] = []

    def find(game: selection.SelectedGame) -> tuple[Path, ...]:
        seen.append(game)
        return tuple(second / file.name for file in game.files)

    result = library.select(find_archive=find)
    assert library.files(result.games[0]) == {'a': 'sub.zip/a', 'b': 'sub.zip/b'}
    assert library.skipped(result) == {'duplicate': ['1.zip/a', '1.zip/b', 'a', 'b']}
    assert {source.path for source in seen[0].files[0].sources} == {library.roms / 'a', first / 'a', second / 'a'}
    assert library.files(library.select(find_archive=lambda _: None).games[0]) == {'a': 'a', 'b': 'b'}


def test_archive_preference_image(library: Library, get_test_data: Callable[[str], Path]) -> None:
    '''An archive with a disc image MUST be preferred to the loose files of the game only if it can be copied.'''
    data = get_test_data('dreamcast-synthetic.chd').read_bytes()
    chd = library.write('image.chd', data)
    views = [view for view in cast('Callable[[Path], ROM]', FORMAT_REGISTRY['sega-dreamcast-chd'])(chd).match_views if view.derivations]
    tracks = {f'track{index}.bin': view.data.read() for index, view in enumerate(views, 1)}
    chd.unlink()
    archive = library.zip('image.zip', {'Game.chd': data})
    library.dat('dat', {'Game': tracks})
    for name, track in tracks.items():
        library.write(f'loose/{name}', track)

    def find(game: selection.SelectedGame) -> tuple[Path, ...] | None:
        return (archive / 'Game.chd',) if game.kind is GameKind.IMAGE else None

    assert library.files(library.select(find_archive=find).games[0]) == {'Game.chd': 'image.zip/Game.chd'}
    assert set(library.files(library.select(find_archive=lambda _: None).games[0])) == set(tracks)

    # Without the loose files, there is only the image to ask for.
    shutil.rmtree(library.roms / 'loose')
    for archives in (find, lambda _: None):
        assert library.files(library.select(find_archive=archives).games[0]) == {'Game.chd': 'image.zip/Game.chd'}


def test_archive_preference_same_data(library: Library) -> None:
    '''Files with the same data MUST each come from their own path in an archive, none of which is then a duplicate.'''
    files = {'a': b'same', 'b': b'same'}
    library.dat('dat', {'Game': files})
    library.write('0', b'same')
    archive = library.zip('1.zip', files)
    result = library.select(find_archive=lambda game: tuple(archive / file.name for file in game.files))

    assert library.files(result.games[0]) == {'a': '1.zip/a', 'b': '1.zip/b'}
    assert library.skipped(result) == {'duplicate': ['0']}


SWAPPED = 'nintendo-64-byte-swapped'
NATIVE = 'nintendo-64-native'
CUE = 'sega-dreamcast-cue'
CHD = 'sega-dreamcast-chd'


def _described(game: selection.SelectedGame) -> tuple[GameKind, list[tuple[str, str | None, list[str]]]]:
    '''Return the kind of a game, and the name, target format, and names of the originals of its files.'''
    return game.kind, [(file.name, file.convert, [original.name for original in file.originals]) for file in game.files]


@pytest.fixture
def sheet(library: Library, get_test_data: Callable[[str], Path]) -> dict[str, bytes]:
    '''Write a CUE sheet, `disc.cue`, with five tracks to the library, and return its files.'''
    return write_dreamcast_sheet(get_test_data('dreamcast-synthetic.chd'), library.roms)


def test_convert_items(library: Library) -> None:
    '''A ROM with one file MUST be converted for each file of a game that needs it, and named after the game only if it is all there is.'''
    rom = synthetic_n64_rom(swapped=True)
    library.write('rom.v64', rom)
    library.write('more', b'more')
    library.dat('dat', {
        'Alone': {'sub/item.v64': rom}, 'Named': {'more': b'more', 'sub/item (v1.0).v64': rom, 'copy.bin': rom}, 'Other': {'more': b'more'},
    })
    result = library.select(convert={SWAPPED: NATIVE})

    assert [_described(game) for game in result.games] == [
        (GameKind.IMAGE, [('item.z64', NATIVE, ['sub/item.v64'])]),
        (GameKind.ITEMS, [
            ('more', None, []), ('sub/item (v1.0).z64', NATIVE, ['sub/item (v1.0).v64']), ('copy.z64', NATIVE, ['copy.bin']),
        ]),
        (GameKind.ITEMS, [('more', None, [])]),
    ]
    file = result.games[0].files[0]
    assert (file.size, file.digests, len(file.sources), file.sources[0].part) == (0, {}, 1, None)
    assert file.matched == file.originals[0].matched != frozenset()
    assert (result.skipped, [game.not_converted for game in result.games]) == ({}, [(), (), ()])
    assert [file.convert for game in library.select().games for file in game.files] == [None] * 5


def test_convert_extension(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The result of a conversion MUST get the extension that is preferred for its format.'''
    fmt = FORMAT_REGISTRY[NATIVE]
    rom = synthetic_n64_rom(swapped=True)
    library.write('rom.v64', rom)
    library.dat('dat', {'Game': {'item.v64': rom}})
    monkeypatch.setattr(FORMAT_REGISTRY._find(fmt), 'preferred_extension', '.n64')
    game, = library.select(convert={SWAPPED: NATIVE}).games
    assert _described(game) == (GameKind.IMAGE, [('item.n64', NATIVE, ['item.v64'])])


def test_convert_set(library: Library, sheet: dict[str, bytes]) -> None:
    '''A ROM with several files MUST be converted once, at the position of its first file, and named after its primary file.'''
    library.write('more', b'more')
    library.dat('dat', {'Game': {'more': b'more', **{f'x/{name}': data for name, data in sheet.items()}, 'z': b'more'}})
    game, = library.select(convert={CUE: CHD}).games

    assert _described(game) == (GameKind.ITEMS, [('more', None, []), ('x/disc.chd', CHD, [f'x/{name}' for name in sheet]), ('z', None, [])])
    assert set(game.paths) == {library.roms / 'more', *(library.roms / name for name in sheet)}


@pytest.mark.parametrize('archived', (False, True))
def test_convert_whole_set(archived: bool, library: Library) -> None:
    '''A whole set, of which no file is the primary one, MUST be converted once, and named after the first of its files in the game.'''
    files = {name: name.encode() for name in ARCADE}
    if archived:
        library.zip('set.zip', files)
    else:
        for name, data in files.items():
            library.write(f'set/{name}', data)
    library.write('more', b'more')
    library.dat('dat', {'Game': {'more': b'more', **{f'x/{name}': data for name, data in files.items()}}})
    game, = library.select(convert={'arcade': NATIVE}).games

    names = [f'x/{name}' for name in files]
    assert _described(game) == (GameKind.ITEMS, [('more', None, []), (f'{names[0].rpartition(".")[0]}.z64', NATIVE, names)])


def test_convert_set_with_copies(library: Library, sheet: dict[str, bytes]) -> None:
    '''The files of a ROM that is converted MUST be preferred to others with the same data, which are then duplicates.'''
    names = list(sheet)
    library.write('a copy', sheet[names[0]])
    library.dat('dat', {'Game': {**sheet, 'more': b'more'}})
    library.write('more', b'more')
    result = library.select(convert={CUE: CHD})

    assert result.games[0].files[0].originals[0].sources[0].path == library.roms / names[0]
    assert library.skipped(result) == {'duplicate': ['a copy']}


def test_convert_same_tracks(library: Library, sheet: dict[str, bytes]) -> None:
    '''A ROM MUST be converted if the game lists one of its files for several of them that have the same data.'''
    names = [name for name in sheet if name.endswith('.trk')]
    data = {**sheet, names[1]: sheet[names[3]]}
    library.write(names[1], data[names[1]])
    library.write('more', b'more')
    library.dat('dat', {'Game': {**data, 'more': b'more'}})
    game, = library.select(convert={CUE: CHD}).games

    assert [file.convert for file in game.files] == [CHD, None]
    assert game.not_converted == ()


def test_not_converted(library: Library, sheet: dict[str, bytes]) -> None:
    '''If a game does not use all files of a ROM, they MUST be copied, and the ROM MUST be listed once.'''
    library.write('more', b'more')
    names = list(sheet)
    library.dat('dat', {'Part': {**{name: sheet[name] for name in names[:2]}, 'more': b'more'}})
    game, = library.select(convert={CUE: CHD}).games

    assert _described(game) == (GameKind.ITEMS, [(names[0], None, []), (names[1], None, []), ('more', None, [])])
    assert game.not_converted == (library.roms / 'disc.cue',)
    assert library.select().games[0].not_converted == ()


def test_convert_with_sheet(library: Library) -> None:
    '''The names of the files in a sheet MUST stay fixed beside a converted ROM, whose name is not.'''
    rom = synthetic_n64_rom(swapped=True)
    library.write('rom.v64', rom)
    library.write('list', b'list')
    library.write('data', b'data')
    library.dat('dat', {'Game': {'disc.cue': b'list', 'track.bin': b'data', 'rom.v64': rom}})

    game, = library.select(convert={SWAPPED: NATIVE}).games
    assert [(file.name, file.fixed) for file in game.files] == [('disc.cue', False), ('track.bin', True), ('rom.z64', False)]


def test_convert_disk(library: Library, get_test_data: Callable[[str], Path]) -> None:
    '''A MAME disk MUST be converted like any other ROM, and keep the note that only its header was compared.'''
    shutil.copyfile(get_test_data('chd-raw.chd'), library.roms / 'x.chd')
    library.write('1', b'1')
    sha1 = bytes.fromhex('6c96e06d b071f85d a8bb601b e46c1e67 974a65c5').hex()
    library.dat('dat', {'game': {'v1.5': sha1, 'rom': b'1'}})
    game, = library.select(convert={'unknown-chd': 'unknown-iso9660'}).games
    disk = next(file for file in game.files if file.convert)

    assert disk.name.startswith('v1.5.')
    assert (disk.disk, disk.header_only, disk.originals[0].disk) == (False, True, True)


def test_convert_image(library: Library, get_test_data: Callable[[str], Path]) -> None:
    '''A disc image that is used whole MUST be converted, with and without DATs.'''
    chd = library.roms / 'image.chd'
    shutil.copyfile(get_test_data('dreamcast-synthetic.chd'), chd)
    views = [view for view in cast('Callable[[Path], ROM]', FORMAT_REGISTRY[CHD])(chd).match_views if view.derivations]
    library.dat('dat', {'Game': {f'{index}.bin': view.data.read() for index, view in enumerate(views)}})

    game, = library.select(convert={CHD: CUE}).games
    assert _described(game) == (GameKind.IMAGE, [('Game.cue', CUE, ['image.chd'])])
    game, = library.detect(convert={CHD: CUE}).games
    assert _described(game) == (GameKind.IMAGE, [('image.cue', CUE, ['image.chd'])])
    assert library.detect(convert={CUE: CHD}).games[0].files[0].convert is None


@pytest.mark.parametrize('position', (0, 1, None))
def test_convert_tied(position: int | None, library: Library) -> None:
    '''A format MUST be asked for if one of the tied ones is to be converted, even if the matches are the same in all of them.'''
    formats = _tied_formats(library)
    library.dat('dat', {'Game': {'item': TIED}})
    asked: list[tuple[str, ...]] = []

    def choose(path: Path, tied: tuple[str, ...], /) -> str:
        asked.append(tied)
        return tied[-1]

    # Which format the ROM would be converted to does not matter for the choice.
    game, = library.select(choose_format=choose, convert={SWAPPED if position is None else formats[position]: NATIVE}).games
    assert asked == ([] if position is None else [formats])
    assert (game.files[0].sources[0].format, game.files[0].convert) == (formats[0 if position is None else -1], None)


def test_convert_tied_unusable(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    '''No format MUST be asked for if the ROM can only be loaded in one of the tied formats.'''
    def fail(self: ROM) -> tuple[Path, ...]:
        raise FRITException('broken')

    first, *others = _tied_formats(library)
    for fmt in others:
        monkeypatch.setattr(FORMAT_REGISTRY[fmt], 'secondary_paths', property(fail))
    library.dat('dat', {'Game': {'item': TIED}})
    game, = library.select(convert={first: NATIVE}, last_resort=False).games
    assert game.files[0].convert == NATIVE


def test_convert_no_archive_copy(library: Library) -> None:
    '''An archive MUST NOT be copied if the ROM in it is to be converted.'''
    rom = synthetic_n64_rom(swapped=True)
    library.zip('Game.zip', {'item.v64': rom})
    library.dat('dat', {'Game': {'item.v64': rom}})
    packer = Packer(archive_format('zip', {}), copy=CopyContainers.ALWAYS)
    assert packer.find_copy(library.select().games[0].files, (PurePosixPath('item.v64'),)) is not None
    assert packer.find_copy(library.select(convert={SWAPPED: NATIVE}).games[0].files, (PurePosixPath('item.v64'),)) is None


def test_token_values(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The values of the tokens MUST come from the entry and the DAT, and MUST only be determined if they are asked for.'''
    library.write('a', b'1')
    digest = hashlib.sha1(b'1', usedforsecurity=False).hexdigest()
    (library.dats / 'dat.dat').write_text(
        '<?xml version="1.0"?><datafile><header><name>D</name><description>About</description><version>1.2</version><date> </date></header>'
        '<game name="G (USA, Europe) (Beta)"><category>Games</category><category>Demos</category>'
        f'<rom name="g" size="1" sha1="{digest}"/></game></datafile>', encoding='utf-8',
    )
    (game,) = library.select(tokens=tuple(PathToken), dat_file_names=('file',)).games

    assert dict(game.token_values) == {
        PathToken.DAT_FILE_NAME: ('file',),
        PathToken.DAT_DESCRIPTION: ('About',),
        PathToken.DAT_VERSION: ('1.2',),
        PathToken.REGION: ('USA', 'EUR'),
        PathToken.LANGUAGE: ('EN',),
        PathToken.TYPE: ('Beta',),
        PathToken.CATEGORY: ('Games', 'Demos'),
    }

    (game,) = library.select(tokens=(PathToken.DAT_FILE_NAME, PathToken.REGION)).games
    assert dict(game.token_values) == {PathToken.REGION: ('USA', 'EUR')}

    for name in ('entry_regions', 'entry_languages', 'entry_type'):
        monkeypatch.setattr(selection, name, lambda _: pytest.fail('The value is not needed'))

    (game,) = library.select(tokens=(PathToken.CATEGORY,)).games
    assert dict(game.token_values) == {PathToken.CATEGORY: ('Games', 'Demos')}
    assert library.select().games[0].token_values == {}


def test_token_values_without_dat(library: Library) -> None:
    '''Without a DAT, the values MUST come from the name of the game, and there MUST be none that need a DAT.'''
    library.write('G (Japan) (Proto).gb', synthetic_gb_rom(0))
    (game,) = library.detect(tokens=tuple(PathToken)).games
    assert dict(game.token_values) == {PathToken.REGION: ('JPN',), PathToken.LANGUAGE: ('JA',), PathToken.TYPE: ('Prototype',)}


def _package(library: Library, name: str) -> tuple[bytes, Path]:
    '''Write a DOSBox Pure package and its overlay, returning the data of the package and the path of the overlay.'''
    library.zip(f'{name}.dosc', {'SAVE.DAT': b'save'})
    return library.zip(f'{name}.dosz', {'GAME.EXE': name.encode()}).read_bytes(), library.roms / f'{name}.dosc'


@pytest.fixture
def auxiliaries(library: Library, monkeypatch: pytest.MonkeyPatch) -> dict[str, list[Path | str]]:
    '''Return a map from the names of files without a format to their auxiliary files, by names in `roms` or as paths.'''
    files: dict[str, list[Path | str]] = {}

    def find(rom: ROM) -> tuple[AuxiliaryFile, ...]:
        return tuple(AuxiliaryFile(path=library.roms / path, role=AuxiliaryRole.OTHER) for path in files.get(rom.primary_path.name, ()))

    monkeypatch.setattr(FORMAT_REGISTRY['unknown-raw'], '_auxiliary_files', find)
    return files


def _auxiliary_names(game: selection.SelectedGame) -> list[str]:
    return [str(item.rel_dir / item.source_name) for item in game.auxiliary_files]


def test_auxiliary_files(library: Library) -> None:
    '''The auxiliary files of a ROM MUST be attached to its game, and MUST stay skipped until the game is planned.'''
    data, overlay = _package(library, 'sub/Pack')
    library.dat('dat', {'Game': {'Game.dosz': data}})
    result = library.select()
    game, = result.games
    item, = game.auxiliary_files

    assert (item.source.path, item.source.contained, item.source.part, item.source.rom_path) == (overlay, False, None, None)
    assert _read(item.source) == overlay.read_bytes()
    assert (item.size, item.rel_dir, item.source_name) == (overlay.stat().st_size, PurePosixPath(), 'Pack.dosc')
    assert (item.matches_rom_stem, item.extension, item.owner_file_index) == (True, '.dosc', 0)
    assert library.skipped(result) == {'unmatched': ['sub/Pack.dosc']}
    assert (game.auxiliary_skipped_paths, game.auxiliary_warnings) == ((), ())
    assert overlay not in game.paths


@pytest.mark.parametrize('tokens', (('none',), ('-dosc',), ('patch',)))
def test_auxiliary_filter(tokens: tuple[str, ...], library: Library) -> None:
    '''Files that the filter does not select MUST only be skipped like other files.'''
    data, _ = _package(library, 'Pack')
    library.dat('dat', {'Game': {'Game.dosz': data}})
    result = library.select(aux_filter=parse_auxiliary_files(tokens))
    game, = result.games

    assert (game.auxiliary_files, game.auxiliary_skipped_paths, game.auxiliary_warnings) == ((), (), ())
    assert library.skipped(result) == {'unmatched': ['Pack.dosc']}


@pytest.mark.parametrize('case', ('selected', 'filtered', 'incomplete'))
def test_auxiliary_file_in_dat(case: str, library: Library) -> None:
    '''A file that matches a DAT MUST NOT be an auxiliary file, even if the entry is not selected.'''
    data, overlay = _package(library, 'Pack')
    items: dict[str, bytes | str] = {'overlay': overlay.read_bytes()}
    if case == 'incomplete':
        items['gone'] = b'gone'
    library.dat('dat', {'Game': {'Game.dosz': data}, 'Out': items})
    result = library.select(entry_filter=build_filter(filter_regex_exclude=['Out']) if case == 'filtered' else None)

    assert [game.name for game in result.games] == (['Game', 'Out'] if case == 'selected' else ['Game'])
    assert not any(game.auxiliary_files or game.auxiliary_skipped_paths for game in result.games)
    assert library.skipped(result) == ({} if case == 'selected' else {case: ['Pack.dosc']})


def test_detected_auxiliary_file(library: Library, auxiliaries: dict[str, list[Path | str]]) -> None:
    '''Without DATs, a file MUST be an auxiliary file only if no format but the fallback recognizes it.'''
    _package(library, 'Pack')
    library.write('rom', b'rom')
    library.write('notes', b'notes')
    auxiliaries['rom'] = ['notes', 'Pack.dosc']
    games = {game.files[0].name: game for game in library.detect(last_resort=True).games}

    assert {name: _auxiliary_names(game) for name, game in games.items()} == {
        'Pack.dosc': [], 'Pack.dosz': [], 'rom': ['notes'], 'notes': [],
    }


def test_unselected_auxiliary_files(library: Library) -> None:
    '''Only the ROM that supplies the data of a game MUST supply its auxiliary files.'''
    data, first = _package(library, 'a/Pack')
    _package(library, 'unused/Other')
    library.write('b/Pack.dosz', data)
    shutil.copyfile(first, library.roms / 'b' / 'Pack.dosc')
    library.dat('dat', {'Game': {'Game.dosz': data}})
    result = library.select()

    assert [item.source.path for item in result.games[0].auxiliary_files] == [first]
    assert library.skipped(result) == {
        'duplicate': ['b/Pack.dosz'], 'unmatched': ['a/Pack.dosc', 'b/Pack.dosc', 'unused/Other.dosc', 'unused/Other.dosz'],
    }


def test_auxiliary_owners(library: Library, auxiliaries: dict[str, list[Path | str]]) -> None:
    '''Each auxiliary file MUST refer to the first file that its ROM supplies, also if this ROM supplies several.'''
    for name in ('x', 'y', 'x.txt', 'y.txt'):
        library.write(name, name.encode())
    auxiliaries.update({'x': ['x.txt'], 'y': ['y.txt']})
    library.dat('dat', {'Game': {'one': b'x', 'two': b'y', 'three': b'y'}})
    game, = library.select().games

    assert [(item.source_name, item.owner_file_index) for item in game.auxiliary_files] == [('x.txt', 0), ('y.txt', 1)]


def test_contained_auxiliary_files(library: Library, auxiliaries: dict[str, list[Path | str]]) -> None:
    '''Files in the archive of a ROM MUST be usable if they are in its folder, and those beside the archive as well.'''
    archive = library.zip('set.zip', {'in/rom': b'rom', 'in/deep/rom.txt': b'text', 'in/dir/': b'', 'top.txt': b'top'})
    other = library.zip('other.zip', {'other.txt': b'other'})
    beside = library.write('beside.txt', b'beside')
    left_out = {archive / 'in/dir', archive / 'in/gone', archive / 'top.txt', other / 'other.txt'}
    auxiliaries['rom'] = [archive / 'in/deep/rom.txt', beside, *left_out]
    library.dat('dat', {'Game': {'item': b'rom'}})
    game, = library.select().games

    assert [(str(item.rel_dir), item.source_name, item.source.contained, item.size) for item in game.auxiliary_files] == [
        ('deep', 'rom.txt', True, 4), ('.', 'beside.txt', False, 6),
    ]
    assert [_read(item.source) for item in game.auxiliary_files] == [b'text', b'beside']
    assert [item.matches_rom_stem for item in game.auxiliary_files] == [True, False]
    assert set(game.auxiliary_skipped_paths) == left_out
    assert len(game.auxiliary_warnings) == 4


def test_auxiliary_files_elsewhere(library: Library, auxiliaries: dict[str, list[Path | str]]) -> None:
    '''Files outside of the source or the folder of the ROM MUST be left out with a warning, and folders below it MUST be kept.'''
    library.write('sub/rom', b'rom')
    library.write('sub/deep/er/a.txt', b'a')
    library.write('b.txt', b'b')
    outside = library.roms.parent / 'c.txt'
    outside.write_bytes(b'c')
    auxiliaries['rom'] = ['sub/deep/er/a.txt', 'sub/../sub/deep/../deep/er/a.txt', 'b.txt', outside]
    library.dat('dat', {'Game': {'item': b'rom'}})
    game, = library.select().games

    assert _auxiliary_names(game) == ['deep/er/a.txt', 'deep/er/a.txt']
    assert game.auxiliary_skipped_paths == (library.roms / 'b.txt', outside)
    assert all('It is not in' in warning for warning in game.auxiliary_warnings)


def test_linked_auxiliary_files(library: Library, auxiliaries: dict[str, list[Path | str]]) -> None:
    '''The folder of a file MUST be the one it is given by, even if it is a link, unless this leads out of the source.'''
    require_symlinks(library.roms.parent)
    library.write('sub/rom', b'rom')
    library.write('sub/real/a.txt', b'a')
    outside = library.roms.parent / 'outside'
    outside.mkdir()
    (outside / 'b.txt').write_bytes(b'b')
    for name, folder in (('sub/link', library.roms / 'sub' / 'real'), ('sub/out', outside)):
        (library.roms / name).symlink_to(folder, target_is_directory=True)
    (library.roms.parent / 'again').symlink_to(library.roms / 'sub', target_is_directory=True)
    auxiliaries['rom'] = ['sub/link/a.txt', 'sub/out/b.txt', library.roms.parent / 'again' / 'real' / 'a.txt']
    library.dat('dat', {'Game': {'item': b'rom'}})
    game, = library.select().games

    assert _auxiliary_names(game) == ['link/a.txt', 'real/a.txt']
    assert game.auxiliary_skipped_paths == (library.roms / 'sub/out/b.txt',)


def test_unusable_auxiliary_files(library: Library, auxiliaries: dict[str, list[Path | str]]) -> None:
    '''Paths that are not regular files MUST be left out with a warning, but only if the ROM is used for a game.'''
    library.write('rom', b'rom')
    library.write('other', b'other')
    (library.roms / 'folder').mkdir()
    auxiliaries.update({'rom': ['folder', 'gone'], 'other': ['gone']})
    library.dat('dat', {'Game': {'item': b'rom'}})
    game, = library.select().games

    assert game.auxiliary_files == ()
    assert game.auxiliary_skipped_paths == (library.roms / 'folder', library.roms / 'gone')
    assert 'not a regular file' in game.auxiliary_warnings[0]
    assert len(game.auxiliary_warnings) == 2


def test_auxiliary_pipe(library: Library, auxiliaries: dict[str, list[Path | str]]) -> None:
    '''A named pipe MUST be left out without being opened.'''
    require_named_pipes(library.roms.parent)
    library.write('rom', b'rom')
    os.mkfifo(library.roms / 'pipe')
    auxiliaries['rom'] = ['pipe']
    library.dat('dat', {'Game': {'item': b'rom'}})
    game, = library.select().games

    assert (game.auxiliary_files, game.auxiliary_skipped_paths) == ((), (library.roms / 'pipe',))


def test_failing_auxiliary_files(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    '''An error of a format that looks for auxiliary files MUST be a warning, and MUST NOT affect the ROM.'''
    def fail(self: ROM) -> tuple[AuxiliaryFile, ...]:
        raise KeyError('broken')

    path = library.write('rom', b'rom')
    library.dat('dat', {'Game': {'item': b'rom'}})
    monkeypatch.setattr(FORMAT_REGISTRY['unknown-raw'], '_auxiliary_files', fail)
    result = library.select()

    assert (result.errors, result.games[0].auxiliary_skipped_paths) == ((), ())
    warning, = result.games[0].auxiliary_warnings
    assert warning.startswith(f'The auxiliary files of {path} are not copied')


def test_auxiliary_files_of_converted_rom(library: Library) -> None:
    '''The auxiliary files of a ROM that is converted MUST be left out with a warning.'''
    data = synthetic_n64_rom(swapped=True)
    library.write('rom.v64', data)
    patch = library.write('rom.ips', IPSPatch.generate(BytesIO(data), BytesIO(data[:-1] + b'?')))
    library.dat('dat', {'Game': {'item.v64': data}})
    selected = parse_auxiliary_files(('all',))

    game, = library.select(autopatch=False, aux_filter=selected).games
    assert [item.source.path for item in game.auxiliary_files] == [patch]

    game, = library.select(autopatch=False, aux_filter=selected, convert={SWAPPED: NATIVE}).games
    assert (game.auxiliary_files, game.auxiliary_skipped_paths) == ((), (patch,))
    assert 'converted' in game.auxiliary_warnings[0]


def test_auxiliary_fingerprints(library: Library) -> None:
    '''The state of an auxiliary file MUST be recorded separately, so that a change to it does not affect the ROM.'''
    data, overlay = _package(library, 'Pack')
    library.dat('dat', {'Game': {'Game.dosz': data}})
    game, = library.select().games
    wait_for_new_timestamp(overlay)
    overlay.write_bytes(b'changed')

    assert path_dependencies_unchanged(game.files[0].sources[0].fingerprints)
    assert not path_dependencies_unchanged(game.auxiliary_files[0].source.fingerprints)


@pytest.mark.parametrize('packed', (True, False))
def test_auxiliary_files_of_set(packed: bool, library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The auxiliary files of a whole set MUST be those that are not part of it, in folders relative to the set or its archive.'''
    if packed:
        path = library.zip('set.zip', {name: name.encode() for name in ARCADE})
    else:
        path = library.roms / 'set'
        for name in ARCADE:
            library.write(f'set/{name}', name.encode())
    notes = library.write('docs/notes.txt' if packed else 'set/docs/notes.txt', b'notes')
    fmt = cast('type[ROM]', FORMAT_REGISTRY['arcade'])
    monkeypatch.setattr(fmt, '_auxiliary_files', lambda self: (AuxiliaryFile(path=notes, role=AuxiliaryRole.OTHER),))

    found, = selection._load(path, (fmt,), library.options(last_resort=False), None, AuxiliaryFilter()).auxiliaries
    assert (found.anchor_dir, selection._rel_dir(found, library.roms)) == (library.roms if packed else path, PurePosixPath('docs'))
    # Every file in the folder of a set is part of it.
    game = next(game for game in library.detect().games if game.kind is GameKind.SET)
    assert _auxiliary_names(game) == (['docs/notes.txt'] if packed else [])


def test_auxiliary_file_with_other_case(library: Library) -> None:
    '''A file that a ROM refers to with other case MUST be known by the path that the scan found.'''
    path = library.write('a.txt', b'a')
    other, missing, source = (library.roms / name for name in ('A.TXT', 'B.TXT', 'rom'))
    if not other.exists():
        os.link(path, other)
    found = tuple(
        selection._FoundAuxiliary(
            path=each, role=AuxiliaryRole.OTHER, size=1, contained=False, fingerprints=(), anchor_dir=library.roms, source_name=each.name,
            matches_rom_stem=False, extension='.TXT',
        ) for each in (other, missing)
    )
    reference = selection.SourceRef(path=source, format='raw')
    rom = selection.FoundROM(
        path=source, source=source, location=source, paths=(source,), reference=reference, group='', name='rom', kind=GameKind.ROM,
        auxiliaries=found,
    )
    file = selection.SelectedFile(name='rom', size=1, sources=(reference,))
    game = selection.SelectedGame(group='', name='rom', kind=GameKind.ROM, files=(file,))

    known = (path, library.roms / 'b.txt')
    for regular, expected in (((), [path, missing]), ((path,), [missing])):
        bound = selection._AuxiliaryBinder(library.roms, regular, known).bind(game, ((None, rom),))
        assert [item.source.path for item in bound.auxiliary_files] == expected


def test_tied_auxiliary_files(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A format MUST be asked for if the auxiliary files differ and the data matches, and only then.'''
    formats = _tied_formats(library)
    notes = library.write('notes.txt', b'notes')
    fmt = FORMAT_REGISTRY[formats[1]]
    monkeypatch.setattr(fmt, '_auxiliary_files', lambda self: (AuxiliaryFile(path=notes, role=AuxiliaryRole.OTHER),))
    library.dat('dat', {'Other': {'other': b'other'}})
    assert library.select().games == ()

    library.dat('dat', {'Game': {'item': TIED}})
    for index, expected in enumerate(([], ['notes.txt'])):
        game, = library.select(choose_format=lambda path, tied, index=index: tied[index]).games
        assert _auxiliary_names(game) == expected


CCI: Final = 'nintendo-3ds-cci'
ZCCI: Final = 'nintendo-3ds-zcci'
GBA_USED: Final = 0x8000
GBA_SIZE: Final = 0x20000
CCI_SIZE: Final = 0x80000


def _gba(size: int = GBA_USED) -> bytes:
    '''Return a GBA ROM that is padded with 0xFF up to the given size.'''
    return (synthetic_gba_rom(0x4000) + b'\x5a' * (GBA_USED - 0x4000)).ljust(size, b'\xff')


@pytest.fixture
def cci(library: Library, monkeypatch: pytest.MonkeyPatch) -> bytes:
    '''Return a trimmed CCI, whose full dump is listed by the DAT `dat` as `Game.cci`.'''
    small_3ds_cartridges(monkeypatch, CCI_SIZE)
    data = synthetic_cci(CCI_SIZE)
    library.dat('dat', {'Game': {'item.cci': data.ljust(CCI_SIZE, b'\xff')}})
    return data


def _zcci(library: Library, name: str, data: bytes) -> Path:
    '''Write a CCI to `roms` as a ZCCI.'''
    return write_zcci(library.roms / name, data)


@pytest.mark.parametrize('untrim', (True, False))
@pytest.mark.parametrize('archived', (False, True))
def test_trimmed(archived: bool, untrim: bool, library: Library) -> None:
    '''A trimmed ROM MUST supply its full dump, or the whole file as it is, with its own size and no hashes to compare it with.'''
    library.dat('dat', {'Game': {'game.gba': _gba(GBA_SIZE)}})
    if archived:
        library.zip('rom.zip', {'rom.gba': _gba()})
    else:
        library.write('rom.gba', _gba())
    result = library.select(untrim=untrim)
    game, = result.games
    file, = game.files

    assert (game.kind, file.name, file.convert, file.matched) == (GameKind.ITEMS, 'game.gba', None, {'sha1'})
    assert _read(file.sources[0]) == _gba(GBA_SIZE if untrim else GBA_USED)
    if untrim:
        assert (file.size, set(file.digests), file.trim_result) == (GBA_SIZE, {'sha1'}, TrimResult.UNTRIMMED)
        assert file.sources[0].part == f'untrimmed-{GBA_SIZE}-ff'
    else:
        assert (file.size, file.digests, file.trim_result) == (GBA_USED, {}, TrimResult.KEPT)
        assert file.sources[0].part is None
    assert library.skipped(result) == {}


@pytest.mark.parametrize('trimmed_archived', (False, True))
@pytest.mark.parametrize('archive_copies', (False, True))
def test_trimmed_preference(archive_copies: bool, trimmed_archived: bool, library: Library) -> None:
    '''The option MUST decide between a trimmed and a full copy, even if the other one is loose or in an archive that can be copied.'''
    library.dat('dat', {'Game': {'game.gba': _gba(GBA_SIZE)}})
    names = {}
    for kind, data in (('trimmed', _gba()), ('full', _gba(GBA_SIZE))):
        if (kind == 'trimmed') is trimmed_archived:
            library.zip(f'{kind}.zip', {'game.gba': data})
            names[kind] = f'{kind}.zip/game.gba'
        else:
            library.write(f'{kind}.gba', data)
            names[kind] = f'{kind}.gba'

    packer = Packer(archive_format('zip', {}), copy=CopyContainers.ALWAYS)

    def find(game: selection.SelectedGame) -> tuple[Path, ...] | None:
        source = packer.find_copy(game.files, (PurePosixPath('game.gba'),))
        return None if source is None else (source.path / 'game.gba',)

    for untrim, used, other in ((True, 'full', 'trimmed'), (False, 'trimmed', 'full')):
        result = library.select(untrim=untrim, find_archive=find if archive_copies else None)
        file, = result.games[0].files
        assert library.files(result.games[0]) == {'game.gba': names[used]}
        assert (file.size, file.trim_result) == ((GBA_SIZE, None) if untrim else (GBA_USED, TrimResult.KEPT))
        assert library.skipped(result) == {'duplicate': [names[other]]}


@pytest.mark.parametrize('untrim', (True, False))
def test_differently_trimmed_copies(untrim: bool, library: Library) -> None:
    '''Sources of a kept file MUST all have its size, while the full dump can come from any of them.'''
    library.dat('dat', {'Game': {'game.gba': _gba(GBA_SIZE)}})
    library.write('a.gba', _gba())
    library.write('b.gba', _gba(GBA_USED + 0x100))
    library.write('c.gba', _gba())
    file, = library.select(untrim=untrim).games[0].files

    assert [source.path.name for source in file.sources] == (['a.gba', 'b.gba', 'c.gba'] if untrim else ['a.gba', 'c.gba'])
    assert {len(_read(source)) for source in file.sources} == {file.size}


@pytest.mark.parametrize('untrim', (True, False))
def test_partly_trimmed_game(untrim: bool, library: Library) -> None:
    '''The option MUST apply to each file of a game on its own.'''
    other = synthetic_gb_rom(0)
    library.dat('dat', {'Game': {'a.gba': _gba(GBA_SIZE), 'b.gb': other}})
    library.write('rom.gba', _gba())
    library.write('rom.gb', other)
    files = library.select(untrim=untrim).games[0].files

    assert [file.name for file in files] == ['a.gba', 'b.gb']
    assert [file.trim_result for file in files] == [TrimResult.UNTRIMMED if untrim else TrimResult.KEPT, None]
    assert [len(_read(file.sources[0])) for file in files] == [GBA_SIZE if untrim else GBA_USED, len(other)]


PADDED: Final = f'untrimmed-{CCI_SIZE}-ff'


@pytest.mark.parametrize(('stored', 'convert', 'untrim', 'expected'), (
    (CCI, None, True, ('item.cci', None, PADDED)),
    (CCI, None, False, ('item.cci', None, None)),
    (CCI, ZCCI, True, ('item.zcci', ZCCI, PADDED)),
    (CCI, ZCCI, False, ('item.zcci', ZCCI, None)),
    (ZCCI, None, True, ('Game.zcci', ZCCI, PADDED)),
    (ZCCI, None, False, ('rom.zcci', None, None)),
    (ZCCI, CCI, True, ('Game.cci', CCI, PADDED)),
    (ZCCI, CCI, False, ('Game.cci', CCI, None)),
))
def test_trimmed_conversion(
    stored: str, convert: str | None, untrim: bool, expected: tuple[str, str | None, str | None], library: Library, cci: bytes,
) -> None:
    '''What is written for a trimmed cartridge image MUST follow from its format, the conversion, and the option.'''
    if stored == CCI:
        library.write('rom.cci', cci)
    else:
        _zcci(library, 'rom.zcci', cci)

    result = library.select(untrim=untrim, convert={} if convert is None else {stored: convert})
    file, = result.games[0].files
    assert (file.name, file.convert, file.sources[0].part) == expected
    assert file.trim_result is (TrimResult.UNTRIMMED if untrim else TrimResult.KEPT)
    assert file.sources[0].path == library.roms / f'rom.{"cci" if stored == CCI else "zcci"}'
    assert library.skipped(result) == {}


def _with_footer(data: bytes, size: int) -> bytes:
    '''Return a trimmed ROM with the footer that Rom Weaver adds to it, given the size of the full dump, which ends in 0xFF.'''
    return data + Footer(padding_byte=0xff, removed=size - len(data)).to_bytes()


CCI_RWT: Final = f'{CCI}-rom-weaver-trimmed'
ZCCI_RWT: Final = f'{ZCCI}-rom-weaver-trimmed'
#: How a file with a footer is written, by its format, the conversions as given by run_manage(), and the option:
#: its extension, the format it is converted to, whether its part is that of the full dump, and whether it counts as not converted.
FOOTER_CASES: Final[tuple[tuple[str, dict[str, str], bool, tuple[str, str | None, bool, bool]], ...]] = (
    (CCI_RWT, {}, True, ('.cci', None, True, False)),
    (CCI_RWT, {}, False, ('.cci', None, False, False)),
    (ZCCI_RWT, {}, True, ('.zcci', ZCCI, False, False)),
    (ZCCI_RWT, {}, False, ('.zcci', None, False, False)),
    (CCI_RWT, {CCI: ZCCI, CCI_RWT: ZCCI}, True, ('.zcci', ZCCI, False, False)),
    (CCI_RWT, {CCI: ZCCI}, False, ('.cci', None, False, True)),
    (ZCCI_RWT, {ZCCI: CCI, ZCCI_RWT: CCI}, True, ('.cci', CCI, False, False)),
    (ZCCI_RWT, {ZCCI: CCI}, False, ('.zcci', None, False, True)),
    (CCI_RWT, {CCI_RWT: CCI}, False, ('.cci', CCI, False, False)),
    (ZCCI_RWT, {ZCCI_RWT: ZCCI}, False, ('.zcci', ZCCI, False, False)),
)


@pytest.mark.parametrize('with_dat', (True, False))
@pytest.mark.parametrize(('stored', 'convert', 'untrim', 'expected'), FOOTER_CASES)
def test_footer(
    stored: str, convert: dict[str, str], untrim: bool, expected: tuple[str, str | None, bool, bool], with_dat: bool,
    library: Library, cci: bytes,
) -> None:
    '''What is written for a file with the footer of Rom Weaver MUST NOT depend on a DAT, except for whether it is verified.'''
    data = _with_footer(cci, CCI_SIZE)
    path = library.write('rom.cci', data) if stored == CCI_RWT else _zcci(library, 'rom.zcci', data)
    result = library.select(untrim=untrim, convert=convert) if with_dat else library.detect(untrim=untrim, convert=convert)
    game, = result.games
    file, = game.files
    source = file.sources[0]
    extension, target, full, not_converted = expected

    assert (PurePosixPath(file.name).suffix, file.convert, source.path) == (extension, target, path)
    assert source.part == ((PADDED if with_dat else 'data') if full else None)
    assert game.not_converted == ((path,) if not_converted else ())
    if full:
        assert (file.size, _read(source)) == (CCI_SIZE, cci.ljust(CCI_SIZE, b'\xff'))
    if full or target is not None:
        assert file.trim_result is (TrimResult.UNTRIMMED if with_dat else TrimResult.UNVERIFIED)
    else:
        assert (file.trim_result, file.size) == (TrimResult.KEPT, path.stat().st_size)
    assert library.skipped(result) == {}


@pytest.mark.parametrize('untrim', (True, False))
def test_footer_of_cartridge(untrim: bool, library: Library) -> None:
    '''The full dump of a ROM that can be patched MUST match a DAT as well.'''
    data = _with_footer(_gba(), GBA_SIZE)
    library.dat('dat', {'Game': {'game.gba': _gba(GBA_SIZE)}})
    library.write('rom.gba', data)
    file, = library.select(untrim=untrim).games[0].files
    assert file.trim_result is (TrimResult.UNTRIMMED if untrim else TrimResult.KEPT)
    assert _read(file.sources[0]) == (_gba(GBA_SIZE) if untrim else data)


def test_footer_with_unknown_converter(library: Library, cci: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The full dump MUST be converted if the target format does not support files with a footer.'''
    library.write('rom.cci', _with_footer(cci, CCI_SIZE))
    meta = cast('type[ROM]', FORMAT_REGISTRY[ZCCI]).META
    monkeypatch.setattr(FORMAT_REGISTRY[ZCCI], 'META', replace(meta, converter=ROMConverter({CCI: lambda *_: None})))
    convert = {CCI: ZCCI, CCI_RWT: ZCCI}

    assert library.select(convert=convert).games[0].files[0].sources[0].part == PADDED
    assert library.detect(convert=convert).games[0].files[0].sources[0].part == 'data'


def test_listed_with_footer(library: Library, cci: bytes) -> None:
    '''A file with a footer that a DAT lists as it is MUST be copied unchanged.'''
    data = _with_footer(cci, CCI_SIZE)
    library.dat('dat', {'Game': {'item.cci': data}})
    library.write('rom.cci', data)
    file, = library.select().games[0].files
    assert (file.sources[0].part, file.convert, file.trim_result, file.size) == (None, None, None, len(data))


def test_trimmed_image_preference(library: Library, cci: bytes) -> None:
    '''A trimmed ZCCI and a full CCI MUST be chosen between by the option, also if the other one could be converted.'''
    _zcci(library, 'trimmed.zcci', cci)
    library.write('full.cci', cci.ljust(CCI_SIZE, b'\xff'))

    for convert in ({}, {ZCCI: CCI}, {CCI: ZCCI}):
        sources = {untrim: library.select(untrim=untrim, convert=convert).games[0].files[0].sources[0] for untrim in (True, False)}
        assert {untrim: source.path.name for untrim, source in sources.items()} == {True: 'full.cci', False: 'trimmed.zcci'}
        assert {source.part for source in sources.values()} == {None}


def test_full_image_preference(library: Library, cci: bytes) -> None:
    '''A full ZCCI MUST be preferred to a trimmed CCI by default, although files are otherwise preferred to images.'''
    _zcci(library, 'full.zcci', cci.ljust(CCI_SIZE, b'\xff'))
    library.write('trimmed.cci', cci)

    assert library.files(library.select().games[0]) == {'full.zcci': 'full.zcci'}
    assert library.files(library.select(untrim=False).games[0]) == {'item.cci': 'trimmed.cci'}


@pytest.mark.parametrize(('stored', 'convert', 'bound'), (
    (ZCCI, {}, True),
    (ZCCI, {ZCCI: CCI}, False),
    (ZCCI_RWT, {}, True),
    (ZCCI_RWT, {ZCCI_RWT: ZCCI}, True),
    (ZCCI_RWT, {ZCCI: CCI, ZCCI_RWT: CCI}, False),
))
def test_auxiliary_files_of_trimmed_image(
    stored: str, convert: dict[str, str], bound: bool, library: Library, cci: bytes, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''The auxiliary files of a trimmed ROM MUST be kept if it is only compressed again, but not if its format changes.'''
    _zcci(library, 'rom.zcci', _with_footer(cci, CCI_SIZE) if stored == ZCCI_RWT else cci)
    path = library.write('rom.aux', b'aux')
    monkeypatch.setattr(
        FORMAT_REGISTRY[stored], '_auxiliary_files', lambda _: (AuxiliaryFile(path=path, role=AuxiliaryRole.OTHER),), raising=False,
    )
    game, = library.select(convert=convert).games

    assert _auxiliary_names(game) == (['rom.aux'] if bound else [])
    assert game.auxiliary_skipped_paths == (() if bound else (path,))


GBA: Final = 'nintendo-gameboy-advance'
GBA_RWT: Final = f'{GBA}-rom-weaver-trimmed'
GBA_PADDED: Final = f'untrimmed-{GBA_SIZE}-ff'
GBA_FULL: Final = _gba(GBA_SIZE)


@pytest.mark.parametrize('untrim', (True, False))
@pytest.mark.parametrize(('data', 'expected'), (
    (GBA_FULL, (GBA_RWT, None, False, False)),
    (_gba(), (GBA_RWT, GBA_PADDED, True, False)),
    (_with_footer(_gba(), GBA_SIZE), (None, None, True, False)),
    (GBA_FULL[:-1] + b'\x01', (None, None, False, True)),
), ids=('full', 'trimmed', 'footer', 'unpadded'))
def test_trimming(
    data: bytes, expected: tuple[str | None, str | None, bool, bool], untrim: bool, library: Library,
) -> None:
    '''A format of Rom Weaver that is given as the target MUST be used whatever the option is, except for ROMs that cannot be trimmed.'''
    library.dat('dat', {'Game': {'game.gba': data if data[-1] == 1 else GBA_FULL}})
    path = library.write('rom.gba', data)
    game, = library.select(untrim=untrim, convert={GBA: GBA_RWT}).games
    file, = game.files
    convert, part, kept, not_converted = expected

    assert (file.convert, file.sources[0].path, file.sources[0].part, file.trim_result) == (
        convert, path, part, TrimResult.KEPT if kept else None,
    )
    assert game.not_converted == ((path,) if not_converted else ())
    if convert is None:
        assert (file.size, _read(file.sources[0])) == (len(data), data)


@pytest.mark.parametrize('untrim', (True, False))
@pytest.mark.parametrize(('data', 'converted', 'not_converted'), (
    (GBA_FULL, True, False),
    (_gba(), False, True),
    (_with_footer(_gba(), GBA_SIZE), False, False),
), ids=('full', 'trimmed', 'footer'))
def test_trimming_without_dats(data: bytes, converted: bool, not_converted: bool, untrim: bool, library: Library) -> None:
    '''Without a DAT, a trimmed ROM without a footer MUST be treated like one that has no padding.'''
    path = library.write('rom.gba', data)
    game, = library.detect(untrim=untrim, convert={GBA: GBA_RWT}).games
    file, = game.files

    assert (file.convert, file.sources[0].part) == (GBA_RWT if converted else None, None)
    assert game.not_converted == ((path,) if not_converted else ())
    if not converted:
        assert (file.size, _read(file.sources[0])) == (len(data), data)


@pytest.mark.parametrize('untrim', (True, False))
def test_untrimmable_full_dump(untrim: bool, library: Library, cci: bytes) -> None:
    '''A trimmed ZCCI whose full dump cannot be trimmed MUST be written as without the conversion.'''
    data = cci + b'\x00' * 0x10
    library.dat('padded', {'Game': {'item.cci': data.ljust(CCI_SIZE, b'\xff')}})
    path = _zcci(library, 'rom.zcci', data)
    game = next(game for game in library.select(untrim=untrim, convert={ZCCI: ZCCI_RWT}).games if game.group == 'padded')
    file, = game.files

    assert (file.convert, file.sources[0].part) == ((ZCCI, PADDED) if untrim else (None, None))
    assert game.not_converted == (path,)
    assert file.trim_result is (TrimResult.UNTRIMMED if untrim else TrimResult.KEPT)


@pytest.mark.parametrize('matched', (True, False))
def test_unmatched_untrimmable(matched: bool, library: Library, caplog: pytest.LogCaptureFixture) -> None:
    '''Whether a ROM can be trimmed MUST only be checked if a DAT matches it.'''
    data = GBA_FULL[:-1] + b'\x01'
    library.dat('dat', {'Game': {'game.gba': data if matched else GBA_FULL}})
    library.write('rom.gba', data)
    with caplog.at_level('INFO'):
        assert len(library.select(convert={GBA: GBA_RWT}).games) == (1 if matched else 0)
    assert len([record for record in caplog.records if record.getMessage().startswith('Not trimming')]) == (1 if matched else 0)


@pytest.mark.parametrize('with_dat', (True, False))
@pytest.mark.parametrize('untrim', (True, False))
@pytest.mark.parametrize(('stored', 'target'), ((CCI_RWT, ZCCI_RWT), (ZCCI_RWT, CCI_RWT)))
def test_converted_with_footer(stored: str, target: str, untrim: bool, with_dat: bool, library: Library, cci: bytes) -> None:
    '''A conversion between the formats of Rom Weaver MUST keep the footer.'''
    data = _with_footer(cci, CCI_SIZE)
    if stored == CCI_RWT:
        library.write('rom.cci', data)
    else:
        _zcci(library, 'rom.zcci', data)

    select = library.select if with_dat else library.detect
    file, = select(untrim=untrim, convert={stored: target}).games[0].files
    assert (file.convert, file.sources[0].part, file.trim_result) == (target, None, TrimResult.KEPT)
