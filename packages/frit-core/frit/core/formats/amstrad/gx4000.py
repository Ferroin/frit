# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Amstrad GX4000 / CPC Plus cartridge images in CPR format.

   A CPR image is a RIFF file with the form type `AMS!`. Its chunks named
   `cb00` through `cb31` hold the 16 KiB banks of the cartridge ROM, with
   the two decimal digits of the chunk ID giving the number of the bank.
   Chunks with other IDs, such as `fmt `, are ignored. A bank chunk
   shorter than 16 KiB leaves the rest of its bank filled with zeros, and
   data beyond the first 16 KiB of a longer one is ignored. As in all RIFF
   files, every chunk with an odd size is followed by a pad byte.'''

import re

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia, ROMPart, ROMView, ROMViewRole
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.riff import CHUNK_HEADER_SIZE, RIFF_HEADER_SIZE, RIFFChunk, RIFFChunks, read_riff
lazy from ...util import file_size, stream_lock

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any, Final, Self

    from ...rom.header.core import BaseHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary
    from ...types.info import InfoDict

PLATFORM: Final = Platform.AMSTRAD_GX4000

#: The size in bytes of each bank of a cartridge.
BANK_SIZE: Final = 0x4000

#: The number of banks a cartridge can have.
MAX_BANKS: Final = 32

#: The RIFF form type of CPR images.
FORM_TYPE: Final = b'AMS!'

_BANK_ID_REGEX: Final = re.compile(rb'cb([0-9]{2})')


@dataclass(kw_only=True, frozen=True, slots=True)
class CPRLayout:
    '''The chunk structure of a CPR image, as returned by read_cpr().

       `riff` holds the RIFF structure of the image. `banks` maps the
       number of each cartridge bank to the chunk holding it. `problems`
       describes each way in which the structure is invalid, including
       those found in `riff`, and is empty if it is valid.'''
    riff: RIFFChunks
    banks: frozendict[int, RIFFChunk]
    problems: tuple[str, ...]

    @property
    def rom_size(self: Self) -> int:
        '''The size of the cartridge ROM, from the start of bank 0 to the end of the highest bank present.'''
        return (max(self.banks) + 1) * BANK_SIZE if self.banks else 0


def read_cpr(file: ROBinary) -> CPRLayout:
    '''Read the chunk structure of a CPR image.

       The RIFF structure is read as described for frit.core.rom.riff.read_riff().
       Bank chunks must have IDs with two decimal digits giving a bank
       number below 32, and each bank may only be present once. A later
       chunk for a bank that was already present is not used for the bank.
       Raises frit.core.rom.riff.NotRIFF if the file is not a RIFF file.'''
    riff = read_riff(file)
    banks = {}
    problems = list(riff.problems)

    if riff.big_endian or riff.type != FORM_TYPE:
        problems.append(f'RIFF form type is not {FORM_TYPE!r}')

    for chunk in filter(lambda x: x.id.startswith(b'cb'), riff.chunks):
        match = _BANK_ID_REGEX.fullmatch(chunk.id)

        if match is None or int(match[1]) >= MAX_BANKS:
            problems.append(f'Chunk {chunk.name!r} at offset {chunk.header_offset:#x} does not name a cartridge bank')
        elif int(match[1]) in banks:
            problems.append(f'Chunk {chunk.name!r} at offset {chunk.header_offset:#x} repeats cartridge bank {int(match[1])}')
        else:
            banks[int(match[1])] = chunk

    if not banks:
        problems.append('No cartridge bank chunks')

    return CPRLayout(riff=riff, banks=frozendict(sorted(banks.items())), problems=tuple(problems))


class CPRCartridgeImage(ROMPart):
    '''Read-only view of the cartridge ROM held by the bank chunks of a CPR image.

       The view holds each bank from bank 0 up to the highest bank present
       in the image, 16 KiB each, in order. Banks without a chunk, and the
       part of a bank beyond the end of a short or truncated chunk, read as
       zeros. Seeking past the end is allowed, and reads there return no
       data. Seeking to a negative position raises ValueError.

       Each instance keeps its own position, and is not meant to be used
       from several threads at once. The source is positioned and read
       while holding its frit.core.util.stream_lock(), so that different
       instances, and other views of the source, may be used from different
       threads at once. __weakref__ is included in __slots__ so that
       instances can be passed to stream_lock().'''
    __slots__ = (
        '__banks',
        '__name',
        '__position',
        '__source',
        '__weakref__',
    )

    def __init__(self: Self, source: ROBinary, layout: CPRLayout, /, *, name: str) -> None:
        self.__source = source
        self.__banks = tuple(layout.banks.get(bank) for bank in range(layout.rom_size // BANK_SIZE))
        self.__name = name
        self.__position = 0

    def read(self: Self, size: int = -1) -> bytes:
        end = self.size if size < 0 else min(self.size, self.__position + size)
        position = self.__position
        data = []

        while position < end:
            bank, offset = divmod(position, BANK_SIZE)
            count = min(end, (bank + 1) * BANK_SIZE) - position
            chunk = self.__banks[bank]
            stored = 0 if chunk is None else max(0, min(count, chunk.stored - offset))

            if chunk is not None and stored:
                with stream_lock(self.__source):
                    self.__source.seek(chunk.offset + offset)
                    stored_data = self.__source.read(stored)

                if len(stored_data) != stored:
                    raise ValueError('Truncated chunk data')

                data.append(stored_data)

            data.append(bytes(count - stored))
            position += count

        self.__position = position
        return b''.join(data)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        match whence:
            case 0:
                position = offset
            case 1:
                position = self.__position + offset
            case 2:
                position = self.size + offset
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
        return len(self.__banks) * BANK_SIZE

    @property
    def name(self: Self) -> str:
        return self.__name


def _validate_riff_size(size: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that the RIFF data ends at the end of the file.'''
    actual = file_size(file) - 8

    if size == actual:
        return (True, '')

    return (False, f'RIFF data size {size} does not match the {actual} bytes following the size field')


