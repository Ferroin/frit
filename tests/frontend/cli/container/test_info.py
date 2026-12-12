# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the container information command.'''

from typing import TYPE_CHECKING
lazy import json

import pytest
lazy import yaml

lazy from click.testing import CliRunner

lazy from frit.core.file.container.gzip import GZip
lazy from frit.core.file.container.zip import Zip
lazy from frit.frontend.cli.container.info import info
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.util import ExitStatus

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize('fmt', ((), ('--format', 'zip')))
def test_info_zip(fmt: tuple[str, ...], zip_file: Path) -> None:
    '''The info command MUST print the YAML information for the container.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'container', 'info', *fmt, str(zip_file)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == Zip(zip_file).serializable_info


@pytest.mark.parametrize('fmt', ((), ('--format', 'gz')))
def test_info_gzip(fmt: tuple[str, ...], gzip_file: Path) -> None:
    '''The info command MUST support compressed files, including by format alias.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'container', 'info', *fmt, str(gzip_file)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == GZip(gzip_file).serializable_info


def test_info_json(zip_file: Path) -> None:
    '''Structured output formats MUST be supported through the top-level group.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'container', 'info', str(zip_file)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert json.loads(result.stdout) == {'path': str(zip_file), 'format': 'zip'}


def test_info_exclude_formats(zip_file: Path) -> None:
    '''The info command MUST NOT detect containers as a format listed in --exclude-container-formats.'''
    result = CliRunner().invoke(info, ('--exclude-container-formats', 'zip', str(zip_file)))
    assert result.exit_code == ExitStatus.AUTODETECTION_FAILED


def test_info_bad_container(gzip_file: Path) -> None:
    '''Containers that cannot be parsed as the requested format MUST exit with the bad-container status.'''
    result = CliRunner().invoke(info, ('--format', 'zip', str(gzip_file)))
    assert result.exit_code == ExitStatus.BAD_CONTAINER


def test_verify_gzip_checks_trailer(tmp_path: Path) -> None:
    '''Verify MUST identify an incorrect uncompressed size even when the CRC matches.'''
    import gzip

    path = tmp_path / 'test.gz'
    path.write_bytes(gzip.compress(b'payload')[:-4] + bytes(4))
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'container', 'verify', '--format', 'gz', str(path)))
    assert result.exit_code == ExitStatus.BAD_CONTAINER, result.output
    report = json.loads(result.stdout)
    assert report['passed'] is False
    assert {check['check']: check['passed'] for check in report['checks']} == {
        'Container structure': True, 'member01:crc32': True, 'member01:size': False,
    }


def test_verify_expansion_limit(tmp_path: Path) -> None:
    '''Container verification MUST honor the limit loaded from the CLI configuration file.'''
    import gzip

    from frit.core.file.expansion import get_max_expanded_size, set_max_expanded_size

    config = tmp_path / 'config.yaml'
    config.write_text('version: 1\nlimits:\n  max-expanded-size: 32\n', encoding='utf-8')
    path = tmp_path / 'test.gz'
    args = ('--config-file', str(config), '--output-format', 'json', 'container', 'verify', '--format', 'gz', str(path))
    previous = get_max_expanded_size()
    try:
        path.write_bytes(gzip.compress(b'x' * 32))
        result = CliRunner().invoke(CLI, args)
        assert result.exit_code == ExitStatus.SUCCESS, result.output
        assert json.loads(result.stdout)['passed'] is True

        path.write_bytes(gzip.compress(b'x' * 33))
        result = CliRunner().invoke(CLI, args)
        assert result.exit_code == ExitStatus.BAD_CONTAINER, result.output
        report = json.loads(result.stdout)
        assert report['passed'] is False
        assert any('configured limit of 32 bytes' in check['detail'] for check in report['checks'])
    finally:
        set_max_expanded_size(previous)


@pytest.mark.parametrize('flag', ('--progress', '--no-progress'))
def test_verify_progress(zip_file: Path, flag: str) -> None:
    '''The progress override MUST control the display without changing the verification.'''
    result = CliRunner().invoke(CLI, ('container', 'verify', flag, str(zip_file)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert ('Verifying' in result.stderr) == (flag == '--progress')


def test_verify_zip_duplicate_entries(tmp_path: Path) -> None:
    '''Verification MUST check each ZIP entry even when several entries have the same name.'''
    import zipfile

    path = tmp_path / 'duplicates.zip'
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('file', b'first entry')
        with pytest.warns(UserWarning, match='Duplicate name'):
            archive.writestr('file', b'second entry')
    path.write_bytes(path.read_bytes().replace(b'first entry', b'wrong entry'))
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'container', 'verify', str(path)))
    assert result.exit_code == ExitStatus.BAD_CONTAINER, result.output
    assert [check['passed'] for check in json.loads(result.stdout)['checks'] if check['check'] == 'crc32'] == [False, True]


@pytest.mark.parametrize('valid', (True, False))
def test_verify_tar_header_checksum(tmp_path: Path, valid: bool) -> None:
    '''Verify MUST check later TAR header checksums even if the first header is valid.'''
    import tarfile

    path = tmp_path / 'test.tar'
    with tarfile.open(path, 'w') as archive:
        archive.addfile(tarfile.TarInfo('first'))
        archive.addfile(tarfile.TarInfo('second'))
    if not valid:
        path.write_bytes(path.read_bytes().replace(b'second', b'broken'))
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'container', 'verify', str(path)))
    assert result.exit_code == (ExitStatus.SUCCESS if valid else ExitStatus.BAD_CONTAINER), result.output
    report = json.loads(result.stdout)
    assert report['passed'] is valid
    assert report['checks'][-1]['passed'] is valid


def test_verify_reports_autodetection_failure(tmp_path: Path) -> None:
    path = tmp_path / 'unknown.bin'
    path.write_bytes(b'not an archive')
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'container', 'verify', str(path)))
    assert result.exit_code == ExitStatus.AUTODETECTION_FAILED, result.output
    report = json.loads(result.stdout)
    assert report['passed'] is False
    assert 'Could not detect or read the input structure' in result.stdout


def test_verify_preserves_file_open_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from frit.frontend.cli.container import util

    path = tmp_path / 'gone.zip'
    path.touch()

    def open_missing(_path: Path) -> None:
        raise FileNotFoundError('File disappeared')

    monkeypatch.setattr(util, 'open_shared', open_missing)
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'container', 'verify', '--format', 'zip', str(path)))
    assert result.exit_code == ExitStatus.FAILED_TO_OPEN_FILE
    assert result.stdout == ''
    assert 'Failed to open file' in result.stderr
