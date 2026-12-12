# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the MCP module entry point.'''

from runpy import run_module

import pytest

lazy from frit.frontend.mcp import cli


def test_import_does_not_start_server(monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected_start() -> None:
        pytest.fail('Importing the entry point started the server')

    monkeypatch.setattr(cli, 'main', unexpected_start)
    entry_point = run_module('frit.frontend.mcp.__main__')
    assert entry_point['main'] is unexpected_start
