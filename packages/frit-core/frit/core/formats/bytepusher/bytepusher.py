# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''BytePusher memory image format.'''

import re

from typing import TYPE_CHECKING
lazy from pathlib import Path

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...types.format import PRIORITY_EXTENSION
lazy from ...types.format import FormatMatch

if TYPE_CHECKING:
    from typing import Any, Final

    from ...file import FileObjectInfo


_HEADER_FIELDS: Final = (
    HeaderFieldMeta(name='Keyboard', type=FieldType.INTEGER, size=2),
    HeaderFieldMeta(name='Initial PC', type=FieldType.INTEGER, size=3),
    HeaderFieldMeta(name='Video Bank', type=FieldType.INTEGER, size=1),
    HeaderFieldMeta(name='Audio Page', type=FieldType.INTEGER, size=2),
)

_HEADER_DATA: Final[tuple[HeaderDataMeta, ...]] = (
    HeaderDataMeta(name='Initial PC', type=int),
    HeaderDataMeta(name='Video Bank', type=int),
    HeaderDataMeta(name='Audio Page', type=int),
)


class BytePusherHeader(
    FixedHeader,
    name='BytePusher memory image header',
    regex=re.compile(rb'.{8}', re.DOTALL),
    fields=_HEADER_FIELDS,
    data=_HEADER_DATA,
):
    '''Initial VM register area at the start of a BytePusher memory image.'''
    __slots__ = ()


class BytePusher(
    FlatROM,
    name='BytePusher Memory Image',
    id='bytepusher-memory-image',
    priority=PRIORITY_EXTENSION,
    file_extensions=frozenset({'.bp', '.bytepusher'}),
    platform=Platform.BYTEPUSHER,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=8, maximum=0x100_0000),
    headers=(BytePusherHeader,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A BytePusher virtual machine memory image loaded starting at address 0.'''
    __slots__ = ()

    @classmethod
    def _match_format(
        cls: type[BytePusher],
        file: Path | FileObjectInfo,
        *args: Any,
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        if ignore_extensions:
            return FormatMatch.NO_MATCH
        path = file if isinstance(file, Path) else file.path
        if path is None or path.suffix.lower() not in cls.META.file_extensions:
            return FormatMatch.NO_MATCH
        result = super()._match_format(file, *args, **kwargs)
        return FormatMatch.EXTENSION_MATCH if result == FormatMatch.FULL_MATCH else FormatMatch.NO_MATCH


FORMATS: Final = (BytePusher,)
