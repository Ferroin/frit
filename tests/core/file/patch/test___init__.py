# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.file.patch'''

from typing import TYPE_CHECKING, Any, Final, cast
lazy import gzip

lazy from io import BytesIO
lazy from pathlib import Path
lazy from zipfile import ZipFile

import pytest

lazy import frit.core.file.patch as export_module

lazy from frit.core.file import open_file
lazy from frit.core.file.node import join_archive_member
lazy from frit.core.file.patch import (
    UnreadablePatch,
    autopatch_candidates,
    autopatch_extensions,
    autopatch_names,
    get_autopatches,
    load_patch,
    patch_extensions,
)
lazy from frit.core.file.patch.bps import BPSPatch
lazy from frit.core.file.patch.bsdiff import BSDiffPatch
lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.core.file.patch.ppf import PPF
lazy from frit.core.file.patch.rup import RUPPatch
lazy from frit.core.file.patch.ups import UPSPatch
lazy from frit.core.file.patch.vcdiff import VCDIFFPatch
lazy from frit.core.file.patch.xdelta1 import XDelta1Patch
lazy from frit.core.plugin import FritPluginModule
lazy from frit.core.types.format import LiteAutodetectionRegistry

lazy from .helpers import detection_only_format

if TYPE_CHECKING:
    from frit.core.file.patch.base import CreatablePatch
    from frit.core.types.file import RWBinaryFile


SLOT_FILES: Final = tuple(f'test.ips{x}' for x in ('', *range(1, 11)))


# Lookup rules follow RetroArch tasks/task_patch.c and runloop.c (commit e9819f3).
@pytest.mark.parametrize('files, expected', (
    (('test.ips', 'test.ips1', 'test.ips2'), ('test.ips', 'test.ips1', 'test.ips2')),
    (('test.ips', 'test.bps', 'test.ups'), ('test.ips',)),
    (('test.bps', 'test.ips1'), ('test.bps', 'test.ips1')),
    (('test.ips', 'test.ips2'), ('test.ips',)),
    (('test.ips1',), ()),
    (('test.ips.txt', 'test.ipsfoo', 'test.base.ips', 'test1.ips', 'test.7z'), ()),
    (SLOT_FILES, SLOT_FILES[:-1]),
))
def test_get_autopatches(files: tuple[str, ...], expected: tuple[str, ...], tmp_path: Path) -> None:
    '''Only exact slot names MUST be used, stopping at the first empty slot.'''
    rom = tmp_path / 'test.base'
    rom.touch()
    for name in files:
        (tmp_path / name).touch()
    assert tuple(x.name for x in get_autopatches(rom)) == expected



@pytest.mark.parametrize('name, files, expected', (
    ('test.ips', ('test.ips',), ()),
    ('test.ips', ('test.ips', 'test.bps', 'test.ips1'), ('test.bps', 'test.ips1')),
    ('test.ips1', ('test.ips', 'test.ips1', 'test.ips2'), ('test.ips',)),
))
def test_get_autopatches_excludes_self(name: str, files: tuple[str, ...], expected: tuple[str, ...], tmp_path: Path) -> None:
    '''A file MUST NOT be a softpatch candidate for itself.'''
    for file in files:
        (tmp_path / file).touch()
    assert tuple(x.name for x in get_autopatches(tmp_path / name)) == expected


def test_get_autopatches_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Directories MUST NOT have softpatches, including those whose paths have no name, or are in an archive.'''
    directory = tmp_path / 'test'
    directory.mkdir()
    archive = tmp_path / 'test.zip'
    with ZipFile(archive, 'w') as file:
        file.writestr('test/file', b'data')
    (tmp_path / 'test.ips').touch()
    monkeypatch.chdir(directory)

    for path in (directory, Path(), Path('..'), Path(directory.anchor), archive / 'test'):
        assert get_autopatches(path) == ()


@pytest.mark.parametrize('files, skip, expected', (
    (('test.ips', 'test.bps', 'test.ips1'), ('ips',), ('test.bps',)),
    (('test.ips', 'test.bps', 'test.bps1'), ('ips', 'bps'), ()),
    (('test.ips', 'test.xdelta', 'test.ips1'), ('xdelta3', 'xdelta', 'ips'), ()),
    (('test.ips', 'test.ips1'), ('ups', 'bogus'), ('test.ips', 'test.ips1')),
))
def test_get_autopatches_skip(files: tuple[str, ...], skip: tuple[str, ...], expected: tuple[str, ...], tmp_path: Path) -> None:
    '''Files of patch formats excluded by ID or alias MUST be treated as if they did not exist.'''
    rom = tmp_path / 'test.base'
    rom.touch()
    for name in files:
        (tmp_path / name).touch()
    assert tuple(x.name for x in get_autopatches(rom, skip)) == expected


def test_candidate_precedence(tmp_path: Path) -> None:
    '''Each slot MUST list RetroArch formats first, followed by frit's other formats.'''
    rom = tmp_path / 'test.base'
    rom.touch()
    extensions = ('.ips', '.bps', '.ups', '.xdelta', '.xdelta3', '.vcd', '.vcdiff', '.bsdiff', '.bdf', '.rup', '.ppf')
    for extension in reversed(extensions):
        (tmp_path / f'test{extension}').touch()
    (slot,) = autopatch_candidates(rom)
    assert tuple(path.name for path, _ in slot) == tuple(f'test{x}' for x in (*extensions, '.xdelta'))
    assert tuple(patch_type for _, patch_type in slot) == (
        IPSPatch, BPSPatch, UPSPatch, VCDIFFPatch, VCDIFFPatch, VCDIFFPatch, VCDIFFPatch, BSDiffPatch, BSDiffPatch, RUPPatch, PPF,
        XDelta1Patch,
    )


