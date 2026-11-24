# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the container extraction command.'''

from typing import TYPE_CHECKING
lazy from zipfile import ZipFile

import pytest

lazy from click.testing import CliRunner

lazy from frit.frontend.cli.core import CLI

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(('member', 'files', 'empty'), (
    ('', ('outside', 'dir/a', 'dir/deep/b'), 'dir/empty'),
    ('dir', ('a', 'deep/b'), 'empty'),
    ('dir/empty', (), ''),
))
def test_extract_directory(tmp_path: Path, member: str, files: tuple[str, ...], empty: str) -> None:
    '''Whole and partial archive extraction MUST preserve relative paths, including empty directories.'''
    source = tmp_path / 'archive.zip'
    with ZipFile(source, 'w') as archive:
        for name in ('outside', 'dir/a', 'dir/deep/b'):
            archive.writestr(name, b'data')
        archive.writestr('dir/empty/', b'')
    output = tmp_path / 'output'
    result = CliRunner().invoke(CLI, ('container', 'extract', str(source / member), str(output)))
    assert result.exit_code == 0, result.output
    assert result.stdout == ''
    assert tuple(sorted(path.relative_to(output).as_posix() for path in output.rglob('*') if path.is_file())) == tuple(sorted(files))
    assert all((output / name).read_bytes() == b'data' for name in files)
    assert (output / empty).is_dir()


@pytest.mark.parametrize('directory', (False, True))
def test_extract_member(zip_file: Path, directory: bool) -> None:
    '''An individual archive member MUST extract as a file to either type of output path.'''
    output = zip_file.parent / 'destination'
    if directory:
        output.mkdir()
    result = CliRunner().invoke(CLI, ('container', 'extract', '--format', 'zip', str(zip_file / 'game.bin'), str(output)))
    assert result.exit_code == 0, result.output
    actual = output / 'game.bin' if directory else output
    assert actual.read_bytes() == b'data'
    result = CliRunner().invoke(CLI, ('container', 'extract', str(zip_file / 'game.bin'), str(output)))
    assert result.exit_code != 0
    assert 'Output already exists' in result.output
    assert actual.read_bytes() == b'data'


def test_extract_compressed(gzip_file: Path) -> None:
    '''Extraction to an existing directory MUST remove the compression extension from the filename.'''
    output = gzip_file.parent / 'extracted'
    output.mkdir()
    result = CliRunner().invoke(CLI, ('container', 'extract', str(gzip_file), str(output)))
    assert result.exit_code == 0, result.output
    assert (output / 'game.bin').read_bytes() == b'data'


def test_extract_missing_member(zip_file: Path) -> None:
    '''Extraction MUST fail for a missing archive member.'''
    output = zip_file.parent / 'destination'
    result = CliRunner().invoke(CLI, ('container', 'extract', str(zip_file / 'missing'), str(output)))
    assert result.exit_code != 0
    assert 'does not exist' in result.output
    assert not output.exists()


def test_extract_compressed_member(gzip_file: Path) -> None:
    '''A path into a compressed file MUST fail.'''
    output = gzip_file.parent / 'destination'
    result = CliRunner().invoke(CLI, ('container', 'extract', str(gzip_file / 'missing'), str(output)))
    assert result.exit_code != 0
    assert 'is not an archive' in result.output
    assert not output.exists()
