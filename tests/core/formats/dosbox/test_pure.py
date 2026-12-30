# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for DOSBox Pure ZIP packages.'''

import zipfile

from typing import TYPE_CHECKING
lazy from io import BytesIO

import pytest

from frit.core.formats import REGISTRY
from frit.core.formats.dosbox import pure
from frit.core.formats.dosbox.pure import DOSC, DOSZ
from frit.core.rom.base import AuxiliaryFile, AuxiliaryRole, ROMFSDir, ROMFSFile, ROMFSImage
from frit.core.types.format import FormatMatch
lazy from frit.core.file.patch.ips import IPSPatch
lazy from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path


def test_dosz_detection_and_members(tmp_path: Path) -> None:
    path = tmp_path / 'game.dosz'
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('GAME/', b'')
        archive.writestr('GAME/START.BAT', b'@echo off\r\n')
    assert (DOSZ, FormatMatch.FULL_MATCH) in REGISTRY.detect_format(path)
    assert DOSZ.file_match(path, ignore_extensions=True) is FormatMatch.NO_MATCH
    rom = DOSZ(path)
    assert rom.headers['DOSBox Pure ZIP directory']['Members'].value == ['GAME/START.BAT']


def test_dosz_empty_or_damaged_archive(tmp_path: Path) -> None:
    empty = tmp_path / 'empty.dosz'
    with zipfile.ZipFile(empty, 'w'):
        pass
    assert DOSZ.file_match(empty) is FormatMatch.FULL_MATCH

    damaged = tmp_path / 'damaged.dosz'
    damaged.write_bytes(b'PK\x03\x04' + bytes(30))
    assert DOSZ.file_match(damaged) is FormatMatch.BAD_STRUCTURE


def test_dosz_filesystem_members_and_range_reads(tmp_path: Path) -> None:
    path = tmp_path / 'files.dosz'
    item = zipfile.ZipInfo('BIN/START.BAT', date_time=(1993, 6, 1, 12, 13, 14))
    item.compress_type = zipfile.ZIP_DEFLATED
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr(item, b'echo Hello\r\n')
        archive.writestr('BIN/START.BAT/not-a-directory', b'')
        archive.writestr('EMPTY/', b'')
        archive.writestr('../escape', b'ignored')
        archive.writestr('/also-outside', b'ignored')
    rom = DOSZ(path)
    fs = rom['fs0']
    assert isinstance(fs, ROMFSImage)
    assert fs.fs_image is fs
    assert fs.read(4) == b'PK\x03\x04'
    assert list(fs.children) == ['BIN', 'EMPTY']
    folder = fs.children['BIN']
    assert isinstance(folder, ROMFSDir)
    assert folder.name == 'BIN'
    assert folder.fs_image is fs
    child = folder.children['START.BAT']
    assert isinstance(child, ROMFSFile)
    assert child.fs_image is fs
    assert child.metadata['modified'] == '1993-06-01T12:13:14'
    assert child.seek(5) == 5
    assert child.read(5) == b'Hello'
    assert child.read() == b'\r\n'


def test_dosc_detection_and_launch_configurations(tmp_path: Path) -> None:
    path = tmp_path / 'game.dosc'
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('DOS.YML', b'run_path: GAME.EXE\n')
        archive.writestr('[Sound Blaster]/DOS.YML', b'run_path: SETUP.EXE\n')
        archive.writestr('[Sound Blaster]/AUDIO.CFG', b'')
        archive.writestr('[AdLib]/', b'')
        archive.writestr('[NOTICE]', b'')
    assert (DOSC, FormatMatch.FULL_MATCH) in REGISTRY.detect_format(path)
    assert DOSC.file_match(path, ignore_extensions=True) is FormatMatch.NO_MATCH
    assert DOSZ.file_match(path) is FormatMatch.NO_MATCH
    assert DOSC(path).info['launch_configurations'] == ('AdLib', 'Sound Blaster')


def test_dosc_stored_files_and_dosz_companion(tmp_path: Path) -> None:
    package = tmp_path / 'game.dosz'
    with zipfile.ZipFile(package, 'w') as archive:
        archive.writestr('GAME.CFG', b'base')
    overlay = tmp_path / 'game.dosc'
    with zipfile.ZipFile(overlay, 'w') as archive:
        archive.writestr('GAME.CFG', b'overlay')
        archive.writestr('[Setup]/DOS.YML', b'run_path: SETUP.EXE\n')

    dosc = DOSC(overlay)
    fs = dosc['fs0']
    assert isinstance(fs, ROMFSImage)
    assert list(fs.children) == ['GAME.CFG', '[Setup]']
    dosz = DOSZ(package)
    assert dosz.auxiliary_paths == (overlay,)
    assert dosz.info['paths'] == {'primary_path': package, 'secondary_paths': (), 'auxiliary_paths': (overlay,)}
    base_fs, overlay_fs = dosz['fs0'], dosz['fs1']
    assert isinstance(base_fs, ROMFSImage)
    assert isinstance(overlay_fs, ROMFSImage)
    base_entry, overlay_entry = base_fs.children['GAME.CFG'], overlay_fs.children['GAME.CFG']
    assert isinstance(base_entry, ROMFSFile)
    assert isinstance(overlay_entry, ROMFSFile)
    assert base_entry.read() == b'base'
    assert overlay_entry.read() == b'overlay'
    assert dosz['overlay'].size == dosc['raw'].size


