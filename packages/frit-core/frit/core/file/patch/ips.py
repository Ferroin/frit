# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Support code for IPS/IPS32 patches.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'bisect',
    'dataclasses',
    'enum',
    'frit.core.file.patch.base',
    'frit.core.file.patch.exceptions',
    'frit.core.file.patch.util',
    'frit.core.struct',
    'frit.core.types.format',
    'frit.core.types.frozen',
    'frit.core.types.info',
    'frit.core.util',
    'logging',
    'os',
    'pathlib',
    'typing',
)

import logging
import os

from bisect import bisect_left
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Self, cast

from .base import CreatablePatch, GenerateFlag, check_limit, read_at
from .exceptions import InvalidPatch, InvalidSource, InvalidTarget
from .util import diff_runs, range_overlap, read_patch_data
from ...struct import Field, FieldType, Structure
from ...types.format import FormatMatch
from ...types.frozen import frozendict
from ...types.info import InfoDict, ObjectInfo
from ...util import copy_file_data, file_size, read_exact

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from .. import FileObjectInfo
    from ...types.file import ROBinary, RWBinaryFile

_LOGGER: Final = logging.getLogger(__name__)

IPS_RECORD_STRUCT: Final = Structure((
    Field(
        type=FieldType.INTEGER,
        size=3,
        little_endian=False,
        name='offset',
    ),
    Field(
        type=FieldType.PASCAL_STRING,
        size=2,
        little_endian=False,
        name='data',
    ),
))

IPS32_RECORD_STRUCT: Final = Structure((
    Field(
        type=FieldType.INTEGER,
        size=4,
        little_endian=False,
        name='offset',
    ),
    Field(
        type=FieldType.PASCAL_STRING,
        size=2,
        little_endian=False,
        name='data',
    ),
))

IPS_RLE_RECORD_STRUCT: Final = Structure((
    Field(
        type=FieldType.INTEGER,
        size=3,
        little_endian=False,
        name='offset',
    ),
    Field(
        type=FieldType.INTEGER,
        size=2,
        little_endian=False,
        name='size',
    ),
    Field(
        type=FieldType.INTEGER,
        size=2,
        little_endian=False,
        name='rle_size',
    ),
    Field(
        type=FieldType.FIXED_STRING,
        size=1,
        name='value',
    ),
))

IPS32_RLE_RECORD_STRUCT: Final = Structure((
    Field(
        type=FieldType.INTEGER,
        size=4,
        little_endian=False,
        name='offset',
    ),
    Field(
        type=FieldType.INTEGER,
        size=2,
        little_endian=False,
        name='size',
    ),
    Field(
        type=FieldType.INTEGER,
        size=2,
        little_endian=False,
        name='rle_size',
    ),
    Field(
        type=FieldType.FIXED_STRING,
        size=1,
        name='value',
    ),
))


_MAX_RECORD: Final = 65535
_EOF_OFFSETS: Final = frozendict({
    False: int.from_bytes(b'EOF'),
    True: int.from_bytes(b'EEOF'),
})


def _select_variant(ssz: int, tsz: int, ips32: bool) -> bool:
    '''Validate generation sizes and return whether IPS32 is required.

       Every record offset is below the target size, so the target size
       determines whether offsets fit in classic IPS.'''
    if ssz > (1 << 32) - 1:
        raise InvalidSource('Source is too large for IPS32')

    if tsz < ssz or tsz > ssz + _MAX_RECORD:
        raise InvalidTarget('Target size cannot be represented by IPS records')

    if tsz > 1 << 32:
        raise InvalidTarget('Target is too large for IPS32')

    return ips32 or ssz > (1 << 24) - 1 or tsz > 1 << 24


