# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for NEC PC Engine, TurboGrafx-16, and SuperGrafx ROMs.

   All three consoles run their software from HuCards (sold as TurboChips
   for the TurboGrafx-16), and dumps of them come in two forms:

   - Headerless: The raw contents of the card. There is no internal
     header, so nothing in the data identifies it with certainty.
   - Headered: The same data preceded by a 512 byte header that was
     added by the copier used to dump the card. Many such headers hold
     nothing meaningful, so emulators recognize them only by the size
     of the file.

   SuperGrafx dumps have exactly the same structure as dumps for the
   other two consoles, and are only told apart by their file extension.

   PC Engine sound rips in the HES format are also supported.'''

import re

from typing import TYPE_CHECKING
lazy import hashlib

from ..platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMMedia
from ...rom.convert import ROMConverter
from ...rom.flat import FlatROM, HeaderROM, convert_strip_header
from ...rom.hash import FullHash, LibRetroCRC
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.helpers.sound import SoundHeader, SoundRip
from ...types.format import PRIORITY_HEURISTIC
lazy from ...rom.header.exceptions import BadHeader
lazy from ...types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Final, Self

    from ...file import FileObjectInfo
    from ...rom.header.core import VariableHeader
    from ...types.file import ROBinary
    from ...types.info import InfoDict, InfoProp

PCE_PLATFORM: Final = Platform.NEC_PC_ENGINE
SGX_PLATFORM: Final = Platform.NEC_PC_ENGINE_SUPERGRAFX

_COPIER_HEADER_SIZE: Final = 512

# Dumps are a whole number of kibibytes, so a file is taken to start with
# a copier header exactly when its size is 512 bytes more than that.
_SIZE_ALIGNMENT: Final = 1024

# The size of the banks that the HuC6280 maps memory in. The first bank
# of a card is the one mapped at the top of the address space on reset.
_BANK_SIZE: Final = 8 * 1024

# An arbitrary upper bound on the size of a dump. The largest licensed
# card holds 2.5 MiB.
_MAX_ROM_SIZE: Final = 8 * 1024 * 1024

# The size in bytes of the units in which the copier header counts.
_COPIER_SIZE_UNIT: Final = 8 * 1024

# The file identifier of the generic header format of the Front Far East
# copiers.
_FFE_FILE_ID: Final = 0xaabb
_FFE_IMAGE_TYPES: Final = frozendict({
    0x02: 'Magic Griffin image',
    0x03: 'Magic Griffin save RAM',
})

# The address at which the first bank of a card is mapped on reset.
_RESET_BANK_BASE: Final = 0xe000

# The offset of the reset vector within the first bank.
_RESET_VECTOR_OFFSET: Final = 0x1ffe

# TAM instructions that set a single mapping register, which is the only
# way for a HuC6280 program to map memory.
_TAM: Final = re.compile(rb'\x53[\x01\x02\x04\x08\x10\x20\x40\x80]')

# Minimum number of TAM instructions needed in the first bank for a match.
_MIN_TAM_HITS: Final = 6


def _looks_like_hucard(bank: bytes) -> bool:
    '''Heuristically check whether data looks like the first bank of a HuCard dump.

       This checks that the reset vector at $FFFE points into the bank,
       which is the only part of the card that is mapped on reset, and
       that the bank holds several TAM instructions, which the startup
       code needs to map the hardware and the rest of the card.

       The required number of instructions is an arbitrary choice.

       Dumps of TurboGrafx-16 cards that keep the reversed bit order of
       the card connector are not detected.'''
    if int.from_bytes(bank[_RESET_VECTOR_OFFSET:_RESET_VECTOR_OFFSET + 2], 'little') < _RESET_BANK_BASE:
        return False

    hits = 0

    for _ in _TAM.finditer(bank):
        hits += 1

        if hits >= _MIN_TAM_HITS:
            return True

    return False


def _is_ffe_header(header: BaseHeader) -> bool:
    '''Check whether a copier header has the Front Far East file identifier.'''
    return header.fields.get_value(int, 'File ID') == _FFE_FILE_ID


def _parse_image_type(header: BaseHeader) -> str | None:
    '''Parse the image type of a Front Far East header.'''
    if not _is_ffe_header(header):
        return None

    b = header.fields.get_value(int, 'Image Type')

    return _FFE_IMAGE_TYPES.get(b, f'Unknown ({b:#04x})')


def _parse_rom_size(header: BaseHeader) -> int | None:
    '''Parse the ROM size of a Front Far East header, which counts in units of 8 KiB.'''
    if not _is_ffe_header(header):
        return None

    return header.fields.get_value(int, 'ROM Size') * _COPIER_SIZE_UNIT


class HuCardCopierHeader(
    FixedHeader,
    name='HuCard copier header',
    regex=re.compile(rb'.{512}', re.DOTALL),
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='ROM Size',
            type=FieldType.INTEGER,
            size=2,
            little_endian=True,
        ),
        HeaderFieldMeta(
            name='Emulation Mode',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Reserved',
            type=FieldType.FIXED_STRING,
            size=5,
        ),
        HeaderFieldMeta(
            name='File ID',
            type=FieldType.INTEGER,
            size=2,
        ),
        HeaderFieldMeta(
            name='Image Type',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Padding',
            type=FieldType.FIXED_STRING,
            size=501,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Front Far East Header',
            parser=_is_ffe_header,
        ),
        HeaderDataMeta(
            name='Image Type',
            parser=_parse_image_type,
        ),
        HeaderDataMeta(
            name='ROM Size',
            parser=_parse_rom_size,
        ),
    ),
):
    '''Class for the copier headers of HuCard dumps.

       The header is a fixed 512 byte block that precedes the contents
       of the card. It has no required contents, and is commonly all
       zeros or leftover data, so any 512 bytes are accepted and nothing
       in it is validated.

       The fields follow the generic header format of the Front Far East
       copiers, which the Magic Griffin used for these consoles:

       - the size of the image as a little-endian 16-bit integer in
         units of 8 KiB;
       - a byte of emulation mode flags, which are only defined for
         other copiers using this format;
       - five reserved bytes;
       - the file identifier, which is the bytes 0xAA and 0xBB;
       - the image type, which is 0x02 for a card image and 0x03 for
         save RAM;
       - 501 reserved bytes.

       The ‘Front Far East Header’ data entry indicates whether the
       file identifier is present. The ‘Image Type’ and ‘ROM Size’
       entries are only meaningful, and only provided, when it is.'''
    __slots__ = ()


class HuCardRAHash(
    FullHash,
    name='Custom (MD5 of headerless ROM)',
):
    '''PC Engine RetroAchievements hash.

       RA looks at the file size to identify if there is a copier header
       or not. If the size has the bit for 512 bytes set, it skips the
       first 512 bytes and hashes the rest of the file. Otherwise it
       hashes the whole file.'''
    __slots__ = (
        '__full',
        '__headerless',
        '__size',
    )

    def __init__(self: Self) -> None:
        self.__full = hashlib.md5(usedforsecurity=False)
        self.__headerless = hashlib.md5(usedforsecurity=False)
        self.__size = 0

    def update(self: Self, data: bytes) -> None:
        self.__full.update(data)
        self.__headerless.update(data[max(0, _COPIER_HEADER_SIZE - self.__size):])
        self.__size += len(data)

    @property
    def value(self: Self) -> str:
        state = self.__headerless if self.__size & _COPIER_HEADER_SIZE else self.__full

        return state.hexdigest()


def _copier_match(
    headers: Mapping[str, FixedHeader | VariableHeader],
    file: FileObjectInfo,
    result: FormatMatch,
) -> FormatMatch:
    '''Limit the match of a dump with a copier header to what its contents show.

       Any 512 bytes are accepted as a copier header, so a header
       without the Front Far East file identifier does not confirm the
       structure of the file, and only its size and extension are
       evidence for the format. Such a file is reported as
       FormatMatch.NO_MATCH if its extension does not match. Otherwise
       the data after the header is checked heuristically in the same
       way as dumps without copier headers, reporting
       FormatMatch.HEURISTIC_MATCH if the check passes and
       FormatMatch.EXTENSION_MATCH if it does not.'''
    if result < FormatMatch.STRUCTURE_MATCH or _is_ffe_header(headers[HuCardCopierHeader.META.name]):
        return result

    if result < FormatMatch.FULL_MATCH:
        return FormatMatch.NO_MATCH

    file.file.seek(_COPIER_HEADER_SIZE)

    return FormatMatch.HEURISTIC_MATCH if _looks_like_hucard(file.file.read(_BANK_SIZE)) else FormatMatch.EXTENSION_MATCH


_HEADERED_SIZE: Final = FileSizeConstraint(
    minimum=_COPIER_HEADER_SIZE + _BANK_SIZE,
    maximum=_COPIER_HEADER_SIZE + _MAX_ROM_SIZE,
    alignment=_SIZE_ALIGNMENT,
    alignment_offset=_COPIER_HEADER_SIZE,
)
_RAW_SIZE: Final = FileSizeConstraint(
    minimum=_BANK_SIZE,
    maximum=_MAX_ROM_SIZE,
    alignment=_SIZE_ALIGNMENT,
)


class PCEngineHeadered(
    HeaderROM,
    name='NEC PC Engine / TurboGrafx-16 Cartridge Dump with Copier Header',
    id='nec-pc-engine-copier',
    aliases=frozenset({
        'nec-turbografx-16-copier',
        'pc-engine-copier',
        'pce-copier',
        'tg16-copier',
        'turbografx-16-copier',
    }),
    file_extensions=frozenset({
        '.pce',
    }),
    platform=PCE_PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    copier_header=HuCardCopierHeader,
    canonical_extension='.pce',
    file_size=_HEADERED_SIZE,
    ra_hash=HuCardRAHash,
    lr_crc=LibRetroCRC,
    header_required=False,
):
    '''Class for PC Engine and TurboGrafx-16 ROMs with copier headers.

       These are identified by their size, which is 512 bytes more than
       a whole number of kibibytes, as the header itself has no required
       contents. Unless the header has the Front Far East file
       identifier, the match is limited as described for
       _copier_match().'''
    __slots__ = ()


    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch,
    ) -> FormatMatch:
        return _copier_match(headers, file, result)


class PCEngineRaw(
    FlatROM,
    name='NEC PC Engine / TurboGrafx-16 Cartridge Dump without headers',
    id='nec-pc-engine-raw',
    priority=PRIORITY_HEURISTIC,
    aliases=frozenset({
        'nec-turbografx-16-raw',
        'pc-engine-raw',
        'pce-raw',
        'tg16-raw',
        'turbografx-16-raw',
    }),
    file_extensions=PCEngineHeadered.META.file_extensions,
    platform=PCE_PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=_RAW_SIZE,
    ra_hash=HuCardRAHash,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'nec-pc-engine-copier': convert_strip_header,
    }),
):
    '''Class for PC Engine and TurboGrafx-16 ROMs without copier headers.

       These are raw dumps of the card with no structure that can be
       strictly recognized, and must be a whole number of kibibytes
       in size.

       Files with a matching extension are additionally checked
       heuristically for a reset vector that points into the first
       8 KiB and for at least six memory mapping instructions in it,
       reporting FormatMatch.HEURISTIC_MATCH if the check passes. The
       number of instructions is an arbitrary choice, and dumps that
       keep the reversed bit order of a TurboGrafx-16 card are not
       detected.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[PCEngineRaw], file: ROBinary, size: int) -> bool:
        return _looks_like_hucard(file.read(_BANK_SIZE))


