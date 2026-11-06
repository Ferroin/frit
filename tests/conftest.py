# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared text fixtures for frit tests.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'compression',
    'pathlib',
    'pytest',
    'shutil',
    'typing',
)

from compression import zstd
from pathlib import Path
from shutil import copyfileobj
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final

TESTDATA: Final = Path(__file__).parent / 'data'


@pytest.fixture(scope='session')
def get_test_data(tmp_path_factory: pytest.TempPathFactory) -> Callable[[str], Path]:
    '''Prepare the requested test data entry and return it’s path.'''
    unpacked: dict[str, Path] = dict()
    tmp_path = tmp_path_factory.mktemp('data')

    def f(name: str) -> Path:
        if (TESTDATA / name).exists():
            return TESTDATA / name

        if (TESTDATA / f'{name}.zst').exists():
            if name in unpacked:
                return unpacked[name]

            target = tmp_path / name

            with open(target, 'wb') as t:
                with zstd.open(TESTDATA / f'{name}.zst', 'rb') as z:
                    copyfileobj(z, t)

            unpacked[name] = target

            return target

        raise RuntimeError(f'Requested test data {name} does not exist')

    return f
