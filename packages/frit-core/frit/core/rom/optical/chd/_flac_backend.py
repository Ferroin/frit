# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Selection of the FLAC decoder used for CHD hunks.

   Backends are tried in the order listed in `BACKENDS`: FFmpeg through PyAV
   (from the optional `chd` dependency group), then the system libFLAC
   through ctypes, and finally the pure Python decoder, which is always
   available. The first backend that loads is used for the rest of the
   process. Every backend produces identical output for valid data.
'''

import logging

from functools import cache
from typing import TYPE_CHECKING, Protocol
lazy from importlib import import_module

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final, Self

_LOGGER: Final = logging.getLogger(__name__)

type _Trailer = Callable[[bytes], bool]


class FLACDecode(Protocol):
    '''Signature shared by the `decode()` functions of all FLAC backends.

       Decodes `samples` interleaved 16-bit stereo sample pairs from `data`,
       returning the PCM data in the requested byte order and the number of
       bytes used by the FLAC frames. Backends that cannot track their input
       position use `trailer`, which must accept exactly the bytes following
       the frames, to locate the end of the frames. Without `trailer`, such
       backends assume all of `data` is FLAC frames.'''
    __slots__ = ()

    def __call__(self: Self, data: bytes, samples: int, *, big_endian: bool, trailer: _Trailer | None = None) -> tuple[bytes, int]: ...


class FLACEncode(Protocol):
    '''Signature shared by the `encode()` functions of FLAC encoder backends.'''
    __slots__ = ()

    def __call__(self: Self, data: bytes, *, big_endian: bool) -> bytes: ...


def _pyav() -> FLACDecode:
    # Importing PyAV here surfaces a missing or broken installation immediately.
    import_module('av')
    from ._flac_av import decode
    return decode


def _pyav_encode() -> FLACEncode:
    import_module('av')
    from ._flac_av import encode
    return encode


def _libflac() -> FLACDecode:
    from ._flac_libflac import decode, load
    load()
    return decode


def _python() -> FLACDecode:
    from ._flac import decode
    return decode


def _python_encode() -> FLACEncode:
    from ._flac import encode
    return encode


BACKENDS: Final = (
    ('PyAV', _pyav),
    ('libFLAC', _libflac),
    ('Python', _python),
)

ENCODE_BACKENDS: Final = (
    ('PyAV', _pyav_encode),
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
