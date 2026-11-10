# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the frit CLI entry point.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.cli.__main__',
    'frit.core.version',
    'pytest',
    'runpy',
    'sys',
    'typing',
)

import runpy
import sys

from typing import TYPE_CHECKING

import pytest

from frit.cli.__main__ import main
from frit.core.version import VERSION

if TYPE_CHECKING:
    from typing import Final


def test_main(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    '''The entry point MUST run the CLI.'''
    monkeypatch.setattr(sys, 'argv', ['frit', 'version'])
    with pytest.raises(SystemExit) as exit:
        main()
    assert exit.value.code == 0
    assert capsys.readouterr().out == f'frit {VERSION}\n'


def test_run_as_module(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    '''Running the package as a script MUST run the CLI.'''
    monkeypatch.setattr(sys, 'argv', ['frit', 'version'])
    monkeypatch.delitem(sys.modules, 'frit.cli.__main__', raising=False)
    with pytest.raises(SystemExit) as exit:
        runpy.run_module('frit.cli', run_name='__main__')
    assert exit.value.code == 0
    assert capsys.readouterr().out == f'frit {VERSION}\n'
