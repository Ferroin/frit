# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for node locking and archive paths.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'concurrent.futures',
    'frit.file.node',
    'pytest',
    'threading',
    'typing',
)

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from typing import TYPE_CHECKING

import pytest

from frit.file.node import _node_lock

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


def test_node_lock_exception(tmp_path: Path) -> None:
    '''An exception MUST release the key for the next operation.'''
    with pytest.raises(ValueError):
        with _node_lock(tmp_path):
            raise ValueError('failure')
    with _node_lock(tmp_path):
        pass


def test_node_lock_contention(tmp_path: Path) -> None:
    '''A waiting thread MUST acquire the key after exceptional release.'''
    waiting = Event()

    def acquire() -> None:
        waiting.set()
        with _node_lock(tmp_path):
            pass

    with ThreadPoolExecutor(max_workers=1) as pool:
        with pytest.raises(ValueError):
            with _node_lock(tmp_path):
                future = pool.submit(acquire)
                assert waiting.wait(5)
                assert not future.done()
                with _node_lock(tmp_path / 'other'):
                    pass
                raise ValueError('failure')
        future.result(timeout=5)
