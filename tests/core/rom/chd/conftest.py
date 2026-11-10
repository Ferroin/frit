# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared fixtures for CHD tests.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.rom.chd._native',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from frit.core.rom.chd._native import NativeHunks

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path
    from typing import BinaryIO, Final


@pytest.fixture(params=('python', 'libchdr'))
def chd_backend(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    '''Run a test with each way of decompressing hunks, returning the name of the one in use.

       Results MUST NOT depend on the backend, so modules testing code that reads hunks use this for all of their tests.
       A test that only applies to one backend selects it through indirect parametrization.'''
    if request.param == 'python':
        monkeypatch.setattr(NativeHunks, 'open', classmethod(lambda *_args, **_kwargs: None))

    return str(request.param)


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
