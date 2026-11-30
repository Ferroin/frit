# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Selection of the FLAC decoder used for CHD hunks.

   Decoding backends are tried in the order listed in `BACKENDS`: the system
   libFLAC through ctypes, then the pure Python decoder, which is always
   available. The first backend that loads is used for the rest of the
   process. Every backend produces identical output for valid data.
   Encoding always uses frit.core.rom.optical.chd._flac.encode().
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


def _libflac() -> FLACDecode:
    from ._flac_libflac import decode, load
    load()
    return decode


def _python() -> FLACDecode:
    from ._flac import decode
    return decode


BACKENDS: Final = (
    ('libFLAC', _libflac),
    ('Python', _python),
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

