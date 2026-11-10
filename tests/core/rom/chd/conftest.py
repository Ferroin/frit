# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared fixtures for CHD tests.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path
    from typing import BinaryIO, Final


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
