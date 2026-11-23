# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Test configuration for frit.core.file.patch tests.'''

from typing import TYPE_CHECKING
lazy import gzip

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from io import BufferedRandom
    from pathlib import Path


@pytest.fixture
def empty_file(tmp_path: Path) -> Iterator[Callable[[int], BufferedRandom]]:
    '''Create an empty file to operate on, which is closed after the test.'''
    opened: list[BufferedRandom] = []

    def f(size: int) -> BufferedRandom:
        p = tmp_path / f'{size}-empty'

        w = open(p, 'w+b')
        opened.append(w)
        w.seek(size - 1)
        w.write(b'\0')

        return w

    yield f

    for w in opened:
        w.close()


@pytest.fixture
def compressed_empty_file(tmp_path: Path) -> Iterator[Callable[[int], gzip.GzipFile]]:
    '''Create a compressed empty file to operate on, which is closed after the test.'''
    opened: list[gzip.GzipFile] = []

    def f(size: int) -> gzip.GzipFile:
        p = tmp_path / f'{size}-empty.gz'

        with gzip.GzipFile(p, 'wb') as w:
            w.seek(size - 1)
            w.write(b'\0')

        opened.append(gzip.GzipFile(p, 'rb'))
        return opened[-1]

    yield f

    for r in opened:
        r.close()
