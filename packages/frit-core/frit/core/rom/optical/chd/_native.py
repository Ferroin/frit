# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Optional decompression of CHD hunks with the Rust extension, and native helpers for reading CHDs.

   When the optional frit.native.chd package is installed, CHDFile uses it
   to decompress hunks, which is much faster than the pure Python codecs,
   and can decompress several hunks on separate threads at once. It is
   an accelerator. Python parses headers and metadata, and the extension
   verifies the checksums of the hunks it decodes. The Python codecs handle
   files and hunks the extension cannot read, including error reporting for
   corrupt data. The package also decodes the compressed hunk maps of version 5
   CHDs and extracts sector data from CD frames, with the same results and
   errors as the Python code used without it, and writes version 5 CHDs.
   Written CHDs can differ in layout depending on whether the package is
   installed, but hold the same data, metadata, and SHA-1 hashes. Other
   results do not depend on whether the package is installed.
'''

import logging

from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING

lazy from frit.core.threads import reserve_threads
lazy from frit.core.util import stream_lock

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from typing import BinaryIO, Final, Self

    from frit.native.chd import ChdError, ChdReader

    from .file import MetadataEntry
    from ....types.file import ROBinary

lazy from ._bitstream import encode_huff as _py_encode_huff
lazy from .ecc import strip_cd_ecc as _py_strip_cd_ecc
lazy from .file import CHDError

_LOGGER: Final = logging.getLogger(__name__)

# frit.native.chd.write_chd() compresses on at most this many threads.
_MAX_WRITE_THREADS: Final = 4

# The largest hunk size frit.native.chd.write_chd() accepts.
_MAX_NATIVE_HUNK_BYTES: Final = 0xff_ffff

# The flag of a CHD metadata entry that includes it in the overall SHA-1.
_METADATA_CHECKSUM: Final = 1

#: A hunk map as decoded by frit.native.chd: the compression type, length, offset, and CRC-16 of each hunk.
type NativeMap = tuple[memoryview[int], memoryview[int], memoryview[int], memoryview[int]]


@dataclass(frozen=True, slots=True, kw_only=True)
class _Native:
    '''The parts of frit.native.chd that are used.'''
    reader: type[ChdReader]
    error: type[ChdError]
    decode_map_v5: Callable[[bytes, int, int, int, int], NativeMap | None]
    encode_huff: Callable[[bytes], bytes]
    extract_frames: Callable[[bytes, int, int, int], bytes]
    strip_cd_ecc: Callable[[bytes], tuple[bytes, bytes]]
    write_chd: Callable[..., None]


@cache
def _load() -> _Native | None:
    '''Return the parts of frit.native.chd that are used, or None if it is not installed.'''
    try:
        from frit.native.chd import ChdError, ChdReader, decode_map_v5, encode_huff, extract_frames, strip_cd_ecc, write_chd
    except ImportError as exc:
        _LOGGER.debug('native CHD backend unavailable: %s', exc)
        return None
    return _Native(
        reader=ChdReader, error=ChdError, decode_map_v5=decode_map_v5, encode_huff=encode_huff,
        extract_frames=extract_frames, strip_cd_ecc=strip_cd_ecc, write_chd=write_chd,
    )


def decode_map_v5(data: bytes, *, hunk_count: int, hunk_bytes: int, unit_bytes: int, codec_count: int) -> NativeMap | None:
    '''Decode a compressed version 5 hunk map natively, as described for frit.native.chd.decode_map_v5().

       None is returned if frit.native.chd is not installed, or if it
       leaves the map to the Python code. ValueError is raised for invalid
       or corrupt maps.'''
    loaded = _load()
    return None if loaded is None else loaded.decode_map_v5(data, hunk_count, hunk_bytes, unit_bytes, codec_count)


def encode_huff(data: bytes) -> bytes:
    '''Encode `data` using MAME's canonical Huffman codec (`huff`).'''
    loaded = _load()
    return _py_encode_huff(data) if loaded is None else loaded.encode_huff(data)


