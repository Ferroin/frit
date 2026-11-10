# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for FLAC decoding through the system libFLAC.

   Tests that use the real libFLAC are skipped if it cannot be found. Frames are written by the
   flac_writer helper following RFC 9639, including valid header and footer
   CRCs, which libFLAC verifies. Failures that a working libFLAC does not
   produce are simulated with a stand-in for the library.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.rom.chd._flac_libflac',
    'pytest',
    'tests.core.rom.chd.flac_writer',
    'tests.core.rom.chd.libflac',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

import frit.core.rom.chd._flac_libflac as libflac_module

from frit.core.rom.chd._flac_libflac import decode, load

from .flac_writer import sample_stream
from .libflac import requires_libflac

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Final, Self


@requires_libflac
def test_decode() -> None:
    data, pcm = sample_stream()
    assert decode(data, 512, big_endian=False) == (pcm, len(data))
    swapped, _ = decode(data, 512, big_endian=True)
    assert swapped[:2] == pcm[1::-1]


@requires_libflac
def test_position_excludes_trailing_data() -> None:
    data, pcm = sample_stream(3)
    assert decode(data + b'TAIL' * 8, 768, big_endian=False) == (pcm, len(data))


@requires_libflac
@pytest.mark.parametrize('data, samples, message', [
    pytest.param(sample_stream()[0], 513, 'hunk size', id='too-few-samples'),
    pytest.param(sample_stream(channels=0)[0], 256, 'stereo', id='mono'),
    pytest.param(sample_stream(size_code=6, offset=0x10_000)[0], 512, '16 bits', id='wide-samples'),
    pytest.param(sample_stream()[0][:-1] + b'\0', 512, 'Corrupt', id='bad-crc'),
])
def test_rejected(data: bytes, samples: int, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        decode(data, samples, big_endian=False)


@pytest.fixture
def reload_library() -> Iterator[None]:
    load.cache_clear()
    yield
    load.cache_clear()


def test_missing_library(reload_library: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(libflac_module, 'find_library', lambda _name: None)
    with pytest.raises(OSError):
        load()


class FakeLibrary:
    '''Stand-in for the loaded library that fails at a chosen step.'''
    __slots__ = ('fail', 'calls')

    def __init__(self: Self, fail: str) -> None:
        self.fail = fail
        self.calls: list[str] = []

    def FLAC__stream_decoder_new(self: Self) -> int:
        return 0 if self.fail == 'new' else 1

    def FLAC__stream_decoder_init_stream(self: Self, *_args: object) -> int:
        return 1 if self.fail == 'init' else 0

    def FLAC__stream_decoder_process_single(self: Self, _decoder: int) -> int:
        return 0 if self.fail == 'process' else 1

    def FLAC__stream_decoder_get_state(self: Self, _decoder: int) -> int:
        return 4

    def FLAC__stream_decoder_get_decode_position(self: Self, _decoder: int, _position: object) -> int:
        return 0

    def FLAC__stream_decoder_finish(self: Self, _decoder: int) -> int:
        self.calls.append('finish')
        return 1

    def FLAC__stream_decoder_delete(self: Self, _decoder: int) -> None:
        self.calls.append('delete')


@pytest.mark.parametrize('fail, samples, error', [
    ('new', 1, MemoryError),
    ('init', 1, ValueError),
    ('process', 1, ValueError),
    ('position', 0, ValueError),
])
def test_library_failures(monkeypatch: pytest.MonkeyPatch, fail: str, samples: int, error: type[Exception]) -> None:
    library = FakeLibrary(fail)
    monkeypatch.setattr(libflac_module, 'load', lambda: library)
    with pytest.raises(error):
        decode(b'', samples, big_endian=False)
    assert library.calls == ([] if fail == 'new' else ['finish', 'delete'])
