# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Atari Lynx ROMs.'''

import re

from typing import TYPE_CHECKING

from ..platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMMedia
from ...rom.convert import ROMConverter
from ...rom.flat import FlatROM, HeaderROM, convert_strip_header
from ...rom.hash import LibRetroCRC, RAFullMD5, RAHeaderlessMD5
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta, ValidationStatus, parse_ascii, validate_not_unknown, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...types.format import PRIORITY_HEURISTIC
lazy from ...util import file_size

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary

PLATFORM: Final = Platform.ATARI_LYNX

LNX_HEADER_REGEX: Final = re.compile(rb'''
LYNX   # Magic text
.{60}  # Header fields
''', re.VERBOSE | re.DOTALL)

LNX2_HEADER_REGEX: Final = re.compile(rb'''
LNX2   # Magic text
.{60}  # Header fields
''', re.VERBOSE | re.DOTALL)

BLL_HEADER_REGEX: Final = re.compile(rb'''
\x80\x08  # BLL magic bytes
.{4}      # Load address and length
BS93      # BS93 signature
''', re.VERBOSE | re.DOTALL)

# The size in bytes of the units in which the bank page size fields count.
_PAGE_SIZE_UNIT: Final = 0x100

# The number of pages in each bank of a cartridge.
_PAGES_PER_BANK: Final = 0x100

# The largest possible amount of cartridge data: two banks of 512 KiB, each with a second copy selected by AUDIN.
_MAX_ROM_SIZE: Final = 4 * 0x800 * _PAGES_PER_BANK

_PAGE_SIZES: Final = frozenset({0x000, 0x100, 0x200, 0x400, 0x800})

# Sizes of dumps holding exactly one full bank, which is the only layout an
# emulator can infer for a dump without a header.
_FULL_BANK_SIZES: Final = frozenset({0x1_0000, 0x2_0000, 0x4_0000, 0x8_0000})

# The size in bytes of each RSA encrypted block of the boot loader.
_LOADER_BLOCK_SIZE: Final = 0x33

# The largest number of blocks accepted in the first stage of the boot
# loader. The two stages of the loader of a commercial cartridge take up
# 410 bytes together, which leaves at most seven blocks for either one.
_MAX_LOADER_BLOCKS: Final = 8

# Minimum number of distinct byte values in the first encrypted block for
# it to be considered encrypted data instead of padding or plain data.
_MIN_DISTINCT_BYTES: Final = 32
_ROTATIONS: Final = ('None', 'Left', 'Right')
_EEPROM_CHIPS: Final = frozendict({
    0x01: '93C46',
    0x02: '93C56',
    0x03: '93C66',
    0x04: '93C76',
    0x05: '93C86',
})


def _looks_like_lynx(start: bytes, size: int) -> bool:
    '''Heuristically check whether data looks like an Atari Lynx ROM without a header.

       Cartridges start with a boot loader that the boot ROM of the
       console decrypts and runs. Its first byte is the negated number
       of 51 byte RSA encrypted blocks that follow it. This checks that
       a dump of `size` bytes holds exactly one full bank, and that
       `start`, the first 52 bytes of it, holds a plausible block count
       followed by a block that is varied enough to be encrypted data.

       The limits on the block count and on the variation of the block
       are arbitrary choices, not documented properties of the format.

       Unencrypted homebrew dumps, which start with zeros instead of a
       boot loader, are not detected.'''
    if size not in _FULL_BANK_SIZES:
        return False

    if not 1 <= 0x100 - start[0] <= _MAX_LOADER_BLOCKS:
        return False

    return len(set(start[1:1 + _LOADER_BLOCK_SIZE])) >= _MIN_DISTINCT_BYTES


def _validate_page_size(size: int) -> ValidationStatus:
    '''Validate a bank page size field.'''
    if size in _PAGE_SIZES:
        return (True, '')

    return (False, f'{size} is not a recognized bank page size')


def _validate_header_version(version: int) -> ValidationStatus:
    '''Validate the header version.'''
    if version == 1:
        return (True, '')

    return (False, f'{version} is not a recognized LNX header version')


def _parse_rotation(header: BaseHeader) -> str:
    '''Parse the screen rotation byte.'''
    b = header.fields.get_value(int, 'Rotation')

    return _ROTATIONS[b] if b < len(_ROTATIONS) else f'Unknown ({b})'


