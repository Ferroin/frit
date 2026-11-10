# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''NINJA ROM normalization and header restoration.

Normalization is tool behavior rather than part of the RUP command grammar.
The reference is Derrick Sobodash’s ninja2.php, functions *_read():
https://github.com/vector-man/ninja2
Already normalized images are also accepted by the RUP checksum matcher.
'''

from __future__ import annotations

__lazy_modules__: Final = ('dataclasses', 'frit.core.file.patch.exceptions', 'typing', 'zlib')

import zlib

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .exceptions import InvalidSource

if TYPE_CHECKING:
    from typing import Final, Self


@dataclass(frozen=True, slots=True, kw_only=True)
class ROMImage:
    '''Normalized data with the container information needed to restore it.'''
    data: bytes
    prefix: bytes = b''
    chunks: tuple[tuple[bytes, bytes], ...] = ()

    def check_size(self: Self, size: int) -> None:
        if (self.prefix or self.chunks) and size != len(self.data):
            raise InvalidSource('Cannot safely resize a preserved ROM container; supply normalized raw ROM data')

    def output_size(self: Self, size: int) -> int:
        self.check_size(size)
        return size + len(self.prefix) + sum(8 + (0 if is_rom_chunk(tag) else len(data)) for tag, data in self.chunks)

    def restore(self: Self, data: bytes) -> bytes:
        self.check_size(len(data))
        if not self.chunks:
            return self.prefix + data
        result = bytearray(self.prefix)
        offset = 0
        banks = {}
        for tag, contents in self.chunks:
            if is_rom_chunk(tag):
                banks[tag] = data[offset:offset + len(contents)]
                offset += len(contents)
        for tag, contents in self.chunks:
            if is_rom_chunk(tag):
                contents = banks[tag]
            elif tag[:3] in (b'PCK', b'CCK'):
                bank = (b'PRG' if tag[:3] == b'PCK' else b'CHR') + tag[3:]
                contents = zlib.crc32(banks[bank]).to_bytes(4, 'little')
            result += tag + len(contents).to_bytes(4, 'little') + contents
        return bytes(result)


def is_rom_chunk(tag: bytes) -> bool:
    return len(tag) == 4 and tag[:3] in (b'PRG', b'CHR') and tag[3] in b'0123456789ABCDEF'


def normalize(data: bytes, kind: int, *, smd_even_first: bool = False, max_chunks: int | None = 1_000_000) -> ROMImage:
    '''Normalize copier images; optionally use LibRUP’s alternate SMD order.'''
    prefix = b''
    if kind == 1:
        if data.startswith(b'UNIF'):
            if len(data) < 0x20:
                raise InvalidSource('Truncated UNIF header')
            chunks: list[tuple[bytes, bytes]] = []
            offset = 0x20
            while offset < len(data):
                if max_chunks is not None and len(chunks) >= max_chunks:
                    raise InvalidSource('UNIF chunk count exceeds configured resource budget')
                if offset + 8 > len(data):
                    raise InvalidSource('Truncated UNIF chunk')
                tag = data[offset:offset + 4]
                size = int.from_bytes(data[offset + 4:offset + 8], 'little')
                offset += 8
                if size > len(data) - offset:
                    raise InvalidSource('Truncated UNIF data')
                chunks.append((tag, data[offset:offset + size]))
                offset += size
            banks = {tag: contents for tag, contents in chunks if is_rom_chunk(tag)}
            if len(banks) != sum(is_rom_chunk(tag) for tag, _ in chunks):
                raise InvalidSource('Duplicate UNIF ROM bank')
            for tag, contents in chunks:
                if tag[:3] in (b'PCK', b'CCK'):
                    bank = (b'PRG' if tag[:3] == b'PCK' else b'CHR') + tag[3:]
                    if bank not in banks or len(contents) != 4 or int.from_bytes(contents, 'little') != zlib.crc32(banks[bank]):
                        raise InvalidSource('Invalid UNIF bank checksum')
            if not banks:
                raise InvalidSource('UNIF has no ROM chunks')
            return ROMImage(data=b''.join(contents for tag, contents in chunks if is_rom_chunk(tag)),
                            prefix=data[:0x20], chunks=tuple(chunks))
        header = 0x10 if data.startswith(b'NES') else 0x200 if data[0x08:0x0a] == b'\xaa\xbb' else 0
        if len(data) < header:
            raise InvalidSource('Truncated NES copier header')
        prefix, data = data[:header], data[header:]
    elif kind == 3:
        return _snes(data)
    elif kind == 4:
        if data.startswith(b'\x37\x80\x40\x12'):
            if len(data) % 2:
                raise InvalidSource('Odd-length byte-swapped N64 image')
            result = bytearray(data)
            result[::2], result[1::2] = data[1::2], data[::2]
            data = bytes(result)
    elif kind in (5, 8):
        alignment = 0x4000 if kind == 5 else 0x1000
        if len(data) % alignment:
            if len(data) < 0x200:
                raise InvalidSource('Truncated copier header')
            data = data[0x200:]
    elif kind in (6, 7):
        signature = 0x7ff4 if kind == 6 else 0x100
        if data[signature:signature + 4] != b'SEGA' and data[0x08:0x0a] == b'\xaa\xbb':
            if len(data) < 0x200:
                raise InvalidSource('Truncated SMD header')
            data = data[0x200:]
            if len(data) % 0x4000:
                raise InvalidSource('Incomplete SMD block')
            result = bytearray(len(data))
            for offset in range(0, len(data), 0x4000):
                block = data[offset:offset + 0x4000]
                # PHP’s reference appends to an associative array in odd/even
                # index order before implode(); LibRUP instead indexes a C array.
                even, odd = (block[:0x2000], block[0x2000:]) if smd_even_first else (block[0x2000:], block[:0x2000])
                result[offset:offset + 0x4000:2] = even
                result[offset + 1:offset + 0x4000:2] = odd
            data = bytes(result)
    elif kind == 9 and data.startswith(b'LYNX'):
        if len(data) < 0x40:
            raise InvalidSource('Truncated Lynx header')
        prefix, data = data[:0x40], data[0x40:]
    return ROMImage(data=data, prefix=prefix)


def _snes(data: bytes) -> ROMImage:
    '''Handle standard and 20/24/48-Mbit copier interleaving and NSRT headers.'''
    ufo = data[0x08:0x10] == b'SUPERUFO'
    prefix = data[:0x200] if data[0x1e8:0x1ec] == b'NSRT' else b''
    if len(data) % 0x8000:
        if len(data) < 0x200:
            raise InvalidSource('Truncated SNES copier header')
        data = data[0x200:]
    inverse = int.from_bytes(data[0x7fdc:0x7fde], 'little')
    checksum = int.from_bytes(data[0x7fde:0x7fe0], 'little')
    if len(data) >= 0x8000 and inverse + checksum == 0xffff and data[0x7fd5] & 1:
        count = len(data) // 0x8000
        if len(data) % 0x10000:
            raise InvalidSource('Incomplete interleaved SNES block')
        if count in (80, 96) and not ufo:
            order = tuple(range(1, count, 2)) + tuple(range(64, count, 2))
            order += tuple(range(32, 64, 2)) + tuple(range(0, 32, 2))
            # The 24-Mbit layout moves all 32 low even banks to the end.
            if count == 96:
                order = tuple(range(1, count, 2)) + tuple(range(64, count, 2)) + tuple(range(0, 64, 2))
        elif count == 192 and not ufo:
            order = tuple(range(129, 192, 2)) + tuple(range(128, 192, 2))
            order += tuple(range(1, 128, 2)) + tuple(range(0, 128, 2))
        else:
            order = tuple(value for index in range(count // 2) for value in (count // 2 + index, index))
            return ROMImage(data=b''.join(data[index * 0x8000:(index + 1) * 0x8000] for index in order), prefix=prefix)
        positions = {value: index for index, value in enumerate(order)}
        data = b''.join(data[positions[index] * 0x8000:(positions[index] + 1) * 0x8000] for index in range(count))
    return ROMImage(data=data, prefix=prefix)
