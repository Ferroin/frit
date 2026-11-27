# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for FLAC decoding through PyAV.

   Frames are written by the flac_writer helper following RFC 9639. The
   chdman-created fixtures are decoded with every backend by the backend
   selection tests.
'''

from typing import TYPE_CHECKING

import pytest
lazy import av

lazy from av.error import InvalidDataError

lazy from frit.core.rom.optical.chd import _flac_av
lazy from frit.core.rom.optical.chd._flac_av import decode

from .flac_writer import sample_stream

if TYPE_CHECKING:
    from typing import Self


def test_decode() -> None:
    data, pcm = sample_stream()
    assert decode(data, 512, big_endian=False) == (pcm, len(data))
    swapped, _ = decode(data, 512, big_endian=True)
    assert swapped[:2] == pcm[1::-1]


def test_trailer_locates_end() -> None:
    data, pcm = sample_stream(3)
    assert decode(data + b'TAIL', 768, big_endian=False, trailer=lambda rest: rest == b'TAIL') == (pcm, len(data))


@pytest.mark.parametrize('stream, samples', [
    pytest.param(sample_stream(), 511, id='sample-count'),
    pytest.param(sample_stream(channels=0), 256, id='mono'),
    pytest.param(sample_stream(size_code=6), 512, id='24-bit'),
])
def test_rejected(stream: tuple[bytes, bytes], samples: int) -> None:
    with pytest.raises(ValueError):
        decode(stream[0], samples, big_endian=False)


class FailingContext:
    __slots__ = ('extradata',)

    def decode(self: Self, _packet: object) -> list[object]:
        raise InvalidDataError(0, 'simulated')


def test_ffmpeg_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    codec_context = SimpleNamespace(create=lambda *_args: FailingContext())
    monkeypatch.setattr(_flac_av, 'av', SimpleNamespace(CodecContext=codec_context, Packet=av.Packet))
    with pytest.raises(ValueError, match='Corrupt FLAC data'):
        decode(sample_stream()[0], 512, big_endian=False)
