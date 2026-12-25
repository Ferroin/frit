# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the container creation and conversion commands.'''

from typing import TYPE_CHECKING
lazy import gzip
lazy import tarfile

lazy from io import BytesIO
lazy from zipfile import ZipFile

import pytest

lazy from click.testing import CliRunner

lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.util import ExitStatus

if TYPE_CHECKING:
    from pathlib import Path


def test_create_directory(tmp_path: Path) -> None:
    '''Archive creation MUST use relative member paths and exclude its own output.'''
    source = tmp_path / 'input'
    (source / 'nested').mkdir(parents=True)
    (source / 'nested' / 'sample.bin').write_bytes(b'bytes')
    result = CliRunner().invoke(CLI, ('container', 'create', 'ZIP', str(source), str(source), '--flags', 'type=zip'))
    assert result.exit_code == 0, result.output
    assert result.stdout == ''
    with ZipFile(source / 'input.zip') as archive:
        assert archive.namelist() == ['nested/sample.bin']
        assert archive.read('nested/sample.bin') == b'bytes'


@pytest.mark.parametrize('directory', (False, True))
@pytest.mark.parametrize('terminal', (False, True))
def test_create_progress(tmp_path: Path, directory: bool, terminal: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Creation MUST show the uncompressed bytes added out of the input size on stderr, on a terminal only.'''
    from click import unstyle
    from click.testing import _NamedTextIOWrapper

    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda stream: terminal and stream.name == '<stderr>')
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('COLUMNS', '100')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    monkeypatch.setenv('TTY_INTERACTIVE', '1')
    source = tmp_path / 'input'
    (source / 'nested').mkdir(parents=True)
    (source / 'a').write_bytes(b'data' * 4)
    (source / 'nested' / 'b').write_bytes(b'data' * 8)
    arguments = ('ZIP', str(source), str(tmp_path / 'out.zip')) if directory else ('gz', str(source / 'a'), str(tmp_path / 'a.gz'))
    result = CliRunner().invoke(CLI, ('container', 'create', *arguments))
    assert result.exit_code == 0, result.output
    assert result.stdout == ''
    assert ('Generating Container' in result.stderr) is terminal
    assert (f'{48 if directory else 16}/{48 if directory else 16} bytes' in unstyle(result.stderr)) is terminal


def test_create_file(zip_file: Path) -> None:
    '''Creating from a file MUST preserve its bytes, even if the file is itself an archive.'''
    output = zip_file.with_suffix('.gz')
    result = CliRunner().invoke(CLI, ('container', 'create', 'gz', str(zip_file), str(output)))
    assert result.exit_code == 0, result.output
    assert gzip.decompress(output.read_bytes()) == zip_file.read_bytes()

    result = CliRunner().invoke(CLI, ('container', 'create', 'gz', str(zip_file), str(output)))
    assert result.exit_code != 0
    assert 'Output already exists' in result.output
    assert gzip.decompress(output.read_bytes()) == zip_file.read_bytes()


@pytest.mark.parametrize(('fmt', 'flags', 'error'), (
    ('gzip', (), 'requires an archive'),
    ('tar', (), 'does not support container creation'),
    ('zip', ('missing',), 'Unknown flag'),
    ('zip', ('type=zip', 'type=zip'), 'given more than once'),
    ('zip', ('type',), 'requires a value'),
    ('zip', ('type=unknown',), 'must be one of'),
))
def test_create_errors(tmp_path: Path, fmt: str, flags: tuple[str, ...], error: str) -> None:
    '''Invalid creation requests MUST fail without creating the output.'''
    destination = tmp_path / 'output'
    options = tuple(arg for flag in flags for arg in ('--flags', flag))
    result = CliRunner().invoke(CLI, ('container', 'create', fmt, str(tmp_path), str(destination), *options))
    assert result.exit_code != 0
    assert error in result.output
    assert not destination.exists()


@pytest.mark.parametrize('compressed', (False, True))
@pytest.mark.parametrize('terminal', (False, True))
def test_convert_progress(tmp_path: Path, compressed: bool, terminal: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Conversion MUST show the uncompressed bytes added out of the source's uncompressed size on stderr, on a terminal only.'''
    from click import unstyle
    from click.testing import _NamedTextIOWrapper

    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda stream: terminal and stream.name == '<stderr>')
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('COLUMNS', '100')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    monkeypatch.setenv('TTY_INTERACTIVE', '1')
    if compressed:
        source = tmp_path / 'input.gz'
        source.write_bytes(gzip.compress(b'data' * 4))
    else:
        source = tmp_path / 'input.zip'
        with ZipFile(source, 'w') as archive:
            archive.writestr('dir/', b'')
            archive.writestr('dir/a', b'data' * 4)
            archive.writestr('b', b'data' * 8)
    result = CliRunner().invoke(CLI, ('container', 'convert', str(source), 'ZIP', str(tmp_path / 'output.zip'), '--flags', 'type=zip'))
    assert result.exit_code == 0, result.output
    assert result.stdout == ''
    assert ('Generating Container' in result.stderr) is terminal
    total = 16 if compressed else 48
    assert (f'{total}/{total} bytes' in unstyle(result.stderr)) is terminal


