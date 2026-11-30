# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for FLAC decoding and encoding through the system libFLAC.

   Tests that use the real libFLAC are skipped if it cannot be found. Frames are written by the
   flac_writer helper following RFC 9639, including valid header and footer
   CRCs, which libFLAC verifies. Failures that a working libFLAC does not
   produce are simulated with a stand-in for the library.
'''

import ctypes

from typing import TYPE_CHECKING

import pytest

lazy import frit.core.rom.optical.chd._flac_libflac as libflac_module

lazy from frit.core.rom.optical.chd._flac import decode as python_decode
lazy from frit.core.rom.optical.chd._flac_libflac import decode, encode, load

from .flac_writer import sample_stream, stereo
from .libflac import requires_libflac

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Self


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


def _audio(samples: int) -> bytes:
    left = [(index * 97) % 4001 - 2000 for index in range(samples)]
    return stereo(left, [value // 2 + (index % 7) for index, value in enumerate(left)])


@requires_libflac
@pytest.mark.parametrize('samples, limit, sizes', [
    (4704, 2352, [2352, 2352]),
    (4704, 2048, [1176] * 4),
    (4097, 2048, [2048, 2048, 1]),
    (5, 2048, [5]),
    (16, 2048, [16]),
])
@pytest.mark.parametrize('big_endian', [False, True])
def test_encode(samples: int, limit: int, sizes: list[int], big_endian: bool) -> None:
    '''Encoded frames MUST use MAME's block sizes, omit the stream header, and decode to the original data.'''
    from frit.core.rom.optical.chd import _flac
    from frit.core.rom.optical.chd._bitstream import BitReader
    pcm = _audio(samples)
    if big_endian:
        pcm = b''.join(pcm[index + 1:index + 2] + pcm[index:index + 1] for index in range(0, len(pcm), 2))
    encoded = encode(pcm, big_endian=big_endian, block_limit=limit)
    assert encoded[:2] == b'\xff\xf8'
    assert python_decode(encoded, samples, big_endian=big_endian) == (pcm, len(encoded))
    assert decode(encoded, samples, big_endian=big_endian) == (pcm, len(encoded))
    bits = BitReader(encoded)
    found = []
    while bits.byte_position < len(encoded):
        found.append(len(_flac._frame(bits)[0]))
    assert found == sizes


def test_encode_invalid() -> None:
    assert encode(b'', big_endian=False) == b''
    with pytest.raises(ValueError, match='stereo'):
        encode(b'\0\0\0', big_endian=False)


class FakeEncoderLibrary:
    '''Stand-in for the loaded library whose encoder fails at a chosen step.'''
    __slots__ = ('fail', 'calls')

    def __init__(self: Self, fail: str) -> None:
        self.fail = fail
        self.calls: list[str] = []

    def FLAC__stream_encoder_new(self: Self) -> int:
        return 0 if self.fail == 'new' else 1

    def _setter(self: Self, _encoder: int, _value: int) -> int:
        return 0 if self.fail == 'configure' else 1

    FLAC__stream_encoder_set_channels = _setter
    FLAC__stream_encoder_set_bits_per_sample = _setter
    FLAC__stream_encoder_set_sample_rate = _setter
    FLAC__stream_encoder_set_compression_level = _setter
    FLAC__stream_encoder_set_blocksize = _setter

    def FLAC__stream_encoder_init_stream(self: Self, *_args: object) -> int:
        return 1 if self.fail == 'init' else 0

    def FLAC__stream_encoder_process_interleaved(self: Self, *_args: object) -> int:
        return 0 if self.fail == 'process' else 1

    def FLAC__stream_encoder_finish(self: Self, _encoder: int) -> int:
        return 0 if self.fail == 'finish' else 1

    def FLAC__stream_encoder_delete(self: Self, _encoder: int) -> None:
        self.calls.append('delete')


@pytest.mark.parametrize('fail, error, message', [
    ('new', MemoryError, 'allocate'),
    ('configure', ValueError, 'configure'),
    ('init', ValueError, 'initialize'),
    ('process', ValueError, 'failed to encode'),
    ('finish', ValueError, 'failed to finish'),
])
def test_encoder_failures(monkeypatch: pytest.MonkeyPatch, fail: str, error: type[Exception], message: str) -> None:
    library = FakeEncoderLibrary(fail)
    monkeypatch.setattr(libflac_module, 'load', lambda: library)
    with pytest.raises(error, match=message):
        encode(b'\0' * 64, big_endian=False)
    assert library.calls == ([] if fail == 'new' else ['delete'])


def test_encoder_skips_metadata() -> None:
    '''Writes without samples, which carry the stream header and metadata, MUST be dropped.'''
    encoder = libflac_module._Encoder()
    header = ctypes.create_string_buffer(b'fLaC')
    frame = ctypes.create_string_buffer(b'\xff\xf8')
    assert encoder.write(None, ctypes.cast(header, ctypes.POINTER(ctypes.c_char)), 4, 0, 0, None) == 0
    assert encoder.write(None, ctypes.cast(frame, ctypes.POINTER(ctypes.c_char)), 2, 16, 0, None) == 0
    assert encoder._frames == [b'\xff\xf8']
