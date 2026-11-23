# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Detect APS patches, which can be detected but not read.

   Layouts follow https://github.com/btimofeev/UniPatcher/wiki/APS-(N64) and
   https://github.com/btimofeev/UniPatcher/wiki/APS-(GBA). For the N64
   variant, the destination size is the four-byte field given by the
   xPSapply.txt erratum quoted there, as also used by RomPatcher.js
   (https://github.com/marcrobledo/RomPatcher.js), so that records start
   at offset 0x3d for simple patches and at offset 0x4e for N64 specific
   patches.'''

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

_GBA_MAGIC: Final = b'APS1'
_GBA_HEADER_SIZE: Final = 0xc
_GBA_RECORD_SIZE: Final = 4 + 2 + 2 + 0x10000

_N64_MAGIC: Final = b'APS10'
_N64_SIMPLE: Final = 0
_N64_SPECIFIC: Final = 1
_N64_HEADER_SIZES: Final = frozendict({_N64_SIMPLE: 0x3d, _N64_SPECIFIC: 0x4e})
_N64_SIMPLE_ENCODING: Final = 0
_N64_IMAGE_FORMAT_OFFSET: Final = 0x39
_N64_IMAGE_FORMATS: Final = frozenset({0, 1})
_N64_RECORD_HEADER_SIZE: Final = 5
_N64_RLE_SIZE: Final = 2


def _gba_structure(stream: ROBinary) -> bool:
    '''Check for the magic, followed by the sizes and a whole number of 64 KiB block records.'''
    size = file_size(stream)

    if size < _GBA_HEADER_SIZE:
        return False

    stream.seek(0, os.SEEK_SET)
    return read_exact(stream, len(_GBA_MAGIC)) == _GBA_MAGIC and (size - _GBA_HEADER_SIZE) % _GBA_RECORD_SIZE == 0


def _n64_structure(stream: ROBinary) -> bool:
    '''Check the header, and that the records exactly fill the rest of the file.'''
    size = file_size(stream)

    if size < _N64_HEADER_SIZES[_N64_SIMPLE]:
        return False

    stream.seek(0, os.SEEK_SET)
    header = read_exact(stream, _N64_HEADER_SIZES[_N64_SIMPLE])
    patch_type, encoding = header[len(_N64_MAGIC)], header[len(_N64_MAGIC) + 1]

    if header[:len(_N64_MAGIC)] != _N64_MAGIC or patch_type not in _N64_HEADER_SIZES or encoding != _N64_SIMPLE_ENCODING:
        return False

    offset = _N64_HEADER_SIZES[patch_type]

    if offset > size or (patch_type == _N64_SPECIFIC and header[_N64_IMAGE_FORMAT_OFFSET] not in _N64_IMAGE_FORMATS):
        return False

    while offset + _N64_RECORD_HEADER_SIZE <= size:
        stream.seek(offset + _N64_RECORD_HEADER_SIZE - 1, os.SEEK_SET)
        length = read_exact(stream, 1)[0]
        offset += _N64_RECORD_HEADER_SIZE + (length or _N64_RLE_SIZE)

    return offset == size


class APSGBAFormat(
    PatchFormat, name='APS (GBA) Patch', id='aps-gba', file_extensions=frozenset({'.aps'}),
):
    '''APS patches for Game Boy Advance ROMs, which XOR whole 64 KiB blocks.'''
    __slots__ = ()

    @classmethod
    def _match_format(
        cls: type[APSGBAFormat],
        file: Path | FileObjectInfo,
        *,
        ignore_extensions: bool = False,
    ) -> FormatMatch:
        with patch_stream(file) as stream:
            structure = _gba_structure(stream)

        return combine_match(structure, super()._match_format(file, ignore_extensions=ignore_extensions))


class APSN64Format(
    PatchFormat, name='APS (N64) Patch', id='aps-n64', file_extensions=frozenset({'.aps'}),
):
    '''APS patches, either simple or specific to Nintendo 64 ROMs, with IPS-like records.'''
    __slots__ = ()

    @classmethod
    def _match_format(
        cls: type[APSN64Format],
        file: Path | FileObjectInfo,
        *,
        ignore_extensions: bool = False,
    ) -> FormatMatch:
        with patch_stream(file) as stream:
            structure = _n64_structure(stream)

        return combine_match(structure, super()._match_format(file, ignore_extensions=ignore_extensions))


#: The formats provided by this module, in the order they are registered.
FORMATS: Final = (
    APSGBAFormat,
    APSN64Format,
)
