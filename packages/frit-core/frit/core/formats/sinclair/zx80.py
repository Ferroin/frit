# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Sinclair ZX80 program dumps.'''

from typing import TYPE_CHECKING

from ._image import le, read
from ._validated import ValidatedImage
from .._platform import Platform
from ...rom.base import FileSizeConstraint
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.magnetic import MagneticMedia
from ...types.format import PRIORITY_HEURISTIC

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary
    from ...types.info import InfoDict

_LOAD_ADDRESS: Final = 0x4000
_SYSTEM_SIZE: Final = 0x28


def _program(source: ROBinary, size: int) -> InfoDict:
    system = read(source, _SYSTEM_SIZE)
    variables, end = le(system, 8), le(system, 0x0a)
    if not _LOAD_ADDRESS + _SYSTEM_SIZE <= variables < end <= _LOAD_ADDRESS + size:
        raise ValueError('Invalid ZX80 program memory bounds')
    return {
        'load_address': _LOAD_ADDRESS,
        'display_address': le(system, 4),
        'variables_address': variables,
        'end_address': end,
    }


class OProgram(
    ValidatedImage,
    name='Sinclair ZX80 Program (O)',
    id='sinclair-zx80-o',
    platform=Platform.SINCLAIR_ZX80,
    file_extensions=frozenset({'.o', '.80'}),
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    file_size=FileSizeConstraint(minimum=_SYSTEM_SIZE + 1),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    priority=PRIORITY_HEURISTIC,
):
    '''ZX80 memory dump from 0x4000 through the end of variable storage.'''

    __slots__ = ()
    _reader = staticmethod(_program)


FORMATS: Final = (OProgram,)
