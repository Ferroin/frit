# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Laserdisc audio/video stored in CHD files.'''

from typing import TYPE_CHECKING
lazy import re

from .file import METADATA_AV, CHDError, CHDLogicalFile

if TYPE_CHECKING:
    from typing import Self

    from .file import CHDFile


class CHDLaserdisc(CHDLogicalFile):
    '''Read-only view of the laserdisc's packed A/V frames, including hunk padding.'''
    __slots__ = ()

    def __init__(self: Self, chd: CHDFile, *, name: str = 'CHD') -> None:
        metadata = next(chd.find_metadata(METADATA_AV), None)
        if metadata is None:
            raise CHDError('CHD does not contain A/V metadata')
        match = re.fullmatch(
            rb'FPS:(\d+\.\d+) WIDTH:(\d+) HEIGHT:(\d+) INTERLACED:[01] CHANNELS:(\d+) SAMPLERATE:(\d+)',
            metadata.data.rstrip(b'\0'),
        )
        if match is None or not all(map(int, match.groups()[1:3])) or not float(match[1]):
            raise CHDError('Invalid CHD A/V metadata')
        super().__init__(chd, name=name)
