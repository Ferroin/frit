# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared fixtures for CHD tests.'''

from typing import TYPE_CHECKING

import pytest

lazy import frit.core.rom.optical.chd._native as native_module

lazy from frit.core.rom.optical.chd.file import _MAP_CACHE
lazy from tests.helpers import native_available

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path
    from typing import BinaryIO


@pytest.fixture(params=('python', 'libchdr'))
def chd_backend(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    '''Run a test with and without frit.native.chd, returning the name of the way of decompressing hunks in use.

       Results MUST NOT depend on the backend, so modules testing code that reads hunks use this for all of their tests.
       A test that only applies to one backend selects it through indirect parametrization. Decoded hunk maps are not
       shared between tests, so that each backend decodes them itself.'''
    if request.param == 'python':
        monkeypatch.setattr(native_module, '_load', lambda: None)
    elif not native_available('chd'):
        # Without frit.native.chd, hunks would silently be decompressed by the Python implementation instead.
        pytest.skip('frit.native.chd is not installed')

    _MAP_CACHE.clear()
    yield str(request.param)
    _MAP_CACHE.clear()


@pytest.fixture
def chd_fixture(get_test_data: Callable[[str], Path]) -> Iterator[Callable[[str], BinaryIO]]:
    '''Open bundled CHD fixtures by name, closing them after the test.'''
    opened: list[BinaryIO] = []

    def f(name: str) -> BinaryIO:
        stream = open(get_test_data(f'chd-{name}.chd'), 'rb')
        opened.append(stream)
        return stream

    yield f

    for stream in opened:
        stream.close()
