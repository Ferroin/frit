# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for DAT CLI utility functions.'''

from typing import TYPE_CHECKING, Self
lazy import gzip

import pytest
lazy import click
lazy import rich_click

lazy from click.testing import CliRunner

from frit.core.dat.registry import DATABASE_REGISTRY
lazy import frit.frontend.cli.dat.util as dat_util

lazy from frit.core.dat.formats.logiqx import LogiqxDAT
lazy from frit.core.types.exceptions import FRITException
lazy from frit.frontend._common.dat_source import DatabaseID, DatSelection
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.dat.util import get_dat
lazy from frit.frontend.cli.util import ExitStatus

if TYPE_CHECKING:
    from pathlib import Path


def test_datpath_type(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''DATPATH must preserve archive validation and recognize special values only in their bare forms.'''
    monkeypatch.chdir(tmp_path)
    local = tmp_path / 'default'
    local.touch()
    convert = dat_util.DATPATH_TYPE.convert
    assert convert('default', None, None) is DatSelection.DEFAULT
    assert convert('./default', None, None) == local.relative_to(tmp_path)
    assert convert('db:libretro', None, None) == DatabaseID(id='libretro')
    assert convert('db:all', None, None) is DatSelection.ALL
    for value in (local, DatabaseID(id='libretro'), DatSelection.DEFAULT, DatSelection.ALL):
        assert convert(value, None, None) is value
    with pytest.raises(click.BadParameter, match="'none' is not accepted"):
        convert('none', None, None)
    with pytest.raises(click.BadParameter, match='does not exist'):
        convert('./none', None, None)


def test_get_dat_explicit(dat_file: Path) -> None:
    '''get_dat MUST load a DAT with an explicitly specified format.'''
    with click.Context(click.Command('info')) as ctx:
        dat = get_dat(ctx, dat_file, fmt='logiqx')
        assert isinstance(dat, LogiqxDAT)
        assert dat.name == 'Test System'


def test_get_dat_unknown_format(dat_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''get_dat MUST exit with INVALID_FORMAT when given an unknown format ID.'''
    messages: list[str] = []
    monkeypatch.setattr(dat_util._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))
    with click.Context(click.Command('info')) as ctx:
        with pytest.raises(click.exceptions.Exit) as exc:
            get_dat(ctx, dat_file, fmt='bogus')
    assert exc.value.exit_code == ExitStatus.INVALID_FORMAT
    assert messages == ['bogus is not a recognized DAT format']


def test_get_dat_explicit_open_failure(dat_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''get_dat MUST exit with FAILED_TO_OPEN_FILE when opening the DAT fails.'''
    monkeypatch.setattr(LogiqxDAT, '__init__', lambda *a, **kw: (_ for _ in ()).throw(OSError('nope')))
    messages: list[str] = []
    monkeypatch.setattr(dat_util._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))
    with click.Context(click.Command('info')) as ctx:
        with pytest.raises(click.exceptions.Exit) as exc:
            get_dat(ctx, dat_file, fmt='logiqx')
    assert exc.value.exit_code == ExitStatus.FAILED_TO_OPEN_FILE
    assert messages == [f'Failed to open file {dat_file}']


def test_get_dat_explicit_bad_dat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''get_dat MUST exit with BAD_DAT when parsing with an explicit format fails.'''
    bad = tmp_path / 'bad.dat'
    bad.write_text('not a logiqx dat', encoding='utf-8')
    messages: list[str] = []
    monkeypatch.setattr(dat_util._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))
    with click.Context(click.Command('info')) as ctx:
        with pytest.raises(click.exceptions.Exit) as exc:
            get_dat(ctx, bad, fmt='logiqx')
    assert exc.value.exit_code == ExitStatus.BAD_DAT
    assert messages == [f'Parsing {bad} as logiqx DAT failed']


def test_get_dat_autodetect(dat_file: Path) -> None:
    '''get_dat MUST autodetect and load a valid DAT file.'''
    with click.Context(click.Command('info')) as ctx:
        dat = get_dat(ctx, dat_file)
        assert isinstance(dat, LogiqxDAT)


def test_get_dat_autodetect_failed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''get_dat MUST exit with AUTODETECTION_FAILED when no format matches.'''
    unknown = tmp_path / 'unknown.bin'
    unknown.write_bytes(b'not a dat')
    messages: list[str] = []
    monkeypatch.setattr(dat_util._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))
    with click.Context(click.Command('info')) as ctx:
        with pytest.raises(click.exceptions.Exit) as exc:
            get_dat(ctx, unknown)
    assert exc.value.exit_code == ExitStatus.AUTODETECTION_FAILED
    assert messages == [f'Could not determine format of {unknown}']


def test_get_dat_autodetect_multiple(dat_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''get_dat MUST prompt the user to select a format when multiple formats are detected.'''
    monkeypatch.setattr(DATABASE_REGISTRY.__class__, 'detect_format', lambda *a, **kw: [(LogiqxDAT, 1), (LogiqxDAT, 1)])
    monkeypatch.setattr(rich_click, 'prompt', lambda *a, **kw: 'logiqx')
    messages: list[str] = []
    monkeypatch.setattr(dat_util._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))
    with click.Context(click.Command('info')) as ctx:
        dat = get_dat(ctx, dat_file)
    assert isinstance(dat, LogiqxDAT)
    assert messages == ['Multiple DAT formats detected: logiqx-xml logiqx-xml']