def test_names(tmp_path: Path) -> None:
    '''Every path that a softpatch file could have MUST be returned, whether or not it exists.'''
    rom = tmp_path / 'test.sfc'
    rom.touch()
    names = autopatch_names(rom)
    assert {tmp_path / name for name in (*SLOT_FILES[:-1], 'test.bps', 'test.ppf9')} <= names
    assert tmp_path / 'test.ips10' not in names
    assert rom not in names
    assert autopatch_names(tmp_path) == frozenset()

    archive = tmp_path / 'set.zip'
    with ZipFile(archive, 'w') as output:
        output.writestr('sub/test.sfc', b'')
    assert autopatch_names(archive / 'sub/test.sfc') == names
    assert tmp_path / 'set.ips' in autopatch_names(archive, skip_container_formats=('zip',))


def test_names_drive_letter(tmp_path: Path) -> None:
    '''Softpatches of members with names that look like they start with a drive letter MUST be looked for next to the archive.'''
    archive = tmp_path / 'set.zip'

    with ZipFile(archive, 'w') as output:
        for name in ('x:test.sfc', 'sub/x:test.sfc'):
            output.writestr(name, b'')

    for directory in (archive, archive / 'sub'):
        names = autopatch_names(join_archive_member(directory, 'x:test.sfc'))
        assert {path.parent for path in names} == {tmp_path}
        assert Path(f'{tmp_path}/x:test.ips') in names


def write_patch(path: Path, patch_type: type[CreatablePatch], source: bytes, target: bytes) -> None:
    '''Write a generated patch converting source into target.'''
    path.write_bytes(patch_type.generate(BytesIO(source), BytesIO(target)))


def test_apply_chain(tmp_path: Path) -> None:
    '''Slots MUST apply in order, each to the output of the previous slot.'''
    rom = tmp_path / 'game.sfc'
    rom.write_bytes(b'A' * 16)
    write_patch(tmp_path / 'game.bps', BPSPatch, b'A' * 16, b'B' * 16)
    write_patch(tmp_path / 'game.ips1', IPSPatch, b'B' * 16, b'C' * 16)
    info = open_file(rom, autopatch=True)
    assert info.file.read() == b'C' * 16
    assert tuple(type(x) for x in info.patches) == (BPSPatch, IPSPatch)


def test_apply_skip(tmp_path: Path) -> None:
    '''Autopatching MUST NOT use excluded patch formats, and MUST keep the results apart from those without exclusions.'''
    rom = tmp_path / 'game.sfc'
    rom.write_bytes(b'A' * 16)
    write_patch(tmp_path / 'game.ips', IPSPatch, b'A' * 16, b'B' * 16)
    write_patch(tmp_path / 'game.bps', BPSPatch, b'A' * 16, b'C' * 16)
    default = open_file(rom, autopatch=True)
    skipped = open_file(rom, autopatch=True, skip_patch_formats=('ips',))
    assert default.file.read() == b'B' * 16
    assert skipped.file.read() == b'C' * 16
    assert tuple(type(x) for x in skipped.patches) == (BPSPatch,)


def test_apply_fallback(tmp_path: Path) -> None:
    '''A file that fails MUST fall through to the next file in its slot.'''
    rom = tmp_path / 'game.sfc'
    rom.write_bytes(b'A' * 16)
    (tmp_path / 'game.ips').write_bytes(b'not a patch')
    write_patch(tmp_path / 'game.bps', BPSPatch, b'A' * 16, b'B' * 16)
    info = open_file(rom, autopatch=True)
    assert info.file.read() == b'B' * 16
    assert tuple(type(x) for x in info.patches) == (BPSPatch,)


