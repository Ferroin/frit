# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for FLAC backend selection.

   Every backend must decode the chdman-created fixtures to the data hashes
   recorded by chdman, whichever backend would otherwise be selected. Tests
   that use the real libFLAC are skipped if it cannot be found.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.rom.chd._flac_backend',
    'frit.core.rom.chd._flac_libflac',
    'frit.core.rom.chd.codec',
    'frit.core.rom.chd.file',
    'hashlib',
    'pytest',
    'tests.core.rom.chd.libflac',
    'typing',
)

import hashlib

from typing import TYPE_CHECKING

import pytest

import frit.core.rom.chd._flac_backend as backend_module
import frit.core.rom.chd._flac_libflac as libflac_module
import frit.core.rom.chd.codec as codec_module

from frit.core.rom.chd._flac_backend import BACKENDS, select
from frit.core.rom.chd.file import CHDFile, CHDLogicalFile

from .libflac import requires_libflac

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from types import ModuleType
    from typing import BinaryIO, Final


@pytest.fixture
def fresh_selection() -> Iterator[None]:
    select.cache_clear()
    yield
    select.cache_clear()


def test_order() -> None:
    assert [name for name, _loader in BACKENDS] == ['PyAV', 'libFLAC', 'Python']


def test_prefers_pyav(fresh_selection: None) -> None:
    assert select()[0] == 'PyAV'
    assert select() is select()


def missing(name: str) -> ModuleType:
    raise ImportError(name)


def no_library() -> None:
    raise OSError('simulated missing libFLAC')


@requires_libflac
def test_falls_back_to_libflac(fresh_selection: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backend_module, 'import_module', missing)
    assert select()[0] == 'libFLAC'


def test_falls_back_to_python(fresh_selection: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backend_module, 'import_module', missing)
    monkeypatch.setattr(libflac_module, 'load', no_library)
    assert select()[0] == 'Python'


@pytest.mark.parametrize('name, loader', [
    pytest.param(name, loader, marks=[requires_libflac] if name == 'libFLAC' else [], id=name) for name, loader in BACKENDS
])
@pytest.mark.parametrize('fixture', ['cd', 'dvd-flac'])
def test_fixtures(chd_fixture: Callable[[str], BinaryIO], monkeypatch: pytest.MonkeyPatch, name: str, loader: Callable[[], object],
                  fixture: str) -> None:
    decode = loader()
    monkeypatch.setattr(codec_module, 'select_flac', lambda: (name, decode))
    chd = CHDFile(chd_fixture(fixture))
    header_sha1 = chd.header.raw_sha1
    assert header_sha1 is not None
    assert hashlib.sha1(CHDLogicalFile(chd).read()).digest() == header_sha1
