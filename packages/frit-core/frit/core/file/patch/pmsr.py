# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Detect Paper Mario Star Rod patches, which can be detected but not read.

   The layout follows RomPatcher.js (rom-patcher-js/modules/RomPatcher.format.pmsr.js
   at https://github.com/marcrobledo/RomPatcher.js), as the original
   specification is no longer available: the `PMSR` magic, a big-endian
   32-bit record count, and that many records, each a big-endian 32-bit
   offset and length followed by that many bytes of data. Data after the
   last record is ignored, as it is by RomPatcher.js.'''

from typing import TYPE_CHECKING, Final
lazy import os

from .base import PatchFormat
lazy from .util import combine_match, patch_stream
lazy from ...util import file_size, read_exact

if TYPE_CHECKING:
    from pathlib import Path

    from .. import FileObjectInfo
    from ...types.file import ROBinary
    from ...types.format import FormatMatch

_MAGIC: Final = b'PMSR'
_HEADER_SIZE: Final = 8
_RECORD_HEADER_SIZE: Final = 8


def _structure(stream: ROBinary) -> bool:
    '''Check the magic, and that every record fits within the file.'''
    size = file_size(stream)

    if size < _HEADER_SIZE:
        return False

    stream.seek(0, os.SEEK_SET)
    header = read_exact(stream, _HEADER_SIZE)
    count = int.from_bytes(header[len(_MAGIC):], 'big')

    if header[:len(_MAGIC)] != _MAGIC or count * _RECORD_HEADER_SIZE > size - _HEADER_SIZE:
        return False

    offset = _HEADER_SIZE

    for _ in range(count):
        if offset + _RECORD_HEADER_SIZE > size:
            return False

        stream.seek(offset + 4, os.SEEK_SET)
        offset += _RECORD_HEADER_SIZE + int.from_bytes(read_exact(stream, 4), 'big')

    return offset <= size


class StarRodFormat(
    PatchFormat, name='Paper Mario Star Rod Patch', id='pmsr', file_extensions=frozenset({'.mod'}),
):
    '''Paper Mario Star Rod mod patches, which only apply to the original USA release of Paper Mario.'''
    __slots__ = ()

    @classmethod
    def _match_format(
        cls: type[StarRodFormat],
        file: Path | FileObjectInfo,
        *,
        ignore_extensions: bool = False,
    ) -> FormatMatch:
        with patch_stream(file) as stream:
            structure = _structure(stream)

        return combine_match(structure, super()._match_format(file, ignore_extensions=ignore_extensions))


#: The formats provided by this module, in the order they are registered.
FORMATS: Final = (
    StarRodFormat,
)
