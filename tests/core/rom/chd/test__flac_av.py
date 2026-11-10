# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for FLAC decoding through PyAV.

   Frames are written by the flac_writer helper following RFC 9639. The
   chdman-created fixtures are decoded with every backend by the backend
   selection tests.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'av',
    'av.error',
    'frit.core.rom.chd._flac_av',
    'pytest',
    'tests.core.rom.chd.flac_writer',
    'typing',
)

from typing import TYPE_CHECKING

import av
import pytest

from av.error import InvalidDataError

from frit.core.rom.chd._flac_av import decode

from .flac_writer import sample_stream

if TYPE_CHECKING:
    from typing import Final, Self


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
    monkeypatch.setattr(av.CodecContext, 'create', lambda *_args: FailingContext())
    with pytest.raises(ValueError, match='Corrupt FLAC data'):
        decode(sample_stream()[0], 512, big_endian=False)
