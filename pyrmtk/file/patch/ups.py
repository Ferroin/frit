# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Support code for UPS patches.'''

from __future__ import annotations

import logging
import os
import struct
import zlib

from dataclasses import dataclass
from pathlib import Path
from shutil import copyfileobj
from typing import Final, Self

from .base import Patch, PatchMeta
from .exceptions import InvalidPatch, InvalidSource
from .util import file_crc32, file_size, ups_decode_int
from ...types.file import ROBinaryFile, RWBinaryFile
from ...types.format import FormatMatch
from ...types.info import ObjectInfo, infoprop

_logger: Final = logging.getLogger(__name__)


@dataclass(kw_only=True, frozen=True, slots=True)
class UPSRecord(ObjectInfo):
    '''A dataclass representing a single patch block in a UPS file.

       The UPS format uses offsets relative to the previous patch block
       offset and size instead of absolute offsets. This is great if
       you’re patching a whole file in one pass, but it causes problems
       for random access, so we store both this relative offset (in the
       `rdo` property) and the absolute offset in the output file that
       it corresponds to (in the `offset` property).'''
    offset: int
    rdo: int
    data: bytes

    @property
    def size(self: Self) -> int:
        return len(self.data)

    @property
    def range(self: Self) -> range:
        return range(self.offset, self.offset + self.size + 1)

    @property
    def info(self: Self) -> dict[str, infoprop]:
        return {
            'absolute_offset': self.offset,
            'relative_offset': self.rdo,
        }


class UPSPatch(Patch):
    '''Class representing a UPS patch.

       A UPS patch starts with the exact string 'UPS1'. This is followed
       by the input file size, the output file size, one or more patch
       entries, the CRC32 checksum of the input file, the CRC32 checksum
       of the output file, and the CRC32 checksum of the patch itself.

       Each patch record consists of the file offset relative to the
       end of the previous record followed by one or more bytes of data
       terminated by a null byte. The data is XORed with the contents
       of the input file at the designated location to apply the patch.

       UPS uses a bit-packed variable length integer format for file sizes
       and file offsets. Each byte stores the next 7 bits of the value,
       with bit 8 indicating whether this is the last byte of the value
       or not.

       Due to both the bit-packed variable length integers and
       the zero-terminated patch entries, parsing of UPS patches is
       unfortunately rather complex. Efficient parsing requires either
       reading the patch in blocks and handling data that’s split
       between blocks, or reading the whole patch file into memory and
       then processing the data from memory directly.

       This implementation chooses the second approach as most patches
       it’s expected to deal with are not expected to be larger than
       a few dozen MiB in size and the code ends up much _much_ cleaner
       (and marginally faster) this way.'''
    META = PatchMeta(
        name='UPS Patch',
        file_extensions=frozenset({
            '.ups',
        }),
        id='ups',
    )

    def __init__(self: Self, patch: Path, source: ROBinaryFile | None = None) -> None:
        super().__init__(patch, source)
        self._records: list[UPSRecord] = []

        data = self._file.read(-1)
        off = 0

        self._source_checksum, self._output_checksum, self._patch_checksum = struct.unpack('<LLL', data[-12:])
        data = data[4:-12]

        self._source_size, consumed = ups_decode_int(data)
        data = data[consumed:]

        if self._source is not None:
            if self._source_size != file_size(self._source):
                raise InvalidSource('Source file size mismatch')

            if self._source_checksum != file_crc32(self._source):
                raise InvalidSource('Source file checksum mismatch')

        self._size, consumed = ups_decode_int(data)
        data = data[consumed:]

        while True:
            rdo, consumed = ups_decode_int(data)
            data = data[consumed:]
            off += rdo

            try:
                value_end = data.index(0x00)
            except ValueError:
                raise InvalidPatch

            value = data[:value_end]

            self._records.append(UPSRecord(
                offset=off,
                rdo=rdo,
                data=value,
            ))

            off += value_end + 1
            data = data[value_end + 1:]

            if not data:
                break

    @property
    def info(self: Self) -> dict[str, infoprop]:
        return super().info | {
            'input': {
                'size': self._source_size,
                'checksum': self._source_checksum,
            },
            'output': {
                'size': self.size,
                'checksum': self._output_checksum,
            },
            'patch_checksum': self._patch_checksum,
            'records': [
                x.info for x in self._records
            ],
        }

    @classmethod
    def _match_format(cls: type[UPSPatch], file: ROBinaryFile) -> FormatMatch:
        cur = file.tell()
        file.seek(0, os.SEEK_SET)
        patch_data = file.read(-1)
        magic = patch_data[0:4]
        csum = struct.unpack('<L', patch_data[-4:])[0]
        file.seek(cur, os.SEEK_SET)

        head_match = magic == b'UPS1'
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

        if self._source_size != file_size(file):
            return False

        if self._source_checksum != file_crc32(file):
            return False

        return True

    def _apply(self: Self, source: ROBinaryFile, target: RWBinaryFile) -> None:
        source.seek(0, os.SEEK_SET)
        target.seek(0, os.SEEK_SET)
        copyfileobj(source, target)
        self._apply_in_place(target)

    def _apply_in_place(self: Self, source: RWBinaryFile) -> None:
        for idx, record in enumerate(self._records):
            _logger.debug(f'Applying patch {idx} from {self.name} to {source.name}')
            source.seek(record.offset)
            data = bytearray(source.read(record.size))

            for idx in range(0, record.size):
                data[idx] ^= record.data[idx]

            source.seek(record.offset)
            source.write(bytes(data))
