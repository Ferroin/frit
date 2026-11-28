# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Support code for BPS patches.'''

import logging

from dataclasses import dataclass
from enum import IntEnum, unique
from typing import TYPE_CHECKING, Any, Final, Self, cast
lazy import os
lazy import zlib

lazy from pathlib import Path

from .base import CreatablePatch, GenerateFlag, check_limit, generation_observer, read_at
from ...struct import Field, FieldType, Structure
from ...types.info import InfoDict, ObjectInfo
lazy from .exceptions import ApplyFailed, InvalidPatch, InvalidSource
lazy from .util import file_crc32, read_patch_data
lazy from ...types.format import FormatMatch
lazy from ...util import file_size, read_exact, write_all

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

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

_BLOCK_SIZE: Final = 65536

#: The minimum number of target bytes between generation progress reports.
_PROGRESS_INTERVAL: Final = 65536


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
    CreatablePatch,
    name='BPS Patch',
    id='bps',
    file_extensions=frozenset({
        '.bps',
    }),
    generate_flags=frozendict({
        'prune-candidates': GenerateFlag(type=bool, default=False, doc='Skip match candidates that cannot improve the selected match.'),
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

    def _parse(self: Self) -> None:
        self._actions: list[BPSAction] = []
        limits = self._limits
        data = read_at(self.storage, 0, self._patch_size)

        try:
            header = BEATS_HEADER.unpack(data)
        except ValueError as error:
            raise InvalidPatch('Invalid BPS header') from error

        trailer = BEATS_TRAILER.unpack(data[-BEATS_TRAILER_SIZE:])

        self._source_size = cast(int, header['source_size'])
        self._size = cast(int, header['output_size'])
        self._metadata = cast(bytes, header['metadata'])
        check_limit(self._size, limits.max_output_size, 'BPS output')
        check_limit(len(self._metadata), limits.max_metadata_size, 'BPS metadata')

        self._source_checksum = cast(int, trailer['source_checksum'])
        self._output_checksum = cast(int, trailer['target_checksum'])
        self._patch_checksum = cast(int, trailer['patch_checksum'])
        offset = header.size
        output = 0

        body = data[:-BEATS_TRAILER_SIZE]

        while offset < len(body):
            check_limit(len(self._actions) + 1, limits.max_records, 'BPS action count')

            try:
                action = BEATS_INTEGER.unpack(body, offset)
            except ValueError as error:
                raise InvalidPatch('Invalid BPS action') from error

            consumed = action.size
            value = cast(int, action[0])

            action_id = BPSActionID(value & 0x03)
            action_length = (value >> 2) + 1
            output += action_length

            # Every action writes its full length, so the declared output size
            # bounds the work done when applying the patch.
            if output > self._size:
                raise InvalidPatch('BPS actions exceed declared output size')

            match action_id:
                case BPSActionID.SOURCE_READ:
                    self._actions.append(BPSAction(
                        id=action_id,
                        length=action_length,
                    ))
                case BPSActionID.TARGET_READ:
                    action_data = body[offset + consumed:offset + consumed + action_length]

                    if len(action_data) != action_length:
                        raise InvalidPatch('Truncated BPS target read data')

                    consumed += action_length
                    self._actions.append(BPSAction(
                        id=action_id,
                        length=action_length,
                        data=action_data,
                    ))
                case BPSActionID.SOURCE_COPY | BPSActionID.TARGET_COPY:
                    try:
                        rdo_data = BEATS_INTEGER.unpack(body, offset + consumed)
                    except ValueError as error:
                        raise InvalidPatch('Invalid BPS relative offset') from error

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

        if output != self._size:
            raise InvalidPatch('BPS actions do not match declared output size')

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
                'size': self._source_size,
                'checksum': self._source_checksum,
            },
            'output': {
                'size': self.size,
                'checksum': self._output_checksum,
            },
            'patch_checksum': self._patch_checksum,
            'actions': len(self._actions),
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
    def _match_format(
        cls: type[BPSPatch],
        file: Path | FileObjectInfo,
        *,
        ignore_extensions: bool = False,
    ) -> FormatMatch:
        patch_data = read_patch_data(file)

        if len(patch_data) < 19:
            return FormatMatch.NO_MATCH

        # Check the magic directly instead of parsing the header, because
        # malformed variable-length header fields raise ValueError.
        trailer = BEATS_TRAILER.unpack(patch_data[-BEATS_TRAILER_SIZE:])
        csum = cast(int, trailer['patch_checksum'])

        head_match = patch_data[:4] == b'BPS1'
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

    @staticmethod
    def generate(source: ROBinary, target: ROBinary, flags: Mapping[str, bool | int] = frozendict()) -> bytes:
        '''Generate a BPS patch using bounded, greedy match searches.

           Two fixed-size hash tables retain one source and one previous
           target offset per bucket. Source sampling bounds index memory
           independently of file size. The source table is built only
           when a source copy candidate is needed. Hash collisions may
           lose matches, but matches are verified before emitting copies.

           Each step compares at most three candidates and consumes the
           longest useful match. Match extension therefore examines at
           most a constant multiple of the target size, without recursive
           searches or collision chains. Reads and seeks trade IO for
           bounded working memory, excluding the returned patch itself.
           The boolean `prune-candidates` flag skips redundant match
           candidates and defaults to False. Both settings produce the
           same patch data. Input positions are restored even when
           generation fails.'''
        scur, tcur = source.tell(), target.tell()
        try:
            return _generate(source, target, bool(flags.get('prune-candidates', False)))
        finally:
            source.seek(scur)
            target.seek(tcur)

    def _apply(self: Self, source: ROBinary, target: RWBinaryFile) -> None:
        '''Apply actions directly to the target using bounded transfers.

           Target copies may overlap the data they produce. They repeat
           the available period in blocks instead of materializing the
           whole copy.'''
        if not self.verify(source):
            raise InvalidSource

        cur = source.tell()
        source_size = file_size(source)

        try:
            target.seek(0, os.SEEK_SET)
            target.truncate()
            src_rdo = 0
            tgt_rdo = 0
            tgt_off = 0

            for idx, action in enumerate(self._actions):
                _LOGGER.debug(f'Performing action {idx} ({action.id.name}) from {self.name}')

                match action.id:
                    case BPSActionID.SOURCE_READ:
                        _copy_source(source, source_size, tgt_off, target, tgt_off, action.length)
                    case BPSActionID.TARGET_READ:
                        target.seek(tgt_off, os.SEEK_SET)
                        write_all(target, action.data)
                    case BPSActionID.SOURCE_COPY:
                        src_rdo += action.rdo
                        _copy_source(source, source_size, src_rdo, target, tgt_off, action.length)
                        src_rdo += action.length
                    case BPSActionID.TARGET_COPY:
                        tgt_rdo += action.rdo

                        if tgt_rdo < 0 or tgt_rdo >= tgt_off:
                            raise ApplyFailed('BPS target copy references unavailable data')

                        _copy_target(target, tgt_rdo, tgt_off, action.length)
                        tgt_rdo += action.length
                    case _:
                        raise RuntimeError

                tgt_off += action.length

            _LOGGER.info(f'Verifying successful application of patch {self.name}')

            if self._size != file_size(target) or self._output_checksum != file_crc32(target):
                raise ApplyFailed('Output file size or checksum does not match patch.')

            target.seek(0, os.SEEK_SET)
        finally:
            source.seek(cur, os.SEEK_SET)


def _copy_source(source: ROBinary, source_size: int, offset: int, target: RWBinaryFile, position: int, length: int) -> None:
    '''Copy a source region to a target position in bounded blocks.'''
    if offset < 0 or offset + length > source_size:
        raise ApplyFailed('BPS source access exceeds source file')

    for start in range(0, length, _BLOCK_SIZE):
        source.seek(offset + start, os.SEEK_SET)
        block = read_exact(source, min(_BLOCK_SIZE, length - start))
        target.seek(position + start, os.SEEK_SET)
        write_all(target, block)


def _copy_target(target: RWBinaryFile, offset: int, position: int, length: int) -> None:
    '''Copy earlier output, repeating its period when the copy overlaps itself.'''
    period = position - offset

    if period < _BLOCK_SIZE:
        pattern = _read_at(target, offset, period)
        block = pattern * (_BLOCK_SIZE // period)

        for start in range(0, length, len(block)):
            target.seek(position + start, os.SEEK_SET)
            write_all(target, block[:length - start])
    else:
        for start in range(0, length, _BLOCK_SIZE):
            count = min(_BLOCK_SIZE, length - start)
            data = _read_at(target, offset + start, count)
            target.seek(position + start, os.SEEK_SET)
            write_all(target, data)


def _read_at(file: ROBinary, offset: int, size: int) -> bytes:
    '''Read a bounded region using absolute positioning.'''
    from .base import _storage_lock

    lock = _storage_lock(file)

    if lock is not None:
        with lock:
            file.seek(offset)
            return file.read(size)

    file.seek(offset)
    return file.read(size)


class _PatchReadBuffer:
    '''Read nearby offsets from a bounded buffer owned by one patch generator.'''
    __slots__ = ('_data', '_file', '_offset', '_size')

    def __init__(self: Self, file: ROBinary, size: int) -> None:
        self._file = file
        self._size = size
        self._data = b''
        self._offset = 0

    def read(self: Self, offset: int, size: int, *, read_ahead: bool = True) -> bytes:
        start = offset - self._offset
        if start < 0 or start + size > len(self._data):
            if not read_ahead:
                return _read_at(self._file, offset, size)
            self._data = _read_at(self._file, offset, min(max(size, 65536), self._size - offset))
            self._offset = offset
            if len(self._data) < size:
                return _read_at(self._file, offset, size)
            start = 0
        return self._data[start:start + size]


def _match_length(
    source: Callable[[int, int], bytes], target: Callable[[int, int], bytes], start: int, offset: int, limit: int,
) -> int:
    '''Extend a verified seed in bounded blocks, including overlapping copies.'''
    length = 8
    while length < limit:
        size = min(4096, limit - length)
        left = source(start + length, size)
        right = target(offset + length, size)
        if left != right:
            index = 0
            while left[index] == right[index]:
                index += 1
            return length + index
        length += size
    return length


def _generate(source: ROBinary, target: ROBinary, prune_candidates: bool) -> bytes:
    '''Build actions directly in the output buffer, coalescing literal runs.'''
    buckets = 65536
    source_index: list[int] | None = None
    target_index = [-1] * buckets
    ssz, tsz = file_size(source), file_size(target)
    source_read = _PatchReadBuffer(source, ssz).read
    target_read = _PatchReadBuffer(target, tsz).read

    def source_copy(start: int, size: int) -> bytes:
        return source_read(start, size, read_ahead=False)

    def target_copy(start: int, size: int) -> bytes:
        return target_read(start, size, read_ahead=False)

    ret = bytearray(BEATS_HEADER.pack((b'BPS1', ssz, tsz, b'')))
    offset = literal = src_relative = tgt_relative = 0
    observer = generation_observer()
    reported = 0
    while offset < tsz:
        seed = target_read(offset, min(8, tsz - offset))
        bucket = zlib.crc32(seed) % buckets
        best_length = 0
        best_start = 0
        best_action = BPSActionID.SOURCE_READ
        remaining = tsz - offset
        if offset + len(seed) <= ssz and source_read(offset, len(seed)) == seed:
            limit = min(ssz - offset, remaining)
            best_length = len(seed) if len(seed) < 8 else _match_length(source_read, target_read, offset, offset, limit)
            best_start = offset

        if best_length < remaining:
            if source_index is None:
                source_index = [-1] * buckets
                stride = max(1, (ssz + buckets - 1) // buckets)
                # Widely spaced samples would read mostly unused bytes into the buffer.
                sample = source_read if stride <= 64 else source_copy
                for pos in range(0, ssz - 7, stride):
                    source_index[zlib.crc32(sample(pos, 8)) % buckets] = pos

            candidates = (
                (source_copy, source_index[bucket], BPSActionID.SOURCE_COPY, ssz),
                (target_copy, target_index[bucket], BPSActionID.TARGET_COPY, tsz),
            )
            for read, start, action, size in candidates:
                if start < 0 or start + len(seed) > size:
                    continue
                # Ties keep the earlier match, including a same-offset source read.
                if prune_candidates and (size - start <= best_length or (start == offset and action == BPSActionID.SOURCE_COPY)):
                    continue
                if read(start, len(seed)) != seed:
                    continue
                limit = min(size - start, remaining)
                length = len(seed) if len(seed) < 8 else _match_length(read, target_read, start, offset, limit)
                if length > best_length:
                    best_length, best_start, best_action = length, start, action
                    if best_length == remaining:
                        break

        # Short matches stay in the literal run to avoid fragmented actions.
        if best_length < 8 and not (best_action == BPSActionID.SOURCE_READ and best_length == tsz - offset):
            target_index[bucket] = offset
            offset += 1
            continue

        if literal < offset:
            ret += BEATS_INTEGER.pack((((offset - literal - 1) << 2) | BPSActionID.TARGET_READ,))
            for pos in range(literal, offset, 65536):
                ret += _read_at(target, pos, min(65536, offset - pos))
        ret += BEATS_INTEGER.pack((((best_length - 1) << 2) | best_action,))
        if best_action in {BPSActionID.SOURCE_COPY, BPSActionID.TARGET_COPY}:
            relative = src_relative if best_action == BPSActionID.SOURCE_COPY else tgt_relative
            delta = best_start - relative
            ret += BEATS_INTEGER.pack(((abs(delta) << 1) | int(delta < 0),))
            if best_action == BPSActionID.SOURCE_COPY:
                src_relative = best_start + best_length
            else:
                tgt_relative = best_start + best_length
        # Index the consumed region only when later copies can reuse it.
        if offset + best_length < tsz:
            end = min(offset + best_length, tsz - 7)
            seeds_per_block = _BLOCK_SIZE - 7
            crc32 = zlib.crc32
            for block_start in range(offset, end, seeds_per_block):
                count = min(seeds_per_block, end - block_start)
                # Read seven extra bytes so the last seed is complete.
                block = target_read(block_start, count + 7)
                if len(block) < count + 7:
                    for pos in range(block_start, block_start + count):
                        target_index[crc32(target_read(pos, 8)) % buckets] = pos
                    continue
                for index in range(count):
                    target_index[crc32(block[index:index + 8]) % buckets] = block_start + index
        offset += best_length
        literal = offset

        # Matches can be short, so report at most once per _PROGRESS_INTERVAL bytes.
        if observer is not None and offset - reported >= _PROGRESS_INTERVAL:
            reported = offset
            observer(offset)

    if literal < tsz:
        ret += BEATS_INTEGER.pack((((tsz - literal - 1) << 2) | BPSActionID.TARGET_READ,))
        for pos in range(literal, tsz, 65536):
            ret += _read_at(target, pos, min(65536, tsz - pos))
    if observer is not None:
        observer(tsz)

    ret += file_crc32(source).to_bytes(4, 'little')
    ret += file_crc32(target).to_bytes(4, 'little')
    ret += zlib.crc32(ret).to_bytes(4, 'little')
    return bytes(ret)


#: The formats provided by this module.
FORMATS: Final = (
    BPSPatch,
)