PC_ENGINE: Final = CompoundROMFormat(
    name='NEC PC Engine / TurboGrafx-16 Cartridge Dump',
    id='nec-pc-engine',
    aliases=frozenset({
        'nec-turbografx-16',
        'pc-engine',
        'pce',
        'tg16',
        'turbografx-16',
    }),
    platform=PCE_PLATFORM,
    formats=(
        PCEngineHeadered,
        PCEngineRaw,
    ),
)


class SuperGrafxHeadered(
    HeaderROM,
    name='NEC PC Engine SuperGrafx Cartridge Dump with Copier Header',
    id='nec-supergrafx-copier',
    aliases=frozenset({
        'sgx-copier',
        'supergrafx-copier',
    }),
    file_extensions=frozenset({
        '.sgx',
    }),
    platform=SGX_PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    copier_header=HuCardCopierHeader,
    canonical_extension='.sgx',
    file_size=_HEADERED_SIZE,
    ra_hash=HuCardRAHash,
    lr_crc=LibRetroCRC,
    header_required=False,
):
    '''Class for SuperGrafx ROMs with copier headers.

       These are identified in the same way as PC Engine ROMs with
       copier headers.'''
    __slots__ = ()


    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch,
    ) -> FormatMatch:
        return _copier_match(headers, file, result)


