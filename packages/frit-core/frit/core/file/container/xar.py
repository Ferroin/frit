# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read XAR archive files using the optional 7-Zip engine.'''

from struct import Struct
from typing import TYPE_CHECKING, Final, cast

from ._seven_zip import ReadOnlyNativeArchive
from ...types.format import PRIORITY_DIRECTORY

if TYPE_CHECKING:
    from ...types.file import ROBinary

_HEADER: Final = Struct('>4sHHQQI')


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

    @classmethod
    def _header_match(cls: type[XAR], source: ROBinary) -> bool:
        header = source.read(_HEADER.size)
        if len(header) != _HEADER.size:
            return False
        magic, header_size, version, compressed_size, toc_size, _ = cast('tuple[bytes, int, int, int, int, int]', _HEADER.unpack(header))
        return (
            magic == cls._SIGNATURE and header_size >= _HEADER.size and version <= 1
            and compressed_size > 0 and toc_size > 0 and header_size + compressed_size <= source.seek(0, 2)
        )


FORMATS: Final = (XAR,)
