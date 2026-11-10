# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Detection of the type of content stored in a CHD file.

   `CONTENT_TYPES` maps metadata tags to the view class used for CHDs that
   carry them, checked in order. Supporting a new kind of CHD only requires
   a view class accepting a CHDFile and a `name` keyword, and an entry here.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.rom.chd.cd',
    'frit.core.rom.chd.dvd',
    'frit.core.rom.chd.file',
    'typing',
)

from typing import TYPE_CHECKING

from .cd import CHDCD
from .dvd import CHDDVD
from .file import (METADATA_AV, METADATA_CD_LEGACY, METADATA_CD_TRACK_V1, METADATA_CD_TRACK_V2,
                   METADATA_DVD, METADATA_GD_LEGACY, METADATA_GD_TRACK, METADATA_HARD_DISK, CHDFile)

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary

CONTENT_TYPES: Final = (
    (frozenset((METADATA_CD_TRACK_V2, METADATA_CD_TRACK_V1, METADATA_CD_LEGACY)), CHDCD),
    (frozenset((METADATA_DVD,)), CHDDVD),
)

# Kinds of CHD that are recognized but have no view yet.
UNSUPPORTED_CONTENT: Final = (
    (METADATA_GD_TRACK, 'GD-ROM'),
    (METADATA_GD_LEGACY, 'GD-ROM'),
    (METADATA_HARD_DISK, 'hard disk'),
    (METADATA_AV, 'A/V'),
)


def open_chd(file: ROBinary, *, parent: CHDFile | None = None, name: str = 'CHD') -> CHDCD | CHDDVD:
    '''Open a CHD and return the view matching its content.

       The caller retains ownership of `file`. Raises NotImplementedError for
       recognized but unsupported content and ValueError otherwise.'''
    chd = CHDFile(file, parent=parent)
    tags = {entry.tag for entry in chd.metadata}
    for content_tags, view in CONTENT_TYPES:
        if tags & content_tags:
            return view(chd, name=name)
    for tag, description in UNSUPPORTED_CONTENT:
        if tag in tags:
            raise NotImplementedError(f'Unsupported CHD content: {description}')
    raise ValueError('Unrecognized CHD content')
