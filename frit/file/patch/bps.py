# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Support code for BPS patches.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'dataclasses',
    'enum',
    'frit.file.patch.base',
    'frit.file.patch.exceptions',
    'frit.file.patch.util',
    'frit.struct',
    'frit.types.format',
    'frit.types.info',
    'frit.util',
    'logging',
    'math',
    'os',
    'pathlib',
    'typing',
    'zlib',
)

import logging
import os
import zlib

from dataclasses import dataclass
from enum import IntEnum, unique
from math import ceil
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Self, cast

from .base import Patch
from .exceptions import ApplyFailed, InvalidSource
from .util import file_crc32
from ...struct import Field, FieldType, Structure
from ...types.format import FormatMatch
from ...types.info import InfoDict, ObjectInfo
from ...util import file_size

if TYPE_CHECKING:
    from .. import FileObjectInfo
    from ...types.file import ROBinary, RWBinaryFile

_LOGGER: Final = logging.getLogger(__name__)

BEATS_HEADER: Final = Structure((
    Field(
        type=FieldType.FIXED_STRING,
        size=4,
        name='magic',
    ),
    Field(
        type=FieldType.BEATS_VARIABLE_INTEGER,
        name='source_size',
    ),
    Field(
        type=FieldType.BEATS_VARIABLE_INTEGER,
        name='output_size',
    ),
    Field(
        type=FieldType.BEATS_STRING,
        name='metadata',
    ),
))

BEATS_INTEGER: Final = Structure((
    Field(
        type=FieldType.BEATS_VARIABLE_INTEGER,
    ),
))

BEATS_TRAILER: Final = Structure((
    Field(
        type=FieldType.INTEGER,
        size=4,
        little_endian=True,
        name='source_checksum',
    ),
    Field(
        type=FieldType.INTEGER,
        size=4,
        little_endian=True,
        name='target_checksum',
    ),
    Field(
        type=FieldType.INTEGER,
        size=4,
        little_endian=True,
        name='patch_checksum',
    ),
))

BEATS_TRAILER_SIZE: Final = cast(int, BEATS_TRAILER.size)


@unique
class BPSActionID(IntEnum):
    '''Enumerable of BPS action IDs.'''
    __slots__ = ()
    SOURCE_READ = 0
    TARGET_READ = 1
    SOURCE_COPY = 2
    TARGET_COPY = 3


@dataclass(kw_only=True, frozen=True, slots=True)
class BPSAction(ObjectInfo):
    '''Dataclass representing a BPS patch action.'''
    id: BPSActionID
    length: int
    data: bytes = b''
    rdo: int = 0

    @property
    def info(self: Self) -> InfoDict:
        ret: InfoDict = {
            'action': self.id.name,
            'length': self.length,
        }

        if self.id in {BPSActionID.SOURCE_COPY, BPSActionID.TARGET_COPY}:
            ret['relative_offset'] = self.rdo

        return ret


