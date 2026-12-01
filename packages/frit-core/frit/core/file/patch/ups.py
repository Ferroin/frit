# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Support code for UPS patches.'''

import logging

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Self, cast
lazy import os
lazy import zlib

lazy from pathlib import Path

from .base import CreatablePatch, check_limit, generation_observer, read_at
from ...struct import Field, FieldType, Structure
from ...types.info import InfoDict, ObjectInfo
lazy from .exceptions import ApplyFailed, InvalidPatch, InvalidSource
lazy from .util import diff_runs, file_crc32, read_padded, read_patch_data
lazy from ...types.format import FormatMatch
lazy from ...util import file_size, write_all

if TYPE_CHECKING:
    from collections.abc import Mapping

    from .. import FileObjectInfo
    from ...types.file import ROBinary, RWBinaryFile

_LOGGER: Final = logging.getLogger(__name__)

UPS_HEADER: Final = Structure((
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
        name='target_size',
    ),
))

UPS_RECORD: Final = Structure((
    Field(
        type=FieldType.BEATS_VARIABLE_INTEGER,
        name='offset',
    ),
    Field(
        type=FieldType.VARIABLE_STRING,
        extra=b'\0',
        name='data',
    ),
))

UPS_TRAILER_PART1: Final = Structure((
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
))

UPS_TRAILER: Final = Structure(UPS_TRAILER_PART1.fields + (
    Field(
        type=FieldType.INTEGER,
        size=4,
        little_endian=True,
        name='patch_checksum',
    ),
))

UPS_TRAILER_SIZE: Final = cast(int, UPS_TRAILER.size)

_BLOCK_SIZE: Final = 65536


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
    def info(self: Self) -> InfoDict:
        return {
            'absolute_offset': self.offset,
            'relative_offset': self.rdo,
        }


