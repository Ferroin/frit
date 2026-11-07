# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.file.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'concurrent.futures',
    'frit.file',
    'frit.file.patch.bps',
    'frit.file.patch.ips',
    'frit.file.patch.ups',
    'io',
    'pytest',
    'threading',
    'typing',
)

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Event
from typing import TYPE_CHECKING

import pytest

import frit.file as export_module

from frit.file.patch.bps import BPSPatch
from frit.file.patch.ips import IPSPatch
from frit.file.patch.ups import UPSPatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from frit.file.patch.base import CreatablePatch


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


@pytest.mark.parametrize('patch_type, suffix', (
    (IPSPatch, '.ips'),
    (UPSPatch, '.ups'),
    (BPSPatch, '.bps'),
))
def test_open_file_patch_path(patch_type: type[CreatablePatch], suffix: str, tmp_path: Path) -> None:
    '''Patch paths MUST be detected and applied regardless of format matcher order.'''
    source = bytes(range(16))
    target = bytes(reversed(source))
    rom = tmp_path / 'game.bin'
    rom.write_bytes(source)
    patch = tmp_path / f'game{suffix}'
    patch.write_bytes(patch_type.generate(BytesIO(source), BytesIO(target)))
    info = export_module.open_file(rom, patches=(patch,))
    assert info.file.read() == target
    assert len(info.patches) == 1
    assert isinstance(info.patches[0], patch_type)