@pytest.mark.parametrize('autopatch, role', ((True, AuxiliaryRole.APPLIED_PATCH), (False, AuxiliaryRole.UNAPPLIED_PATCH)))
def test_dosz_reports_softpatches_and_overlay(autopatch: bool, role: AuxiliaryRole, tmp_path: Path) -> None:
    '''A package MUST report its softpatches as well as its overlay.'''
    package, overlay, patch = (tmp_path / f'game{extension}' for extension in ('.dosz', '.dosc', '.ips'))
    for path in (package, overlay):
        with zipfile.ZipFile(path, 'w') as archive:
            archive.writestr('GAME.CFG', b'data')
    data = package.read_bytes()
    # Only the stored contents of the member are changed.
    patch.write_bytes(IPSPatch.generate(BytesIO(data), BytesIO(data.replace(b'data', b'DATA', 1))))

    rom = DOSZ(package, autopatch=autopatch)
    assert rom.auxiliary_files == (AuxiliaryFile(path=patch, role=role), AuxiliaryFile(path=overlay, role=AuxiliaryRole.OTHER))
    assert rom.auxiliary_paths == (patch, overlay)


def test_dosz_normalized_duplicates_and_invalid_timestamp(tmp_path: Path) -> None:
    path = tmp_path / 'duplicates.dosz'
    invalid = zipfile.ZipInfo('BIN/START.BAT', date_time=(1993, 0, 1, 0, 0, 0))
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr(invalid, b'first')
        archive.writestr('BIN\\START.BAT', b'second')
    fs = DOSZ(path)['fs0']
    assert isinstance(fs, ROMFSImage)
    folder = fs.children['BIN']
    assert isinstance(folder, ROMFSDir)
    assert list(folder.children) == ['START.BAT']
    child = folder.children['START.BAT']
    assert isinstance(child, ROMFSFile)
    assert 'modified' not in child.metadata
    assert child.read() == b'first'


def test_dosz_bad_member_crc_is_reported_on_read(tmp_path: Path) -> None:
    path = tmp_path / 'original.dosz'
    with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_STORED) as archive:
        archive.writestr('GAME.EXE', b'sample payload')
    damaged = tmp_path / 'bad-member.dosz'
    damaged.write_bytes(path.read_bytes().replace(b'sample payload', b'damaged payload'[:14], 1))
    fs = DOSZ(damaged)['fs0']
    assert isinstance(fs, ROMFSImage)
    member = fs.children['GAME.EXE']
    assert isinstance(member, ROMFSFile)
    with pytest.raises(ValueError, match='Cannot read ZIP member'):
        member.read()


@pytest.mark.parametrize('problem', ('directory', 'empty', 'permission'))
def test_dosz_ignores_unreadable_overlay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, problem: str) -> None:
    package = tmp_path / 'game.dosz'
    with zipfile.ZipFile(package, 'w') as archive:
        archive.writestr('GAME.CFG', b'base')
    overlay = package.with_suffix('.dosc')
    if problem == 'directory':
        overlay.mkdir()
    elif problem == 'empty':
        overlay.touch()
    else:
        def unreadable(path: Path, *, skip_container_formats: frozenset[str]) -> DOSC:
            assert path == overlay
            assert skip_container_formats == frozenset({'zip'})
            raise PermissionError(path)
        monkeypatch.setattr(pure, 'DOSC', unreadable)
    rom = DOSZ(package, skip_container_formats={'zip'})
    assert rom.auxiliary_paths == ()
    assert 'fs0' in rom
    assert 'fs1' not in rom


def test_dosc_windows_paths_and_configuration_names(tmp_path: Path) -> None:
    path = tmp_path / 'windows.dosc'
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('EMPTY/', b'')
        archive.writestr('[Setup]/', b'')
        archive.writestr('[Setup]/DOS.YML', b'run_path: SETUP.EXE\n')
        archive.writestr('[]/DOS.YML', b'run_path: GAME.EXE\n')
    # Write the same backslashes to both ZIP headers, independent of host path normalization.
    stored = path.read_bytes()
    for prefix in (b'EMPTY', b'[Setup]', b'[]'):
        stored = stored.replace(prefix + b'/', prefix + b'\\')
    path.write_bytes(stored)
    rom = DOSC(path)
    fs = rom['fs0']
    assert isinstance(fs, ROMFSImage)
    empty = fs.children['EMPTY']
    assert isinstance(empty, ROMFSDir)
    assert not empty.children
    setup = fs.children['[Setup]']
    assert isinstance(setup, ROMFSDir)
    config = setup.children['DOS.YML']
    assert isinstance(config, ROMFSFile)
    assert config.read() == b'run_path: SETUP.EXE\n'
    assert rom.info['launch_configurations'] == ('Setup',)
    names = rom.headers['DOSBox Pure ZIP directory']['Members'].value
    assert names in (['[Setup]\\DOS.YML', '[]\\DOS.YML'], ['[Setup]/DOS.YML', '[]/DOS.YML'])


def test_libretro_id(tmp_path: Path) -> None:
    '''The libretro ID MUST be the CRC32 of the file, as RetroArch does not list `.dosz` or `.dosc` in extension_to_file_type().'''
    package, overlay = tmp_path / 'game.dosz', tmp_path / 'game.dosc'
    for path in (package, overlay):
        with zipfile.ZipFile(path, 'w') as archive:
            archive.writestr('GAME.CFG', path.suffix)
    rom = DOSZ(package)
    # The overlay is not part of the file that RetroArch reads.
    assert rom.auxiliary_paths == (overlay,)
    check_ids(rom, package.read_bytes())
    check_ids(DOSC(overlay), overlay.read_bytes())
