# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the frit CLI entry point.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit',
    'frit.version',
    'pytest',
    'runpy',
    'sys',
    'typing',
)

import runpy
import sys

from typing import TYPE_CHECKING

import pytest

import frit.cli

from frit.__main__ import main
from frit.version import VERSION

if TYPE_CHECKING:
    from typing import Final


def test_main_unsupported(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    '''The entry point MUST exit with status 255 and an error message when the CLI is unavailable.'''
    monkeypatch.setattr(frit.cli, 'SUPPORTED', False)
    with pytest.raises(SystemExit) as exit:
        main()
    assert exit.value.code == 255
    assert capsys.readouterr().err == 'ERROR: CLI dependencies are not available.'


def test_main_supported(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    '''The entry point MUST run the CLI when it is available.'''
    monkeypatch.setattr(sys, 'argv', ['frit', 'version'])
    with pytest.raises(SystemExit) as exit:
        main()
    assert exit.value.code == 0
    assert capsys.readouterr().out == f'frit {VERSION}\n'


def test_run_as_module(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    '''Running the package as a script MUST run the CLI.'''
    monkeypatch.setattr(sys, 'argv', ['frit', 'version'])
    monkeypatch.delitem(sys.modules, 'frit.__main__', raising=False)
    with pytest.raises(SystemExit) as exit:
        runpy.run_module('frit', run_name='__main__')
    assert exit.value.code == 0
    assert capsys.readouterr().out == f'frit {VERSION}\n'
