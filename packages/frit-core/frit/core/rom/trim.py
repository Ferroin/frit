# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Rules for restoring the padding that was trimmed from the end of a ROM.

   Many cartridge dumps end with a run of one repeated byte, which is often
   removed to save space. A ROM format whose full dumps have known sizes can
   state how to restore it by passing a TrimRules instance as its `trimming`
   parameter. FRIT then compares the restored data of a ROM with DATs if the
   data that is present does not match.

   A ROM does not record whether, or how, it was trimmed. The rules only
   give candidates for the full data, each described by a Padding. Whether
   one of them is right has to be confirmed by other means, such as the
   hashes in a DAT.

   The `sizes`, `padding_bytes`, and `declared_size` of TrimRules are stable.
   Everything else in this module is provisional: version 2 of the plugin API
   is planned to replace the named parts that hold the full data with an
   argument for loading a ROM with its padding.'''

import re

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Self
lazy from zlib import crc32, crc32_combine

from .base import ROMPart
lazy from ..util import stream_lock

if TYPE_CHECKING:
    from collections.abc import Callable, Collection

    from .base import ROM, ViewDerivation

# Sizes are limited to 18 digits, which is far above any real size, but keeps the conversion of other names cheap.
_PART_REGEX: Final = re.compile(r'untrimmed-([1-9][0-9]{0,17})-([0-9a-f]{2})', re.ASCII)


# On Windows, crc32_combine() only accepts lengths that fit into 32 bits with a sign.
_MAX_RUN: Final = 1 << 30


@dataclass(kw_only=True, frozen=True, slots=True)
class Padding:
    '''The padding that turns the data of a trimmed ROM into that of a full dump.

       `size` is the size in bytes of the full data, including the padding.
       `byte` is the value of the byte that the padding consists of.

       Raises ValueError if the size is not positive, or `byte` is not the
       value of a byte.'''
    size: int
    byte: int

    def __post_init__(self: Self) -> None:
        if self.size <= 0:
            raise ValueError(f'The size of a full dump must be positive: {self.size}')
        if not 0 <= self.byte <= 0xff:
            raise ValueError(f'Not the value of a byte: {self.byte}')

    @property
    def part(self: Self) -> str:
        '''The name of the ROM part that holds the full data, such as `untrimmed-8388608-ff`.'''
        return f'untrimmed-{self.size}-{self.byte:02x}'

    @classmethod
    def from_part(cls: type[Self], name: str) -> Self | None:
        '''Return the padding that the name of a ROM part stands for, or None if it is not a name that `part` returns.'''
        match = _PART_REGEX.fullmatch(name)
        return None if match is None else cls(size=int(match[1]), byte=int(match[2], 16))


class PaddedPart(ROMPart):
    '''Read-only view of a part of a ROM, followed by the padding that makes it a full dump.

       It has the name of the part it was made from. The size of that part is
       determined once, when the view is created, which raises ValueError if
       the part is larger than the full data. Seeking past the end is allowed,
       and reads there return no data. Seeking to a negative position raises
       ValueError, and so does reading if the part ends early.

       The part is positioned and read while holding its
       frit.core.util.stream_lock(), so it can be shared, but a single
       instance MUST NOT be used from several threads at once without
       holding the lock for the instance. __weakref__ is included in
       __slots__ so that instances can be passed to stream_lock().'''
    __slots__ = (
        '__data',
        '__data_size',
        '__lock',
        '__padding',
        '__position',
        '__weakref__',
    )

    def __init__(self: Self, data: ROMPart, padding: Padding) -> None:
        size = data.size
        if size > padding.size:
            raise ValueError(f'The data ({size} bytes) is larger than the full dump ({padding.size} bytes)')

        self.__data = data
        self.__data_size = size
        self.__lock = stream_lock(data)
        self.__padding = padding
        self.__position = 0

    def read(self: Self, size: int = -1) -> bytes:
        remaining = max(0, self.__padding.size - self.__position)
        count = remaining if size < 0 else min(size, remaining)
        chunks = []

        if stored := min(count, max(0, self.__data_size - self.__position)):
            count -= stored

            with self.__lock:
                self.__data.seek(self.__position)

                while stored:
                    data = self.__data.read(stored)

                    if not data:
                        raise ValueError('Truncated stream data')

                    chunks.append(data)
                    stored -= len(data)
                    self.__position += len(data)

        if count:
            chunks.append(bytes((self.__padding.byte,)) * count)
            self.__position += count

        return b''.join(chunks)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        match whence:
            case 0:
                position = offset
            case 1:
                position = self.__position + offset
            case 2:
                position = self.__padding.size + offset
            case _:
                raise ValueError('Invalid seek origin')

        if position < 0:
            raise ValueError('Negative seek position')

        self.__position = position
        return position

    def tell(self: Self) -> int:
        return self.__position

    @property
    def size(self: Self) -> int:
        return self.__padding.size

    @property
    def name(self: Self) -> str:
        return self.__data.name

    @property
    def padding(self: Self) -> Padding:
        '''The padding that follows the data.'''
        return self.__padding

    @property
    def stored_size(self: Self) -> int:
        '''The size in bytes of the data without the padding.'''
        return self.__data_size


@dataclass(kw_only=True, frozen=True, slots=True)
class TrimRules:
    '''How the ROMs of a format can be restored to full dumps.

       `sizes` holds the known sizes in bytes of full dumps.

       `padding_bytes` holds the values that the removed padding can consist
       of. The padding of a ROM is always one of them, repeated.

       `declared_size` is an optional function that returns the size of the
       full dump that the ROM itself states, or None if it states none. If
       it is given, only the size it returns is tried, whether or not it is
       in `sizes`. The ROM has no candidates if this size is None, smaller
       than the smallest known size, larger than twice the largest one, or
       larger than the format accepts.

       `part` is the name of the part of the ROM that lacks the padding.

       `part_format` is the ID of the format that the data of this part has
       once its padding is restored, or None if it is the format that the
       rules belong to.

       `derivations` holds how the data of this part differs from the stored
       file, such as `DECOMPRESSED`.

       Raises ValueError if there are no sizes or padding bytes, or if a size
       is not positive.'''
    sizes: Collection[int]
    padding_bytes: bytes = b'\x00\xff'
    declared_size: Callable[[ROM], int | None] | None = None
    part: str = 'raw'
    part_format: str | None = None
    derivations: frozenset[ViewDerivation] = frozenset()

    def __post_init__(self: Self) -> None:
        if not self.sizes:
            raise ValueError('Trimming rules need at least one known size')
        if min(self.sizes) <= 0:
            raise ValueError('The known sizes of full dumps must be positive')
        if not self.padding_bytes:
            raise ValueError('Trimming rules need at least one padding byte')

        # Sorted and without duplicates, so that the order of candidates does not depend on how the rules are written.
        object.__setattr__(self, 'sizes', tuple(sorted(set(self.sizes))))
        object.__setattr__(self, 'padding_bytes', bytes(dict.fromkeys(self.padding_bytes)))

    def candidates(self: Self, rom: ROM, *, max_size: int | None = None) -> tuple[Padding, ...]:
        '''Return each padding that could turn the data of a ROM into a full dump, from the smallest size to the largest.

           Sizes that are not larger than the data, or larger than
           `max_size`, are left out.'''
        if self.declared_size is None:
            sizes = tuple(self.sizes)
        else:
            declared = self.declared_size(rom)
            in_range = declared is not None and min(self.sizes) <= declared <= 2 * max(self.sizes)
            sizes = (declared,) if declared is not None and in_range else ()

        if max_size is not None:
            sizes = tuple(size for size in sizes if size <= max_size)
        if not sizes:
            return ()

        present = rom[self.part].size
        return tuple(Padding(size=size, byte=byte) for size in sizes if size > present for byte in self.padding_bytes)

    def padded_part(self: Self, rom: ROM, name: str) -> PaddedPart | None:
        '''Build the part with the given name that holds the full data of a ROM.

           Returns None if it is not the name of the part for one of the
           candidates that ROM.padding_candidates() returns.'''
        padding = Padding.from_part(name)
        if padding is None or padding not in rom.padding_candidates():
            return None
        return PaddedPart(rom[self.part], padding)


def padded_crc32(crc: int, size: int, padding: Padding) -> int:
    '''Return the CRC32 of data followed by its padding, without reading or building either.

       `crc` and `size` are the CRC32 and the size in bytes of the data
       without the padding. Raises ValueError if this size is negative, or
       larger than that of the full dump.'''
    if size < 0:
        raise ValueError(f'The size of the data must not be negative: {size}')

    count = padding.size - size
    if count < 0:
        raise ValueError(f'The data ({size} bytes) is larger than the full dump ({padding.size} bytes)')

    # The CRC32 of a run of 2**n bytes follows from that of a run half as long, and those for the bits set in the count are combined.
    run = crc32(bytes((padding.byte,)))
    length = 1

    while count and length < _MAX_RUN:
        if count & 1:
            crc = crc32_combine(crc, run, length)
        if count := count >> 1:
            run = crc32_combine(run, run, length)
            length *= 2

    # What is left is the number of runs of the largest length, of which even the largest dumps only have a few.
    for _ in range(count):
        crc = crc32_combine(crc, run, length)

    return crc
