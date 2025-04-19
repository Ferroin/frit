# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Support code for BPS patches.'''

from __future__ import annotations

import logging
import os
import struct
import zlib

from dataclasses import dataclass
from enum import IntEnum, unique
from pathlib import Path
from typing import Final, Self

from .base import Patch, PatchMeta
from .exceptions import ApplyFailed, InvalidSource
from .util import file_crc32, file_size, ups_decode_int
from ...types.file import ROBinaryFile, RWBinaryFile
from ...types.format import FormatMatch
from ...types.info import ObjectInfo, infoprop

_logger: Final = logging.getLogger(__name__)


@unique
class BPSActionID(IntEnum):
    '''Enumerable of BPS action IDs.'''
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
    def info(self: Self) -> dict[str, infoprop]:
        ret: dict[str, infoprop] = {
            'action': self.id.name,
            'length': self.length,
        }

        if self.id in {BPSActionID.SOURCE_COPY, BPSActionID.TARGET_COPY}:
            ret['relative_offset'] = self.rdo

        return ret


class BPSPatch(Patch):
    '''Class representing a BPS patch.

       A BPS patch starts with the exact string 'BPS1'. This is folloed by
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
       implications for parsing that it does for UPS, and PyRMTK's BPS
       implementation takes the simpler and marginally faster but less
       memory-efficient approach to parsing that is done for PyRMTK's
       UPS implementation.'''
    META = PatchMeta(
        name='BPS Patch',
        file_extensions=frozenset({
            '.bps',
        }),
        id='bps',
    )

    def __init__(self: Self, patch: Path, source: ROBinaryFile | None = None) -> None:
        super().__init__(patch, source)
        self._actions: list[BPSAction] = []

        data = self._file.read(-1)

        self._source_checksum, self._output_checksum, self._patch_checksum = struct.unpack('<LLL', data[-12:])
        data = data[4:-12]

        self._input_size, consumed = ups_decode_int(data)
        data = data[consumed:]

        if self._source is not None:
            if self._input_size != file_size(self._source):
                raise InvalidSource('Source file size mismatch')

            if self._source_checksum != file_crc32(self._source):
                raise InvalidSource('Source file checksum mismatch')

        self._size, consumed = ups_decode_int(data)
        data = data[consumed:]

        metadata_size, consumed = ups_decode_int(data)
        data = data[consumed:]

        if metadata_size > 0:
            self._metadata = data[:metadata_size]
            data = data[metadata_size:]
        else:
            self._metadata = b''

        while data:
            value, consumed = ups_decode_int(data)
            data = data[consumed:]

            action_id = BPSActionID(value & 0x03)
            action_length = (value >> 2) + 1

            match action_id:
                case BPSActionID.SOURCE_READ:
                    self._actions.append(BPSAction(
                        id=action_id,
                        length=action_length,
                    ))
                case BPSActionID.TARGET_READ:
                    action_data = data[:action_length]
                    data = data[action_length:]
                    self._actions.append(BPSAction(
                        id=action_id,
                        length=action_length,
                        data=action_data,
                    ))
                case BPSActionID.SOURCE_COPY | BPSActionID.TARGET_COPY:
                    rdo, consumed = ups_decode_int(data)
                    data = data[consumed:]
                    rdo = (-1 if rdo & 0x1 else 1) * (rdo >> 1)
                    self._actions.append(BPSAction(
                        id=action_id,
                        length=action_length,
                        rdo=rdo,
                    ))
                case _:
                    raise RuntimeError

    @property
    def info(self: Self) -> dict[str, infoprop]:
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
    def metadata(self: Self) -> bytes:
        '''Embedded metadata from the patch.'''
        return self._metadata

    @classmethod
    def _match_format(cls: type[BPSPatch], file: ROBinaryFile) -> FormatMatch:
        cur = file.tell()
        file.seek(0, os.SEEK_SET)
        patch_data = file.read(-1)
        magic = patch_data[0:4]
        csum = struct.unpack('<L', patch_data[-4:])[0]
        file.seek(cur, os.SEEK_SET)

        head_match = magic == b'BPS1'
        csum_valid = csum == zlib.crc32(patch_data[:-4])
        ext_match = super()._match_format(file)

        match (head_match and csum_valid, ext_match > FormatMatch.NO_MATCH):
            case (True, True):
                return FormatMatch.FULL_MATCH
            case (True, False):
                return FormatMatch.STRUCTURE_MATCH
            case (False, _):
                return FormatMatch.BAD_STRUCTURE
            case _:
                return FormatMatch.NO_MATCH

    def verify(self: Self, file: ROBinaryFile | None = None) -> bool:
        if file is None:
            if self._source is None:
                return False

            file = self._source

        if self._input_size != file_size(file):
            return False

        if self._source_checksum != file_crc32(file):
            return False

        return True

    def _apply(self: Self, source: ROBinaryFile, target: RWBinaryFile) -> None:
        if not self.verify(source):
            raise InvalidSource

        cur = source.tell()
        source.seek(0, os.SEEK_SET)
        target.seek(0, os.SEEK_SET)
        target.truncate()
        src_rdo = 0
        tgt_rdo = 0
        off = 0
        wbuf = bytearray()

        for action in self._actions:
            match action.id:
                case BPSActionID.SOURCE_READ:
                    source.seek(off, os.SEEK_SET)
                    wbuf += source.read(action.length)
                case BPSActionID.TARGET_READ:
                    wbuf += action.data
                case BPSActionID.SOURCE_COPY:
                    src_rdo += action.rdo
                    source.seek(src_rdo, os.SEEK_SET)
                    src_rdo += action.length
                    wbuf += source.read(action.length)
                case BPSActionID.TARGET_COPY:
                    # This case is unfortunately more complicated because
                    # the length to copy may be longer than the current
                    # size of the target file.
                    #
                    # If that is the case, then data that has already
                    # been copied is supposed to be copied again to fill
                    # the remaining length.
                    #
                    # This implementation chooses to optimize for code
                    # simplicity over performance.
                    target.write(bytes(wbuf))
                    wbuf.clear()
                    tgt_rdo += action.rdo

                    if tgt_rdo + action.length < target.tell():
                        target.seek(tgt_rdo, os.SEEK_SET)
                        buf = target.read(action.length)
                        target.seek(0, os.SEEK_END)
                        target.write(buf)
                    else:
                        for idx in range(tgt_rdo, tgt_rdo + action.length):
                            target.seek(idx, os.SEEK_SET)
                            buf = target.read(1)
                            target.seek(0, os.SEEK_END)
                            target.write(buf)

                    tgt_rdo += action.length
                case _:
                    raise RuntimeError

            off += action.length

            if len(wbuf) >= 1024 * 1024:
                target.write(bytes(wbuf))
                wbuf.clear()

        target.write(bytes(wbuf))

        if self._size != file_size(target):
            raise ApplyFailed

        if self._output_checksum != file_crc32(target):
            raise ApplyFailed

        source.seek(cur, os.SEEK_SET)
        target.seek(0, os.SEEK_SET)