@pytest.mark.parametrize('count', (0, 1, 2))
def test_convert_archive(tmp_path: Path, count: int) -> None:
    '''Conversion to a compressed format MUST count only files in the source archive.'''
    source = tmp_path / 'input.zip'
    with ZipFile(source, 'w') as archive:
        archive.writestr('dir/', b'')
        for index in range(count):
            archive.writestr(f'dir/file{index}', b'data')
    output = tmp_path / 'output.gz'
    result = CliRunner().invoke(CLI, ('container', 'convert', str(source), 'gz', str(output)))
    if count == 1:
        assert result.exit_code == 0, result.output
        assert gzip.decompress(output.read_bytes()) == b'data'
    else:
        assert result.exit_code != 0
        assert 'exactly one file' in result.output
        assert not output.exists()


@pytest.mark.parametrize(('name', 'fmt', 'expected'), (
    ('input.ZIP', 'gzip', 'file.bin.gz'),
    ('input.zip', 'zip', 'input.zip'),
    ('input.data', 'tar', None),
    ('game.bin.gz', 'zip', 'game.bin.zip'),
    ('game.bin.gz', 'xz', 'game.bin.xz'),
))
def test_convert_to_directory(name: str, fmt: str, expected: str | None, tmp_path: Path) -> None:
    '''In a directory, the container MUST be named after the source, or after the only file if it becomes a compressed file.'''
    source = tmp_path / name
    if name.endswith('.gz'):
        source.write_bytes(gzip.compress(b'data'))
    else:
        with ZipFile(source, 'w') as archive:
            archive.writestr('dir/file.bin', b'data')
    target = tmp_path / 'out'
    target.mkdir()
    result = CliRunner().invoke(CLI, ('container', 'convert', str(source), fmt, str(target)))
    if expected is None:
        assert result.exit_code != 0
    else:
        assert result.exit_code == 0, result.output
    assert [path.name for path in target.iterdir()] == ([] if expected is None else [expected])


@pytest.mark.parametrize(('member', 'expected'), (('..\\..\\evil', '.._.._evil.gz'), ('dir/..', 'output.gz')))
def test_convert_unsafe_member(member: str, expected: str, tmp_path: Path) -> None:
    '''The name of a file in an archive MUST NOT make the container be written outside of the directory.'''
    source = tmp_path / 'input.tar'
    with tarfile.open(source, 'w') as archive:
        info = tarfile.TarInfo(member)
        info.size = 4
        archive.addfile(info, BytesIO(b'data'))
    target = tmp_path / 'a' / 'b'
    target.mkdir(parents=True)
    result = CliRunner().invoke(CLI, ('container', 'convert', str(source), 'gzip', str(target)))
    assert result.exit_code == 0, result.output
    assert tuple(tmp_path.rglob('*.gz')) == (target / expected,)


def test_convert_to_archive(gzip_file: Path) -> None:
    '''An explicit input format and a target creation flag MUST be honored.'''
    source = gzip_file.rename(gzip_file.with_suffix('.data'))
    output = source.with_suffix('.zip')
    result = CliRunner().invoke(CLI, (
        'container', 'convert', '--source-format', 'gzip', str(source), 'zip', str(output), '--flag', 'type=zip',
    ))
    assert result.exit_code == 0, result.output
    with ZipFile(output) as archive:
        assert archive.read('game.bin') == b'data'


def test_convert_between_archives(tmp_path: Path) -> None:
    '''Archive-to-archive conversion MUST keep files and directory entries.'''
    source = tmp_path / 'input.data'
    with ZipFile(source, 'w') as archive:
        archive.writestr('empty/', b'')
        archive.writestr('a', b'first')
        archive.writestr('nested/b', b'second')
    output = tmp_path / 'output.zip'
    result = CliRunner().invoke(CLI, (
        'container', 'convert', '--input-format', 'zip', str(source), 'zip', str(output), '--flags', 'type=zip',
    ))
    assert result.exit_code == 0, result.output
    with ZipFile(output) as archive:
        assert set(archive.namelist()) == {'empty/', 'a', 'nested/b'}
        assert archive.read('a') == b'first'
        assert archive.read('nested/b') == b'second'


def test_convert_exclude_format(zip_file: Path) -> None:
    '''Excluded source formats MUST be omitted from autodetection.'''
    result = CliRunner().invoke(CLI, (
        'container', 'convert', str(zip_file), 'gz', str(zip_file.with_suffix('.gz')), '--exclude-container-formats', 'zip',
    ))
    assert result.exit_code == ExitStatus.AUTODETECTION_FAILED


def test_create_backend_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Backend errors during container creation MUST be reported as ClickExceptions.'''
    from frit.core.registry import CONTAINER_REGISTRY

    source = tmp_path / 'input.bin'
    source.write_bytes(b'data')
    output = tmp_path / 'out.gz'

    def fail(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError('backend boom')

    monkeypatch.setattr(CONTAINER_REGISTRY['gz'], 'create', fail)
    result = CliRunner().invoke(CLI, ('container', 'create', 'gz', str(source), str(output)))
    assert result.exit_code != 0
    assert 'backend boom' in result.output


def test_create_os_error(tmp_path: Path) -> None:
    '''Filesystem OSErrors when creating the output directory MUST be reported as ClickExceptions.'''
    source = tmp_path / 'input.bin'
    source.write_bytes(b'data')
    blocker = tmp_path / 'blocker'
    blocker.write_bytes(b'x')
    result = CliRunner().invoke(CLI, ('container', 'create', 'gz', str(source), str(blocker / 'out.gz')))
    assert result.exit_code != 0
    assert 'Could not write' in result.output
