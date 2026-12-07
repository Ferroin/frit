# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Native CHD V3–V5 readers, V5 writer, and codec utilities.'''

from typing import TYPE_CHECKING, Final
lazy from binascii import crc_hqx
lazy from contextlib import ExitStack
lazy from os import PathLike, replace
lazy from pathlib import Path
lazy from tempfile import TemporaryDirectory

lazy from . import _chd
lazy from ._chd import ChdError
lazy from ._reader import ChdReader

if TYPE_CHECKING:
    from collections.abc import Buffer, Sequence

    from ._chd import Sink, Source

CODECS: Final = frozenset({'avhu', 'cdfl', 'cdlz', 'cdzl', 'cdzs', 'flac', 'huff', 'lzma', 'zlib', 'zstd'})

__all__: Final = (
    'CODECS', 'ChdError', 'ChdReader', 'crc16', 'decode_map_v5', 'encode_huff', 'extract_frames', 'strip_cd_ecc', 'write_chd',
)


def crc16(data: Buffer, /) -> int:
    '''Return the CRC-16/CCITT-FALSE checksum used by CHD V5.'''
    return crc_hqx(bytes(data), 0xffff)


def decode_map_v5(
    data: Buffer, hunk_count: int, hunk_bytes: int, unit_bytes: int, codec_count: int, /,
) -> tuple[memoryview[int], memoryview[int], memoryview[int], memoryview[int]] | None:
    '''Decode the V5 compressed map into type, length, offset and checksum columns.'''
    result = _chd.decode_map(bytes(data), hunk_count, hunk_bytes, unit_bytes, codec_count)
    if result is None:
        return None
    types, lengths, offsets, crcs = result
    return memoryview(types), memoryview(lengths).cast('I'), memoryview(offsets).cast('Q'), memoryview(crcs).cast('H')


def encode_huff(data: Buffer, /) -> bytes:
    '''Encode bytes with the CHD Huffman codec.'''
    return _chd.encode_huff(bytes(data))


def extract_frames(data: Buffer, frame_size: int, offset: int, size: int, /) -> bytes:
    '''Concatenate a slice of each fixed-size frame.'''
    return _chd.extract_frames(bytes(data), frame_size, offset, size)


def strip_cd_ecc(data: Buffer, /) -> tuple[bytes, bytes]:
    '''Zero valid sync and parity bytes, and return the sectors and their ECC bitmap.'''
    return _chd.strip_cd_ecc(bytes(data))


def write_chd(
    source: str | PathLike[str] | Source,
    output: str | PathLike[str] | Sink,
    /,
    *,
    hunk_bytes: int,
    unit_bytes: int,
    logical_bytes: int | None = None,
    codecs: Sequence[str] = (),
    metadata: Sequence[tuple[bytes, bytes, bool]] = (),
    threads: int = 1,
) -> None:
    '''Write a V5 CHD from raw data, using up to four codecs and threads.

       `source` is a path or a binary stream read from its current position,
       and `output` is a path or a seekable binary stream written from its
       start. `logical_bytes` is the amount of raw data, and defaults to the
       size of a source path; it is required for a source stream, which must
       hold at least that much data. The GIL is released while hunks are
       compressed, and taken for each call to a stream.

       `threads` must be 1 to 4, and at most four codecs may be given;
       `hunk_bytes` must be a positive multiple of `unit_bytes` no larger
       than 0xFFFFFF; otherwise ValueError is raised.

       Metadata entries are (four-byte tag, contents, include in overall SHA-1).
       An output path is published atomically after the writer finishes.
    '''
    tags = []
    for tag, data, checksum in metadata:
        if len(tag) != 4:
            raise ValueError('CHD metadata tags must contain four bytes')
        tags.append((int.from_bytes(tag, 'big'), data, checksum))
    with ExitStack() as stack:
        if isinstance(source, (str, PathLike)):
            if logical_bytes is None:
                logical_bytes = Path(source).stat().st_size
            source = stack.enter_context(open(source, 'rb'))
        elif logical_bytes is None:
            raise TypeError('logical_bytes is required when the source is a stream')
        if not isinstance(output, (str, PathLike)):
            _chd.write_chd(source, output, logical_bytes, (hunk_bytes, unit_bytes), codecs, tags, threads)
            return
        target = Path(output)
        temporary = stack.enter_context(TemporaryDirectory(dir=target.parent))
        stage = Path(temporary) / 'image.chd'
        with stage.open('xb') as stream:
            _chd.write_chd(source, stream, logical_bytes, (hunk_bytes, unit_bytes), codecs, tags, threads)
        replace(stage, target)
