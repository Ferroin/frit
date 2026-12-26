# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Support code for PPF (PlayStation Patch File) 1.0, 2.0, and 3.0 patches.'''

import logging

from dataclasses import dataclass
from enum import IntEnum
from typing import TYPE_CHECKING, ClassVar, Final, Self
lazy import os

lazy from pathlib import Path

from .base import CreatablePatch, GenerateFlag, Patch, PatchFormat, Payload, Reader, _PatchMeta, check_limit, read_at
from ...types.format import CompoundFormat
from ...types.info import InfoDict, ObjectInfo
lazy from .base import generation_observer
lazy from .exceptions import InvalidPatch, InvalidSource, InvalidTarget
lazy from .util import RecordOverlay, diff_runs, read_padded
lazy from ...types.format import FormatMatch
lazy from ...util import file_size, open_shared, stream_lock, write_all

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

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


_VERSIONS: Final = frozendict({
    b'PPF10\x00': PPFVersion.PPF1,
    b'PPF20\x01': PPFVersion.PPF2,
    b'PPF30\x02': PPFVersion.PPF3,
})
_EXTENSIONS: Final = frozenset({'.ppf'})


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
    file_extensions=_EXTENSIONS,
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
        '_overlay',
        '_records',
        '_version',
    )

    _format_version: ClassVar[PPFVersion | None] = None

    def _parse(self: Self) -> None:
        reader = Reader(self.storage, 0, self._patch_size)
        version = _VERSIONS.get(reader.read(6))

        if version is None or (self._format_version is not None and version != self._format_version):
            raise InvalidPatch('Invalid PPF magic or encoding method')

        self._version = version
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
        self._overlay = RecordOverlay(self._records, _MAX_RECORD, str(self.name))

        extent = self._overlay.extent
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
        ret: InfoDict = super().info | {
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
            with open_shared(file) as stream:
                magic = stream.read(6)
        else:
            with stream_lock(file.file):
                position = file.file.tell()
                try:
                    file.file.seek(0)
                    magic = file.file.read(6)
                finally:
                    file.file.seek(position)

        ext_match = super()._match_format(file, ignore_extensions=ignore_extensions)
        version = _VERSIONS.get(magic)

        if version is None or (cls._format_version is not None and version != cls._format_version):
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

        target.seek(0, os.SEEK_SET)
        target.truncate()
        self._overlay.write(source, target, max(file_size(source), self._overlay.extent))

    def _apply_in_place(self: Self, source: RWBinaryFile) -> None:
        if not self.verify(source):
            raise InvalidSource('Source file size or block check does not match PPF patch')

        self._write_records(source)

    def _read(self: Self, size: int, /) -> bytes:
        assert self._source is not None

        ret = self._overlay.block(self._source, self._offset, size)
        self._offset += size

        return ret


class PPF1Patch(PPFPatch, name='PPF 1.0 Patch', id='ppf-1', file_extensions=_EXTENSIONS):
    __slots__ = ()
    _format_version = PPFVersion.PPF1


class PPF2Patch(PPFPatch, name='PPF 2.0 Patch', id='ppf-2', file_extensions=_EXTENSIONS):
    __slots__ = ()
    _format_version = PPFVersion.PPF2


def _ppf_runs(
    source: ROBinary,
    source_size: int,
    target: ROBinary,
    target_size: int,
    progress: Callable[[int], None] | None = None,
) -> Iterator[range]:
    '''Yield the ranges of the target that PPF 3.0 records must write.

       These are the ranges differing from the source, and everything past
       the end of the source, merged when adjacent.'''
    pending: range | None = None

    for run in diff_runs(source, source_size, target, target_size, min(source_size, target_size), progress=progress):
        if run.stop == source_size:
            pending = run
        else:
            yield run

    if target_size > source_size:
        pending = range(source_size if pending is None else pending.start, target_size)

    if pending is not None:
        yield pending


class PPF3Patch(
    PPFPatch,
    CreatablePatch,
    name='PPF 3.0 Patch',
    id='ppf-3',
    file_extensions=_EXTENSIONS,
    generate_flags=frozendict({
        'block-check': GenerateFlag(type=bool, default=False, doc='Include a 1024-byte source block check in the patch header.'),
        'gi': GenerateFlag(type=bool, default=False, doc='Use the GI disc image type (block check at 0x80a0) instead of BIN (0x9320).'),
        'undo': GenerateFlag(type=bool, default=False, doc='Include original source bytes as undo data in each record.'),
    }),
):
    __slots__ = ()
    _format_version = PPFVersion.PPF3

    @staticmethod
    def generate(source: ROBinary, target: ROBinary, flags: Mapping[str, bool | int] = frozendict()) -> bytes:
        '''Generate a PPF 3.0 patch from the source and target files.

           PPF 3.0 cannot shrink the source file; a target smaller than the
           source raises InvalidTarget. Set 'block-check' to True to include
           the 1024-byte source block check, 'gi' to True to select the GI
           image type (block check at 0x80a0 instead of BIN at 0x9320), and
           'undo' to True to include undo data in each record.'''
        options = PPF3Patch.check_flags(flags)
        block_check = bool(options['block-check'])
        gi = bool(options['gi'])
        undo = bool(options['undo'])

        scur: Final = source.tell()
        tcur: Final = target.tell()

        try:
            ssz: Final = file_size(source)
            tsz: Final = file_size(target)

            if tsz < ssz:
                raise InvalidTarget('Target size cannot be represented by PPF 3.0 patches')

            image_type = PPFImageType.GI if gi else PPFImageType.BIN
            block_check_data = b''

            if block_check:
                check_offset = _GI_BLOCK_CHECK_OFFSET if gi else _BIN_BLOCK_CHECK_OFFSET

                if ssz < check_offset + _BLOCK_CHECK_SIZE:
                    raise InvalidSource('Source file is too small for PPF 3.0 block check')

                block_check_data = read_at(source, check_offset, _BLOCK_CHECK_SIZE)

            ret = bytearray(b'PPF30\x02')
            ret += b' ' * _DESCRIPTION_SIZE
            ret += bytes((image_type, 1 if block_check else 0, 1 if undo else 0, 0))
            ret += block_check_data

            observer = generation_observer()

            for run in _ppf_runs(source, ssz, target, tsz, observer):
                for offset in range(run.start, run.stop, _MAX_RECORD):
                    chunk_len = min(_MAX_RECORD, run.stop - offset)
                    ret += offset.to_bytes(8, 'little')
                    ret += bytes((chunk_len,))
                    ret += read_at(target, offset, chunk_len)

                    if undo:
                        ret += read_padded(source, ssz, offset, chunk_len)

                if observer is not None:
                    observer(run.stop)

            return bytes(ret)
        finally:
            source.seek(scur, os.SEEK_SET)
            target.seek(tcur, os.SEEK_SET)


PPF: Final = CompoundFormat[PatchFormat, _PatchMeta](
    meta=_PatchMeta,
    name='PPF Patch',
    id='ppf',
    formats=(PPF1Patch, PPF2Patch, PPF3Patch),
    read=True,
)

#: The formats provided by this module.
FORMATS: Final = (PPF1Patch, PPF2Patch, PPF3Patch, PPF)
