# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for runtime availability of declared public exports.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'concurrent.futures',
    'frit.file',
    'pytest',
    'threading',
    'typing',
)

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from typing import TYPE_CHECKING

import pytest

import frit.file as export_module

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


def test_declared_exports() -> None:
    '''Every declared public export MUST be available at runtime.'''
    for name in export_module.__all__:
        assert hasattr(export_module, name), name


def test_file_lock_exception(tmp_path: Path) -> None:
    '''Exceptions MUST release file keys so retrying can succeed.'''
    key = (tmp_path, (), False)
    with pytest.raises(ValueError):
        with export_module.__of_lock(key):
            raise ValueError('failure')
    with export_module.__of_lock(key):
        pass


def test_file_lock_contention(tmp_path: Path) -> None:
    '''A waiting file opener MUST be released after an exception.'''
    key = (tmp_path, (), False)
    waiting = Event()

    def acquire() -> None:
        waiting.set()
        with export_module.__of_lock(key):
            pass

    with ThreadPoolExecutor(max_workers=1) as pool:
        with pytest.raises(ValueError):
            with export_module.__of_lock(key):
                future = pool.submit(acquire)
                assert waiting.wait(5)
                assert not future.done()
                with export_module.__of_lock((tmp_path / 'other', (), False)):
                    pass
                raise ValueError('failure')
        future.result(timeout=5)
