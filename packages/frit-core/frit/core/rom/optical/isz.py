# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read UltraISO ISZ images using the EZB specification and libMirage's table and bzip2 conventions.'''

import struct

from typing import TYPE_CHECKING
lazy import bz2
lazy import zlib

lazy from array import array
lazy from bisect import bisect_right
lazy from contextlib import ExitStack
lazy from dataclasses import replace
lazy from itertools import cycle

lazy from .base import OPTICAL_MEDIA_TYPES, OpticalMedia
lazy from .block import BlockImage, block_disc_source, read_at
lazy from .cue import CUETrackType
lazy from ...file import open_file, retain_loaded_resources
lazy from ...file.expansion import check_expanded_size
lazy from ...types.exceptions import FRITException
lazy from ...util import file_size

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from typing import Final

    from .base import DiscSource
    from ...file import FileObjectInfo
    from ...types.file import ROBinary

_HEADER: Final = struct.Struct('<4sBBIHI B QII BB III x')
_SEGMENT: Final = struct.Struct('<QIIII')
_MASK: Final = b'\xb6\x8c\xa5\xde'
_MAX_BLOCK: Final = 16 * 1024 * 1024


def isz_capacity(media_types: tuple[str, ...]) -> int:
    '''Return the largest decoded image that fits the supplied optical media types.'''
    return max(OPTICAL_MEDIA_TYPES[OpticalMedia(media)].max_size for media in media_types)


def _unmask(data: bytes) -> bytes:
    return bytes(value ^ mask for value, mask in zip(data, cycle(_MASK)))


def _part_name(name: str, index: int) -> str:
    for width in (3, 2):
        suffix = f'.part{1:0{width}d}.isz'
        if name.lower().endswith(suffix):
            return f'{name[:-width - 4]}{index + 1:0{width}d}{name[-4:]}'
    extension = 'I' if name.endswith('.ISZ') else 'i'
    return f'{name[:-4]}.{extension}{index:02d}'


def isz_shared_names(name: str, files: Iterable[str]) -> frozendict[str, str]:
    '''Map the name of an ISZ image and those of its continuation files to what follows the part of their names they share.

       If `name` has no three-letter extension, only the names of the
       continuation files would change, so the mapping is empty.'''
    width = next((width for width in (3, 2) if name.lower().endswith(f'.part{1:0{width}d}.isz')), None)
    shared = len(name) - (4 if width is None else width + 9)
    return frozendict((file, file[shared:]) for file in (name, *files)) if name[-4:-3] == '.' else frozendict()


def _decode(kind: int, data: bytes, expected: int, block_size: int) -> bytes:
    if kind == 0:
        return bytes(expected)
    if kind == 1:
        return data[:expected]
    try:
        if kind == 2:
            inflater = zlib.decompressobj()
            output = inflater.decompress(data, block_size + 1)
            complete = inflater.eof
        else:
            decompressor = bz2.BZ2Decompressor()
            output = decompressor.decompress(b'BZh' + data[3:], max_length=block_size + 1)
            complete = decompressor.eof
    except (OSError, zlib.error) as exc:
        raise ValueError('Invalid compressed ISZ chunk') from exc
    if not complete or len(output) not in (expected, block_size):
        raise ValueError('Invalid decoded ISZ chunk size')
    return output[:expected]


def _segments(
    stream: ROBinary, start: int, limit: int, data_start: int, count: int, segment_size: int, stored_size: int,
) -> tuple[tuple[int, int, int, int, int], ...]:
    if not start:
        if segment_size and data_start + stored_size > file_size(stream):
            raise ValueError('Split ISZ image has no segment table')
        return ((file_size(stream), count, 0, data_start, 0),)
    segments: list[tuple[int, int, int, int, int]] = []
    for index in range(100):
        offset = start + index * _SEGMENT.size
        if offset + _SEGMENT.size > limit:
            break
        entry = _SEGMENT.unpack(_unmask(read_at(stream, offset, _SEGMENT.size)))
        if entry[0] == 0:
            if segments:
                return tuple(segments)
            break
        segments.append(entry)
    raise ValueError('Invalid ISZ segment table')


