# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM class for Coleco ColecoVision ROMs.'''

import re

from typing import TYPE_CHECKING

lazy import os

lazy from typing import cast

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta

lazy from ...types.format import FormatMatch
lazy from ...util import file_size

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Final

    from ...file import FileObjectInfo
    from ...rom.header.core import VariableHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary

COLECOVISION_HEADER_REGEX: Final = re.compile(rb'(?:\xaa\x55|\x55\xaa).{34}', re.DOTALL)

# The signature of cartridges for which the BIOS shows its title screen.
_TITLE_SCREEN_SIGNATURE: Final = b'\xaa\x55'

# The address at which a cartridge is mapped.
_CARTRIDGE_BASE: Final = 0x8000

# MegaCart uses up to 64 banks of 16 KiB.
_BANK_SIZE: Final = 0x4000
_UNBANKED_SIZE: Final = 0x8000
_MAX_ROM_SIZE: Final = 1024 * 1024

# The names of the fields holding the instructions that the BIOS jumps
# to for restarts and interrupts.
_VECTORS: Final = (
    'RST 08h Vector',
    'RST 10h Vector',
    'RST 18h Vector',
    'RST 20h Vector',
    'RST 28h Vector',
    'RST 30h Vector',
    'RST 38h Vector',
    'NMI Vector',
)

# Opcodes plausible as the first byte of a vector: NOP, JR, JP, RET,
# the prefix of RETI and RETN, and the value of unprogrammed ROM.
_VECTOR_OPCODES: Final = frozenset({0x00, 0x18, 0xc3, 0xc9, 0xed, 0xff})

# Minimum number of vectors that need to start with such an opcode.
_MIN_VECTOR_HITS: Final = 3

# The largest amount of title screen text that is read. The BIOS has no
# limit of its own, but each of the two lines has to fit on a screen
# that is 32 characters wide.
_MAX_TITLE_SIZE: Final = 0x60

# The title screen text, which is two lines and a four character year,
# separated by slashes.
_TITLE: Final = re.compile(rb'([\x00-\x2e\x30-\x7f]*)/([\x00-\x2e\x30-\x7f]*)/([\x00-\x2e\x30-\x7f]{4})')

# Characters of the BIOS font that differ from ASCII: a copyright sign,
# and the two halves of a trademark sign.
_FONT: Final = (
    (b'\x1e\x1f', '™'),
    (b'\x1d', '©'),
)

# Characters other than those of the BIOS font, which are shown as blanks here.
_UNPRINTABLE: Final = re.compile(rb'[\x00-\x1f\x7f]')


def _decode(text: bytes) -> str:
    '''Decode text in the character set of the BIOS font.'''
    ret = text

    for raw, char in _FONT:
        ret = ret.replace(raw, char.encode('utf-8'))

    return _UNPRINTABLE.sub(b' ', ret).decode('utf-8').strip()


def _read_title(header: BaseHeader, file: ROBinary) -> re.Match[bytes] | None:
    '''Read the title screen text that follows the header, if the cartridge has any.'''
    if header.fields.get_value(bytes, 'Signature') != _TITLE_SCREEN_SIGNATURE:
        return None

    file.seek(cast(FixedHeader, header).offset + ColecoVisionHeader.META.size, os.SEEK_SET)

    return _TITLE.match(file.read(_MAX_TITLE_SIZE))


def _parse_title_screen(header: BaseHeader) -> bool:
    '''Parse whether the BIOS shows its title screen for the cartridge.'''
    return header.fields.get_value(bytes, 'Signature') == _TITLE_SCREEN_SIGNATURE


def _parse_title(header: BaseHeader, file: ROBinary) -> str | None:
    '''Parse the title screen text, with the upper line of the screen first.'''
    if (title := _read_title(header, file)) is None:
        return None

    return ' '.join(filter(None, (_decode(title[2]), _decode(title[1])))) or None


def _parse_year(header: BaseHeader, file: ROBinary) -> str | None:
    '''Parse the year shown on the title screen.'''
    if (title := _read_title(header, file)) is None:
        return None

    return _decode(title[3])


def _validate_start_address(address: int) -> ValidationStatus:
    '''Validate that the start address is within the cartridge address space.'''
    if address >= _CARTRIDGE_BASE:
        return (True, '')

    return (False, f'Start address {address:#06x} is outside of the cartridge')


def _vector(name: str) -> HeaderFieldMeta:
    '''Describe the three bytes that the BIOS jumps to for a restart or interrupt.'''
    return HeaderFieldMeta(
        name=name,
        type=FieldType.FIXED_STRING,
        size=3,
    )


