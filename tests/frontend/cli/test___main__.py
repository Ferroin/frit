# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the frit CLI entry point.'''

lazy import runpy
lazy import sys

lazy import pytest

lazy from frit.core.version import VERSION
lazy from frit.frontend.cli.__main__ import main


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
    monkeypatch.delitem(sys.modules, 'frit.frontend.cli.__main__', raising=False)
    with pytest.raises(SystemExit) as exit:
        runpy.run_module('frit.frontend.cli', run_name='__main__')
    assert exit.value.code == 0
    assert capsys.readouterr().out == f'frit {VERSION}\n'


def test_main_raises_open_file_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The entry point MUST raise the limit on open files before running the CLI.'''
    import frit.frontend.cli.__main__ as entry

    calls: list[str] = []
    monkeypatch.setattr(entry, 'raise_open_file_limit', lambda: calls.append('limit'))
    monkeypatch.setattr(entry.core, 'CLI', lambda: calls.append('cli'))
    main()
    assert calls == ['limit', 'cli']
