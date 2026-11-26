# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''MADrigal simulator bundles for the libretro GW core.'''

import re

from typing import TYPE_CHECKING, cast
lazy import bz2

lazy from io import BytesIO

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...types.format import PRIORITY_DIRECTORY
lazy from ...util import file_size, stream_lock

if TYPE_CHECKING:
    from typing import BinaryIO, Final

    from ...rom.header.core import BaseHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary

_BLOCK: Final = 512
_LIMIT: Final = 64 * 1024 * 1024
_END: Final = b'\0' * _BLOCK
_NAME: Final = re.compile(rb'[ -~]{1,100}')
_OCTAL: Final = re.compile(rb'[0-7]{1,12}')


def _tar_directory(file: ROBinary, size: int) -> list[str] | None:
    '''Read the GW core's TAR v7 records, which may have zeroed checksums.'''
    if size % _BLOCK:
        return None

    offset = 0
    names: list[str] = []
    main_script = False
    while offset + _BLOCK <= size:
        file.seek(offset)
        block = file.read(_BLOCK)
        if block == _END:
            if offset + 2 * _BLOCK > size or file.read(size - offset - _BLOCK).strip(b'\0'):
                return None
            return names if main_script else None

        name = block[:100].split(b'\0', 1)[0]
        length = block[0x7c:0x88].split(b'\0', 1)[0].strip()
        if not _NAME.fullmatch(name) or not _OCTAL.fullmatch(length):
            return None

        member_size = int(length, 8)
        main_script |= name == b'main.bs' and member_size > 0
        names.append(name.decode('ascii'))
        offset += _BLOCK + ((member_size + _BLOCK - 1) // _BLOCK) * _BLOCK

    return None


def _members(header: BaseHeader, file: ROBinary) -> list[str] | None:
    with stream_lock(file):
        size = file_size(file)
        if size > _LIMIT:
            return None
        if not cast(bytes, header.fields['Prefix']).startswith(b'BZh'):
            return _tar_directory(file, size)

        file.seek(0)
        try:
            with bz2.BZ2File(cast('BinaryIO', file)) as compressed:
                data = compressed.read(_LIMIT + 1)
        except (OSError, EOFError):
            return None

    if len(data) > _LIMIT:
        return None

    return _tar_directory(BytesIO(data), len(data))


def _valid_members(members: list[str] | None) -> ValidationStatus:
    if members is None:
        return (False, 'Invalid MGW archive or missing main.bs')
    return (True, '')


class MGWHeader(
    FixedHeader,
    name='MGW simulator directory',
    regex=re.compile(rb'[ -~]{4}'),
    fields=(HeaderFieldMeta(name='Prefix', type=FieldType.FIXED_STRING, size=4),),
    data=(HeaderDataMeta(name='Members', parser=_members, validator=_valid_members, must_validate=True),),
):
    '''The directory of a raw or bzip2-compressed simulator bundle.'''
    __slots__ = ()


class MGW(
    FlatROM,
    name='Handheld Electronic Game Simulator Bundle',
    id='madrigal-mgw',
    priority=PRIORITY_DIRECTORY,
    file_extensions=frozenset({'.mgw'}),
    platform=Platform.MADRIGAL,
    media_types=(ROMMedia.DIGITAL_ARCHIVE,),
    file_size=FileSizeConstraint(minimum=4, maximum=_LIMIT),
    headers=(MGWHeader,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A GW simulator bundle with a main.bs entry point.'''
    __slots__ = ()


FORMATS: Final = (MGW,)