def _avoid_eof_marker(
    records: list[IPSRecord | IPSRLERecord],
    marker: int,
    target: ROBinary,
) -> list[IPSRecord | IPSRLERecord]:
    '''Move records whose offset encodes as the EOF marker one byte earlier.

       The moved record starts with the target byte preceding the marker
       offset, so overlapping a previous record writes the same value. A
       record that becomes too long is split, and the split record cannot
       start at the marker offset.'''
    ret: list[IPSRecord | IPSRLERecord] = []

    for record in records:
        if record.offset != marker:
            ret.append(record)
            continue

        target.seek(marker - 1, os.SEEK_SET)
        data = read_exact(target, 1) + record.data
        ret.append(IPSRecord(offset=marker - 1, size=min(len(data), _MAX_RECORD), data=data[:_MAX_RECORD]))

        if len(data) > _MAX_RECORD:
            ret.append(IPSRecord(offset=marker - 1 + _MAX_RECORD, size=len(data) - _MAX_RECORD, data=data[_MAX_RECORD:]))

    return ret


def _ips_runs(source: ROBinary, source_size: int, target: ROBinary, target_size: int) -> Iterator[range]:
    '''Yield the ranges of the target that IPS records must write.

       These are the ranges differing from the source, and everything past
       the end of the source, merged when adjacent.'''
    pending: range | None = None

    for run in diff_runs(source, source_size, target, target_size, source_size):
        if pending is not None:
            yield pending

        pending = run

    if target_size > source_size:
        if pending is not None and pending.stop == source_size:
            pending = range(pending.start, target_size)
        else:
            if pending is not None:
                yield pending

            pending = range(source_size, target_size)

    if pending is not None:
        yield pending


class IPSType(Enum):
    '''IPS file type enumeration'''
    __slots__ = ()
    CLASSIC = auto()
    IPS32 = auto()


@dataclass(kw_only=True, frozen=True, slots=True)
class IPSRecord(ObjectInfo):
    '''Dataclass representing an IPS file record.'''
    offset: int
    size: int
    data: bytes

    @property
    def range(self: Self) -> range:
        return range(self.offset, self.offset + self.size)

    @property
    def info(self: Self) -> InfoDict:
        return {
            'type': 'Data',
            'offset': self.offset,
            'size': self.size,
        }


@dataclass(kw_only=True, frozen=True, slots=True)
class IPSRLERecord:
    '''Dataclass representing a run-length encoded IPS file record.'''
    offset: int
    size: int = 0
    rle_size: int
    value: bytes

    @property
    def range(self: Self) -> range:
        return range(self.offset, self.offset + self.rle_size)

    @property
    def data(self: Self) -> bytes:
        return self.value * self.rle_size

    @property
    def info(self: Self) -> InfoDict:
        return {
            'type': 'RLE Data',
            'offset': self.offset,
            'size': self.rle_size,
        }


