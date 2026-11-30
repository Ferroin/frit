# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Selection of the FLAC decoder and encoder used for CHD hunks.

   Decoding backends are tried in the order listed in `BACKENDS`, and
   encoding backends in the order listed in `ENCODE_BACKENDS`: the system
   libFLAC through ctypes, then the pure Python implementation, which is
   always available. The first backend that loads is used for the rest of
   the process. Every decoder produces identical output for valid data.
   Encoders may produce different frames, but all of them use MAME's block
   sizes and decode to the original data.
'''

import logging

from functools import cache
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from typing import Final, Self

_LOGGER: Final = logging.getLogger(__name__)


class FLACDecode(Protocol):
    '''Signature shared by the `decode()` functions of all FLAC backends.

       Decodes `samples` interleaved 16-bit stereo sample pairs from `data`,
       returning the PCM data in the requested byte order and the number of
       bytes used by the FLAC frames.'''
    __slots__ = ()

    def __call__(self: Self, data: bytes, samples: int, *, big_endian: bool) -> tuple[bytes, int]: ...


class FLACEncode(Protocol):
    '''Signature shared by the `encode()` functions of all FLAC backends.

       Encodes 16-bit stereo PCM `data` in the given byte order as bare FLAC
       frames, using MAME's block size for `block_limit`.'''
    __slots__ = ()

    def __call__(self: Self, data: bytes, *, big_endian: bool, block_limit: int = 2048) -> bytes: ...


def _libflac() -> FLACDecode:
    from ._flac_libflac import decode, load
    load()
    return decode


def _python() -> FLACDecode:
    from ._flac import decode
    return decode


def _libflac_encode() -> FLACEncode:
    from ._flac_libflac import encode, load
    load()
    return encode


def _python_encode() -> FLACEncode:
    from ._flac import encode
    return encode


BACKENDS: Final = (
    ('libFLAC', _libflac),
    ('Python', _python),
)

ENCODE_BACKENDS: Final = (
    ('libFLAC', _libflac_encode),
    ('Python', _python_encode),
)


@cache
def select() -> tuple[str, FLACDecode]:
    '''Return the name and decode function of the first available backend.'''
    for name, loader in BACKENDS[:-1]:
        try:
            return name, loader()
        except (ImportError, OSError) as exc:
            _LOGGER.debug('FLAC backend %s unavailable: %s', name, exc)
    name, loader = BACKENDS[-1]
    return name, loader()



@cache
def select_encoder() -> tuple[str, FLACEncode]:
    '''Return the name and encode function of the first available encoder backend.'''
    for name, loader in ENCODE_BACKENDS[:-1]:
        try:
            return name, loader()
        except (ImportError, OSError) as exc:
            _LOGGER.debug('FLAC encoder backend %s unavailable: %s', name, exc)
    name, loader = ENCODE_BACKENDS[-1]
    return name, loader()
