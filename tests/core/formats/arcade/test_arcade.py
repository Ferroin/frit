# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Arcade set matching based on the MAME and FinalBurn Neo chip naming conventions.'''

import hashlib
import zipfile

from pathlib import Path
from typing import Any, cast
lazy import errno
lazy import io
lazy import os
lazy import tarfile
lazy import zlib

import pytest

from frit.core.formats.arcade.arcade import ArcadeROM
from frit.core.registry import FORMAT_REGISTRY
from frit.core.rom.base import ROMMedia
from frit.core.types.format import FormatMatch, InvalidFormat
from tests.helpers import requires_native
lazy import frit.core.formats.arcade.arcade as arcade_module

lazy from frit.core.file.node import Directory
lazy from frit.core.util import track_read_errors
lazy from tests.helpers import require_symlinks, wait_for_new_timestamp


@pytest.mark.parametrize(('names', 'expected'), (
    (('861m01.k18', '861m02.k16', '861d01.d9'), FormatMatch.HEURISTIC_MATCH),
    (('PROGRAM.U2', 'chip.IC12', 'other.12B'), FormatMatch.HEURISTIC_MATCH),
    (('a.u2', 'b.U2', 'c.u3'), FormatMatch.NO_MATCH),
    (('prog09.bin', 'PROG10.BIN', 'prog11.bin'), FormatMatch.POSSIBLE_MATCH),
    (('prog01.bin', 'prog02.rom', 'prog03.bin'), FormatMatch.NO_MATCH),
    (('a.bin', 'b.rom', 'extensionless'), FormatMatch.NO_MATCH),
    (('parent/a.u1', 'clone/b.u2', 'clone/c.u3'), FormatMatch.NO_MATCH),
))
def test_directory_match(tmp_path: Path, names: tuple[str, ...], expected: FormatMatch) -> None:
    for name in names:
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.touch()
    assert FORMAT_REGISTRY.match(ArcadeROM, tmp_path) == expected


def test_archive_parts(tmp_path: Path) -> None:
    path = tmp_path / 'Test.zip'
    with zipfile.ZipFile(path, 'w') as archive:
        for name in ('201-p1.p1', '201-c1.c1', '201-m1.m1'):
            archive.writestr('wrapper/' + name, name.encode())
        archive.writestr('empty', b'')
    assert FORMAT_REGISTRY['mame'] is FORMAT_REGISTRY['fbneo'] is ArcadeROM
    assert FORMAT_REGISTRY.detect_format(path, formats=('arcade',)) == [(ArcadeROM, FormatMatch.HEURISTIC_MATCH)]
    rom = ArcadeROM(path)
    assert rom.info['platform'] == 'SNK Neo Geo'
    assert rom.info['file_count'] == 4
    # The files of a whole set are held by the archive at its path, so it has no secondary paths.
    assert rom.primary_path == path
    assert rom.secondary_paths == ()
    assert rom['wrapper/201-c1.c1'].read() == b'201-c1.c1'
    assert rom['empty'].size == 0
    assert rom.hashes['sha256'] is None
    assert 'sha256' not in rom.hashes.info
    assert rom.hashes.components['wrapper/201-c1.c1']['sha256'] == hashlib.sha256(b'201-c1.c1').hexdigest()
    empty_crc = rom.hashes.container['empty:crc32']
    assert (empty_crc.type, empty_crc.value, empty_crc.valid) == ('crc32', '00000000', True)
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(b'Test', usedforsecurity=False).hexdigest()


@pytest.mark.parametrize('names', (
    ('000-lo.lo', 'sfix.sfix', 'sm1.sm1', 'game-p1.bin', 'game-c1.bin', 'bios.rom'),
    ('000-lo.lo', 'SFIX.SFIX', 'sm1.sm1', 'bios.rom'),
))
def test_neo_geo_bios_files(tmp_path: Path, names: tuple[str, ...]) -> None:
    '''A set holding the merged Neo Geo BIOS files MUST be a Neo Geo set, even if no chip names match their roles.

       It MUST also outrank formats matching a single member by its extension, such as a 128 KiB `.rom` file.'''
    path = tmp_path / 'Test.zip'
    with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for name in names:
            archive.writestr(name, bytes(0x2_0000))
    assert FORMAT_REGISTRY.detect_format(path) == [(ArcadeROM, FormatMatch.HEURISTIC_MATCH)]
    assert ArcadeROM(path).info['platform'] == 'SNK Neo Geo'


