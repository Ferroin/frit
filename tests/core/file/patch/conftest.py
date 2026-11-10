# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Test configuration for frit.core.file.patch tests.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'gzip',
    'pytest',
    'typing',
)

import gzip

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable
    from io import BufferedRandom
    from pathlib import Path
    from typing import Final


@pytest.fixture
def empty_file(tmp_path: Path) -> Callable[[int], BufferedRandom]:
    '''Create an empty file to operate on.'''
    def f(size: int) -> BufferedRandom:
        p = tmp_path / f'{size}-empty'

        w = open(p, 'w+b')
        w.seek(size - 1)
        w.write(b'\0')

        return w

    return f


@pytest.fixture
def compressed_empty_file(tmp_path: Path) -> Callable[[int], gzip.GzipFile]:
    '''Create a compressed empty file to operate on.'''
    def f(size: int) -> gzip.GzipFile:
        p = tmp_path / f'{size}-empty.gz'

        with gzip.GzipFile(p, 'wb') as w:
            w.seek(size - 1)
            w.write(b'\0')

        return gzip.GzipFile(p, 'rb')

    return f
