# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Support code for PPF (PlayStation Patch File) 1.0, 2.0, and 3.0 patches.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'bisect',
    'dataclasses',
    'enum',
    'frit.core.file.patch.base',
    'frit.core.file.patch.exceptions',
    'frit.core.file.patch.util',
    'frit.core.types.format',
    'frit.core.types.info',
    'frit.core.util',
    'logging',
    'pathlib',
    'typing',
)

import logging

from bisect import bisect_left
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path
from typing import TYPE_CHECKING, Final, Self

from .base import Patch, Payload, Reader, check_limit, read_at
from .exceptions import InvalidPatch, InvalidSource
from .util import range_overlap
from ...types.format import FormatMatch
from ...types.info import InfoDict, ObjectInfo
from ...util import copy_file_data, file_size, write_all

if TYPE_CHECKING:
    from .. import FileObjectInfo
    from ...types.file import ROBinary, RWBinaryFile

_LOGGER: Final = logging.getLogger(__name__)

_BLOCK_CHECK_SIZE: Final = 0x400
_BIN_BLOCK_CHECK_OFFSET: Final = 0x9320
_GI_BLOCK_CHECK_OFFSET: Final = 0x80a0
_DESCRIPTION_SIZE: Final = 0x32
_MAX_RECORD: Final = 0xff
_DIZ_BEGIN: Final = b'@BEGIN_FILE_ID.DIZ'
_DIZ_END: Final = b'@END_FILE_ID.DIZ'
_DIZ_OVERHEAD: Final = len(_DIZ_BEGIN) + len(_DIZ_END) + 4


class PPFVersion(IntEnum):
    '''PPF format version enumeration.'''
    __slots__ = ()
    PPF1 = 1
    PPF2 = 2
    PPF3 = 3


class PPFImageType(IntEnum):
    '''PPF 3.0 disc image type enumeration.'''
    __slots__ = ()
    BIN = 0
    GI = 1


@dataclass(kw_only=True, frozen=True, slots=True)
class PPFRecord(ObjectInfo):
    '''Dataclass representing a PPF patch record.'''
    offset: int
    payload: Payload

    @property
    def size(self: Self) -> int:
        return self.payload.size

    @property
    def range(self: Self) -> range:
        return range(self.offset, self.offset + self.payload.size)

    @property
    def data(self: Self) -> bytes:
        return bytes(self.payload)

    @property
    def info(self: Self) -> InfoDict:
        return {
            'type': 'Data',
            'offset': self.offset,
            'size': self.payload.size,
        }