def test_apply_fallback_after_ips_source_rejection(tmp_path: Path) -> None:
    rom = tmp_path / 'game.sfc'
    source = bytes(1 << 24)
    target = b'B' + source[1:]
    rom.write_bytes(source)
    write_patch(tmp_path / 'game.ips', IPSPatch, b'A', b'C')
    write_patch(tmp_path / 'game.ups', UPSPatch, source, target)

    info = open_file(rom, autopatch=True)
    assert info.file.read() == target
    assert tuple(type(patch) for patch in info.patches) == (UPSPatch,)


def test_apply_failed_slot_ends_chain(tmp_path: Path) -> None:
    '''A slot where nothing applies MUST end application.'''
    rom = tmp_path / 'game.sfc'
    rom.write_bytes(b'A' * 16)
    write_patch(tmp_path / 'game.bps', BPSPatch, b'Z' * 16, b'B' * 16)
    write_patch(tmp_path / 'game.ips1', IPSPatch, b'A' * 16, b'C' * 16)
    info = open_file(rom, autopatch=True)
    assert info.file.read() == b'A' * 16
    assert info.patches == ()


def test_compressed_file_names(tmp_path: Path) -> None:
    '''Compressed files MUST use the name of the uncompressed file.'''
    rom = tmp_path / 'game.sfc.gz'
    with gzip.open(rom, 'wb') as file:
        file.write(b'A' * 16)
    write_patch(tmp_path / 'game.ips', IPSPatch, b'A' * 16, b'B' * 16)
    (tmp_path / 'game.sfc.ips').touch()
    assert tuple(x.name for x in get_autopatches(rom)) == ('game.ips',)
    assert open_file(rom, autopatch=True).file.read() == b'B' * 16


def test_archive_names(tmp_path: Path) -> None:
    '''Archive members MUST use the member file name next to the archive.'''
    archive = tmp_path / 'set.zip'
    with ZipFile(archive, 'w') as file:
        file.writestr('dir/game.sfc', b'A' * 16)
    (tmp_path / 'game.ips').touch()
    (tmp_path / 'set.ips').touch()
    assert tuple(x.name for x in get_autopatches(archive / 'dir' / 'game.sfc')) == ('game.ips',)


def test_patch_extensions() -> None:
    '''Every readable patch format MUST add its extensions, unless it is skipped, without those of numbered softpatches.'''
    extensions = patch_extensions()
    assert {'.ips', '.bps', '.ups', '.ppf', '.xdelta', '.vcdiff', '.aps'} <= extensions
    assert '.ips1' not in extensions
    assert patch_extensions(skip_formats=('ips',)) == extensions - {'.ips'}


def test_patch_extensions_shared() -> None:
    '''An extension of several formats MUST be kept until all of them are skipped, whether by ID or alias.'''
    assert '.xdelta' in patch_extensions(skip_formats=('xdelta1',))
    assert '.xdelta' in patch_extensions(skip_formats=('vcdiff',))
    assert '.xdelta' not in patch_extensions(skip_formats=('xdelta', 'xdelta3'))


@pytest.mark.parametrize('skip, included', (
    ((), True),
    (('ppf',), False),
    (('ppf-1', 'ppf-2'), True),
    (('ppf-1', 'ppf-2', 'ppf-3'), False),
))
def test_extensions_of_compound_formats(skip: tuple[str, ...], included: bool) -> None:
    '''Extensions of a compound format MUST be left out if it is skipped, or all of its members are.'''
    assert ('.ppf' in patch_extensions(skip_formats=skip)) is included
    assert {'.ppf', '.ppf1', '.ppf9'} & autopatch_extensions(skip_formats=skip) == ({'.ppf', '.ppf1', '.ppf9'} if included else set())


def test_autopatch_extensions() -> None:
    '''The extensions MUST be those that softpatches are looked for with, in slot 0 and slots 1 to 9.'''
    extensions = autopatch_extensions()
    assert extensions == {path.name.removeprefix('game') for path in autopatch_names(Path('game.bin'))}
    assert {'.ips', '.ips1', '.ips9', '.bps9'} <= extensions
    assert extensions.isdisjoint({'.ips0', '.ips10', '.aps'})
    assert autopatch_extensions(skip_formats=('ips',)).isdisjoint({'.ips', '.ips1'})