def test_neo_geo_bios_files_split(tmp_path: Path) -> None:
    '''The Neo Geo BIOS files MUST all be in one directory to identify a Neo Geo set.'''
    for name in ('a/000-lo.lo', 'a/sfix.sfix', 'b/sm1.sm1'):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.touch()
    assert FORMAT_REGISTRY.match(ArcadeROM, tmp_path) == FormatMatch.NO_MATCH


def test_hash_scopes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    directory = tmp_path / 'board'
    directory.mkdir()
    payload = b'abc'
    for name in ('a.u1', 'b.u2', 'c.u3'):
        (directory / name).write_bytes(payload)
    archive_path = tmp_path / 'board.zip'
    with zipfile.ZipFile(archive_path, 'w', compression=zipfile.ZIP_STORED) as archive:
        for path in directory.iterdir():
            archive.write(path, path.name)
    extracted = ArcadeROM(directory)
    archived = ArcadeROM(archive_path)
    assert FORMAT_REGISTRY.detect_format(directory) == [(ArcadeROM, FormatMatch.HEURISTIC_MATCH)]
    assert extracted.info['files'] == archived.info['files'] == {
        name: {'size': 3, 'hashes': {
            'crc32': '352441c2', 'md5': hashlib.md5(payload, usedforsecurity=False).hexdigest(),
            'sha1': hashlib.sha1(payload, usedforsecurity=False).hexdigest(), 'sha256': hashlib.sha256(payload).hexdigest(),
        }} for name in extracted
    }
    with monkeypatch.context() as patch:
        def fail(*args: object) -> None:
            pytest.fail('Arcade set member hashes were computed')

        patch.setattr(arcade_module, 'update_hashes', fail)
        for rom in (extracted, archived):
            skipped = rom.serializable_info_without_hashes()
            assert isinstance(skipped, dict)
            assert skipped['hashes'] == {}
            assert skipped['files'] == {name: {'size': 3, 'hashes': {}} for name in rom}
    selected = cast('dict[str, Any]', ArcadeROM(directory).serializable_info_with_hashes(('crc32', 'lr_crc')))
    assert selected['files'] == {name: {'size': 3, 'hashes': {'crc32': '352441c2'}} for name in extracted}
    assert selected['hashes']['components'] == {name: {'crc32': '352441c2'} for name in extracted}
    assert selected['hashes']['retroachievements_hash'] == 'Skipped'
    assert selected['hashes']['libretro_crc'] == extracted.hashes['libretro_crc']
    for key in ('crc32', 'md5', 'sha1', 'sha256'):
        assert extracted.hashes[key] is None
        assert archived.hashes[key] is None
    assert archived.hashes.components == extracted.hashes.components
    assert extracted.hashes.container == {}
    assert archived.hashes['retroachievements_hash'] == extracted.hashes['retroachievements_hash']
    assert archived.hashes['libretro_crc'] == extracted.hashes['libretro_crc']


def test_wrapper_and_collection(tmp_path: Path) -> None:
    for folder in ('first', 'second'):
        # Only the modification time of the wrapper shows the second set added to it.
        wait_for_new_timestamp(tmp_path)
        root = tmp_path / folder
        root.mkdir()
        for name in ('x.ic1', 'y.ic2', 'z.ic3'):
            (root / name).touch()
        assert ArcadeROM.file_match(root) == FormatMatch.HEURISTIC_MATCH
        expected = FormatMatch.HEURISTIC_MATCH if folder == 'first' else FormatMatch.NO_MATCH
        assert ArcadeROM.file_match(tmp_path) == expected


