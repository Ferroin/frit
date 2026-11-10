# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Test fixtures for frit.native.chd tests.

   These tests MUST be runnable with only frit.native.chd installed, so
   nothing here may depend on the shared fixtures and helpers of the rest
   of the test suite, which require frit.core. Only the following files
   from outside of this directory are used, at their paths relative to the
   repository root:

   - tests/data/chd-cd-cdzs.chd.zst
   - tests/data/chd-cd.chd.zst
   - tests/data/chd-dvd-child.chd
   - tests/data/chd-dvd-flac.chd.zst
   - tests/data/chd-dvd-huff.chd.zst
   - tests/data/chd-dvd-lzma.chd.zst
   - tests/data/chd-dvd-none.chd.zst
   - tests/data/chd-dvd-parent.chd.zst
   - tests/data/chd-dvd-zlib.chd.zst
   - tests/data/chd-dvd-zstd.chd.zst
   - tests/data/chd-raw-cdlz.chd
   - tests/data/chd-raw-cdzl.chd
   - tests/data/chd-raw-cdzs.chd

   The contents of these files are described in tests/data/chd.md.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'compression',
    'pathlib',
    'pytest',
    'typing',
)

from compression import zstd
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final

TESTDATA: Final = Path(__file__).parents[3] / 'tests' / 'data'


def pytest_configure(config: pytest.Config) -> None:
    '''Register the marks used by these tests, as the configuration of the repository is not available in isolation.'''
    config.addinivalue_line('markers', 'romtest: marks tests that use bundled test images, and thus need Git LFS data initialized')


@pytest.fixture(scope='session')
def chd_data(tmp_path_factory: pytest.TempPathFactory) -> Callable[[str], Path]:
    '''Return the path of the CHD fixture with the given name, decompressing it first if it is stored compressed.'''
    unpacked: dict[str, Path] = {}
    tmp_path = tmp_path_factory.mktemp('native-chd-data')

    def f(name: str) -> Path:
        filename = f'chd-{name}.chd'

        if (TESTDATA / filename).exists():
            return TESTDATA / filename

        if name not in unpacked:
            target = tmp_path / filename
            target.write_bytes(zstd.decompress((TESTDATA / f'{filename}.zst').read_bytes()))
            unpacked[name] = target

        return unpacked[name]

    return f
