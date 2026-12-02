# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''MADrigal simulator bundles for the libretro GW core.'''

import re

from typing import TYPE_CHECKING, cast
lazy import bz2

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...types.format import PRIORITY_DIRECTORY
lazy from ...file.expansion import LimitedExpansionReader, check_expanded_size, get_max_expanded_size
lazy from ...util import file_size, stream_lock

if TYPE_CHECKING:
    from typing import BinaryIO, Final

    from ...rom.header.core import BaseHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary, ROBinaryFile

_BLOCK: Final = 512
_LIMIT: Final = 64 * 1024 * 1024
# Allow enough input for a full 900 KiB bzip2 block, including its overhead.
_PROBE_INPUT: Final = 1024 * 1024
_PROBE_OUTPUT: Final = 64 * 1024
_BZIP2_MAGIC: Final = re.compile(rb'BZh[1-9]')
_END: Final = b'\0' * _BLOCK
_NAME: Final = re.compile(rb'[ -~]{1,100}')
_OCTAL: Final = re.compile(rb'[0-7]{1,12}')


def _tar_entry(block: bytes) -> tuple[bytes, int] | None:
    if len(block) != _BLOCK:
        return None
    name = block[:100].split(b'\0', 1)[0]
    length = block[0x7c:0x88].split(b'\0', 1)[0].strip()
    if not _NAME.fullmatch(name) or not _OCTAL.fullmatch(length):
        return None
    return name, int(length, 8)


def _next_header(offset: int, member_size: int) -> int:
    return offset + _BLOCK + ((member_size + _BLOCK - 1) // _BLOCK) * _BLOCK


def _valid_trailer(file: ROBinary, remaining: int) -> bool:
    end = file.read(_BLOCK)
    if end != _END:
        return False

    length = _BLOCK
    while data := file.read(min(8192, remaining - length + 1)):
        length += len(data)
        if length > remaining or data.strip(b'\0'):
            return False
    return length <= remaining and length % _BLOCK == 0


def _tar_directory(file: ROBinary, limit: int, *, compressed: bool = False) -> list[str] | None:
    '''Read GW TAR v7 records, which may have zeroed checksums.'''
    offset = 0
    names: list[str] = []
    main_script = False
    while offset + _BLOCK <= limit:
        block = file.read(_BLOCK)
        if block == _END:
            return names if main_script and _valid_trailer(file, limit - offset - _BLOCK) else None

        entry = _tar_entry(block)
        if entry is None:
            return None

        name, member_size = entry
        main_script |= name == b'main.bs' and member_size > 0
        names.append(name.decode('ascii'))
        next_header = _next_header(offset, member_size)
        if next_header + 2 * _BLOCK > limit:
            return None

        if compressed:
            remaining = next_header - offset - _BLOCK
            while remaining:
                data = file.read(min(8192, remaining))
                if not data:
                    return None
                remaining -= len(data)
        else:
            file.seek(next_header)
        offset = next_header

    return None


def _members(header: BaseHeader, file: ROBinary) -> list[str] | None:
    prefix = cast(bytes, header.fields['Prefix'])
    with stream_lock(file):
        size = file_size(file)
        if size > _LIMIT:
            return None
        file.seek(0)
        if not _BZIP2_MAGIC.fullmatch(prefix):
            return _tar_directory(file, size) if size % _BLOCK == 0 else None

        try:
            with bz2.BZ2File(cast('BinaryIO', file)) as compressed:
                return _tar_directory(LimitedExpansionReader(cast('ROBinaryFile', compressed)), _LIMIT, compressed=True)
        except (OSError, EOFError):
            return None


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

    @classmethod
    def _probe_structure(cls: type[FlatROM], file: ROBinary, size: int) -> bool:
        prefix = file.read(4)
        if not _BZIP2_MAGIC.fullmatch(prefix):
            if size < 4 * _BLOCK or size % _BLOCK:
                return False
            entry = _tar_entry(prefix + file.read(_BLOCK - len(prefix)))
            return entry is not None and _next_header(0, entry[1]) <= size - 2 * _BLOCK

        limit = get_max_expanded_size()
        probe_size = _PROBE_OUTPUT if limit is None else min(_PROBE_OUTPUT, limit + 1)
        decoder = bz2.BZ2Decompressor()
        remaining = _PROBE_INPUT - len(prefix)
        data = bytearray()
        chunk = prefix
        try:
            while chunk:
                data.extend(decoder.decompress(chunk, max_length=probe_size - len(data)))
                check_expanded_size(len(data))
                if decoder.eof or len(data) == probe_size:
                    break
                chunk = file.read(min(8192, remaining))
                remaining -= len(chunk)
        except OSError:
            return False

        offset = 0
        while entry := _tar_entry(bytes(data[offset:offset + _BLOCK])):
            name, member_size = entry
            offset = _next_header(offset, member_size)
            if name == b'main.bs' and member_size > 0:
                return True
        return False


FORMATS: Final = (MGW,)
