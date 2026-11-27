# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read ARJ archive files using the optional 7-Zip engine.'''

from typing import Final

from ._seven_zip import AVAILABLE, ReadOnlyNativeArchive
from ...types.format import PRIORITY_DIRECTORY


class ARJ(
    ReadOnlyNativeArchive,
    name='ARJ archive',
    id='arj',
    file_extensions=frozenset({'.arj'}),
    priority=PRIORITY_DIRECTORY,
):
    '''A read-only ARJ archive.'''

    __slots__ = ()
    _ARCHIVE_TYPE = 'arj'
    _SIGNATURE = b'\x60\xea'


FORMATS: Final = (ARJ,) if AVAILABLE else ()