class UPSPatch(
    CreatablePatch,
    name='UPS Patch',
    id='ups',
    file_extensions=frozenset({
        '.ups',
    }),
):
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
    __slots__ = (
        '_source_checksum',
        '_output_checksum',
        '_patch_checksum',
    )

    def _parse(self: Self) -> None:
        self._records: list[UPSRecord] = []
        data = read_at(self.storage, 0, self._patch_size)
        body = data[:-UPS_TRAILER_SIZE]

        try:
            header = UPS_HEADER.unpack(body)
        except ValueError as error:
            raise InvalidPatch('Invalid UPS header') from error
        trailer = UPS_TRAILER.unpack(data[-UPS_TRAILER_SIZE:])

        self._source_checksum = cast(int, trailer['source_checksum'])
        self._output_checksum = cast(int, trailer['target_checksum'])
        self._patch_checksum = cast(int, trailer['patch_checksum'])

        self._source_size = cast(int, header['source_size'])
        self._size = cast(int, header['target_size'])
        check_limit(self._size, self._limits.max_output_size, 'UPS output')
        offset = header.size
        patch_offset = 0

        while offset < len(body):
            check_limit(len(self._records) + 1, self._limits.max_records, 'UPS record count')

            try:
                record = UPS_RECORD.unpack(body, offset)
            except ValueError:
                raise InvalidPatch

            patch_offset += cast(int, record['offset'])

            self._records.append(UPSRecord(
                offset=patch_offset,
                rdo=cast(int, record['offset']),
                data=cast(bytes, record['data']),
            ))

            patch_offset += len(cast(bytes, record['data'])) + 1
            offset += record.size

    def _attach(self: Self) -> None:
        if self._source is not None:
            if self._source_size != file_size(self._source):
                raise InvalidSource('Source file size mismatch')

            if self._source_checksum != file_crc32(self._source):
                raise InvalidSource('Source file checksum mismatch')

    def __eq__(self: Self, other: Any) -> bool:
        if not isinstance(other, self.__class__):
            return False

        return (
            self._source_checksum == other._source_checksum and
            self._output_checksum == other._output_checksum and
            self._patch_checksum == other._patch_checksum and
            self._source_size == other._source_size and
            self._size == other._size and
            self.records == other.records
        )

    def __hash__(self: Self) -> int:
        return hash((
            self._source_checksum,
            self._output_checksum,
            self._patch_checksum,
            self._source_size,
            self._size,
            self.records,
        ))

    @property
    def records(self: Self) -> tuple[UPSRecord, ...]:
        return tuple(self._records)

    @property
    def info(self: Self) -> InfoDict:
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
            'records': len(self._records),
        }

    @classmethod
    def _match_format(
        cls: type[UPSPatch],
        file: Path | FileObjectInfo,
        *,
        ignore_extensions: bool = False,
    ) -> FormatMatch:
        patch_data = read_patch_data(file)

        if len(patch_data) < 18:
            return FormatMatch.NO_MATCH

        magic = patch_data[:4]
        trailer = UPS_TRAILER.unpack(patch_data[-0xc:])
        csum = cast(int, trailer['patch_checksum'])

        head_match = magic == b'UPS1'
        csum_valid = csum == zlib.crc32(patch_data[:-4])
        ext_match = super()._match_format(
            file if isinstance(file, Path) else file.path,
            ignore_extensions=ignore_extensions,
        )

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

        if self._source_size != file_size(file):
            return False

        if self._source_checksum != file_crc32(file):
            return False

        return True

    def _apply(self: Self, source: ROBinary, target: RWBinaryFile) -> None:
        '''Write exactly the target-size output in a single pass, reading missing source bytes as zero.

           Record data beyond the target size is discarded. The output is
           verified against the target size and checksum from the patch
           as it is written.'''
        if not self.verify(source):
            raise InvalidSource('Source file size or checksum does not match patch.')

        assert self._size is not None
        size = self._size
        source_size = cast(int, self._source_size)
        position = source.tell()
        crc = 0
        idx = 0

        try:
            target.seek(0, os.SEEK_SET)
            target.truncate()

            for start in range(0, size, _BLOCK_SIZE):
                count = min(_BLOCK_SIZE, size - start)
                stop = start + count
                data = bytearray(read_padded(source, source_size, start, count))

                # Records are stored in increasing, non-overlapping offset
                # order, so only those from idx onward can reach this block.
                while idx < len(self._records) and self._records[idx].offset < stop:
                    record = self._records[idx]
                    first = max(record.offset, start)
                    last = min(record.offset + record.size, stop)

                    _LOGGER.debug(f'Applying patch {idx} from {self.name}')
                    delta = record.data[first - record.offset:last - record.offset]
                    old = data[first - start:last - start]
                    data[first - start:last - start] = (int.from_bytes(old) ^ int.from_bytes(delta)).to_bytes(len(old))

                    if record.offset + record.size > stop:
                        break

                    idx += 1

                block = bytes(data)
                write_all(target, block)
                crc = zlib.crc32(block, crc)

            _LOGGER.info(f'Verifying successful application of patch {self.name}')

            if file_size(target) != size or crc != self._output_checksum:
                raise ApplyFailed('Output file size or checksum does not match patch.')

            target.seek(0, os.SEEK_SET)
        finally:
            source.seek(position, os.SEEK_SET)

    @staticmethod
    def generate(source: ROBinary, target: ROBinary, flags: Mapping[str, bool | int] = frozendict()) -> bytes:
        '''Generate a UPS patch from the source and target files.'''
        ssz: Final = file_size(source)
        tsz: Final = file_size(target)
        scur: Final = source.tell()
        tcur: Final = target.tell()
        scrc: Final = file_crc32(source)
        tcrc: Final = file_crc32(target)

        records = []
        next_offset = 0
        observer = generation_observer()
        progress = None if observer is None else lambda position: observer(min(position, tsz))

        # Missing bytes in either input are zero so the generated patch
        # remains reversible.
        for run in diff_runs(source, ssz, target, tsz, max(ssz, tsz), progress=progress):
            delta = int.from_bytes(read_padded(source, ssz, run.start, len(run)))
            delta ^= int.from_bytes(read_padded(target, tsz, run.start, len(run)))
            records.append(UPSRecord(
                offset=run.start,
                rdo=run.start - next_offset,
                data=delta.to_bytes(len(run)),
            ))
            next_offset = run.stop + 1

            if progress is not None:
                progress(run.stop)

        ret = UPS_HEADER.pack((
            b'UPS1',
            ssz,
            tsz,
        ))

        for r in records:
            ret += UPS_RECORD.pack((
                r.rdo,
                r.data,
            ))

        tmp = ret + UPS_TRAILER_PART1.pack((scrc, tcrc))

        crc = zlib.crc32(tmp)
        ret += UPS_TRAILER.pack((scrc, tcrc, crc))

        source.seek(scur, os.SEEK_SET)
        target.seek(tcur, os.SEEK_SET)

        return bytes(ret)


#: The formats provided by this module.
FORMATS: Final = (
    UPSPatch,
)
