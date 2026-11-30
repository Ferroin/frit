# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for FLAC backend selection.

   Every backend must decode the chdman-created fixtures to the data hashes
   recorded by chdman, whichever backend would otherwise be selected. Tests
   that use the real libFLAC are skipped if it cannot be found.
'''

from typing import TYPE_CHECKING
lazy import hashlib

import pytest

from frit.core.rom.optical.chd._flac_backend import BACKENDS, ENCODE_BACKENDS, select, select_encoder
lazy import frit.core.rom.optical.chd._flac_libflac as libflac_module
lazy import frit.core.rom.optical.chd.codec as codec_module

lazy from frit.core.rom.optical.chd.file import CHDFile, CHDLogicalFile

from .libflac import requires_libflac

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from typing import BinaryIO


@pytest.fixture
def fresh_selection() -> Iterator[None]:
    select.cache_clear()
    select_encoder.cache_clear()
    yield
    select.cache_clear()
    select_encoder.cache_clear()


def test_order() -> None:
    assert [name for name, _loader in BACKENDS] == ['libFLAC', 'Python']
    assert [name for name, _loader in ENCODE_BACKENDS] == ['libFLAC', 'Python']


@requires_libflac
def test_prefers_libflac(fresh_selection: None) -> None:
    assert select()[0] == 'libFLAC'
    assert select() is select()
    assert select_encoder()[0] == 'libFLAC'
    assert select_encoder() is select_encoder()


def no_library() -> None:
    raise OSError('simulated missing libFLAC')


def test_falls_back_to_python(fresh_selection: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(libflac_module, 'load', no_library)
    assert select()[0] == 'Python'
    assert select_encoder()[0] == 'Python'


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


@pytest.mark.parametrize('name, loader', [
    pytest.param(name, loader, marks=[requires_libflac] if name == 'libFLAC' else [], id=name) for name, loader in ENCODE_BACKENDS
])
@pytest.mark.parametrize('tag, hunk_bytes', [('flac', 32768), ('cdfl', 8 * 2448)])
def test_encoder_backends(monkeypatch: pytest.MonkeyPatch, name: str, loader: Callable[[], object], tag: str, hunk_bytes: int) -> None:
    '''Hunks compressed with each encoder backend MUST decompress with each codec.'''
    encode = loader()
    monkeypatch.setattr(codec_module, 'select_flac_encoder', lambda: (name, encode))
    codec = codec_module.get_codec(tag, hunk_bytes)
    data = bytes((index * 37 + (index >> 9)) & 0xff for index in range(hunk_bytes))
    assert codec.decompress(codec.compress(data), hunk_bytes) == data
