# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Timex Sinclair 2068 and TC2068 cartridge formats.'''

from typing import TYPE_CHECKING

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.validated import ValidatedImage
from ...types.format import PRIORITY_HEURISTIC
from ...util import read_bounded, skip_bounded

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary
    from ...types.info import InfoDict, InfoProp

_BANK_TYPES: Final = {0: 'DOCK', 0xfe: 'EXROM', 0xff: 'HOME'}
_PAGE_TYPES: Final = ('Absent', 'Empty RAM', 'ROM', 'RAM')
_PAGE_SIZE: Final = 8192


def _dck(source: ROBinary, size: int) -> InfoDict:
    banks: list[InfoProp] = []
    while source.tell() < size:
        bank, *pages = read_bounded(source, 9)
        if bank not in _BANK_TYPES or any(page >= len(_PAGE_TYPES) for page in pages):
            raise ValueError('Invalid DCK bank or page type')
        skip_bounded(source, sum(page in (2, 3) for page in pages) * _PAGE_SIZE, size)
        banks.append({'type': _BANK_TYPES[bank], 'pages': tuple(_PAGE_TYPES[page] for page in pages)})
    return {'banks': banks}


class DCK(
    ValidatedImage,
    name='Timex Sinclair 2068 / TC2068 Dock Cartridge Dump (DCK)',
    id='timex-ts2068-dck',
    platform=Platform.TIMEX_TS2068,
    file_extensions=frozenset({'.dck'}),
    media_types=(ROMMedia.CARTRIDGE,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    file_size=FileSizeConstraint(minimum=9),
    priority=PRIORITY_HEURISTIC,
):
    '''A cartridge with bank and page descriptors followed by stored pages.'''

    __slots__ = ()
    _reader = staticmethod(_dck)


FORMATS: Final = (DCK,)