def load_isz_image(
    file: FileObjectInfo, *, max_size: int,
) -> tuple[BlockImage, tuple[tuple[str, ROBinary], ...]]:
    '''Read an unencrypted ISZ as a seekable image and return any continuation files.'''
    stream = file.file
    (
        magic, header_size, version, _, sector_size, sectors, encryption, segment_size, count, block_size,
        width, segment_number, index_start, segment_start, data_start,
    ) = _HEADER.unpack(read_at(stream, 0, _HEADER.size))
    if magic != b'IsZ!' or version != 1 or segment_number or not _HEADER.size <= header_size <= data_start:
        raise ValueError('Invalid ISZ header')
    if encryption:
        raise ValueError('Encrypted ISZ images are unsupported')
    size = sector_size * sectors
    if (not 0 < size <= max_size or sector_size not in (2048, 2352) or not sector_size <= block_size <= _MAX_BLOCK
            or block_size % sector_size or count != (size + block_size - 1) // block_size):
        raise ValueError('Invalid ISZ image geometry')
    check_expanded_size(size)

    kinds = bytearray()
    offsets = array('Q', [0])
    if index_start:
        index_end = index_start + width * count
        if not 1 <= width <= 4 or not header_size <= index_start < index_end <= min(data_start, file_size(stream)):
            raise ValueError('Invalid ISZ chunk table')
        table = _unmask(read_at(stream, index_start, width * count))
        bits = width * 8 - 2
        for index in range(count):
            pointer = int.from_bytes(table[index * width:(index + 1) * width], 'little')
            kind, length = divmod(pointer, 1 << bits)
            expected = min(block_size, size - index * block_size)
            if (kind and not 0 < length <= block_size) or (kind == 1 and length not in (expected, block_size)):
                raise ValueError('Invalid stored ISZ chunk length')
            kinds.append(kind)
            offsets.append(offsets[-1] + (length if kind else 0))
    else:
        kinds = bytearray(b'\x01') * count
        offsets = array('Q', range(0, size, block_size))
        offsets.append(size)

    if segment_start and not header_size <= segment_start < (index_start or data_start):
        raise ValueError('Invalid ISZ segment table offset')
    segments = _segments(stream, segment_start, index_start or data_start, data_start, count, segment_size, offsets[-1])
    files = []
    streams: list[ROBinary] = [stream]
    ends = []
    starts = []
    first = previous_left = 0
    with ExitStack() as cleanup:
        for segment, (extent, chunks, first_chunk, offset, left) in enumerate(segments):
            end = first + chunks
            if (first_chunk != first or end > count or offset < previous_left
                    or left and (end == first or left > offsets[end] - offsets[end - 1])
                    or (segment == 0 and offset != data_start)):
                raise ValueError('Invalid ISZ segment extent')
            if segment:
                name = _part_name(file.path.name, segment)
                try:
                    opened = open_file(file.path.with_name(name), skip_container_formats=file.node.skip_container_formats)
                except (FRITException, OSError, ValueError) as exc:
                    raise ValueError(f'Missing ISZ segment: {name}') from exc
                cleanup.callback(opened.close)
                streams.append(opened.file)
                files.append((name, opened.file))
            physical_start = offset - previous_left
            physical_end = offset + offsets[end] - offsets[first] - left
            if not physical_start <= physical_end <= min(extent, file_size(streams[-1])):
                raise ValueError('Truncated ISZ segment')
            starts.append(physical_start)
            ends.append(offsets[end] - left)
            first, previous_left = end, left
        if first != count or previous_left:
            raise ValueError('Incomplete ISZ segment table')
        cleanup.pop_all()

    def read_blocks(first: int, count: int) -> Iterator[bytes]:
        for index in range(first, first + count):
            start, end = offsets[index], offsets[index + 1]
            expected = min(block_size, size - index * block_size)
            data = bytearray()
            while start < end:
                segment = bisect_right(ends, start)
                stop = min(end, ends[segment])
                base = ends[segment - 1] if segment else 0
                data += read_at(streams[segment], starts[segment] + start - base, stop - start)
                start = stop
            yield _decode(kinds[index], bytes(data), expected, block_size)

    return BlockImage(read_blocks, block_size=block_size, size=size, name=file.path.name), tuple(files)


def load_isz(file: FileObjectInfo, *, max_size: int, mode2: bool = False, allow_raw: bool = False) -> DiscSource:
    '''Load an ISZ as a single cooked data track.'''
    image, files = load_isz_image(file, max_size=max_size)
    with retain_loaded_resources(*(stream for _, stream in files)):
        track_type = CUETrackType.MODE2_2048 if mode2 else CUETrackType.MODE1_2048
        if allow_raw and image.size % 2352 == 0 and read_at(image, 0, 16)[:12] == b'\0' + b'\xff' * 10 + b'\0':
            if read_at(image, 15, 1) != b'\x01':
                raise ValueError('ISZ raw track is not Mode 1')
            track_type = CUETrackType.MODE1_2352
        if image.size % track_type.sector_size:
            raise ValueError('ISZ image does not contain whole ISO sectors')
        source = block_disc_source(file, image, track_type=track_type)
        names = isz_shared_names(file.path.name, (name for name, _ in files))
        return replace(source, auxiliary_files=frozendict(files), shared_names=names, compressed=True)
