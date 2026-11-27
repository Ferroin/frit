# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read Microsoft CAB archive files using the optional 7-Zip engine.'''

from typing import Final

from ._seven_zip import AVAILABLE, ReadOnlyNativeArchive
from ...types.format import PRIORITY_DIRECTORY


class Cabinet(
    ReadOnlyNativeArchive,
    name='Microsoft CAB archive',
    id='microsoft-cab',
    file_extensions=frozenset({'.cab'}),
    priority=PRIORITY_DIRECTORY,
):
    '''A read-only Microsoft CAB archive.'''

    __slots__ = ()
    _ARCHIVE_TYPE = 'cab'
    _SIGNATURE = b'MSCF'


FORMATS: Final = (Cabinet,) if AVAILABLE else ()