class BPSPatch(
    Patch,
    name='BPS Patch',
    id='bps',
    file_extensions=frozenset({
        '.bps',
    }),
):
    '''Class representing a BPS patch.

       A BPS patch starts with the exact string 'BPS1'. This is followed by
       the source file size, output file size, an optional metadata block
       (encoded as the metadata size followed by the actual metadata),
       one or more patch actions, and then finally CRC32 checksums of
       the source file, output file, and the rest of the patch file.

       Each patch action consists of an integer length for the action
       record, with the low two bits encoding the action ID (and being
       ignored in the size value), followed by any action-specific
       ancillary data.

       BPS uses the same bit-packed variable-length integer storage
       format for file sizes and offsets that UPS does. This has the same
       implications for parsing that it does for UPS, and frit's BPS
       implementation takes the simpler and marginally faster but less
       memory-efficient approach to parsing that is done for frit's
       UPS implementation.'''
    __slots__ = (
        '_actions',
        '_metadata',
        '_source_checksum',
        '_output_checksum',
        '_patch_checksum',
    )

    def __init__(self: Self, patch: Path | FileObjectInfo, source: ROBinary | None = None) -> None:
        super().__init__(patch, source)
        self._actions: list[BPSAction] = []

        data = self._file.read(-1)

        header = BEATS_HEADER.unpack(data)
        trailer = BEATS_TRAILER.unpack(data[-BEATS_TRAILER_SIZE:])

        self._input_size = cast(int, header['source_size'])
        self._size = cast(int, header['output_size'])
        self._metadata = cast(bytes, header['metadata'])

        self._source_checksum = cast(int, trailer['source_checksum'])
        self._output_checksum = cast(int, trailer['target_checksum'])
        self._patch_checksum = cast(int, trailer['patch_checksum'])

        if self._source is not None:
            if self._input_size != file_size(self._source):
                raise InvalidSource('Source file size mismatch')

            if self._source_checksum != file_crc32(self._source):
                raise InvalidSource('Source file checksum mismatch')

        offset = header.size

        while True:
            tmp = data[offset:-BEATS_TRAILER_SIZE]

            if len(tmp) == 0:
                break

            action = BEATS_INTEGER.unpack(tmp)
            consumed = action.size
            value = cast(int, action[0])

            action_id = BPSActionID(value & 0x03)
            action_length = (value >> 2) + 1

            match action_id:
                case BPSActionID.SOURCE_READ:
                    self._actions.append(BPSAction(
                        id=action_id,
                        length=action_length,
                    ))
                case BPSActionID.TARGET_READ:
                    action_data = tmp[consumed:consumed + action_length]
                    consumed += action_length
                    self._actions.append(BPSAction(
                        id=action_id,
                        length=action_length,
                        data=action_data,
                    ))
                case BPSActionID.SOURCE_COPY | BPSActionID.TARGET_COPY:
                    rdo_data = BEATS_INTEGER.unpack(tmp[consumed:])
                    consumed += rdo_data.size
                    rdo = cast(int, rdo_data[0])
                    rdo = (-1 if rdo & 0x1 else 1) * (rdo >> 1)
                    self._actions.append(BPSAction(
                        id=action_id,
                        length=action_length,
                        rdo=rdo,
                    ))
                case _:
                    raise RuntimeError

            offset += consumed

    def __eq__(self: Self, other: Any) -> bool:
        if not isinstance(other, self.__class__):
            return False

        return (
            self._source_checksum == other._source_checksum and
            self._output_checksum == other._output_checksum and
            self._patch_checksum == other._patch_checksum and
            self._source_size == other._source_size and
            self._size == other._size and
            self.actions == other.actions
        )

    def __hash__(self: Self) -> int:
        return hash((
            self._source_checksum,
            self._output_checksum,
            self._patch_checksum,
            self._source_size,
            self._size,
            self.actions,
        ))

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'input': {
                'size': self._input_size,
                'checksum': self._source_checksum,
            },
            'output': {
                'size': self.size,
                'checksum': self._output_checksum,
            },
            'patch_checksum': self._patch_checksum,
            'actions': [
                x.info for x in self._actions
            ],
        }

    @property
    def actions(self: Self) -> tuple[BPSAction, ...]:
        '''A sequence of the actions in the patch.'''
        return tuple(self._actions)

    @property
    def metadata(self: Self) -> bytes:
        '''Embedded metadata from the patch.'''
        return self._metadata

    @classmethod
    def _match_format(cls: type[BPSPatch], file: Path | FileObjectInfo) -> FormatMatch:
        patch_data = file.read_bytes() if isinstance(file, Path) else file.file.read(-1)

        if len(patch_data) < 24:
            return FormatMatch.NO_MATCH

        header = BEATS_HEADER.unpack(patch_data)
        trailer = BEATS_TRAILER.unpack(patch_data[-BEATS_TRAILER_SIZE:])
        magic = cast(bytes, header['magic'])
        csum = cast(int, trailer['patch_checksum'])

        head_match = magic == b'BPS1'
        csum_valid = csum == zlib.crc32(patch_data[:-4])
        ext_match = super()._match_format(file if isinstance(file, Path) else file.path)

        match (head_match and csum_valid, ext_match > FormatMatch.NO_MATCH):
            case (True, True):
                return FormatMatch.FULL_MATCH
            case (True, False):
                return FormatMatch.STRUCTURE_MATCH
            case (False, _):
                return FormatMatch.BAD_STRUCTURE
            case _:
                return FormatMatch.NO_MATCH

    def verify(self: Self, file: ROBinary | None = None) -> bool:
        if file is None:
            if self._source is None:
                return False

            file = self._source

        if self._input_size != file_size(file):
            return False

        if self._source_checksum != file_crc32(file):
            return False

        return True

    def _apply(self: Self, source: ROBinary, target: RWBinaryFile) -> None:
        if not self.verify(source):
            raise InvalidSource

        cur = source.tell()
        source.seek(0, os.SEEK_SET)
        target.seek(0, os.SEEK_SET)
        target.truncate()
        src_rdo = 0
        tgt_rdo = 0
        tgt_off = 0
        last_off = 0
        out_buf = bytearray()

        for idx, action in enumerate(self._actions):
            _LOGGER.debug(f'Performing action {idx} ({action.id.name}) from {self.name}')

            if len(out_buf) >= 65536:
                target.write(bytes(out_buf))
                last_off = tgt_off
                out_buf = bytearray()

            match action.id:
                case BPSActionID.SOURCE_READ:
                    source.seek(tgt_off, os.SEEK_SET)
                    out_buf += source.read(action.length)
                    tgt_off += action.length
                case BPSActionID.TARGET_READ:
                    out_buf += action.data
                    tgt_off += action.length
                case BPSActionID.SOURCE_COPY:
                    src_rdo += action.rdo
                    source.seek(src_rdo, os.SEEK_SET)
                    src_rdo += action.length
                    out_buf += source.read(action.length)
                    tgt_off += action.length
                case BPSActionID.TARGET_COPY:
                    # This case is unfortunately more complicated because
                    # the length to copy may be longer than the current
                    # size of the target file.
                    #
                    # If that is the case, then data that has already
                    # been copied is supposed to be copied again to fill
                    # the remaining length.
                    tgt_rdo += action.rdo

                    if tgt_rdo >= tgt_off:
                        raise ApplyFailed
                    elif tgt_rdo >= last_off:
                        start = tgt_rdo - last_off
                        tbuf = out_buf[start:start + action.length]
                    else:
                        target.write(bytes(out_buf))
                        last_off = tgt_off
                        out_buf = bytearray()
                        target.seek(tgt_rdo, os.SEEK_SET)
                        tbuf = bytearray(target.read(action.length))
                        target.seek(0, os.SEEK_END)

                    if (remaining := action.length - len(tbuf)) > 0:
                        if len(tbuf) == 1:
                            tbuf.extend(tbuf * remaining)
                        elif len(tbuf) > remaining:
                            tbuf.extend(tbuf[:remaining])
                        else:
                            tbuf.extend(tbuf * ceil(remaining / len(tbuf)))
                            tbuf = tbuf[:action.length]

                    tgt_rdo += action.length
                    tgt_off += action.length
                    out_buf.extend(tbuf)
                case _:
                    raise RuntimeError

        if out_buf:
            target.write(bytes(out_buf))

        _LOGGER.info(f'Verifying successful application of patch {self.name}')
        if self._size != file_size(target):
            raise ApplyFailed

        if self._output_checksum != file_crc32(target):
            raise ApplyFailed

        source.seek(cur, os.SEEK_SET)
        target.seek(0, os.SEEK_SET)