def test_extensions_of_unregistered_formats(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Patch formats that are not registered, such as those of disabled plugins, MUST NOT add any extensions.'''
    registry: LiteAutodetectionRegistry[Any] = LiteAutodetectionRegistry(plugin_manager=None)
    registry.register(BPSPatch)
    monkeypatch.setattr(export_module, 'REGISTRY', registry)
    assert patch_extensions() == {'.bps'}
    assert autopatch_extensions() == {'.bps', *(f'.bps{slot}' for slot in range(1, 10))}


def test_archive_has_no_softpatches(tmp_path: Path) -> None:
    '''Archives as a whole MUST have no softpatches, even if they hold a single member.'''
    archive = tmp_path / 'set.zip'
    with ZipFile(archive, 'w') as file:
        file.writestr('one.bin', b'1')
    (tmp_path / 'one.ips').touch()
    (tmp_path / 'set.ips').touch()
    assert get_autopatches(archive) == ()


def test_declared_exports() -> None:
    '''Every declared public export MUST be available at runtime.'''
    for name in export_module.__all__:
        assert hasattr(export_module, name), name


def ips_patch(offset: int, data: bytes) -> bytes:
    '''Build a single-record IPS patch: PATCH, 3-byte offset, 2-byte size, data, EOF.'''
    return b'PATCH' + offset.to_bytes(3, 'big') + len(data).to_bytes(2, 'big') + data + b'EOF'


def test_load_patch_fresh(tmp_path: Path) -> None:
    '''Each load MUST return a new, open patch reflecting the file on disk.'''
    path = tmp_path / 'test.ips'
    path.write_bytes(ips_patch(0, b'AB'))
    first = load_patch(path, IPSPatch)
    first.close()

    path.write_bytes(ips_patch(0, b'XYZ'))

    with load_patch(path, IPSPatch) as second:
        assert second is not first
        assert not second.closed
        target = tmp_path / 'target'
        target.write_bytes(b'')
        with target.open('r+b') as data:
            second.apply(cast('RWBinaryFile', data))

    assert target.read_bytes() == b'XYZ'


def test_candidates_skip_container_formats(tmp_path: Path) -> None:
    '''Excluded container formats MUST NOT be used to find the name softpatch files are found by.'''
    rom = tmp_path / 'game.sfc.gz'
    rom.write_bytes(gzip.compress(b'data'))
    (tmp_path / 'game.ips').touch()
    (tmp_path / 'game.sfc.ips').touch()

    assert get_autopatches(rom) == (tmp_path / 'game.ips',)
    assert get_autopatches(rom, skip_container_formats=('gzip',)) == (tmp_path / 'game.sfc.ips',)
    assert autopatch_candidates(rom, skip_container_formats=('gz',)) == (((tmp_path / 'game.sfc.ips', IPSPatch),),)


def test_autopatch_unregistered_formats(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''Files of patch formats that are not registered, such as those of disabled plugins, MUST be treated as if they did not exist.'''
    registry: LiteAutodetectionRegistry[Any] = LiteAutodetectionRegistry(plugin_manager=None)
    registry.register(BPSPatch)
    monkeypatch.setattr(export_module, 'REGISTRY', registry)
    rom = tmp_path / 'test.base'
    rom.touch()
    for name in ('test.ips', 'test.bps', 'test.ips1'):
        (tmp_path / name).touch()

    assert autopatch_candidates(rom) == (((tmp_path / 'test.bps', BPSPatch),),)


def test_autopatch_detection_only_formats(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''Files of patch formats that can only be detected MUST be treated as if they did not exist.'''
    registry: LiteAutodetectionRegistry[Any] = LiteAutodetectionRegistry(plugin_manager=None)
    registry.register(detection_only_format('ips', '.ips'))
    registry.register(BPSPatch)
    monkeypatch.setattr(export_module, 'REGISTRY', registry)
    rom = tmp_path / 'test.base'
    rom.touch()
    for name in ('test.ips', 'test.bps', 'test.ips1'):
        (tmp_path / name).touch()

    assert autopatch_candidates(rom) == (((tmp_path / 'test.bps', BPSPatch),),)


def test_load_patch_detection_only(tmp_path: Path) -> None:
    '''Loading a patch in a format that can only be detected MUST raise UnreadablePatch without opening the file.'''
    with pytest.raises(UnreadablePatch, match='Detection-only patch files can be detected but not read'):
        load_patch(tmp_path / 'missing.det', detection_only_format())


def test_open_file_detection_only(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''Softpatching with a patch detected as a format that can only be detected MUST raise UnreadablePatch.'''
    registry: LiteAutodetectionRegistry[Any] = LiteAutodetectionRegistry(plugin_manager=None)
    registry.register(detection_only_format())
    monkeypatch.setattr(export_module, 'REGISTRY', registry)
    rom = tmp_path / 'test.base'
    rom.write_bytes(b'data')
    patch = tmp_path / 'patch.det'
    patch.write_bytes(b'patch')

    with pytest.raises(UnreadablePatch):
        open_file(rom, patches=(patch,))


def test_plugin_module() -> None:
    '''The package MUST be the plugin module providing the built-in patch formats.'''
    assert isinstance(export_module, FritPluginModule)