def extract_frames(data: bytes, *, frame_size: int, offset: int, size: int) -> bytes:
    '''Return the `size` bytes at `offset` within each frame of `frame_size` bytes in `data`, joined together.'''
    if frame_size <= 0 or offset < 0 or size < 0 or offset > frame_size or size > frame_size - offset:
        raise ValueError('Invalid frame layout')
    if len(data) % frame_size:
        raise ValueError('Data does not contain whole frames')
    loaded = _load()
    if loaded is not None:
        return loaded.extract_frames(data, frame_size, offset, size)
    view = memoryview(data)
    return b''.join(view[start + offset:start + offset + size] for start in range(0, len(data), frame_size))


def strip_cd_ecc(data: bytes) -> tuple[bytes, bytes]:
    '''Verify and strip sync and P/Q parity from 2352-byte CD sectors.'''
    loaded = _load()
    return _py_strip_cd_ecc(data) if loaded is None else loaded.strip_cd_ecc(data)


def write_chd(
    output: BinaryIO, data: ROBinary, *, logical_bytes: int, hunk_bytes: int, unit_bytes: int, codecs: Sequence[str],
    metadata: Sequence[MetadataEntry],
) -> bool:
    '''Write a version 5 CHD file natively, as described for frit.core.rom.optical.chd.file.write_chd().

       `data` is read from its start. Compression runs on the calling
       thread and on up to three threads reserved with reserve_threads().
       False is returned without writing anything if frit.native.chd is
       not installed, or if it cannot write the file as requested. CHDError
       is raised if the extension fails to write it.'''
    loaded = _load()
    if loaded is None or hunk_bytes > _MAX_NATIVE_HUNK_BYTES or any(len(entry.tag) != 4 for entry in metadata):
        # The Python writer handles what the extension rejects, so that the errors do not depend on it.
        return False
    wanted = min(_MAX_WRITE_THREADS, -(-logical_bytes // hunk_bytes)) - 1 if codecs else 0
    data.seek(0)
    with reserve_threads(wanted) as reservation:
        try:
            loaded.write_chd(
                data, output, hunk_bytes=hunk_bytes, unit_bytes=unit_bytes, logical_bytes=logical_bytes, codecs=tuple(codecs),
                metadata=tuple((entry.tag, entry.data, bool(entry.flags & _METADATA_CHECKSUM)) for entry in metadata),
                threads=reservation.count + 1,
            )
        except loaded.error as exc:
            raise CHDError(exc.strerror or str(exc)) from exc
    return True


class NativeHunks:
    '''Hunks of a CHD file as decoded by the Rust extension.'''
    __slots__ = ('_reader', '_error')

    def __init__(self: Self, reader: ChdReader, error: type[ChdError]) -> None:
        self._reader = reader
        self._error = error

    @classmethod
    def open(cls: type[Self], file: ROBinary, *, hunk_bytes: int, hunk_count: int, parent: NativeHunks | None, has_parent: bool) -> Self | None:
        '''Open a CHD file with the Rust extension, returning None if that is not possible.

           `hunk_bytes` and `hunk_count` are the values from the parsed
           header, which the native decoder must agree with. `parent` is the result
           of this method for the parent CHD, which the native decoder requires in
           order to open a CHD that has one.'''
        loaded = _load()
        if loaded is None or (has_parent and parent is None):
            return None
        reader_type, error = loaded.reader, loaded.error
        try:
            reader = reader_type(
                file, parent=parent._reader if has_parent and parent is not None else None, source_lock=stream_lock(file),
            )
        except error as exc:
            _LOGGER.debug('Native decoder cannot open CHD: %s', exc)
            return None
        if reader.hunk_bytes != hunk_bytes or reader.hunk_count != hunk_count:
            reader.close()
            return None
        return cls(reader, error)

    def read(self: Self, index: int) -> bytes | None:
        '''Return the contents of a hunk, or None if the native decoder cannot decode it.

           The decoder also returns None for a stored checksum mismatch.'''
        try:
            return self._reader.read_hunk(index)
        except self._error:
            return None

    def read_many(self: Self, indices: Sequence[int], threads: int) -> list[bytes | None]:
        '''Return the contents of several hunks, decoded on up to `threads` threads at once.

           The result holds None for hunks that the native decoder cannot decode,
           including version 5 hunks that do not match their CRC-16.'''
        try:
            return self._reader.read_hunks(indices, threads=threads)
        except self._error as exc:
            # The hunks are then read one at a time, which reports the error for the hunk that it affects.
            _LOGGER.debug('Native decoder cannot read CHD hunks: %s', exc)
            return [None] * len(indices)
