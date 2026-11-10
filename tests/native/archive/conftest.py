# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Test fixtures for frit.native.archive tests.

   These tests MUST be runnable with only frit.native.archive installed, so
   nothing here may depend on the shared fixtures and helpers of the rest
   of the test suite, which require frit.core. Only the following files
   from outside of this directory are used, at their paths relative to the
   repository root:

   - tests/data/case1.7z
   - tests/data/case1.zip
   - tests/data/iso9660-joliet.iso.zst
   - tests/data/iso9660-plain.iso.zst
   - packages/frit-native-archive/vendor/libarchive/build/version'''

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

ROOT: Final = Path(__file__).parents[3]
TESTDATA: Final = ROOT / 'tests' / 'data'


def pytest_configure(config: pytest.Config) -> None:
    '''Register the marks used by these tests, as the configuration of the repository is not available in isolation.'''
    config.addinivalue_line('markers', 'romtest: marks tests that use bundled test images, and thus need Git LFS data initialized')


@pytest.fixture(scope='session')
def vendored_version_file() -> Path:
    '''The file recording the version of the vendored libarchive sources.'''
    return ROOT / 'packages' / 'frit-native-archive' / 'vendor' / 'libarchive' / 'build' / 'version'


@pytest.fixture(scope='session')
def native_test_data(tmp_path_factory: pytest.TempPathFactory) -> Callable[[str], Path]:
    '''Return the path of the requested test data file, decompressing it first if it is stored compressed.'''
    unpacked: dict[str, Path] = {}
    tmp_path = tmp_path_factory.mktemp('native-archive-data')

    def f(name: str) -> Path:
        if (TESTDATA / name).exists():
            return TESTDATA / name

        if name not in unpacked:
            target = tmp_path / name
            target.write_bytes(zstd.decompress((TESTDATA / f'{name}.zst').read_bytes()))
            unpacked[name] = target

        return unpacked[name]

    return f