def _parse_audin(header: BaseHeader) -> bool:
    '''Parse the AUDIN byte, of which only the lowest bit is defined.'''
    return bool(header.fields.get_value(int, 'AUDIN') & 0x01)


def _parse_eeprom(header: BaseHeader) -> str | None:
    '''Parse the EEPROM byte.

       The lower bits select the EEPROM chip, bit 6 indicates that
       saves are stored on the SD card of a flash cartridge instead,
       and bit 7 indicates that the chip is used with 8-bit instead of
       16-bit words.'''
    b = header.fields.get_value(int, 'EEPROM')

    if b == 0:
        return None

    chip = _EEPROM_CHIPS.get(b & 0x3f)

    if chip is None and b & 0xbf:
        return f'Unknown ({b:#04x})'

    opts = []

    if chip is not None:
        opts.append(f'{chip} ({8 if b & 0x80 else 16}-bit)')

    if b & 0x40:
        opts.append('SD card storage')

    return ', '.join(opts)


def _parse_rom_size(header: BaseHeader) -> int:
    '''Compute the size of the cartridge data described by the header.

       Each bank consists of 256 pages of the size given by the header,
       and is present twice if the cartridge uses AUDIN for banking.'''
    pages = header.fields.get_value(int, 'Bank 0 Page Size') + header.fields.get_value(int, 'Bank 1 Page Size')

    return pages * _PAGE_SIZE_UNIT * (2 if _parse_audin(header) else 1)


