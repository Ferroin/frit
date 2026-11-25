# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Optional decompression of CHD hunks with libchdr, and native helpers for reading CHDs.

   When the optional frit.native.chd package is installed, CHDFile uses it
   to decompress hunks, which is much faster than the pure Python codecs,
   and can decompress several hunks on separate threads at once. It is
   strictly an accelerator: headers and metadata are always parsed in
   Python, every hunk it returns is verified against the checksum in the
   hunk map, by libchdr itself for the CRC-16 of version 5 CHDs and by
   CHDFile for the CRC-32 of older versions, which libchdr does not check,
   and anything it cannot open or decode is handled by the pure Python
   codecs instead, which also produce the errors for corrupt
   data. The package also decodes the compressed hunk maps of version 5
   CHDs and extracts sector data from CD frames, with the same results and
   errors as the Python code used without it. Results therefore do not
   depend on whether the package is installed.
'''

import logging

from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from typing import Final, Self

    from frit.native.chd import ChdError, ChdReader

    from ....types.file import ROBinary

lazy from ._bitstream import encode_huff as _py_encode_huff
lazy from ._ecc import strip_cd_ecc as _py_strip_cd_ecc

_LOGGER: Final = logging.getLogger(__name__)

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


@cache
def _load() -> _Native | None:
    '''Return the parts of frit.native.chd that are used, or None if it is not installed.'''
    try:
        from frit.native.chd import ChdError, ChdReader, decode_map_v5, encode_huff, extract_frames, strip_cd_ecc
    except ImportError as exc:
        _LOGGER.debug('libchdr backend unavailable: %s', exc)
        return None
    return _Native(
        reader=ChdReader, error=ChdError, decode_map_v5=decode_map_v5, encode_huff=encode_huff,
        extract_frames=extract_frames, strip_cd_ecc=strip_cd_ecc,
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
    loaded = _load()
    if loaded is not None:
        return loaded.extract_frames(data, frame_size, offset, size)
    view = memoryview(data)
    return b''.join(view[start + offset:start + offset + size] for start in range(0, len(data), frame_size))


def strip_cd_ecc(data: bytes) -> tuple[bytes, bytes]:
    '''Verify and strip sync and P/Q parity from 2352-byte CD sectors.'''
    loaded = _load()
    return _py_strip_cd_ecc(data) if loaded is None else loaded.strip_cd_ecc(data)


class NativeHunks:
    '''Hunks of a CHD file as decompressed by libchdr.'''
    __slots__ = ('_reader', '_error')

    def __init__(self: Self, reader: ChdReader, error: type[ChdError]) -> None:
        self._reader = reader
        self._error = error

    @classmethod
    def open(cls: type[Self], file: ROBinary, *, hunk_bytes: int, hunk_count: int, parent: NativeHunks | None, has_parent: bool) -> Self | None:
        '''Open a CHD file with libchdr, returning None if that is not possible.

           `hunk_bytes` and `hunk_count` are the values from the parsed
           header, which libchdr has to agree with. `parent` is the result
           of this method for the parent CHD, which libchdr requires in
           order to open a CHD that has one.'''
        loaded = _load()
        if loaded is None or (has_parent and parent is None):
            return None
        reader_type, error = loaded.reader, loaded.error
        try:
            reader = reader_type(file, parent=parent._reader if has_parent and parent is not None else None)
        except error as exc:
            _LOGGER.debug('libchdr cannot open CHD: %s', exc)
            return None
        if reader.hunk_bytes != hunk_bytes or reader.hunk_count != hunk_count:
            reader.close()
            return None
        return cls(reader, error)

    def read(self: Self, index: int) -> bytes | None:
        '''Return the contents of a hunk, or None if libchdr cannot decode it.

           libchdr checks the CRC-16 of version 5 hunks, so None is also
           returned for those that do not match it.'''
        try:
            return self._reader.read_hunk(index)
        except self._error:
            return None

    def read_many(self: Self, indices: Sequence[int], threads: int) -> list[bytes | None]:
        '''Return the contents of several hunks, decoded on up to `threads` threads at once.

           The result holds None for hunks that libchdr cannot decode,
           including version 5 hunks that do not match their CRC-16.'''
        return self._reader.read_hunks(indices, threads=threads)
