# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared test fixtures for frit tests.'''

from pathlib import Path
from typing import TYPE_CHECKING

lazy from compression import zstd
lazy from shutil import copyfileobj

import pytest

lazy import platformdirs

lazy from .helpers import SYNTHETIC_ROMS

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final

TESTDATA: Final = Path(__file__).parent / 'data'


@pytest.fixture(scope='session')
def get_test_data(tmp_path_factory: pytest.TempPathFactory) -> Callable[[str], Path]:
    '''Prepare the requested test data entry and return its path.'''
    unpacked: dict[str, Path] = dict()
    tmp_path = tmp_path_factory.mktemp('data')

    def f(name: str) -> Path:
        if (TESTDATA / name).exists():
            return TESTDATA / name

        if name in unpacked:
            return unpacked[name]

        if name in SYNTHETIC_ROMS:
            target = tmp_path / name
            target.write_bytes(SYNTHETIC_ROMS[name]())
            unpacked[name] = target

            return target

        if (TESTDATA / f'{name}.zst').exists():
            target = tmp_path / name
            target.parent.mkdir(parents=True, exist_ok=True)

            with open(target, 'wb') as t:
                with zstd.open(TESTDATA / f'{name}.zst', 'rb') as z:
                    copyfileobj(z, t)

            unpacked[name] = target

            return target

        raise RuntimeError(f'Requested test data {name} does not exist')

    return f


@pytest.fixture(autouse=True)
def config_home(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> Path:
    '''Point the user configuration directory at an empty temporary directory.

    This keeps configuration files belonging to the user running the tests from affecting them.
    '''
    path = tmp_path_factory.mktemp('config-home')
    monkeypatch.setattr(platformdirs, 'user_config_path', lambda *args, **kwargs: path)
    return path


@pytest.fixture(autouse=True)
def cache_home(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> Path:
    '''Point the user cache directory at an empty temporary directory.

    This keeps tests from reading or writing the caches of the user running them.
    '''
    path = tmp_path_factory.mktemp('cache-home')
    monkeypatch.setattr(platformdirs, 'user_cache_path', lambda *args, **kwargs: path)
    return path
