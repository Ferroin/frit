# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for CLI utility import behavior.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'errno',
    'frit.cli.util',
    'logging',
    'os',
    'pathlib',
    'pytest',
    'subprocess',
    'sys',
    'typing',
)

import errno
import logging
import os
import subprocess
import sys

from pathlib import Path
from typing import TYPE_CHECKING

import click
import pytest

from frit.cli.util import log_message, new_output

if TYPE_CHECKING:
    from typing import Final


def test_runtime_imports() -> None:
    '''Runtime dependencies MUST be deferred on 3.15+, with type-only imports absent.'''
    source = Path(__file__).parents[2] / 'packages' / 'frit-cli' / 'frit' / 'cli' / 'util.py'
    script = '''
import importlib.util
import sys
import types

spec = importlib.util.spec_from_file_location('cli_util', sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

assert module.TYPE_CHECKING is False
assert 'Any' not in vars(module)
assert 'Final' not in vars(module)

if sys.version_info >= (3, 15):
    assert isinstance(vars(module)['yaml'], types.LazyImportType)
    assert isinstance(vars(module)['click'], types.LazyImportType)
    assert 'yaml' not in sys.modules
    assert 'click' not in sys.modules
else:
    assert isinstance(vars(module)['yaml'], types.ModuleType)
    assert isinstance(vars(module)['click'], types.ModuleType)
    assert 'yaml' in sys.modules
    assert 'click' in sys.modules

assert module.dump_yaml({'answer': 42}) == 'answer: 42\\n'
assert isinstance(vars(module)['yaml'], types.ModuleType)
assert 'yaml' in sys.modules
'''
    result = subprocess.run((sys.executable, '-c', script, str(source)), capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_new_output_publish(tmp_path: Path) -> None:
    '''A destination MUST only appear once its complete contents are ready.'''
    path = tmp_path / 'output'
    with new_output(path) as stream:
        stream.write(b'complete')
        assert not path.exists()
    assert path.read_bytes() == b'complete'
    assert tuple(tmp_path.iterdir()) == (path,)


def test_new_output_failure(tmp_path: Path) -> None:
    '''A failed operation MUST remove temporary data without publishing partial output.'''
    path = tmp_path / 'output'
    with pytest.raises(ValueError, match='failed'):
        with new_output(path) as stream:
            stream.write(b'partial')
            raise ValueError('failed')
    assert not tuple(tmp_path.iterdir())


def test_new_output_race(tmp_path: Path) -> None:
    '''A destination created during processing MUST survive publication unchanged.'''
    path = tmp_path / 'output'
    with pytest.raises(click.ClickException, match='already exists'):
        with new_output(path) as stream:
            stream.write(b'new')
            path.write_bytes(b'concurrent')
    assert path.read_bytes() == b'concurrent'
    assert tuple(tmp_path.iterdir()) == (path,)


@pytest.mark.parametrize('kind', ('same', 'regular', 'hardlink', 'symlink', 'dangling'))
def test_new_output_existing(kind: str, tmp_path: Path) -> None:
    '''Existing destinations and every type of alias MUST be rejected before writing.'''
    original = tmp_path / 'original'
    original.write_bytes(b'preserve')
    path = tmp_path / 'output'
    if kind == 'same':
        path = original
    elif kind == 'regular':
        path.write_bytes(b'preserve')
    elif kind == 'hardlink':
        path.hardlink_to(original)
    else:
        path.symlink_to(original if kind == 'symlink' else tmp_path / 'missing')
    before = set(tmp_path.iterdir())
    with pytest.raises(click.ClickException, match='already exists'):
        with new_output(path):
            pytest.fail('Existing output was opened')
    assert original.read_bytes() == b'preserve'
    assert set(tmp_path.iterdir()) == before


def _no_links(monkeypatch: pytest.MonkeyPatch) -> None:
    def link(*args: object, **kwargs: object) -> None:
        raise PermissionError(errno.EPERM, 'Operation not permitted')

    monkeypatch.setattr(os, 'link', link)


def test_new_output_without_links(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Filesystems without hard links MUST still publish complete outputs and remove temporary data.'''
    _no_links(monkeypatch)
    path = tmp_path / 'output'
    with new_output(path) as stream:
        stream.write(b'complete')
    assert path.read_bytes() == b'complete'
    assert tuple(tmp_path.iterdir()) == (path,)


def test_new_output_without_links_race(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Without hard links, a destination created during processing MUST survive unchanged.'''
    _no_links(monkeypatch)
    path = tmp_path / 'output'
    with pytest.raises(click.ClickException, match='already exists'):
        with new_output(path) as stream:
            stream.write(b'new')
            path.write_bytes(b'concurrent')
    assert path.read_bytes() == b'concurrent'
    assert tuple(tmp_path.iterdir()) == (path,)


@pytest.mark.parametrize('failing', ('open', 'replace'))
def test_new_output_without_links_failure(failing: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Publication failures MUST be reported without leaving a reservation or temporary data behind.'''
    _no_links(monkeypatch)
    original = getattr(os, failing)

    def fail(target: object, *args: object, **kwargs: object) -> object:
        if failing == 'open' and target != tmp_path / 'output':
            return original(target, *args, **kwargs)
        raise OSError(errno.EIO, 'Input/output error')

    monkeypatch.setattr(os, failing, fail)
    path = tmp_path / 'output'
    with pytest.raises(click.ClickException, match='Unable to create output .*: Input/output error'):
        with new_output(path) as stream:
            stream.write(b'new')
    assert not tuple(tmp_path.iterdir())


def test_log_message_handlers(caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]) -> None:
    '''Messages MUST be logged through the logger when logging handlers are configured.'''
    caplog.set_level(logging.INFO)
    log_message(logging.getLogger('frit.test'), logging.WARNING, 'message')
    assert [(r.name, r.levelno, r.message) for r in caplog.records] == [('frit.test', logging.WARNING, 'message')]
    assert capsys.readouterr().err == ''


def test_log_message_stderr(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    '''Messages MUST be written to stderr when no logging handlers are configured.'''
    monkeypatch.setattr(logging.getLogger(), 'handlers', [])
    log_message(logging.getLogger('frit.test'), logging.WARNING, 'message')
    assert capsys.readouterr().err == 'message\n'
