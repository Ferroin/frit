# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Support code for IPS/IPS32 patches.'''

import logging

from dataclasses import dataclass
from enum import Enum, auto
from typing import TYPE_CHECKING, Any, Final, Self, cast
lazy import os

lazy from pathlib import Path

from .base import CreatablePatch, GenerateFlag, check_limit, generation_observer, read_at
from ...struct import Field, FieldType, Structure
from ...types.info import InfoDict, ObjectInfo
lazy from .exceptions import InvalidPatch, InvalidSource, InvalidTarget
lazy from .util import RecordOverlay, combine_match, diff_runs, patch_stream
lazy from ...types.format import FormatMatch
lazy from ...util import file_size, read_exact

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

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


def _select_variant(ssz: int, tsz: int, ips32: bool, *, truncate: bool = False) -> bool:
    '''Validate generation sizes and return whether IPS32 is required.

       Every record offset is below the target size, so the target size
       determines whether offsets fit in classic IPS.'''
    if ssz > (1 << 32) - 1:
        raise InvalidSource('Source is too large for IPS32')

    if (tsz < ssz and not truncate) or tsz > ssz + _MAX_RECORD:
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


def _ips_runs(
    source: ROBinary, source_size: int, target: ROBinary, target_size: int,
    progress: Callable[[int], None] | None = None,
) -> Iterator[range]:
    '''Yield the ranges of the target that IPS records must write.

       These are the ranges differing from the source, and everything past
       the end of the source, merged when adjacent. If `progress` is
       given, it is passed to `diff_runs()`; only the last range is held
       back, so every offset it reports remains accurate.'''
    pending: range | None = None

    for run in diff_runs(source, source_size, target, target_size, min(source_size, target_size), progress=progress):
        # Only a range reaching the end of the source can merge with the part past it.
        if run.stop == source_size:
            pending = run
        else:
            yield run

    if target_size > source_size:
        pending = range(source_size if pending is None else pending.start, target_size)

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
        'truncate': GenerateFlag(type=bool, default=False, doc='Allow smaller targets by writing a truncation footer.'),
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

       Records end with 'EOF', optionally followed by a 24-bit big endian output size.

       The IPS32 format is structured in the same way, except:

       - It uses the exact string 'IPS32' instead of 'PATCH' as its file marker.
       - It uses the exact string 'EEOF' instead of 'EOF' to end the records.
       - It uses 32-bit big endian integers for offsets and the optional output size.

       This class supports both formats and auto-detects which to use
       based on the five character magic number at the start of the
       file.'''
    __slots__ = (
        '_records',
        '_overlay',
        '_truncated_size',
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

        tail = data[offset + len(eof_marker):]
        self._truncated_size = None
        if tail:
            if len(tail) != self._off_sz:
                raise InvalidPatch('Invalid IPS footer')
            self._truncated_size = int.from_bytes(tail, 'big')
            check_limit(self._truncated_size, self._limits.max_output_size, 'IPS output')

        self._overlay = RecordOverlay(self._records, _MAX_RECORD, str(self.name))

        # Records may write past the end of the source, extending the patched file.
        extent = self._overlay.extent
        check_limit(extent, self._limits.max_output_size, 'IPS output')

        if self._truncated_size is not None:
            self._size = self._truncated_size
        elif self._source_size is not None:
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
            self._truncated_size == other._truncated_size and
            self.records == other.records
        )

    def __hash__(self: Self) -> int:
        return hash((self.variant, self._truncated_size, self.records))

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
        ext_match = super()._match_format(
            file if isinstance(file, Path) else file.path,
            ignore_extensions=ignore_extensions,
        )
        with patch_stream(file) as stream:
            stream.seek(0, os.SEEK_SET)
            magic = stream.read(5)
            size = stream.seek(0, os.SEEK_END)
            valid = False
            marker = {b'PATCH': b'EOF', b'IPS32': b'EEOF'}.get(magic)
            if marker is not None and size >= 5 + len(marker):
                footer_size = 2 * len(marker)
                stream.seek(max(5, size - footer_size), os.SEEK_SET)
                tail = stream.read(footer_size)
                valid = tail.endswith(marker) or (len(tail) == footer_size and tail.startswith(marker))

        return combine_match(valid, ext_match)

    def verify(self: Self, file: ROBinary | None = None) -> bool:
        if file is None:
            if self._source is None:
                return False

            file = self._source

        return file_size(file) < (1 << (8 * self._off_sz))

    def _apply(self: Self, source: ROBinary, target: RWBinaryFile) -> None:
        '''Replace the contents of target with the patched output, written in a single pass.'''
        if not self.verify(source):
            raise InvalidSource('Source file too large')

        target.seek(0, os.SEEK_SET)
        target.truncate()
        size = self._truncated_size
        if size is None:
            size = max(file_size(source), self._overlay.extent)
        self._overlay.write(source, target, size)

    def _apply_in_place(self: Self, source: RWBinaryFile) -> None:
        if self._truncated_size is not None:
            super()._apply_in_place(source)
            return

        if not self.verify(source):
            raise InvalidSource('Source file too large')

        for idx, record in enumerate(self._records):
            _LOGGER.debug(f'Applying patch {idx} from {self.name} to {source.name}')
            source.seek(record.offset)
            source.write(record.data)

    def _read(self: Self, size: int, /) -> bytes:
        assert self._source is not None

        ret = self._overlay.block(self._source, self._offset, size)
        self._offset += size

        return ret

    @staticmethod
    def generate(source: ROBinary, target: ROBinary, flags: Mapping[str, bool | int] = frozendict()) -> bytes:
        '''Generate an IPS patch from the source and target files.

           IPS versus IPS32 generation is automatic based on the file
           size, but IPS32 can be forced by setting 'ips32' in the flags
           to True.

           RLE records are handled specially to optimize for patch size.
           Set 'truncate' to True to allow smaller targets and emit a truncation
           footer when the target is smaller than the source.

           Records whose offset would encode as the EOF marker are started
           one byte earlier so that readers do not end the patch there.'''
        min_rle_split: Final = 8
        min_rle: Final = 4
        max_record: Final = _MAX_RECORD
        ssz: Final = file_size(source)
        tsz: Final = file_size(target)
        scur: Final = source.tell()
        tcur: Final = target.tell()
        ips32 = _select_variant(ssz, tsz, bool(flags.get('ips32', False)), truncate=bool(flags.get('truncate', False)))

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
        observer = generation_observer()

        for run in _ips_runs(source, ssz, target, tsz, observer):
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

            if observer is not None:
                observer(run.stop)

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

        marker = b'EEOF' if ips32 else b'EOF'
        ret += marker
        if tsz < ssz:
            ret += tsz.to_bytes(len(marker), 'big')

        source.seek(scur, os.SEEK_SET)
        target.seek(tcur, os.SEEK_SET)

        return bytes(ret)


#: The formats provided by this module.
FORMATS: Final = (
    IPSPatch,
)
