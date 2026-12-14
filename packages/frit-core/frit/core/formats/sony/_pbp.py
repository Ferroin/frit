# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared PBP header and seekable disc block access.'''

import struct

from typing import TYPE_CHECKING
lazy import hashlib
lazy import zlib

from ...rom.base import ROM, ROMFile, ROMPart
from ...rom.hash import DeferredHash
from ...rom.optical.cue import CUETrack, CUETrackType
lazy from ...rom.optical.base import DiscSource, libretro_disc_suffix
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
    from typing import BinaryIO, Final, Self

    from ...file import FileObjectInfo
    from ...types.file import ROBinary

_HEADER: Final = struct.Struct('<4sI8I')
_SECTION_NAMES: Final = ('PARAM.SFO', 'ICON0.PNG', 'ICON1.PMF', 'PIC0.PNG', 'PIC1.PNG', 'SND0.AT3', 'DATA.PSP', 'DATA.PSAR')
_SFO_HEADER: Final = struct.Struct('<4s4I')
_SFO_ENTRY: Final = struct.Struct('<HHIII')
_BLOCK_BATCH_BYTES: Final = 0x10_0000
_MAX_EXTENT_GAP: Final = 0x1000


def write_pbp_header(output: BinaryIO, sfo: bytes) -> None:
    '''Write a PBP header with `sfo` as `PARAM.SFO` and `DATA.PSAR` immediately following.'''
    psar_offset = _HEADER.size + len(sfo)
    output.write(_HEADER.pack(b'\0PBP', 0x10000, _HEADER.size, *((psar_offset,) * 7)))
    output.write(sfo)


def build_sfo(entries: Mapping[str, str | int]) -> bytes:
    '''Encode a `PARAM.SFO` table from string (`0x0204`) and unsigned integer (`0x0404`) entries.'''
    items = sorted(entries.items())
    keys = bytearray()
    values = bytearray()
    table = bytearray()

    for key, value in items:
        key_offset = len(keys)
        keys += key.encode('utf-8') + b'\0'
        value_offset = len(values)
        if isinstance(value, int):
            kind, length, capacity = 0x0404, 4, 4
            values += value.to_bytes(4, 'little')
        else:
            encoded = value.encode('utf-8') + b'\0'
            kind = 0x0204
            length = len(encoded)
            capacity = (length + 3) & ~3
            values += encoded.ljust(capacity, b'\0')
        table += _SFO_ENTRY.pack(key_offset, kind, length, capacity, value_offset)

    keys_offset = _SFO_HEADER.size + len(table)
    key_padding = (-len(keys)) & 3
    values_offset = keys_offset + len(keys) + key_padding
    header = _SFO_HEADER.pack(b'\0PSF', 0x101, keys_offset, values_offset, len(items))
    return header + bytes(table) + bytes(keys) + bytes(key_padding) + bytes(values)


def read_at(file: ROBinary, offset: int, size: int, *, truncated: str = 'Truncated disc image data') -> bytes:
    with stream_lock(file):
        file.seek(offset)
        data = file.read(size)
    if len(data) != size:
        raise ValueError(truncated)
    return data


def _read_extent_group(file: ROBinary, extents: Sequence[tuple[int, int]], end: int, truncated: str) -> Iterator[bytes]:
    start, size = extents[0]
    if len(extents) == 1:
        yield read_at(file, start, size, truncated=truncated)
        return

    with stream_lock(file):
        file.seek(start)
        data = file.read(end - start)
    for offset, size in extents:
        block = data[offset - start:offset - start + size]
        if len(block) != size:
            block = read_at(file, offset, size, truncated=truncated)
        yield block


def read_extents(
    file: ROBinary, extents: Iterable[tuple[int, int]], *, truncated: str = 'Truncated disc image data',
) -> Iterator[bytes]:
    '''Read indexed (offset, size) extents in order, combining nearby ranges into bounded reads.

       Small gaps can contain alignment padding. Empty extents are yielded without reading the stream.'''
    pending: list[tuple[int, int]] = []
    end = 0
    for offset, size in extents:
        if pending and (not size or not 0 <= offset - end <= _MAX_EXTENT_GAP or offset + size - pending[0][0] > _BLOCK_BATCH_BYTES):
            yield from _read_extent_group(file, pending, end, truncated)
            pending.clear()
        if size:
            pending.append((offset, size))
            end = offset + size
        else:
            yield b''
    if pending:
        yield from _read_extent_group(file, pending, end, truncated)


def sections(file: ROBinary) -> tuple[ROMFile, ...]:
    '''Read the eight PBP section offsets, following PPSSPP Core/ELF/PBPReader.cpp.'''
    size = file.seek(0, 2)
    magic, _, *offsets = _HEADER.unpack(read_at(file, 0, _HEADER.size))
    if magic != b'\0PBP' or offsets[0] < _HEADER.size or offsets[-1] > size or offsets != sorted(offsets):
        raise ValueError('Invalid PBP header or section offsets')

    return tuple(
        ROMFile(file=file, name=name, start=start, size=end - start)
        for name, start, end in zip(_SECTION_NAMES, offsets, (*offsets[1:], size), strict=True)
    )