def _pointer(name: str) -> HeaderFieldMeta:
    '''Describe a little-endian 16-bit address.'''
    return HeaderFieldMeta(
        name=name,
        type=FieldType.INTEGER,
        size=2,
        little_endian=True,
    )


class ColecoVisionHeader(
    FixedHeader,
    name='ColecoVision cartridge header',
    regex=COLECOVISION_HEADER_REGEX,
    offset=(0, -_BANK_SIZE),
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Signature',
            type=FieldType.FIXED_STRING,
            size=2,
        ),
        _pointer('Sprite Name Table Address'),
        _pointer('Sprite Order Table Address'),
        _pointer('Work Buffer Address'),
        _pointer('Controller Map Address'),
        _pointer('Start Address'),
        *map(_vector, _VECTORS),
    ),
    data=(
        HeaderDataMeta(
            name='Signature',
            type=bytes,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Title Screen',
            parser=_parse_title_screen,
        ),
        HeaderDataMeta(
            name='Start Address',
            validator=_validate_start_address,
        ),
        HeaderDataMeta(
            name='Title',
            parser=_parse_title,
        ),
        HeaderDataMeta(
            name='Year',
            parser=_parse_year,
        ),
    ),
):
    '''Class for ColecoVision cartridge headers.

       The header is part of the cartridge itself, and is what the BIOS
       of the console uses to start the cartridge. It is the first 36
       bytes mapped at $8000, at the start of the dump or in its final
       16 KiB bank for MegaCart cartridges, and consists
       of:

       - a two byte signature, which is either 0xAA 0x55 for the BIOS
         to show its title screen before starting the cartridge, or
         0x55 0xAA for it to start the cartridge immediately;
       - four little-endian addresses of data structures in RAM that
         routines of the BIOS use for the cartridge: a copy of the
         sprite name table, the sprite order table, a work buffer, and
         the controller map;
       - the little-endian address at which the cartridge is started;
       - eight groups of three bytes that the BIOS jumps to for the
         restarts 08h to 30h, for the maskable interrupt (which is also
         restart 38h), and for the non-maskable interrupt, each of them
         normally holding a jump instruction.

       The signature must be present for the class to recognize the
       header. The start address is additionally validated to be within
       the cartridge address space.

       Cartridges with the title screen signature are followed by the
       text for it, which is not part of the header as it has no fixed
       length. It consists of the lower line of the screen, the upper
       line, and a four character year, separated by slashes and using
       the character set of the BIOS font, in which 0x1D is a copyright
       sign and 0x1E 0x1F is a trademark sign. The ‘Title’ data entry
       is the two lines in the order they are shown, and the ‘Year’
       data entry is the year. Both are only provided for cartridges
       with the title screen signature and text in this form.'''
    __slots__ = ()


class ColecoVision(
    FlatROM,
    name='Coleco ColecoVision Cartridge Dump',
    id='coleco-colecovision',
    aliases=frozenset({
        'coleco',
        'colecovision',
    }),
    file_extensions=frozenset({
        '.col',
    }),
    platform=Platform.COLECO_COLECOVISION,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=FileSizeConstraint(
        minimum=ColecoVisionHeader.META.size,
        maximum=_MAX_ROM_SIZE,
    ),
    headers=(
        ColecoVisionHeader,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for ColecoVision format ROMs.

       All ColecoVision cartridges start with a header that the BIOS
       uses to start them, which begins with one of two signatures.

       Unbanked cartridges fit in the 32 KiB cartridge address space
       ($8000-$FFFF). Banked dumps can contain up to 1 MiB in whole
       16 KiB banks. MegaCart keeps its header in the last bank;
       Activision-style cartridges keep it at the start of the dump.
       The initial header takes precedence if both locations match.

       The signature is only two bytes, and cartridges for other
       consoles can start with the same bytes, so the vectors of the
       header are additionally required to look like vectors: at least
       three of the eight have to start with an instruction that is
       plausible there, or with the value of unprogrammed ROM. The
       opcodes and the number of vectors were chosen by examining dumps
       of commercial cartridges.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        header = headers[ColecoVisionHeader.META.name]
        size = file_size(file.file)

        if size > _UNBANKED_SIZE and size % _BANK_SIZE:
            return FormatMatch.BAD_STRUCTURE

        if header.offset and size <= _UNBANKED_SIZE:
            return FormatMatch.BAD_STRUCTURE

        fields = header.fields

        if sum(map(lambda x: fields.get_value(bytes, x)[0] in _VECTOR_OPCODES, _VECTORS)) < _MIN_VECTOR_HITS:
            return FormatMatch.BAD_STRUCTURE

        return result


#: The formats provided by this module, in the order they are registered.
FORMATS: Final = (
    ColecoVision,
)