class PPFPatch(
    Patch,
    name='PPF Patch',
    id='ppf',
    file_extensions=frozenset({
        '.ppf',
    }),
):
    '''Class representing a PPF 1.0, 2.0, or 3.0 patch.

       PPF patches start with a 5-byte magic string ('PPF10', 'PPF20',
       or 'PPF30'), an encoding method byte (0x00, 0x01, or 0x02), and
       a 50-byte description, followed by version-specific header fields
       and patch records. PPF 2.0 and 3.0 may also include a FILE_ID.DIZ
       trailer at the end of the file.'''
    __slots__ = (
        '_block_check',
        '_description',
        '_expected_size',
        '_file_id_diz',
        '_has_undo',
        '_image_type',
        '_order',
        '_records',
        '_starts',
        '_version',
    )

    def _parse(self: Self) -> None:
        reader = Reader(self.storage, 0, self._patch_size)
        magic = reader.read(6)

        match magic:
            case b'PPF10\x00':
                self._version = PPFVersion.PPF1
            case b'PPF20\x01':
                self._version = PPFVersion.PPF2
            case b'PPF30\x02':
                self._version = PPFVersion.PPF3
            case _:
                raise InvalidPatch('Invalid PPF magic or encoding method')

        self._description = reader.read(_DESCRIPTION_SIZE).split(b'\x00', 1)[0].rstrip(b' ').decode('latin-1')
        self._expected_size: int | None = None
        self._image_type: PPFImageType | None = None
        self._block_check: bytes | None = None
        self._has_undo = False
        self._file_id_diz: str | None = None

        if self._version == PPFVersion.PPF2:
            self._expected_size = int.from_bytes(reader.read(4), 'little')
            self._block_check = reader.read(_BLOCK_CHECK_SIZE)
        elif self._version == PPFVersion.PPF3:
            image_type = reader.read(1)[0]

            if image_type not in (0, 1):
                raise InvalidPatch('Unknown PPF 3.0 image type')

            self._image_type = PPFImageType(image_type)
            block_check_flag = reader.read(1)[0]

            if block_check_flag not in (0, 1):
                raise InvalidPatch('Invalid PPF 3.0 block check flag')

            undo_flag = reader.read(1)[0]

            if undo_flag not in (0, 1):
                raise InvalidPatch('Invalid PPF 3.0 undo flag')

            self._has_undo = bool(undo_flag)
            reader.skip(1)

            if block_check_flag:
                self._block_check = reader.read(_BLOCK_CHECK_SIZE)

        records_end = self._parse_file_id_diz(reader.offset)
        record_reader = Reader(self.storage, reader.offset, records_end - reader.offset)
        offset_size = 8 if self._version == PPFVersion.PPF3 else 4
        records: list[PPFRecord] = []
        decoded = 0

        while record_reader.offset < record_reader.end:
            check_limit(len(records) + 1, self._limits.max_records, 'PPF record count')
            offset = int.from_bytes(record_reader.read(offset_size), 'little')
            length = record_reader.read(1)[0]
            decoded += length
            check_limit(decoded, self._limits.max_decoded_size, 'PPF payload')
            payload = record_reader.payload(length)

            if self._has_undo:
                record_reader.skip(length)

            records.append(PPFRecord(offset=offset, payload=payload))

        self._records = tuple(records)
        self._order = tuple(sorted(range(len(self._records)), key=lambda index: self._records[index].offset))
        self._starts = tuple(self._records[index].offset for index in self._order)

        extent = max((record.range.stop for record in self._records if record.size > 0), default=0)
        check_limit(extent, self._limits.max_output_size, 'PPF output')

        base_size = self._source_size if self._source_size is not None else self._expected_size

        if base_size is not None:
            output_size = max(base_size, extent)
            check_limit(output_size, self._limits.max_output_size, 'PPF output')
            self._size = output_size

    def _parse_file_id_diz(self: Self, records_start: int) -> int:
        '''Parse an optional FILE_ID.DIZ trailer and return the end offset of patch records.'''
        if self._version == PPFVersion.PPF1 or self._patch_size - records_start < _DIZ_OVERHEAD:
            return self._patch_size

        tail = read_at(self.storage, self._patch_size - 20, 20)

        if tail[:len(_DIZ_END)] != _DIZ_END:
            return self._patch_size

        diz_len = int.from_bytes(tail[len(_DIZ_END):], 'little')
        diz_start = self._patch_size - 20 - diz_len
        begin_pos = diz_start - len(_DIZ_BEGIN)

        if begin_pos < records_start or read_at(self.storage, begin_pos, len(_DIZ_BEGIN)) != _DIZ_BEGIN:
            return self._patch_size

        check_limit(diz_len, self._limits.max_metadata_size, 'PPF FILE_ID.DIZ')
        self._file_id_diz = read_at(self.storage, diz_start, diz_len).decode('latin-1')
        return begin_pos

    def _attach(self: Self) -> None:
        if self._source is not None and not self.verify(self._source):
            raise InvalidSource('Source file size or block check does not match PPF patch')

    def __eq__(self: Self, other: object) -> bool:
        if not isinstance(other, self.__class__):
            return False

        return (
            self._version == other._version and
            self._description == other._description and
            self._expected_size == other._expected_size and
            self._image_type == other._image_type and
            self._block_check == other._block_check and
            self._has_undo == other._has_undo and
            self._file_id_diz == other._file_id_diz and
            self._records == other._records
        )

    def __hash__(self: Self) -> int:
        return hash((
            self._version,
            self._description,
            self._expected_size,
            self._image_type,
            self._block_check,
            self._has_undo,
            self._file_id_diz,
            self._records,
        ))

    @property
    def version(self: Self) -> PPFVersion:
        return self._version

    @property
    def description(self: Self) -> str:
        return self._description

    @property
    def expected_size(self: Self) -> int | None:
        return self._expected_size

    @property
    def image_type(self: Self) -> PPFImageType | None:
        return self._image_type

    @property
    def has_block_check(self: Self) -> bool:
        return self._block_check is not None

    @property
    def has_undo(self: Self) -> bool:
        return self._has_undo

    @property
    def file_id_diz(self: Self) -> str | None:
        return self._file_id_diz

    @property
    def records(self: Self) -> tuple[PPFRecord, ...]:
        return self._records

    @property
    def info(self: Self) -> InfoDict:
        ret = super().info | {
            'format': f'PPF {self._version.value}.0 Patch',
            'version': int(self._version),
            'description': self._description,
            'records': len(self._records),
            'has_block_check': self._block_check is not None,
            'has_undo': self._has_undo,
        }

        if self._expected_size is not None:
            ret['expected_source_size'] = self._expected_size

        if self._image_type is not None:
            ret['image_type'] = 'BIN' if self._image_type == PPFImageType.BIN else 'GI'

        if self._file_id_diz is not None:
            ret['file_id_diz'] = self._file_id_diz

        return ret

    @classmethod
    def _match_format(
        cls: type[PPFPatch],
        file: Path | FileObjectInfo,
        *,
        ignore_extensions: bool = False,
    ) -> FormatMatch:
        if isinstance(file, Path):
            with file.open('rb') as stream:
                magic = stream.read(6)
        else:
            position = file.file.tell()

            try:
                magic = read_at(file.file, 0, min(6, file_size(file.file)))
            finally:
                file.file.seek(position)

        ext_match = super()._match_format(
            file if isinstance(file, Path) else file.path,
            ignore_extensions=ignore_extensions,
        )

        if magic not in {b'PPF10\x00', b'PPF20\x01', b'PPF30\x02'}:
            return FormatMatch.BAD_STRUCTURE if ext_match > FormatMatch.NO_MATCH else FormatMatch.NO_MATCH

        return FormatMatch.FULL_MATCH if ext_match > FormatMatch.NO_MATCH else FormatMatch.STRUCTURE_MATCH

    def verify(self: Self, file: ROBinary | None = None) -> bool:
        self._check_closed()

        if file is None:
            if self._source is None:
                return False

            file = self._source

        position = file.tell()

        try:
            src_size = file_size(file)

            if self._expected_size is not None and src_size != self._expected_size:
                return False

            if self._block_check is not None:
                check_offset = _GI_BLOCK_CHECK_OFFSET if self._image_type == PPFImageType.GI else _BIN_BLOCK_CHECK_OFFSET

                if src_size < check_offset + _BLOCK_CHECK_SIZE:
                    return False

                if read_at(file, check_offset, _BLOCK_CHECK_SIZE) != self._block_check:
                    return False

            return True
        finally:
            file.seek(position)

    def _write_records(self: Self, target: RWBinaryFile) -> None:
        for idx, record in enumerate(self._records):
            if record.size == 0:
                continue

            _LOGGER.debug(f'Applying patch {idx} from {self.name}')
            target.seek(record.offset)
            write_all(target, record.data)

    def _apply(self: Self, source: ROBinary, target: RWBinaryFile) -> None:
        if not self.verify(source):
            raise InvalidSource('Source file size or block check does not match PPF patch')

        copy_file_data(source, target)
        self._write_records(target)

    def _apply_in_place(self: Self, source: RWBinaryFile) -> None:
        if not self.verify(source):
            raise InvalidSource('Source file size or block check does not match PPF patch')

        self._write_records(source)

    def _read(self: Self, size: int, /) -> bytes:
        assert self._source is not None

        region = range(self._offset, self._offset + size)

        self._source.seek(self._offset)
        ret = bytearray(self._source.read(size).ljust(size, b'\x00'))

        first = bisect_left(self._starts, region.start - _MAX_RECORD)
        last = bisect_left(self._starts, region.stop)

        for idx in sorted(self._order[first:last]):
            record = self._records[idx]
            overlap = range_overlap(region, record.range)

            if overlap is None:
                continue

            _LOGGER.debug(f'Applying patch {idx} from {self.name}')

            a1 = overlap.start - self._offset
            a2 = overlap.start - record.offset

            ret[a1:a1 + len(overlap)] = record.data[a2:a2 + len(overlap)]

        self._offset += size

        return bytes(ret)
