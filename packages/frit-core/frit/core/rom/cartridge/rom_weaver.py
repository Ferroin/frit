# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Support for ROMs that Rom Weaver trimmed and that end with its footer.

   Rom Weaver can add a footer to the ROMs it trims, which states how many
   bytes of padding were removed and which byte they consisted of. The footer
   has a checksum of its own, so it identifies such a file without a DAT. It
   does not cover the data of the ROM, and does not prove that the removed
   bytes were all the same.

   The layout is described at
   https://github.com/rom-weaver/rom-weaver/blob/main/docs/development/trim-revert-footer.md'''

from abc import abstractmethod
from dataclasses import dataclass
from struct import Struct
from typing import TYPE_CHECKING, Final, Self, cast
lazy import io
lazy import os

lazy from zlib import crc32

from ..base import ROM, ROMFile
from ..flat import FlatROM
lazy from ..optical.base import ConcatenatedROMPart
lazy from ..trim import PaddedPart, Padding
lazy from ...file.expansion import get_max_expanded_size
lazy from ...registry import FORMAT_REGISTRY
lazy from ...types.format import InvalidFormat
lazy from ...util import copy_file_data, new_output, preserve_stream_position, stream_lock

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from ..base import ROMPart
    from ...types.file import ROBinary
    from ...types.info import InfoDict

#: What the ID of a format ends with if its ROMs are those of another format, trimmed by Rom Weaver.
FORMAT_SUFFIX: Final = '-rom-weaver-trimmed'

#: The size of the footer that current versions of Rom Weaver write.
FOOTER_SIZE: Final = 12

#: The size of the footer that older versions of Rom Weaver wrote.
OLD_FOOTER_SIZE: Final = 14

#: The largest number of removed bytes that a footer can state.
MAX_REMOVED: Final = (1 << 40) - 1

# The magic number of each layout, which is followed by the padding byte, the number of removed bytes, and the CRC32 of all of them.
_LAYOUTS: Final = ((OLD_FOOTER_SIZE, b'RWT\x01'), (FOOTER_SIZE, b'RW'))
_CRC32: Final = Struct('<I')

_BLOCK_SIZE: Final = 1024 * 1024


@dataclass(kw_only=True, frozen=True, slots=True)
class Footer:
    '''What the footer of a ROM trimmed by Rom Weaver states.

       `padding_byte` is the value of the byte that the removed padding
       consists of.
       `removed` is the number of bytes that were removed.
       `footer_size` is the size in bytes of the footer itself.

       Raises ValueError if a footer cannot state one of the values.'''
    padding_byte: int
    removed: int
    footer_size: int = FOOTER_SIZE

    def __post_init__(self: Self) -> None:
        if not 0 <= self.padding_byte <= 0xff:
            raise ValueError(f'Not the value of a byte: {self.padding_byte}')
        if not 0 <= self.removed <= MAX_REMOVED:
            raise ValueError(f'Not a number of bytes that a footer can state: {self.removed}')
        if self.footer_size not in (FOOTER_SIZE, OLD_FOOTER_SIZE):
            raise ValueError(f'Not the size of a footer: {self.footer_size}')

    def to_bytes(self: Self) -> bytes:
        '''Return the footer in the layout that current versions of Rom Weaver write, whatever its `footer_size` is.'''
        data = b'RW' + bytes((self.padding_byte,)) + self.removed.to_bytes(5, 'little')
        return data + _CRC32.pack(crc32(data))