def _parse_banks(_header: BaseHeader, file: ROBinary) -> list[int]:
    '''Parse the numbers of the cartridge banks present in the image.'''
    return list(read_cpr(file).banks)


def _validate_banks(_banks: list[int], _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the chunk structure of the image.'''
    problems = read_cpr(file).problems

    if problems:
        return (False, '; '.join(problems))

    return (True, '')


class CPRHeader(
    FixedHeader,
    name='CPR RIFF Header',
    regex=re.compile(rb'RIFF.{4}AMS!', re.DOTALL),
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.FIXED_STRING, size=4),
        HeaderFieldMeta(name='RIFF Size', type=FieldType.INTEGER, size=4, little_endian=True),
        HeaderFieldMeta(name='Form Type', type=FieldType.FIXED_STRING, size=4),
    ),
    data=(
        HeaderDataMeta(name='Magic', type=bytes, validator=validate_via_header_regex, must_validate=True),
        HeaderDataMeta(name='RIFF Size', validator=_validate_riff_size, size_check=True),
        HeaderDataMeta(name='Cartridge Banks', parser=_parse_banks, validator=_validate_banks),
    ),
):
    '''Class for the RIFF header of CPR images, identified by `RIFF` and the `AMS!` form type.

       The `Cartridge Banks` entry lists the cartridge banks present in the
       image, and validates the chunk structure as described for read_cpr().'''
    __slots__ = ()


class GX4000CPR(
    FlatROM,
    name='Amstrad GX4000 / CPC Plus Cartridge Image (CPR)',
    id='amstrad-gx4000-cpr',
    aliases=frozenset({
        'gx4000-cpr',
    }),
    file_extensions=frozenset({
        '.cpr',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        CPRHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=RIFF_HEADER_SIZE + CHUNK_HEADER_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for Amstrad GX4000 / CPC Plus cartridge images in CPR format.

       The `data` part is the cartridge ROM assembled from the bank chunks
       of the image, as described for CPRCartridgeImage.'''
    __slots__ = ('__layout',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self.__layout = read_cpr(self._parts['patched'])
        self._parts['data'] = CPRCartridgeImage(self._parts['patched'], self.__layout, name='ROM data')

    @property
    def layout(self: Self) -> CPRLayout:
        '''The chunk structure of the image.'''
        return self.__layout

    @property
    def info(self: Self) -> InfoDict:
        ret = super().info | {
            'rom_size': self.__layout.rom_size,
            'cartridge_banks': tuple(self.__layout.banks),
        }

        if self.patches:
            ret['original_rom_size'] = read_cpr(self._parts['raw']).rom_size

        return ret

    @property
    def match_views(self: Self) -> tuple[ROMView, ...]:
        '''The data of the ROM that may be compared against records of individual files, as described for ROM.

           In addition to the views provided by FlatROM, the cartridge ROM
           in the `data` part is provided as a DERIVED view if it is not
           empty.'''
        views = super().match_views

        if self._parts['data'].size:
            views += (ROMView(name=self._parts['data'].name, role=ROMViewRole.DERIVED, data=self._parts['data'], part='data'),)

        return views


#: The formats provided by this module, in the order they are registered.
FORMATS: Final = (
    GX4000CPR,
)
