# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Integration tests for virtual archive paths in the CLI.'''

from typing import TYPE_CHECKING
lazy import json
lazy import os

lazy from pathlib import Path
lazy from zipfile import ZipFile

import pytest
lazy import rich_click as click

lazy from click.testing import CliRunner

lazy from frit.core.file import open_file
lazy from frit.frontend.cli._paths import ArchivePath
lazy from frit.frontend.cli.core import CLI

if TYPE_CHECKING:
    from collections.abc import Callable


@pytest.mark.sandbox_unsafe
@pytest.mark.parametrize('separator', ('/', '#'))
def test_archive_rom_paths(tmp_path: Path, get_test_data: Callable[[str], Path], separator: str) -> None:
    '''ROM commands MUST accept both spellings, and reports MUST show the path with the platform's separators.'''
    (tmp_path / 'roms').write_bytes(b'Other file')
    archive = tmp_path / 'roms#1.zip'
    member = 'nes/game#1.nes'
    with ZipFile(archive, 'w') as output:
        output.write(get_test_data('240pee.nes'), member)
        output.writestr('readme.txt', 'Test archive')

    runner = CliRunner()
    result = runner.invoke(CLI, ('rom', 'info', '--skip-hashes', '--no-autopatch', f'{archive}{separator}{member}'))
    assert result.exit_code == 0, result.output
    report = tmp_path / 'report.json'
    result = runner.invoke(CLI, ('rom', 'report', '--report-format', 'json', '--min-match', 'FULL_MATCH',
                                 f'{archive}{separator}nes', str(report)))
    assert result.exit_code == 0, result.output
    assert 'game#1.nes' in report.read_text()
    root_report = tmp_path / 'root.json'
    result = runner.invoke(CLI, ('rom', 'report', '--report-format', 'json', '--min-match', 'FULL_MATCH',
                                 str(archive), str(root_report)))
    assert result.exit_code == 0, result.output
    assert [row['path'] for row in json.loads(root_report.read_text())] == [os.path.join('nes', 'game#1.nes')]
    missing = runner.invoke(CLI, ('rom', 'info', f'{archive}{separator}nes/missing.nes'))
    assert missing.exit_code == 2, missing.output


@pytest.mark.parametrize('separator', ('/', '#'))
def test_archive_raw_inputs(tmp_path: Path, separator: str) -> None:
    '''Container and patch commands MUST read raw bytes of explicitly selected members.'''
    archive = tmp_path / 'inputs.zip'
    with ZipFile(archive, 'w') as output:
        output.writestr('assets/game.bin', b'abc')
        output.writestr('assets/game.ips', b'PATCH\x00\x00\x01\x00\x01zEOF')
    game = f'{archive}{separator}assets/game.bin'
    patch = f'{archive}{separator}assets/game.ips'
    runner = CliRunner()
    result = runner.invoke(CLI, ('container', 'cat', game))
    assert result.exit_code == 0, result.output
    assert result.stdout_bytes == b'abc'

    patched = tmp_path / 'patched.bin'
    result = runner.invoke(CLI, ('patch', 'apply', game, patch, str(patched)))
    assert result.exit_code == 0, result.output
    assert patched.read_bytes() == b'azc'

    result = runner.invoke(CLI, ('--output-format', 'json', 'patch', 'info', patch))
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)['name'] == (archive / 'assets' / 'game.ips').as_posix()

    copied = tmp_path / 'copied'
    result = runner.invoke(CLI, ('container', 'cp', f'{archive}{separator}assets', str(copied)))
    assert result.exit_code == 0, result.output
    assert (copied / 'game.bin').read_bytes() == b'abc'


def test_literal_hash_path(tmp_path: Path) -> None:
    '''An existing filesystem path containing a hash MUST take precedence over a virtual member.'''
    archive = tmp_path / 'inputs.zip'
    with ZipFile(archive, 'w') as output:
        output.writestr('patch.ips', b'not a patch')
    host = tmp_path / 'inputs.zip#patch.ips'
    host.write_bytes(b'PATCHEOF')
    result = CliRunner().invoke(CLI, ('patch', 'info', str(host)))
    assert result.exit_code == 0, result.output


@pytest.mark.parametrize('separator', ('/', '#'))
def test_trailing_separator(tmp_path: Path, separator: str) -> None:
    '''A member path ending in a separator MUST only name a directory, however the member is separated.'''
    archive = tmp_path / 'inputs.zip'
    with ZipFile(archive, 'w') as output:
        output.writestr('dir/rom.bin', b'abc')
    runner = CliRunner()
    for command in ('ls', 'cat'):
        result = runner.invoke(CLI, ('container', command, f'{archive}{separator}dir/rom.bin/'))
        assert result.exit_code != 0, result.output
    result = runner.invoke(CLI, ('container', 'ls', f'{archive}{separator}dir/'))
    assert result.exit_code == 0, result.output
    result = runner.invoke(CLI, ('patch', 'info', f'{archive}{separator}dir/rom.bin/'))
    assert result.exit_code == 2, result.output


def test_archive_root_trailing_separator(tmp_path: Path) -> None:
    '''An archive named with a trailing separator MUST be treated as its root, not rejected as missing.'''
    archive = tmp_path / 'inputs.zip'
    with ZipFile(archive, 'w') as output:
        output.writestr('dir/rom.bin', b'abc')
    result = CliRunner().invoke(CLI, ('patch', 'info', f'{archive}/'))
    assert result.exit_code == 2, result.output
    assert 'does not exist' not in result.output
    result = CliRunner().invoke(CLI, ('container', 'ls', f'{archive}/'))
    assert result.exit_code == 0, result.output


def test_archive_path_unreadable_container(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''ArchivePath MUST reject an archive container that is not readable.'''
    archive = tmp_path / 'inputs.zip'
    with ZipFile(archive, 'w') as output:
        output.writestr('dir/rom.bin', b'abc')
    monkeypatch.setattr(os, 'access', lambda _path, _mode: False)
    with pytest.raises(click.BadParameter, match='is not readable'):
        ArchivePath(exists=True).convert(f'{archive}#dir/rom.bin', None, None)


@pytest.mark.parametrize('separator', ('/', '#'))
def test_archive_path_drive_letters(tmp_path: Path, separator: str) -> None:
    '''ArchivePath MUST accept members with names that look like they start with a drive letter.'''
    archive = tmp_path / 'inputs.zip'
    names = ('x:y.bin', 'x:/z.bin', 'dir/x:y.bin')
    with ZipFile(archive, 'w') as output:
        for name in names:
            output.writestr(name, name)
    for name in names:
        path = ArchivePath(exists=True).convert(f'{archive}{separator}{name}', None, None)
        assert path == Path(f'{archive}/{name}')
        assert open_file(path).file.read() == name.encode()


def test_archive_path_rejects_parent_traversal(tmp_path: Path) -> None:
    '''ArchivePath MUST reject member paths containing parent directory traversal.'''
    archive = tmp_path / 'inputs.zip'
    with ZipFile(archive, 'w') as output:
        output.writestr('dir/rom.bin', b'abc')
    with pytest.raises(click.BadParameter, match='Invalid archive member path'):
        ArchivePath(exists=True).convert(f'{archive}#../rom.bin', None, None)