def read_footer(data: ROBinary, max_size: int) -> Footer | None:
    '''Return the footer at the end of some data, or None if there is no valid one.

       A footer is not valid if the full size of the ROM would be 0, or larger
       than `max_size` or than FRIT's limit for expanded data. The older layout is
       checked first, as Rom Weaver does. The position in the data is
       preserved.'''
    with stream_lock(data), preserve_stream_position(data):
        size = data.seek(0, os.SEEK_END)
        data.seek(max(0, size - OLD_FOOTER_SIZE))
        end = data.read(OLD_FOOTER_SIZE)

    if (limit := get_max_expanded_size()) is not None:
        max_size = min(max_size, limit)

    for footer_size, magic in _LAYOUTS:
        footer = end[-footer_size:]
        if len(footer) != footer_size or not footer.startswith(magic) or _CRC32.pack(crc32(footer[:-4])) != footer[-4:]:
            continue

        removed = int.from_bytes(footer[-9:-4], 'little')
        if 0 < size - footer_size + removed <= max_size:
            return Footer(padding_byte=footer[-10], removed=removed, footer_size=footer_size)

    return None


class TrimmedPart(ROMFile):
    '''The data of a ROM before the footer, which `footer` holds.

       Raises ValueError if the ROM is smaller than the footer.'''
    __slots__ = ('__footer',)

    def __init__(self: Self, data: ROMPart, footer: Footer) -> None:
        if data.size < footer.footer_size:
            raise ValueError(f'The ROM ({data.size} bytes) is smaller than its footer ({footer.footer_size} bytes)')

        super().__init__(file=data, name=data.name, size=data.size - footer.footer_size, allow_empty=True)
        self.__footer = footer

    @property
    def footer(self: Self) -> Footer:
        '''The footer that follows the data.'''
        return self.__footer

    @property
    def padding(self: Self) -> Padding:
        '''The padding that turns the data into that of the full dump.'''
        return Padding(size=self.size + self.__footer.removed, byte=self.__footer.padding_byte)


def full_part(trimmed: TrimmedPart) -> PaddedPart:
    '''Return the full dump that the footer of a ROM describes.'''
    return PaddedPart(trimmed, trimmed.padding)


def trimmed_format(format_id: str, /) -> str | None:
    '''Return the ID of the format of the ROMs of a format that Rom Weaver trimmed, or None if there is no such format.'''
    trimmed = f'{format_id}{FORMAT_SUFFIX}'
    return trimmed if trimmed in FORMAT_REGISTRY else None


def untrimmed_format(format_id: str, /) -> str:
    '''Return the ID of the format that the ROMs of a format had before Rom Weaver trimmed them, which is the same for any other format.'''
    return format_id.removesuffix(FORMAT_SUFFIX)


def trimmed_with_footer(data: ROMPart, cut: int) -> ROMPart:
    '''Return the data of a full dump up to the position `cut`, followed by the footer that states what was removed.

       Raises InvalidFormat if the full dump cannot be restored from this, as
       the removed bytes are not all the same, if there are none, or if `cut`
       is not in the data. Raises ValueError if the data ends early. The
       position in the data is preserved.'''
    size = data.size

    if not 0 < cut <= size:
        raise InvalidFormat(f'Cannot trim the ROM: the end of its used data ({cut}) is not possible for {size} bytes of data')
    if cut == size:
        raise InvalidFormat('Cannot trim the ROM: it has no padding to remove')

    with stream_lock(data), preserve_stream_position(data):
        data.seek(cut)
        position = cut
        padding = data.read(1)
        data.seek(cut)

        while chunk := data.read(_BLOCK_SIZE):
            if chunk.count(padding) != len(chunk):
                position += len(chunk) - len(chunk.lstrip(padding))
                raise InvalidFormat(f'Cannot trim the ROM: the bytes to remove are not all the same, the first that differs is at {position:#x}')
            position += len(chunk)

    if position != size:
        raise ValueError('Truncated stream data')

    footer = Footer(padding_byte=padding[0], removed=size - cut)
    return ConcatenatedROMPart((ROMFile(file=data, name=data.name, size=cut), io.BytesIO(footer.to_bytes())), name=data.name)