class IPSPatch(
    CreatablePatch,
    name='IPS/IPS32 Patch',
    id='ips',
    file_extensions=frozenset({
        '.ips',
    }),
    generate_flags=frozendict({
        'ips32': GenerateFlag(type=bool, default=False, doc='Write IPS32 even when classic IPS can address the files.'),
    }),
):
    '''Class representing an IPS or IPS32 patch.

       IPS patches start with the exact string 'PATCH', which is then
       followed by one or more patch entries consisting of:

       - A 24-bit big endian integer indicating the offset in the source file to modify.
       - A 16-bit big endian integer indicating the size of the data to replace.
       - The data to replace the contents of the input file at the indicated offset with.

       If the size is 0, the data in the record is an RLE encoded value consisting of:

       - A 16-bit big endian integer indicating the run length.
       - A single byte representing the value of the run.

       The IPS32 format is structured in the same way, except:

       - It uses the exact string 'IPS32' instead of 'PATCH' as its file marker.
       - It uses 32-bit big endian integers to indicate offsets instead of 24-bit big endian integers.

       This class supports both formats and auto-detects which to use
       based on the five character magic number at the start of the
       file.'''
    __slots__ = (
        '_records',
        '_starts',
        '_order',
    )

    def _parse(self: Self) -> None:
        self._records: list[IPSRecord | IPSRLERecord] = []
        data = read_at(self.storage, 0, self._patch_size)

        match data[:0x5]:
            case b'PATCH':
                self._off_sz = 3
                rec_struct = IPS_RECORD_STRUCT
                rle_struct = IPS_RLE_RECORD_STRUCT
                eof_marker = b'EOF'
                self._variant = IPSType.CLASSIC
            case b'IPS32':
                self._off_sz = 4
                rec_struct = IPS32_RECORD_STRUCT
                rle_struct = IPS32_RLE_RECORD_STRUCT
                eof_marker = b'EEOF'
                self._variant = IPSType.IPS32
            case _:
                raise InvalidPatch

        offset = 5

        while True:
            if len(data) - offset < len(eof_marker):
                raise InvalidPatch

            if data[offset:offset + len(eof_marker)] == eof_marker:
                break

            check_limit(len(self._records) + 1, self._limits.max_records, 'IPS record count')

            try:
                d = rec_struct.unpack(data, offset)
            except (ValueError, TypeError):
                raise InvalidPatch

            if not d['data']:
                try:
                    d = rle_struct.unpack(data, offset)
                except (ValueError, TypeError):
                    raise InvalidPatch

                self._records.append(IPSRLERecord(
                    offset=cast(int, d['offset']),
                    rle_size=cast(int, d['rle_size']),
                    value=cast(bytes, d['value']),
                ))
            else:
                self._records.append(IPSRecord(
                    offset=cast(int, d['offset']),
                    size=len(cast(bytes, d['data'])),
                    data=cast(bytes, d['data']),
                ))

            offset += d.size

        # Record indices sorted by offset, so reads only consider records near the region read.
        self._order = sorted(range(len(self._records)), key=lambda index: self._records[index].offset)
        self._starts = [self._records[index].offset for index in self._order]

        # Records may write past the end of the source, extending the patched file.
        extent = max((record.range.stop for record in self._records), default=0)
        check_limit(extent, self._limits.max_output_size, 'IPS output')

        if self._source_size is not None:
            self._size = max(self._source_size, extent)

    def _attach(self: Self) -> None:
        if self._source is not None:
            if file_size(self._source) >= (1 << (8 * self._off_sz)):
                raise InvalidSource('Source file too large')

    def __eq__(self: Self, other: Any) -> bool:
        if not isinstance(other, self.__class__):
            return False

        return (
            self.variant == other.variant and
            self.records == other.records
        )

    def __hash__(self: Self) -> int:
        return hash((self.variant, self.records))

    @property
    def records(self: Self) -> tuple[IPSRecord | IPSRLERecord, ...]:
        return tuple(self._records)

    @property
    def variant(self: Self) -> IPSType:
        return self._variant

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'format': 'IPS Patch' if self._off_sz == 3 else 'IPS32 Patch',
            'records': len(self._records),
        }

    @classmethod
    def _match_format(
        cls: type[IPSPatch],
        file: Path | FileObjectInfo,
        *,
        ignore_extensions: bool = False,
    ) -> FormatMatch:
        patch_data = read_patch_data(file)
        magic = patch_data[:5]
        eof = patch_data[-3:]

        head_match = magic in {b'PATCH', b'IPS32'} and eof == b'EOF'
        ext_match = super()._match_format(
            file if isinstance(file, Path) else file.path,
            ignore_extensions=ignore_extensions,
        )

        match (head_match, ext_match > FormatMatch.NO_MATCH):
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

        return file_size(file) < (1 << (8 * self._off_sz))

    def _apply(self: Self, source: ROBinary, target: RWBinaryFile) -> None:
        copy_file_data(source, target)
        self._apply_in_place(target)

    def _apply_in_place(self: Self, source: RWBinaryFile) -> None:
        for idx, record in enumerate(self._records):
            _LOGGER.debug(f'Applying patch {idx} from {self.name} to {source.name}')
            source.seek(record.offset)
            source.write(record.data)

    def _read(self: Self, size: int, /) -> bytes:
        assert self._source is not None
        assert self._size is not None

        region = range(self._offset, self._offset + size)

        self._source.seek(self._offset)
        # Bytes past the end of the source read as zero until a record writes them.
        ret = bytearray(self._source.read(size).ljust(size, b'\0'))

        # No record covers more than _MAX_RECORD bytes, so only records starting
        # that far before the region can overlap it. They are applied in patch
        # order, since later records overwrite earlier ones.
        first = bisect_left(self._starts, region.start - _MAX_RECORD)
        last = bisect_left(self._starts, region.stop)

        for idx in sorted(self._order[first:last]):
            record = self._records[idx]
            r = range_overlap(region, record.range)

            if r is None:
                continue

            _LOGGER.debug(f'Applying patch {idx} from {self.name}')

            a1 = r.start - self._offset
            a2 = r.start - record.range[0]

            ret[a1:a1 + len(r)] = record.data[a2:a2 + len(r)]

        self._offset += size

        return bytes(ret)

    @staticmethod
    def generate(source: ROBinary, target: ROBinary, flags: Mapping[str, bool | int] = frozendict()) -> bytes:
        '''Generate an IPS patch from the source and target files.

           IPS versus IPS32 generation is automatic based on the file
           size, but IPS32 can be forced by setting 'ips32' in the flags
           to True.

           RLE records are handled specially to optimize for patch size.
           Shrinking targets raise InvalidTarget because truncation extensions
           are not supported.

           Records whose offset would encode as the EOF marker are started
           one byte earlier so that readers do not end the patch there.'''
        min_rle_split: Final = 8
        min_rle: Final = 4
        max_record: Final = _MAX_RECORD
        ssz: Final = file_size(source)
        tsz: Final = file_size(target)
        scur: Final = source.tell()
        tcur: Final = target.tell()
        ips32 = _select_variant(ssz, tsz, bool(flags.get('ips32', False)))

        regions: list[IPSRecord | IPSRLERecord] = []
        changed_data = bytearray()
        first_changed = 0

        def flush() -> None:
            nonlocal changed_data

            if len(changed_data) >= min_rle and changed_data.count(changed_data[0]) == len(changed_data):
                regions.append(IPSRLERecord(
                    offset=first_changed,
                    rle_size=len(changed_data),
                    value=bytes((changed_data[0],)),
                ))
            else:
                regions.append(IPSRecord(
                    offset=first_changed,
                    size=len(changed_data),
                    data=bytes(changed_data),
                ))

            changed_data = bytearray()

        # Only changed bytes need the per-byte record logic. Everything
        # past the end of the source counts as changed.
        for run in _ips_runs(source, ssz, target, tsz):
            for idx, value in enumerate(read_at(target, run.start, len(run)), run.start):
                if not changed_data:
                    first_changed = idx

                changed_data.append(value)

                if len(changed_data) >= min_rle_split + 1 and \
                   changed_data[-min_rle_split:-2].count(value) == min_rle_split - 2 and \
                   changed_data[-(min_rle_split + 1)] != value:
                    regions.append(IPSRecord(
                        offset=first_changed,
                        data=bytes(changed_data[:-min_rle_split]),
                        size=len(changed_data) - min_rle_split,
                    ))

                    first_changed = first_changed + len(changed_data) - min_rle_split
                    changed_data = changed_data[-min_rle_split:]

                if len(changed_data) == max_record:
                    flush()

            if changed_data:
                flush()

        regions = _avoid_eof_marker(regions, _EOF_OFFSETS[ips32], target)
        ret = bytearray(b'IPS32') if ips32 else bytearray(b'PATCH')
        rec_struct = IPS32_RECORD_STRUCT if ips32 else IPS_RECORD_STRUCT
        rle_struct = IPS32_RLE_RECORD_STRUCT if ips32 else IPS_RLE_RECORD_STRUCT

        for f in regions:
            match f:
                case IPSRecord():
                    ret += rec_struct.pack((
                        f.offset,
                        f.data,
                    ))
                case IPSRLERecord():
                    ret += rle_struct.pack((
                        f.offset,
                        0,
                        f.rle_size,
                        f.value,
                    ))
                case _:
                    raise RuntimeError

        ret += bytearray(b'EEOF') if ips32 else bytearray(b'EOF')

        source.seek(scur, os.SEEK_SET)
        target.seek(tcur, os.SEEK_SET)

        return bytes(ret)