class SuperGrafxRaw(
    FlatROM,
    name='NEC PC Engine SuperGrafx Cartridge Dump without headers',
    id='nec-supergrafx-raw',
    priority=PRIORITY_HEURISTIC,
    aliases=frozenset({
        'sgx-raw',
        'supergrafx-raw',
    }),
    file_extensions=SuperGrafxHeadered.META.file_extensions,
    platform=SGX_PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=_RAW_SIZE,
    ra_hash=HuCardRAHash,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'nec-supergrafx-copier': convert_strip_header,
    }),
):
    '''Class for SuperGrafx ROMs without copier headers.

       These are checked heuristically in the same way as PC Engine
       ROMs without copier headers. Nothing in the contents is checked
       for use of the additional hardware of the SuperGrafx.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[SuperGrafxRaw], file: ROBinary, size: int) -> bool:
        return _looks_like_hucard(file.read(_BANK_SIZE))


SUPERGRAFX: Final = CompoundROMFormat(
    name='NEC PC Engine SuperGrafx Cartridge Dump',
    id='nec-supergrafx',
    aliases=frozenset({
        'sgx',
        'supergrafx',
    }),
    platform=SGX_PLATFORM,
    formats=(
        SuperGrafxHeadered,
        SuperGrafxRaw,
    ),
)


class HESHeader(SoundHeader, name='HES header', signature=b'HESM', size=0x10):
    '''HuC6280 playback header and memory load records.'''
    __slots__ = ()

    def _parse_metadata(self: Self, file: ROBinary, size: int) -> InfoDict:
        if self.raw[4] != 0:
            raise BadHeader('Unsupported HES version')

        records: list[InfoProp] = []
        offset = 0x10
        while offset < size:
            file.seek(offset)
            record = file.read(0x10)
            if len(record) != 0x10 or record[:4] != b'DATA':
                raise BadHeader('Invalid HES DATA record header')

            data_size = int.from_bytes(record[0x04:0x08], 'little')
            address = int.from_bytes(record[0x08:0x0C], 'little')
            offset += 0x10 + data_size
            if offset > size:
                raise BadHeader('Truncated HES DATA record')

            records.append(frozendict({'address': address, 'size': data_size}))

        if not records:
            raise BadHeader('Missing HES DATA record')

        return {
            'version': self.raw[4],
            'first_track': self.raw[5],
            'init_address': int.from_bytes(self.raw[0x06:0x08], 'little'),
            'bank_registers': tuple(self.raw[0x08:0x10]),
            'data_records': tuple(records),
        }


class PCEngineHES(
    SoundRip,
    name='NEC PC Engine HES Sound Rip',
    id='nec-pc-engine-hes',
    file_extensions=frozenset({'.hes'}),
    platform=PCE_PLATFORM,
    headers=(HESHeader,),
    file_size=FileSizeConstraint(minimum=0x20),
):
    '''NEC PC Engine HES Sound Rip.'''
    __slots__ = ()


#: The formats provided by this module.
FORMATS: Final = (
    PC_ENGINE,
    PCEngineHeadered,
    PCEngineHES,
    PCEngineRaw,
    SUPERGRAFX,
    SuperGrafxHeadered,
    SuperGrafxRaw,
)