def _validate_rom_size(sz: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the size of the cartridge data described by the header.

       Images are commonly not padded to the full size of the cartridge,
       so the file is allowed to contain less data than described.'''
    if sz == 0:
        return (False, 'Header indicates zero ROM size')

    actual = file_size(file) - LNXHeader.META.size

    if actual <= sz:
        return (True, '')

    return (False, f'Actual ROM size {actual}')


class LNXHeader(
    FixedHeader,
    name='LNX file header',
    regex=LNX_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Magic Text',
            type=FieldType.FIXED_STRING,
            size=4,
        ),
        HeaderFieldMeta(
            name='Bank 0 Page Size',
            type=FieldType.INTEGER,
            size=2,
            little_endian=True,
        ),
        HeaderFieldMeta(
            name='Bank 1 Page Size',
            type=FieldType.INTEGER,
            size=2,
            little_endian=True,
        ),
        HeaderFieldMeta(
            name='Header Version',
            type=FieldType.INTEGER,
            size=2,
            little_endian=True,
        ),
        HeaderFieldMeta(
            name='Cart Name',
            type=FieldType.FIXED_STRING,
            size=32,
        ),
        HeaderFieldMeta(
            name='Manufacturer',
            type=FieldType.FIXED_STRING,
            size=16,
        ),
        HeaderFieldMeta(
            name='Rotation',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='AUDIN',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='EEPROM',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Reserved',
            type=FieldType.FIXED_STRING,
            size=3,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Magic Text',
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Bank 0 Page Size',
            validator=_validate_page_size,
        ),
        HeaderDataMeta(
            name='Bank 1 Page Size',
            validator=_validate_page_size,
        ),
        HeaderDataMeta(
            name='Header Version',
            validator=_validate_header_version,
        ),
        HeaderDataMeta(
            name='Cart Name',
            parser=parse_ascii('Cart Name'),
        ),
        HeaderDataMeta(
            name='Manufacturer',
            parser=parse_ascii('Manufacturer'),
        ),
        HeaderDataMeta(
            name='Rotation',
            parser=_parse_rotation,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='AUDIN',
            parser=_parse_audin,
        ),
        HeaderDataMeta(
            name='EEPROM',
            parser=_parse_eeprom,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='ROM Size',
            parser=_parse_rom_size,
            validator=_validate_rom_size,
            size_check=True,
        ),
    ),
):
    '''Class for Atari Lynx LNX headers.

       The header is a fixed 64 byte block of binary data that the Handy
       emulator introduced to describe a cartridge image, and which is
       not part of the cartridge itself. It consists of:

       - the magic text ‘LYNX’;
       - the page sizes of the two banks of the cartridge as
         little-endian 16-bit integers in units of 256 bytes, with each
         bank consisting of 256 pages, and zero meaning that the bank
         is not present;
       - the header version as a little-endian 16-bit integer, which is
         always 1;
       - the null-padded name of the cartridge (32 bytes) and of its
         manufacturer (16 bytes);
       - the screen rotation (0 for none, 1 for left, 2 for right);
       - a byte whose lowest bit indicates that the cartridge uses the
         AUDIN line for banking, in which case the image contains two
         copies of each bank;
       - a byte describing the EEPROM of the cartridge;
       - three reserved bytes.

       The last two bytes before the reserved ones are later additions
       to the format, and are zero in headers written by older tools.

       The magic text must be present for the class to recognize the
       header. The ‘ROM Size’ data entry is not a header field, but is
       the size of the cartridge data that the page sizes and the AUDIN
       flag describe.'''
    __slots__ = ()


class LynxRAHash(
    RAHeaderlessMD5,
    header_size=LNXHeader.META.size,
    header_regex=re.compile(b'LYNX\0'),
):
    '''Atari Lynx RetroAchievements hash.

       RA looks for the exact ASCII string ‘LYNX’ followed by a null
       byte at the start of the file. If found it skips the first 64
       bytes, if not it hashes the whole file.

       The null byte is the low byte of the page size of bank 0, so an
       image whose bank 0 page size is not a multiple of 65536 bytes is
       hashed with its header.'''
    __slots__ = ()


class AtariLynxHeadered(
    HeaderROM,
    name='Atari Lynx Cartridge Dump with LNX Header',
    id='atari-lynx-lnx',
    aliases=frozenset({
        'lynx-lnx',
    }),
    file_extensions=frozenset({
        '.lnx',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    copier_header=LNXHeader,
    canonical_extension='.lyx',
    file_size=FileSizeConstraint(
        minimum=LNXHeader.META.size + 1,
        maximum=LNXHeader.META.size + _MAX_ROM_SIZE,
    ),
    ra_hash=LynxRAHash,
    lr_crc=LibRetroCRC,
):
    '''Class for Atari Lynx format ROMs with LNX headers.

       These are cartridge dumps preceded by a 64 byte header, which
       tells an emulator about the layout of the cartridge and the
       hardware it contains. The cartridge data is commonly shorter
       than the full size of the cartridge.'''
    __slots__ = ()


def _validate_lnx2_version(version: int) -> ValidationStatus:
    '''Validate the LNX2 header version.'''
    if version == 1:
        return (True, '')

    return (False, f'{version} is not a recognized LNX2 header version')


def _parse_lnx2_rotation(header: BaseHeader) -> str:
    '''Decode the rotation byte from an LNX2 header.'''
    val = header.fields.get_value(int, 'Rotation')
    return _ROTATIONS[val] if val < len(_ROTATIONS) else f'Unknown ({val})'


class BLLHeader(
    FixedHeader,
    name='BLL Header',
    regex=BLL_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Magic',
            type=FieldType.INTEGER,
            size=2,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Load Address',
            type=FieldType.INTEGER,
            size=2,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Length',
            type=FieldType.INTEGER,
            size=2,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Signature',
            type=FieldType.FIXED_STRING,
            size=4,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Magic',
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Load Address',
            type=int,
        ),
        HeaderDataMeta(
            name='Length',
            type=int,
        ),
    ),
):
    '''10-byte Atari Lynx BLL / BS93 RAM-loadable program header.'''
    __slots__ = ()


class LNX2Header(
    FixedHeader,
    name='LNX2 Header',
    regex=LNX2_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Magic',
            type=FieldType.FIXED_STRING,
            size=4,
        ),
        HeaderFieldMeta(
            name='Version',
            type=FieldType.INTEGER,
            size=2,
            little_endian=True,
        ),
        HeaderFieldMeta(
            name='Bank 0 Descriptor',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Bank 1 Descriptor',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Bank 0A Descriptor',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Bank 1A Descriptor',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Cartridge Name',
            type=FieldType.FIXED_STRING,
            size=32,
        ),
        HeaderFieldMeta(
            name='Manufacturer',
            type=FieldType.FIXED_STRING,
            size=16,
        ),
        HeaderFieldMeta(
            name='Rotation',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Hardware Flags',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Reserved',
            type=FieldType.INTEGER,
            size=4,
            little_endian=True,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Magic',
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Version',
            type=int,
            validator=_validate_lnx2_version,
        ),
        HeaderDataMeta(
            name='Bank 0 Descriptor',
            type=int,
        ),
        HeaderDataMeta(
            name='Bank 1 Descriptor',
            type=int,
        ),
        HeaderDataMeta(
            name='Bank 0A Descriptor',
            type=int,
        ),
        HeaderDataMeta(
            name='Bank 1A Descriptor',
            type=int,
        ),
        HeaderDataMeta(
            name='Cartridge Name',
            parser=parse_ascii('Cartridge Name'),
        ),
        HeaderDataMeta(
            name='Manufacturer',
            parser=parse_ascii('Manufacturer'),
        ),
        HeaderDataMeta(
            name='Rotation',
            parser=_parse_lnx2_rotation,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='Hardware Flags',
            type=int,
        ),
    ),
):
    '''64-byte Atari Lynx LNX2 cartridge header.'''
    __slots__ = ()


class AtariLynxBLL(
    FlatROM,
    name='Atari Lynx RAM-Loadable Program (BLL / BS93)',
    id='atari-lynx-bll',
    aliases=frozenset({
        'atari-lynx-bs93',
        'lynx-bll',
        'lynx-bs93',
    }),
    file_extensions=frozenset({
        '.bll',
        '.com',
        '.o',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(
        BLLHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=BLLHeader.META.size + 1,
        maximum=64 * 1024 + BLLHeader.META.size,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Atari Lynx RAM-loadable programs in BLL / BS93 format.'''
    __slots__ = ()


class AtariLynxLNX2(
    HeaderROM,
    name='Atari Lynx Cartridge Dump with LNX2 header',
    id='atari-lynx-lnx2',
    aliases=frozenset({
        'lynx-lnx2',
    }),
    file_extensions=frozenset({
        '.lnx',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    copier_header=LNX2Header,
    canonical_extension='.lyx',
    file_size=FileSizeConstraint(
        minimum=LNX2Header.META.size + 1,
        maximum=LNX2Header.META.size + _MAX_ROM_SIZE,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Atari Lynx cartridge dumps with LNX2 headers.'''
    __slots__ = ()


class AtariLynxHeaderless(
    FlatROM,
    name='Atari Lynx Cartridge Dump without headers',
    id='atari-lynx-raw',
    priority=PRIORITY_HEURISTIC,
    aliases=frozenset({
        'atari-lynx-lyx',
        'lynx-lyx',
        'lynx-raw',
    }),
    file_extensions=frozenset({
        '.lyx',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=FileSizeConstraint(
        maximum=_MAX_ROM_SIZE,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'atari-lynx-lnx': convert_strip_header,
        'atari-lynx-lnx2': convert_strip_header,
    }),
):
    '''Class for Atari Lynx format ROMs without LNX headers.

       These are functionally just raw dumps of the cartridge with no
       structure that can be reliably recognized.

       Files with a matching extension are additionally checked
       heuristically for dumps of a single full bank that start with
       an encrypted boot loader, reporting FormatMatch.HEURISTIC_MATCH
       if the check passes.

       The limits used by that check, of at most eight blocks in the
       first stage of the boot loader and of at least 32 distinct byte
       values in its first block, are arbitrary choices instead of
       documented properties of the format, so unusual dumps may not
       be detected.

       Unencrypted homebrew dumps, which start with zeros instead of
       an encrypted boot loader, cannot be detected heuristically and
       are only identified by their extension.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[AtariLynxHeaderless], file: ROBinary, size: int) -> bool:
        return _looks_like_lynx(file.read(1 + _LOADER_BLOCK_SIZE), size)


ATARI_LYNX: Final = CompoundROMFormat(
    name='Atari Lynx Cartridge Dump',
    id='atari-lynx',
    aliases=frozenset({
        'lynx',
    }),
    platform=PLATFORM,
    formats=(
        AtariLynxBLL,
        AtariLynxHeadered,
        AtariLynxLNX2,
        AtariLynxHeaderless,
    ),
)


#: The formats provided by this module.
FORMATS: Final = (
    ATARI_LYNX,
    AtariLynxBLL,
    AtariLynxHeadered,
    AtariLynxHeaderless,
    AtariLynxLNX2,
)