def test_get_dat_autodetect_bad_dat(dat_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''get_dat MUST exit with BAD_DAT when loading the autodetected format fails.'''
    class _BrokenDAT:
        __slots__ = ()

        META = LogiqxDAT.META

        def __init__(self: Self, *a: object, **kw: object) -> None:
            raise FRITException('broken')

    monkeypatch.setattr(DATABASE_REGISTRY.__class__, 'detect_format', lambda *a, **kw: [(_BrokenDAT, 1)])
    messages: list[str] = []
    monkeypatch.setattr(dat_util._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))
    with click.Context(click.Command('info')) as ctx:
        with pytest.raises(click.exceptions.Exit) as exc:
            get_dat(ctx, dat_file)
    assert exc.value.exit_code == ExitStatus.BAD_DAT
    assert messages == [f'Parsing {dat_file} as logiqx-xml DAT failed']


def test_get_dat_autodetect_open_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''get_dat MUST exit with FAILED_TO_OPEN_FILE when autodetection fails to open the file.'''
    missing = tmp_path / 'missing.dat'
    monkeypatch.setattr(DATABASE_REGISTRY.__class__, 'detect_format', lambda *a, **kw: (_ for _ in ()).throw(OSError('nope')))
    messages: list[str] = []
    monkeypatch.setattr(dat_util._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))
    with click.Context(click.Command('info')) as ctx:
        with pytest.raises(click.exceptions.Exit) as exc:
            get_dat(ctx, missing)
    assert exc.value.exit_code == ExitStatus.FAILED_TO_OPEN_FILE
    assert messages == [f'Failed to open file {missing}']


def test_get_dat_exclude_formats(dat_file: Path) -> None:
    '''get_dat MUST skip formats listed in skip_formats during autodetection.'''
    with click.Context(click.Command('info')) as ctx:
        with pytest.raises(click.exceptions.Exit) as exc:
            get_dat(ctx, dat_file, skip_formats=('logiqx',))
    assert exc.value.exit_code == ExitStatus.AUTODETECTION_FAILED


def test_get_dat_exclude_container_formats(dat_file: Path, tmp_path: Path) -> None:
    '''get_dat MUST skip container formats listed in skip_container_formats.'''
    gz_dat = tmp_path / 'test.dat.gz'
    with gzip.open(gz_dat, 'wb') as f:
        f.write(dat_file.read_bytes())

    with click.Context(click.Command('info')) as ctx:
        dat = get_dat(ctx, gz_dat)
        assert isinstance(dat, LogiqxDAT)

        with pytest.raises(click.exceptions.Exit) as exc:
            get_dat(ctx, gz_dat, skip_container_formats=('gzip',))
    assert exc.value.exit_code == ExitStatus.AUTODETECTION_FAILED


@pytest.mark.parametrize('command', ('info', 'match', 'report', 'cache'))
@pytest.mark.parametrize(('output_format', 'terminal'), (('human', True), ('human', False), ('json', True)))
def test_dat_load_progress(
    command: str,
    output_format: str,
    terminal: bool,
    dat_file: Path,
    sample_rom: Path,
    tmp_path: Path,
    config_home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''DAT loading commands MUST show file counts on stderr for human terminal output.'''
    from click import unstyle
    from click.testing import _NamedTextIOWrapper

    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda self: terminal)
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('COLUMNS', '100')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    monkeypatch.setenv('TTY_INTERACTIVE', '1')
    (config_home / 'config.yaml').write_text('version: 1\nconcurrency:\n  workers: 0\n', encoding='utf-8')

    dats = tmp_path / 'dats'
    dats.mkdir()
    for name in ('first.dat', 'second.dat'):
        (dats / name).write_bytes(dat_file.read_bytes())
    (dats / 'readme.txt').write_text('DAT collection', encoding='utf-8')

    label = 'Loading DAT files'
    args: tuple[str, ...]
    match command:
        case 'info':
            args = (str(dat_file),)
            count = '1/1'
        case 'match':
            args = ('--no-autopatch', '--format', 'a2600', str(dats), str(sample_rom))
            count = '2/2'
        case 'report':
            roms = tmp_path / 'roms'
            roms.mkdir()
            sample_rom.rename(roms / sample_rom.name)
            args = (str(dats), str(roms), str(tmp_path / 'report.csv'))
            count = '2/2'
        case _:
            args = (str(dats),)
            label = 'Checking files for DATs'
            count = '3/3'

    cli_args = ('--output-format', output_format, 'dat', command)
    result = CliRunner().invoke(CLI, (*cli_args, *args))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert label not in result.stdout
    if output_format == 'human' and terminal:
        assert any(label in line and count in line for line in unstyle(result.stderr).splitlines())
        if command == 'match':
            quiet = CliRunner().invoke(CLI, (*cli_args, '--quiet', *args))
            assert quiet.exit_code == ExitStatus.SUCCESS, quiet.output
            assert label not in quiet.stderr
    else:
        assert label not in result.stderr