def convert_trim(format_id: str, /) -> Callable[[ROM, Path], None]:
    '''Factory function for converter functions that trim ROMs, given the ID of the format with the footer that they convert to.'''
    def f(source: ROM, target: Path) -> None:
        data = cast('type[RomWeaverROM]', FORMAT_REGISTRY[format_id]).trim(source)

        with new_output(target) as output, stream_lock(data):
            copy_file_data(data, output)

    return f


class RomWeaverROM(ROM, base=True):
    '''Mixin for formats whose files end with the footer.

       Formats MUST add a TrimmedPart as the `trimmed` part, which is the
       part that their `trimming` rules name, and use full_part() for the
       `data` part. They MUST implement _cut() if ROMs without a footer can
       be converted to them.'''
    __slots__ = ()

    @classmethod
    def _cut(cls: type[Self], rom: ROM, data: ROMPart) -> int:
        '''Hook that returns the size of the used data of a ROM without a footer, given the full dump of it.

           The default implementation raises InvalidFormat. So SHOULD
           others if the size cannot be determined.'''
        raise InvalidFormat(f'ROMs cannot be converted to {cls.META.id}')

    @classmethod
    def trim(cls: type[Self], rom: ROM, part: str = 'data') -> ROMPart:
        '''Return the data that a ROM without a footer has in this format once its padding is removed.

           `part` is the name of the part of the ROM that holds the full
           dump. This reads the padding, but writes nothing. Raises
           InvalidFormat if the ROM cannot be trimmed, as described for
           trimmed_with_footer().'''
        data = rom[part]
        return trimmed_with_footer(data, cls._cut(rom, data))

    @property
    def _trimmed(self: Self) -> TrimmedPart:
        part = self._parts['trimmed']
        assert isinstance(part, TrimmedPart)  # nosec B101 # Set by each format.
        return part

    @property
    def footer(self: Self) -> Footer:
        '''The footer of the ROM.'''
        return self._trimmed.footer

    @property
    def info(self: Self) -> InfoDict:
        footer = self.footer
        return super().info | {
            'full_size': self._trimmed.padding.size,
            'padding_byte': footer.padding_byte,
            'bytes_removed': footer.removed,
            'footer_size': footer.footer_size,
        }

    def padding_candidates(self: Self) -> tuple[Padding, ...]:
        '''Return the padding that the footer states, or nothing if patches are applied.'''
        return () if self._has_distinct_patch() else (self._trimmed.padding,)


class RomWeaverFlatROM(RomWeaverROM, FlatROM, base=True):
    '''Base class for flat ROMs that end with the footer.

       In addition to the parts of FlatROM, the `trimmed` part is the ROM
       with patches applied, but without the footer. The `data` part is the
       full dump. The headers are checked against the `trimmed` part.

       Formats MUST implement _read_footer(). The format of the files without
       a footer SHOULD reject the files that have one in the same way, by
       overriding FlatROM._match_data().'''
    __slots__ = ()

    def padding_candidates(self: Self) -> tuple[Padding, ...]:
        '''Return the padding that the footer states, or nothing if patches are applied.'''
        # The data also counts as distinct if patches were looked for, but not found.
        return () if self.patches else (self._trimmed.padding,)

    @classmethod
    @abstractmethod
    def _read_footer(cls: type[Self], file: ROBinary) -> Footer | None:
        '''Return the footer of a file, or None if it has no valid one, usually with read_footer() and the largest size of a full dump.'''

    def _header_part(self: Self) -> ROMPart:
        patched = self._parts['patched']
        footer = self._read_footer(patched)
        if footer is None:
            raise InvalidFormat(f'{self.path} does not end with a valid footer of Rom Weaver')

        trimmed = TrimmedPart(patched, footer)
        self._parts['trimmed'] = trimmed
        self._parts['data'] = full_part(trimmed)
        return trimmed

    @classmethod
    def _match_data(cls: type[Self], file: ROBinary) -> ROBinary | None:
        footer = cls._read_footer(file)
        if footer is None:
            return None
        return TrimmedPart(ROMFile(file=file, name='ROM data'), footer)
