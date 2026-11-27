# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read XAR archive files using the optional 7-Zip engine.'''

from typing import Final

from ._seven_zip import AVAILABLE, ReadOnlyNativeArchive
from ...types.format import PRIORITY_DIRECTORY


class XAR(
    ReadOnlyNativeArchive,
    name='XAR archive',
    id='xar',
    file_extensions=frozenset({'.pkg', '.xar', '.xip'}),
    priority=PRIORITY_DIRECTORY,
):
    '''A read-only XAR archive.'''

    __slots__ = ()
    _ARCHIVE_TYPE = 'xar'
    _SIGNATURE = b'xar!'


FORMATS: Final = (XAR,) if AVAILABLE else ()
