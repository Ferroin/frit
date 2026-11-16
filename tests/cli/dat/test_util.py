# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for DAT CLI utility functions.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'frit.cli.dat.util',
    'frit.cli.util',
    'frit.core.types.exceptions',
    'frit.dat.formats.logiqx',
    'frit.dat.registry',
    'gzip',
    'pytest',
    'typing',
)

import gzip

from typing import TYPE_CHECKING

import click
import pytest

import frit.cli.dat.util as dat_util

from frit.cli.dat.util import get_dat
from frit.cli.util import ExitStatus
from frit.core.types.exceptions import FRITException
from frit.dat.formats.logiqx import LogiqxDAT
from frit.dat.registry import DATABASE_REGISTRY

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


def test_get_dat_explicit(dat_file: Path) -> None:
    '''get_dat MUST load a DAT with an explicitly specified format.'''
    with click.Context(click.Command('info')) as ctx:
        dat = get_dat(ctx, dat_file, fmt='logiqx')
        assert isinstance(dat, LogiqxDAT)
        assert dat.name == 'Test System'


def test_get_dat_unknown_format(dat_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''get_dat MUST exit with INVALID_FORMAT when given an unknown format ID.'''
    messages: list[str] = []
    monkeypatch.setattr(dat_util, 'log_message', lambda log, level, msg: messages.append(msg))
    with click.Context(click.Command('info')) as ctx:
        with pytest.raises(click.exceptions.Exit) as exc:
            get_dat(ctx, dat_file, fmt='bogus')
    assert exc.value.exit_code == ExitStatus.INVALID_FORMAT
    assert messages == ['bogus is not a recognized DAT format']


def test_get_dat_explicit_open_failure(dat_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''get_dat MUST exit with FAILED_TO_OPEN_FILE when opening the DAT fails.'''
    monkeypatch.setattr(LogiqxDAT, '__init__', lambda *a, **kw: (_ for _ in ()).throw(OSError('nope')))
    messages: list[str] = []
    monkeypatch.setattr(dat_util, 'log_message', lambda log, level, msg: messages.append(msg))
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
    monkeypatch.setattr(dat_util, 'log_message', lambda log, level, msg: messages.append(msg))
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
    monkeypatch.setattr(dat_util, 'log_message', lambda log, level, msg: messages.append(msg))
    with click.Context(click.Command('info')) as ctx:
        with pytest.raises(click.exceptions.Exit) as exc:
            get_dat(ctx, unknown)
    assert exc.value.exit_code == ExitStatus.AUTODETECTION_FAILED
    assert messages == [f'Could not determine format of {unknown}']


def test_get_dat_autodetect_multiple(dat_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''get_dat MUST prompt the user to select a format when multiple formats are detected.'''
    monkeypatch.setattr(DATABASE_REGISTRY.__class__, 'detect_format', lambda *a, **kw: [(LogiqxDAT, 1), (LogiqxDAT, 1)])
    monkeypatch.setattr(click, 'prompt', lambda *a, **kw: 'logiqx')
    messages: list[str] = []
    monkeypatch.setattr(dat_util, 'log_message', lambda log, level, msg: messages.append(msg))
    with click.Context(click.Command('info')) as ctx:
        dat = get_dat(ctx, dat_file)
    assert isinstance(dat, LogiqxDAT)
    assert messages == ['Multiple DAT formats detected: logiqx-xml logiqx-xml']


def test_get_dat_autodetect_bad_dat(dat_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''get_dat MUST exit with BAD_DAT when loading the autodetected format fails.'''
    class _BrokenDAT:
        META = LogiqxDAT.META

        def __init__(self, *a: object, **kw: object) -> None:
            raise FRITException('broken')

    monkeypatch.setattr(DATABASE_REGISTRY.__class__, 'detect_format', lambda *a, **kw: [(_BrokenDAT, 1)])
    messages: list[str] = []
    monkeypatch.setattr(dat_util, 'log_message', lambda log, level, msg: messages.append(msg))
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
    monkeypatch.setattr(dat_util, 'log_message', lambda log, level, msg: messages.append(msg))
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