def raw_part(file: FileObjectInfo) -> ROMFile:
    return ROMFile(file=file.unpatched_file, name=file.path.name)


def block_disc_source(
    file: FileObjectInfo, image: ROMPart, *, track_type: CUETrackType = CUETrackType.MODE1_2048,
) -> DiscSource:
    '''Describe a single-file image holding one track of cooked 2048-byte sectors, decoded as `image`.'''
    name = file.path.name
    track = CUETrack(image, start=0, size=image.size, number=1, track_type=track_type, file_name=name)
    return DiscSource(
        raw=raw_part(file), files=frozendict({name: image}), separate_files=False,
        tracks=(track,), libretro_source=str(file.path), lbas=(0,),
    )


class BlockImage(ROMPart):
    '''A decoded disc image that reads blocks in batches and caches the last one.

       Each view has its own position and must be used by only one thread at a time.'''
    __slots__ = ('__weakref__', '_block_size', '_size', '_read_blocks', '_name', '_position', '_cache')

    def __init__(
        self: Self, read_blocks: Callable[[int, int], Iterable[bytes]], *, block_size: int, size: int, name: str,
    ) -> None:
        self._read_blocks = read_blocks
        self._block_size = block_size
        self._size = size
        self._name = name
        self._position = 0
        self._cache = (-1, b'')

    @classmethod
    def from_extents(
        cls: type[Self], file: ROBinary, blocks: tuple[tuple[int, int], ...], *,
        block_size: int, size: int, decode: Callable[[bytes, int], bytes], name: str,
    ) -> Self:
        def read_blocks(first: int, count: int) -> Iterator[bytes]:
            for data in read_extents(file, blocks[first:first + count]):
                yield data if len(data) == block_size else decode(data, block_size)

        return cls(read_blocks, block_size=block_size, size=size, name=name)

    def read(self: Self, size: int = -1) -> bytes:
        end = self._size if size < 0 else min(self._size, self._position + size)
        chunks = []
        blocks_per_read = max(1, _BLOCK_BATCH_BYTES // self._block_size)
        while self._position < end:
            index, start = divmod(self._position, self._block_size)
            if index == self._cache[0]:
                count = 1
                blocks: Iterable[bytes] = (self._cache[1],)
            else:
                count = min((end - 1) // self._block_size - index + 1, blocks_per_read)
                blocks = self._read_blocks(index, count)

            for block, data in zip(range(index, index + count), blocks, strict=True):
                if len(data) < min(self._block_size, self._size - block * self._block_size):
                    raise ValueError('Truncated decoded disc block')
                self._cache = (block, data)
                length = min(end - self._position, self._block_size - start)
                chunks.append(data[start:start + length])
                self._position += length
                start = 0
        return b''.join(chunks)

    def tell(self: Self) -> int:
        return self._position

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        match whence:
            case 0:
                position = offset
            case 1:
                position = self._position + offset
            case 2:
                position = self._size + offset
            case _:
                raise ValueError('Invalid seek mode')

        if position < 0:
            raise ValueError('Negative seek position')
        self._position = position
        return position

    @property
    def size(self: Self) -> int:
        return self._size

    @property
    def name(self: Self) -> str:
        return self._name


class RAPSPPBPHash(DeferredHash, name='MD5 of the first 64 MiB of the PBP'):
    '''rcheevos rc_hash_psp() hashes PBP files using rc_hash_whole_file().'''
    __slots__ = ('_value',)

    def __init__(self: Self) -> None:
        self._value = ''

    def update(self: Self, rom: ROM) -> None:
        raw = rom['raw']
        raw.seek(0)
        digest = hashlib.md5(usedforsecurity=False)
        remaining = min(raw.size, 64 * 1024 * 1024)
        while remaining:
            chunk = raw.read(min(remaining, 0x10_0000))
            if not chunk:
                self._value = 'Hashing failed: truncated PBP'
                return
            digest.update(chunk)
            remaining -= len(chunk)
        self._value = digest.hexdigest()

    @property
    def value(self: Self) -> str:
        return self._value


class LibRetroPBP(DeferredHash, name='PBP serial or CRC32'):
    '''RetroArch scans the package PARAM.SFO and falls back to CRC32 of the PBP.'''
    __slots__ = ('_value',)

    def __init__(self: Self) -> None:
        self._value = ''

    def update(self: Self, rom: ROM) -> None:
        from .psp import parse_sfo

        raw = rom['raw']
        sfo = sections(raw)[0]
        parameters = frozendict()
        if 0 < sfo.size <= 0x1_0000:
            try:
                parameters = parse_sfo(sfo.read())
            except ValueError:
                pass

        for key, value in parameters.items():
            if key in ('DISC_ID', 'TITLE_ID') and isinstance(value, str) and len(value) >= 9:
                serial = ''.join(f'{value[:4]}-{value[4:9]}'.split())
                self._value = f'{serial}{libretro_disc_suffix(str(rom.path))}|serial'
                return

        crc = 0
        raw.seek(0)
        while block := raw.read(0x10_0000):
            crc = zlib.crc32(block, crc)
        self._value = f'{crc:08X}|crc'

    @property
    def value(self: Self) -> str:
        return self._value