def test_wrapped_set_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Matches MUST be cached, and invalidated when the set a wrapper wraps changes without changing the wrapper.'''
    original = vars(ArcadeROM)['_match_format'].__func__
    calls = []

    def counting(cls: type[ArcadeROM], *args: Any, **kwargs: Any) -> FormatMatch:
        calls.append(args[0])
        return cast(FormatMatch, original(cls, *args, **kwargs))

    monkeypatch.setattr(ArcadeROM, '_match_format', classmethod(counting))
    root = tmp_path / 'board'
    root.mkdir()
    for name in ('x.ic1', 'y.ic2'):
        (root / name).touch()
    assert ArcadeROM.file_match(tmp_path) == FormatMatch.NO_MATCH
    assert ArcadeROM.file_match(tmp_path) == FormatMatch.NO_MATCH
    assert len(calls) == 1
    # The cached match is only checked again once the set's modification time changes.
    wait_for_new_timestamp(root)
    (root / 'z.ic3').touch()
    assert ArcadeROM.file_match(tmp_path) == FormatMatch.HEURISTIC_MATCH
    assert len(calls) == 2


@pytest.mark.parametrize('extra', ('games.zip', 'readme.txt'))
def test_wrapper_with_other_files(tmp_path: Path, extra: str) -> None:
    '''A directory holding a set alongside other files MUST NOT be treated as a wrapper around the set.'''
    root = tmp_path / 'board'
    root.mkdir()
    for name in ('x.ic1', 'y.ic2', 'z.ic3'):
        (root / name).touch()
    assert ArcadeROM.file_match(tmp_path) == FormatMatch.HEURISTIC_MATCH
    # The cached match is only checked again once the directory's modification time changes.
    wait_for_new_timestamp(tmp_path)
    (tmp_path / extra).touch()
    assert ArcadeROM.file_match(tmp_path) == FormatMatch.NO_MATCH
    assert ArcadeROM.file_match(root) == FormatMatch.HEURISTIC_MATCH


def test_part_access_and_hash_position(tmp_path: Path) -> None:
    (tmp_path / 'chip').write_bytes(b'abcdef')
    rom = ArcadeROM(tmp_path)
    part = rom['chip']
    assert part.name == 'chip' and part.size == 6
    assert part.read(2) == b'ab'
    assert part.seek(1, 1) == 3
    assert part.read(0) == b''
    assert part.seek(-2, 2) == 4
    assert rom.info['file_count'] == 1
    assert part.tell() == 4
    assert part.read() == b'ef'
    assert part.read() == b''
    assert part.seek(0) == 0 and part.read(20) == b'abcdef'
    with pytest.raises(ValueError):
        part.seek(-1)
    with pytest.raises(ValueError):
        part.seek(0, 3)
    assert [(view.part, view.path) for view in rom.match_views] == [('chip', rom.path / 'chip')]


def test_view_paths(tmp_path: Path) -> None:
    '''The view of each file of a set MUST give its path, unless no path within the archive refers to the file.'''
    directory = tmp_path / 'board'
    (directory / 'sub').mkdir(parents=True)
    (directory / 'sub' / 'a.u1').write_bytes(b'abc')
    path = tmp_path / 'board.zip'
    with zipfile.ZipFile(path, 'w') as archive:
        for name in ('sub/a.u1', '../b.u2', '/c.u3', './d.u4', 'sub//e.u5', '.', 'x:f.u6', '/sub/g.u7', '/h.u8', 'h.u8', '../sub/i.u9'):
            archive.writestr(name, name.encode())

    assert {view.name: view.path for view in ArcadeROM(directory).match_views} == {'sub/a.u1': directory / 'sub' / 'a.u1'}
    assert {view.name: view.path for view in ArcadeROM(path).match_views} == {
        'sub/a.u1': path / 'sub' / 'a.u1', '../b.u2': path / 'b.u2', '/c.u3': path / 'c.u3', './d.u4': path / 'd.u4',
        'sub//e.u5': path / 'sub' / 'e.u5', '.': None,
        'x:f.u6': Path(f'{path}/x:f.u6'), '/sub/g.u7': path / 'sub' / 'g.u7', '/h.u8': None, 'h.u8': path / 'h.u8',
        '../sub/i.u9': path / 'sub' / 'i.u9',
    }
    directory_set = ArcadeROM(path / 'sub')
    assert {view.name: view.path for view in directory_set.match_views} == {
        'a.u1': path / 'sub' / 'a.u1', 'e.u5': path / 'sub' / 'e.u5', 'g.u7': path / 'sub' / 'g.u7', 'i.u9': path / 'sub' / 'i.u9',
    }
    assert directory_set['g.u7'].read() == b'/sub/g.u7'
    assert directory_set['i.u9'].read() == b'../sub/i.u9'


@pytest.mark.parametrize(('names', 'preferred'), (
    (('board/game.u1', '/board/game.u1'), 'board/game.u1'),
    (('/board/game.u1', '../board/game.u1', 'board/game.u1'), 'board/game.u1'),
    (('../board/game.u1', '/board/game.u1'), '../board/game.u1'),
))
def test_subdirectory_same_path(tmp_path: Path, names: tuple[str, ...], preferred: str) -> None:
    '''A set in a directory of an archive MUST only use the preferred one of several members with the same path.'''
    path = tmp_path / 'sets.zip'
    with zipfile.ZipFile(path, 'w') as archive:
        for name in names:
            archive.writestr(name, name.encode())

    rom = ArcadeROM(path / 'board')
    assert [(view.name, view.path) for view in rom.match_views] == [('game.u1', path / 'board' / 'game.u1')]
    assert rom['game.u1'].read() == preferred.encode()


@pytest.mark.parametrize(('names', 'preferred'), (
    (('board\\game.u1',), 'board\\game.u1'),
    (('\\board\\game.u1', 'board\\', 'board\\sub\\'), '\\board\\game.u1'),
    (('board/game.u1', 'board\\game.u1'), 'board\\game.u1'),
    (('\\board\\game.u1', '/board/game.u1', 'board/game.u1'), 'board/game.u1'),
))
def test_subdirectory_backslashes(tmp_path: Path, names: tuple[str, ...], preferred: str) -> None:
    '''Backslashes in the names of the members of a set MUST only separate folders if they do so in paths.'''
    path = tmp_path / 'sets.tar'
    with tarfile.open(path, 'w') as archive:
        for name in names:
            member = tarfile.TarInfo(name)
            member.size = len(name)
            archive.addfile(member, io.BytesIO(name.encode()))

    if os.path.sep == '/':
        preferred = 'board/game.u1'
        if preferred not in names:
            with pytest.raises(ValueError, match='does not exist within archive'):
                ArcadeROM(path / 'board')
            return

    rom = ArcadeROM(path / 'board')
    assert [(view.name, view.path) for view in rom.match_views] == [('game.u1', path / 'board' / 'game.u1')]
    assert rom['game.u1'].read() == preferred.encode()


@pytest.mark.filterwarnings('ignore:Duplicate name:UserWarning')
def test_subdirectory_duplicate_names(tmp_path: Path) -> None:
    '''A set in a directory of an archive MUST be rejected if several of its members have the same name.'''
    path = tmp_path / 'sets.zip'
    with zipfile.ZipFile(path, 'w') as archive:
        for data in (b'a', b'b'):
            archive.writestr('board/game.u1', data)

    with pytest.raises(InvalidFormat, match='duplicate'):
        ArcadeROM(path / 'board')


def test_optional_compressor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from frit.core.file.container import _torrentzip
    monkeypatch.setattr(_torrentzip, 'available', lambda: False)
    assert ArcadeROM(tmp_path).hashes['libretro_crc'] == 'Not Supported'


def test_canonical_id(tmp_path: Path) -> None:
    import zlib

    from frit.core.file.container import _torrentzip
    from frit.core.file.container.zip import Zip

    if _torrentzip.available():
        directory = tmp_path / 'set'
        directory.mkdir()
        (directory / 'chip').write_bytes(b'test')
        (directory / 'empty').mkdir()
        source = tmp_path / 'ordinary.zip'
        with zipfile.ZipFile(source, 'w') as archive:
            archive.writestr('chip', b'test')
            archive.writestr('empty/', b'')
        canonical = tmp_path / 'canonical.zip'
        Zip.create(Zip(source), canonical, {'type': 'torrentzip'})
        expected = f'{zlib.crc32(canonical.read_bytes()):08X}|crc'
        assert ArcadeROM(directory).hashes['libretro_crc'] == expected


@requires_native('zip')
@pytest.mark.parametrize('zip64', (False, True))
def test_reuse_torrentzip_for_libretro_crc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, zip64: bool) -> None:
    '''A matching TorrentZip marker MUST allow direct hashing even without the native compressor.'''
    from frit.core.file.container import _torrentzip
    from frit.core.file.container.zip import Zip

    source = tmp_path / 'chip'
    source.write_bytes(b'test')
    if zip64:
        monkeypatch.setattr(_torrentzip, '_LIMIT_16', 1)
    canonical = tmp_path / 'canonical.zip'
    Zip.create(source, canonical, {'type': 'torrentzip'})
    expected = f'{zlib.crc32(canonical.read_bytes()):08X}|crc'

    monkeypatch.setattr(_torrentzip, 'available', lambda: False)
    assert ArcadeROM(canonical).hashes['libretro_crc'] == expected


@requires_native('zip')
@pytest.mark.parametrize('kind', ('bad-checksum', 'bad-hex', 'appended-data', 'rvzstd'))
def test_rebuild_archive_for_libretro_crc(tmp_path: Path, kind: str) -> None:
    '''An archive without a matching TorrentZip marker MUST be rebuilt.'''
    from frit.core.file.container.zip import Zip

    source = tmp_path / 'chip'
    source.write_bytes(b'test')
    canonical = tmp_path / 'canonical.zip'
    input_path = tmp_path / 'input.zip'
    Zip.create(source, canonical, {'type': 'torrentzip'})
    canonical_bytes = canonical.read_bytes()

    match kind:
        case 'rvzstd':
            Zip.create(source, input_path, {'type': 'rvzstd'})
        case 'bad-checksum':
            replacement = b'1' if canonical_bytes.endswith(b'0') else b'0'
            input_path.write_bytes(canonical_bytes[:-1] + replacement)
        case 'bad-hex':
            input_path.write_bytes(canonical_bytes[:-1] + b'G')
        case 'appended-data':
            input_path.write_bytes(canonical_bytes + b'additional bytes')

    assert input_path.read_bytes() != canonical_bytes
    assert ArcadeROM(input_path).hashes['libretro_crc'] == f'{zlib.crc32(canonical_bytes):08X}|crc'


def test_subsystem_ra_hash(tmp_path: Path) -> None:
    directory = tmp_path / 'MSX'
    directory.mkdir()
    path = directory / 'Mixed.zip'
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('chip', b'')
    expected = hashlib.md5(b'msx_Mixed', usedforsecurity=False).hexdigest()
    assert ArcadeROM(path).hashes['retroachievements_hash'] == expected


@pytest.mark.parametrize('recorded', (True, False))
def test_archive_part_size(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, recorded: bool) -> None:
    '''Archive parts MUST take their size from the archive when it records one, without opening the member.'''
    from frit.core.file.container.zip import Zip

    path = tmp_path / 'Test.zip'
    with zipfile.ZipFile(path, 'w') as archive:
        for name in ('201-p1.p1', '201-c1.c1', '201-m1.m1'):
            archive.writestr(name, name.encode())
    rom = ArcadeROM(path)
    original = Zip.open_member
    opened: list[str] = []

    def open_member(self: Zip, member: str) -> Any:
        opened.append(member)
        return original(self, member)

    monkeypatch.setattr(Zip, 'open_member', open_member)
    if not recorded:
        monkeypatch.setattr(Zip, 'member_recorded_size', lambda _self, _member: None)
    assert rom['201-c1.c1'].size == 9
    assert opened == ([] if recorded else ['201-c1.c1'])


@pytest.mark.parametrize('name', ('ArcadeRAHash', 'ArcadeLibretroCRC'))
def test_hash_value_before_update(name: str) -> None:
    '''A deferred hash MUST have an empty value before update() is called.'''
    assert getattr(arcade_module, name)().value == ''


def _write_set(path: Path, prefix: str) -> None:
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('other.txt', b'other')
        archive.writestr(prefix + 'sub/', b'')
        for name in ('861m01.k18', '861m02.k16', '861d01.d9'):
            archive.writestr(prefix + name, name.encode())


def test_archive_member_directory(tmp_path: Path) -> None:
    '''A set directory inside an archive MUST be read through the archive.'''
    outer = tmp_path / 'collection.zip'
    _write_set(outer, 'games/test/')
    path = outer / 'games' / 'test'
    assert FORMAT_REGISTRY.match(ArcadeROM, path) == FormatMatch.HEURISTIC_MATCH
    rom = ArcadeROM(path)
    assert rom.media == ROMMedia.DIGITAL_DIR
    assert sorted(rom) == ['861d01.d9', '861m01.k18', '861m02.k16']
    assert rom.directory_entries == ('sub/',)
    assert rom['861m02.k16'].read() == b'861m02.k16'
    assert rom['861m02.k16'].size == len(b'861m02.k16')
    assert rom.hashes.components['861d01.d9']['sha256'] == hashlib.sha256(b'861d01.d9').hexdigest()
    extracted = tmp_path / 'extracted'
    with zipfile.ZipFile(outer) as archive:
        archive.extractall(extracted)
    assert rom.hashes['libretro_crc'] == ArcadeROM(extracted / 'games' / 'test').hashes['libretro_crc']


def test_nested_archive_rejected(tmp_path: Path) -> None:
    '''A set archive nested in another archive is not supported and MUST be rejected as an invalid format.'''
    inner = tmp_path / 'inner.zip'
    _write_set(inner, '')
    outer = tmp_path / 'collection.zip'
    with zipfile.ZipFile(outer, 'w') as archive:
        archive.write(inner, 'test.zip')
    path = outer / 'test.zip'
    assert FORMAT_REGISTRY.match(ArcadeROM, path) == FormatMatch.NO_MATCH
    with pytest.raises(InvalidFormat):
        ArcadeROM(path)


def test_links_are_left_out(tmp_path: Path) -> None:
    '''Links to files and directories, and those without a target, MUST NOT be part of a set.'''
    require_symlinks(tmp_path)
    other = tmp_path / 'other'
    path = tmp_path / 'set'
    for directory in (other, path, path / 'sub'):
        directory.mkdir()
        (directory / 'file').write_bytes(b'')
    for parent in (path, path / 'sub'):
        (parent / 'directory-link').symlink_to(other, target_is_directory=True)
        (parent / 'file-link').symlink_to(other / 'file')
        (parent / 'broken-link').symlink_to(tmp_path / 'missing')
    assert arcade_module._entries(Directory(path)) == ('file', 'sub/', 'sub/file')


def test_unreadable_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A directory below a set that cannot be listed MUST be left out, and the error noted.'''
    (tmp_path / 'sub').mkdir()
    (tmp_path / 'file').write_bytes(b'')
    (tmp_path / 'sub' / 'file').write_bytes(b'')
    node = Directory(tmp_path)
    with track_read_errors() as errors:
        assert arcade_module._entries(node) == ('file', 'sub/', 'sub/file')
    assert not errors.found

    scandir = os.scandir

    def fail(path: Path) -> Any:
        if str(path).endswith('sub'):
            raise PermissionError(errno.EACCES, 'denied')
        return scandir(path)

    monkeypatch.setattr(os, 'scandir', fail)
    with track_read_errors() as errors:
        assert arcade_module._entries(node) == ('file', 'sub/')
    assert errors.found
