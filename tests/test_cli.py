# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for optional CLI dependency detection.'''

from __future__ import annotations

import sys

import pytest

from frit.cli import _click_available


@pytest.mark.parametrize('available', (False, True))
def test_cli_optional_dependency(monkeypatch: pytest.MonkeyPatch, available: bool) -> None:
    '''CLI availability MUST reflect whether Click can be imported.'''
    if not available:
        monkeypatch.setitem(sys.modules, 'click', None)

    assert _click_available() is available
