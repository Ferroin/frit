# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Nintendo GameBoy ROMs.'''

from __future__ import annotations

import logging

from typing import TYPE_CHECKING, Final, cast

from ..base import RAMD5, CompoundROMFormat, FlatHeaderROM, FormatInfo, FormatMatch, LibretroCRC
from ..header import HeaderDataMeta, HeaderFieldMap, HeaderFieldMeta, HeaderMeta, ROMHeader, parse_decode
from ...util import file_size

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ...file import ROMFile
    from ...types.file import ROBinaryFile

_logger: Final = logging.getLogger(__name__)


def _gb_validate_nintendo_logo(data: bytes, _data: bytes, _file: ROBinaryFile) -> tuple[bool, str]:
    '''Validate the Nintendo Logo in a GB/GBC header.

       This only checks the first half of the logo, just like the actual
       GBC firmware does.'''
    GB_NINTENDO_LOGO_FIRST_HALF: Final = bytes([
        0xce, 0xed, 0x66, 0x66, 0xcc, 0x0d, 0x00, 0x0b,
        0x03, 0x73, 0x00, 0x83, 0x00, 0x0c, 0x00, 0x0d,
        0x00, 0x08, 0x11, 0x1f, 0x88, 0x89, 0x00, 0x0e,
    ])

    if data[0:24] == GB_NINTENDO_LOGO_FIRST_HALF:
        return (True, '')

    return (False, 'Nintendo Logo data is invalid')


def _gb_parse_game_title(fields: HeaderFieldMap, _data: bytes, _file: ROBinaryFile) -> str:
    '''Parse the game title in a GB/GBC header.

       The last byte represents GBC support status. If it’s 0x80,
       then both GBC and original GB are supported. If it’s 0xC0 then
       only GBC is supported. Otherwise only original GB is supported.

       If GBC is supported, then the title may be either 11 or 15
       characters depending on how old the cartridge is.'''
    assert isinstance(fields['Game Title'], bytes)
    assert isinstance(fields['Manufacturer Code'], bytes)
    assert isinstance(fields['CGB'], int)

    match fields['CGB']:
        case 0x80 | 0xc0:
            if all([(x in range(0x41, 0x5B) or x in range(0x30, 0x3A)) for x in fields['Manufacturer Code']]):
                try:
                    return (fields['Game Title'] + fields['Manufacturer Code']).decode('ascii').rstrip('\0 ')
                except UnicodeDecodeError:
                    return fields['Game Title'].decode('ascii').rstrip('\0 ')
            else:
                return fields['Game Title'].decode('ascii').rstrip('\0 ')
        case _:
            try:
                return (
                    fields['Game Title'] +
                    fields['Manufacturer Code'] +
                    fields['CGB'].to_bytes(1, byteorder='big')
                ).decode('ascii').rstrip('\0 ')
            except UnicodeDecodeError:
                try:
                    return (fields['Game Title'] + fields['Manufacturer Code']).decode('ascii').rstrip('\0 ')
                except UnicodeDecodeError:
                    return fields['Game Title'].decode('ascii').rstrip('\0 ')


def _gb_parse_manufacturer_code(fields: HeaderFieldMap, _data: bytes, _file: ROBinaryFile) -> str | bytes:
    '''Parse the manufacturer code for a GB/GBC header.'''
    assert isinstance(fields['Manufacturer Code'], bytes)
    assert isinstance(fields['CGB'], int)

    if bool(fields['CGB'] & 0x80) and all([(x in range(0x41, 0x5B) or x in range(0x30, 0x3A)) for x in fields['Manufacturer Code']]):
        return fields['Manufacturer Code'].decode('ascii')

    return fields['Manufacturer Code']


def _gb_parse_cgb_flag(fields: HeaderFieldMap, _data: bytes, _file: ROBinaryFile) -> str:
    '''Parse the CGB flag in a GB/GBC header.'''
    assert isinstance(fields['CGB'], int)

    match fields['CGB']:
        case 0x80:
            return 'Supported'
        case 0xC0:
            return 'CGB Only'
        case 0x00:
            return 'Unsupported'
        case cgb if cgb in range(0x20, 0x7F):
            return 'Unsupported'
        case _:
            return f'Unknown (0x{fields["CGB"]:20X})'


def _gb_parse_cart_type(fields: HeaderFieldMap, data: bytes, _file: ROBinaryFile) -> str:
    '''Parse the cartridge type for a GB/GBC cartridge.'''
    assert isinstance(fields['Cartridge Type'], int)

    match fields['Cartridge Type']:
        case 0x00 if data[0x48] == 0 and data[0x34:0x3F] in {b'WISDOM TREE', b'WISDOM\0TREE'}:
            ret = 'Wisdom Tree'
        case 0x00:
            ret = 'ROM Only'
        case 0x01:
            ret = 'MBC1'
        case 0x02:
            ret = 'MBC1+RAM'
        case 0x03:
            ret = 'MBC1+RAM+Battery'
        case 0x05:
            ret = 'MBC2'
        case 0x06:
            ret = 'MBC2+Battery'
        case 0x08:
            ret = 'ROM+RAM'
        case 0x09:
            ret = 'ROM+RAM+Battery'
        case 0x0b:
            ret = 'MMM01'
        case 0x0c:
            ret = 'MMM01+RAM'
        case 0x0d:
            ret = 'MMM01+RAM+Battery'
        case 0x0f:
            ret = 'MBC3+RTC+Battery'
        case 0x10:
            ret = 'MBC3+RTC+RAM+Battery'
        case 0x11:
            ret = 'MBC3'
        case 0x12:
            ret = 'MBC3+Battery'
        case 0x13:
            ret = 'MBC3+RAM+Battery'
        case 0x19:
            ret = 'MBC5'
        case 0x1a:
            ret = 'MBC5+RAM'
        case 0x1b if data[0x4a] == 0xe1:
            ret = 'EMS Multicart'
        case 0x1b:
            ret = 'MBC5+RAM+Battery'
        case 0x1c:
            ret = 'MBC5+Rumble'
        case 0x1d:
            ret = 'MBC5+Rumble+RAM'
        case 0x1e:
            ret = 'MBC5+Rumble+RAM+Battery'
        case 0x20:
            ret = 'MBC6'
        case 0x22:
            ret = 'MBC7+Sensor+Rumble+RAM+Battery'
        case 0xbe:
            ret = 'Bung Multicart'
        case 0xc0 if data[0x4a] == 0xd1:
            ret = 'Wisdom Tree'
        case 0xfc:
            ret = 'Pocket Camera'
        case 0xfd:
            ret = 'Bandai TAMA5'
        case 0xfe:
            ret = 'HuC3'
        case 0xff:
            ret = 'HuC1+RAM+Battery'
        case _:
            ret = f'Unknown ({fields["Cartridge Type"]})'

    return ret


def _gb_validate_rom_size(value: int, _data: bytes, file: ROBinaryFile) -> tuple[bool, str]:
    '''Validate the ROM size for a GB/GBC game.'''
    actual = file_size(file)

    if actual == value:
        return (True, '')

    return (False, f'ROM size does not match file size (actual: {actual}, expected: {value})')


def _gb_parse_ram_size(fields: HeaderFieldMap, _data: bytes, _file: ROBinaryFile) -> int:
    '''Parse the RAM size value for a GB/GBC game.'''
    assert isinstance(fields['RAM Size'], int)

    match fields['RAM Size']:
        case 0x01:
            return 2 * 1024
        case 0x02:
            return 8 * 1024
        case 0x03:
            return 32 * 1024
        case 0x04:
            return 128 * 1024
        case 0x05:
            return 64 * 1024
        case _:
            return 0


def _gb_parse_dest_code(fields: HeaderFieldMap, _data: bytes, _file: ROBinaryFile) -> str:
    '''Parse the destination code for a GB/GBC header.'''
    assert isinstance(fields['Destination Code'], int)

    if fields['Destination Code'] & 0x01 == 0:
        return 'Japan (and possibly overseas)'

    return 'Overseas only'


def gb_header_checksum(data: bytes) -> int:
    '''Compute the header checksum for a GB/GBC header.'''
    _logger.info('Computing GameBoy cartridge header checksum.')
    csum = 0

    for i in range(0x34, 0x4d):
        csum = csum - data[i] - 1

    return csum & 0xff


def _gb_validate_header_checksum(csum: int, data: bytes, _file: ROBinaryFile) -> tuple[bool, str]:
    '''Validate the GB/GBC cartridge header checksum.'''
    actual = gb_header_checksum(data)

    if csum == actual:
        return (True, '')

    return (False, f'Invalid header checksum (expected: {csum:#40x}, actual: {actual:#40x})')


def gb_cart_checksum(rom: ROBinaryFile) -> int:
    '''Compute the GB/GBC cartridge checksum for a ROMFile.'''
    _logger.info('Computing GameBoy cartridge data checksum')
    cur = rom.tell()
    rom.seek(0)
    data = rom.read(0x014d)
    rom.seek(0x0150)
    data += rom.read()
    rom.seek(cur)

    return sum(list(data)) & 0xffff


def _gb_validate_cart_checksum(csum: int, data: bytes, file: ROBinaryFile) -> tuple[bool, str]:
    '''Validate the GB/GBC cartridge header checksum.'''
    cur = file.tell()
    file.seek(0, 0)
    actual = gb_cart_checksum(file)
    file.seek(cur, 0)

    if csum == actual:
        return (True, '')

    return (False, f'Invalid cartridge checksum (expected: {csum:#40x}, actual: {actual:#40x})')


class GBHeader(ROMHeader):
    '''Class for GameBoy and GameBoyColor ROM headers.

       GameBoy and GameBoy Color games include a header block 0x50 bytes
       long starting at offset 0x0100 within the file.

       This header consists of:

       - 4 bytes for the reset vector (many games use the same value here,
         but not all do).
       - 48 bytes for the Nintendo Logo. This is checked by the boot ROM,
         though GBC hardware only checks the first 24 bytes.
       - 16 bytes used for the game title and other info:
           - If byte 16 is not 0x80 or 0xC0, it’s a GB game and the
             full 16 bytes is the title.
           - If byte 16 is 0x80 or 0xC0, it’s a GBC game and only the
             first 11 or 15 bytes is the title. If the title is only 11
             bytes, then bytes 11-14 are a manufacturer code.
       - 2 bytes for a licensee code.
       - 1 byte indicating SGB support.
       - 1 byte indicating cartridge type.
       - 1 byte indicating ROM size.
       - 1 byte indicating cartridge RAM size.
       - 1 byte indicating non-Japanese games.
       - 1 byte for a licensee code. This will be 0x33 if the earlier
         2 bytes are to be used.
       - 1 byte for a mask ROM version number.
       - 1 byte for a header checksum.
       - 2 bytes for a ROM checksum (excluding the header, not checked
         by the boot ROM).

       When validating the header, this class checks that:

       - The header is exactly 0x50 bytes long.
       - The first 24 bytes of the Nintendo logo at offset 0x04 are correct.
       - The header checksum is correct.'''
    META = HeaderMeta(
        name='Game Boy / Game Boy Color cartridge header',
        offset=0x0100,
        size=0x50,
        little_endian=False,
        required=True,
        fields=(
            HeaderFieldMeta(
                name='Reset Vector',
                fmt='4s',
            ),
            HeaderFieldMeta(
                name='Nintendo Logo',
                fmt='48s',
            ),
            HeaderFieldMeta(
                name='Game Title',
                fmt='11s',
            ),
            HeaderFieldMeta(
                name='Manufacturer Code',
                fmt='4s',
            ),
            HeaderFieldMeta(
                name='CGB',
                fmt='B',
            ),
            HeaderFieldMeta(
                name='New Licensee Code',
                fmt='2s',
            ),
            HeaderFieldMeta(
                name='SGB',
                fmt='B',
            ),
            HeaderFieldMeta(
                name='Cartridge Type',
                fmt='B',
            ),
            HeaderFieldMeta(
                name='ROM Size',
                fmt='B',
            ),
            HeaderFieldMeta(
                name='RAM Size',
                fmt='B',
            ),
            HeaderFieldMeta(
                name='Destination Code',
                fmt='B',
            ),
            HeaderFieldMeta(
                name='Old Licensee Code',
                fmt='B',
            ),
            HeaderFieldMeta(
                name='ROM Version',
                fmt='B',
            ),
            HeaderFieldMeta(
                name='Header Checksum',
                fmt='B',
            ),
            HeaderFieldMeta(
                name='Global Checksum',
                fmt='H',
            ),
        ),
        data=(
            HeaderDataMeta(
                name='Reset Vector',
            ),
            HeaderDataMeta(
                name='Nintendo Logo',
                validate=_gb_validate_nintendo_logo,
                must_validate=True,
            ),
            HeaderDataMeta(
                name='Game Title',
                parse=_gb_parse_game_title,
            ),
            HeaderDataMeta(
                name='Manufacturer Code',
                parse=_gb_parse_manufacturer_code,
                validate=lambda x, _1, _2: (True, '') if isinstance(x, str) else (False, 'Manufacturer code is not ASCII'),
            ),
            HeaderDataMeta(
                name='CGB',
                parse=_gb_parse_cgb_flag,
            ),
            HeaderDataMeta(
                name='New Licensee Code',
                parse=parse_decode('ascii', 'New Licensee Code'),
            ),
            HeaderDataMeta(
                name='SGB',
                parse=lambda x, _1, _2: 'Supported' if x['SGB'] == 0x03 else 'Unsupported',
            ),
            HeaderDataMeta(
                name='Cartridge Type',
                parse=_gb_parse_cart_type,
            ),
            HeaderDataMeta(
                name='ROM Size',
                parse=lambda x, _1, _2: 32768 * (1 << cast(int, x['ROM Size'])),
                validate=_gb_validate_rom_size,
            ),
            HeaderDataMeta(
                name='RAM Size',
                parse=_gb_parse_ram_size,
            ),
            HeaderDataMeta(
                name='Destination Code',
            ),
            HeaderDataMeta(
                name='Old Licensee Code',
            ),
            HeaderDataMeta(
                name='ROM Version',
            ),
            HeaderDataMeta(
                name='Header Checksum',
                validate=_gb_validate_header_checksum,
                must_validate=True,
            ),
            HeaderDataMeta(
                name='Global Checksum',
                validate=_gb_validate_cart_checksum,
            ),
        ),
    )


class GameBoyCGBUnsupported(FlatHeaderROM):
    '''Class for GameBoy format ROMs that only support original hardware.'''
    META = FormatInfo(
        name='Nintendo Game Boy Cartridge Dump (CGB Unsupported)',
        id='nintendo-gameboy-cgb-unsupported',
        aliases=frozenset({
            'gameboy-cgb-unsupported',
            'gb-cgb-unsupported',
        }),
        file_extensions=frozenset({
            '.gb',
            '.sgb',
        }),
        preferred_file_extension='.gb',
        bin_valid=False,
        platform='Nintendo Game Boy',
        minimum_size=32 * 1024,
        headers=(
            GBHeader,
        ),
        ra_hash=RAMD5,
        lr_crc=LibretroCRC,
    )


class GameBoyCGBSupported(FlatHeaderROM):
    '''Class for GameBoy format ROMs with GameBoy Color support.'''
    META = FormatInfo(
        name='Nintendo Game Boy Cartridge Dump (CGB Supported)',
        id='nintendo-gameboy-cgb-supported',
        aliases=frozenset({
            'gameboy-cgb-supported',
            'gb-cgb-supported',
        }),
        file_extensions=frozenset({
            '.gb',
            '.gbc',
            '.sgb',
        }),
        preferred_file_extension='.gb',
        bin_valid=False,
        platform='Nintendo Game Boy',
        minimum_size=32 * 1024,
        headers=(
            GBHeader,
        ),
        ra_hash=RAMD5,
        lr_crc=LibretroCRC,
    )

    @classmethod
    def _extra_match_checks(
        cls: type[FlatHeaderROM],
        headers: Sequence[ROMHeader],
        rom: ROMFile,
        result: FormatMatch
    ) -> FormatMatch:
        if headers[0]['CGB'].value != 'Supported':
            return FormatMatch.BAD_STRUCTURE

        return result


GameBoy: Final = CompoundROMFormat(
    name='Nintendo Game Boy Cartridge Dump',
    id='nintendo-gameboy',
    aliases=frozenset({
        'gameboy',
        'gb',
    }),
    preferred_file_extension='.gb',
    platform='Nintendo Game Boy',
    formats=(
        GameBoyCGBSupported,
        GameBoyCGBUnsupported,
    ),
)


class GameBoyColor(FlatHeaderROM):
    '''Class for GameBoyColor format ROMs'''
    META = FormatInfo(
        name='Nintendo Game Boy Color Cartridge Dump',
        id='nintendo-gameboy-color',
        aliases=frozenset({
            'cgb',
            'gameboy-color',
            'gbc',
        }),
        file_extensions=frozenset({'.gbc'}),
        preferred_file_extension='.gbc',
        bin_valid=False,
        platform='Nintendo Game Boy Color',
        minimum_size=32 * 1024,
        headers=(
            GBHeader,
        ),
        ra_hash=RAMD5,
        lr_crc=LibretroCRC,
    )

    @classmethod
    def _extra_match_checks(
        cls: type[FlatHeaderROM],
        headers: Sequence[ROMHeader],
        rom: ROMFile,
        result: FormatMatch
    ) -> FormatMatch:
        if headers[0]['CGB'] == 'Unsupported':
            return FormatMatch.BAD_STRUCTURE

        return result


def _gba_validate_nintendo_logo(field: bytes, _data: bytes, _file: ROBinaryFile) -> tuple[bool, str]:
    '''Check the Nintendo logo for a GBA cartridge header.

       The logo itself is 156 bytes of Huffman encoded data without the
       compression header and with four specific bits that are variable:

       - Bit 7 of byte 0x98.
       - Bit 2 of byte 0x98.
       - Bit 1 of byte 0x9a.
       - Bit 0 of byte 0x9a.

       This function checks for all possible combinations of those
       four bits.'''
    valid = True

    # First line starts at actual offset 0x04
    if field[0x00:0x98] != bytes([
        0x24, 0xff, 0xae, 0x51, 0x69, 0x9a, 0xa2, 0x21, 0x3d, 0x84, 0x82, 0x0a,
        0x84, 0xe4, 0x09, 0xad, 0x11, 0x24, 0x8b, 0x98, 0xc0, 0x81, 0x7f, 0x21, 0xa3, 0x52, 0xbe, 0x19,
        0x93, 0x09, 0xce, 0x20, 0x10, 0x46, 0x4a, 0x4a, 0xf8, 0x27, 0x31, 0xec, 0x58, 0xc7, 0xe8, 0x33,
        0x82, 0xe3, 0xce, 0xbf, 0x85, 0xf4, 0xdf, 0x94, 0xce, 0x4b, 0x09, 0xc1, 0x94, 0x56, 0x8a, 0xc0,
        0x13, 0x72, 0xa7, 0xfc, 0x9f, 0x84, 0x4d, 0x73, 0xa3, 0xca, 0x9a, 0x61, 0x58, 0x97, 0xa3, 0x27,
        0xfc, 0x03, 0x98, 0x76, 0x23, 0x1d, 0xc7, 0x61, 0x03, 0x04, 0xae, 0x56, 0xbf, 0x38, 0x84, 0x00,
        0x40, 0xa7, 0x0e, 0xfd, 0xff, 0x52, 0xfe, 0x03, 0x6f, 0x95, 0x30, 0xf1, 0x97, 0xfb, 0xc0, 0x85,
        0x60, 0xd6, 0x80, 0x25, 0xa9, 0x63, 0xbe, 0x03, 0x01, 0x4e, 0x38, 0xe2, 0xf9, 0xa2, 0x34, 0xff,
        0xbb, 0x3e, 0x03, 0x44, 0x78, 0x00, 0x90, 0xcb, 0x88, 0x11, 0x3a, 0x94, 0x65, 0xc0, 0x7c, 0x63,
        0x87, 0xf0, 0x3c, 0xaf, 0xd6, 0x25, 0xe4, 0x8b, 0x38, 0x0a, 0xac, 0x72,
    ]):
        valid = False

    if field[0x98] not in {
        0x21, 0x23, 0xa1, 0xa3
    }:
        valid = False

    if field[0x99] != 0xd4:
        valid = False

    if field[0x9a] not in {
        0xf8, 0xf9, 0xfa, 0xfb,
    }:
        valid = False

    if field[0x9b] != 0x07:
        valid = False

    if not valid:
        return (False, 'Nintendo Logo data is invalid')

    return (True, '')


def gba_header_checksum(data: bytes) -> int:
    '''Calculate the GBA header checksum of the given data.'''
    _logger.info('Computing GameBoy Advance cartridge header checksum')
    csum = 0

    for i in range(0xa0, 0xbd):
        csum = (csum - data[i])

    csum = (csum - 0x19) & 0xff

    return csum


def _gba_validate_header_checksum(csum: int, data: bytes, _file: ROBinaryFile) -> tuple[bool, str]:
    '''Validate the GBA header checkum.'''
    actual = gba_header_checksum(data)

    if csum == actual:
        return (True, '')

    return (False, f'Invalid header checksum (expected: {csum:#X}, actual: {actual:#X})')


class GBAHeader(ROMHeader):
    '''Class for GameBoy Advance ROM headers.

       GameBoy Advance games include a 196 byte header starting at the
       beginning of the ROM.

       This header consists of:

       - 4 bytes for the reset vector (many games use the same value here,
         but not all do).
       - 156 bytes for the Nintendo Logo. This is checked by the boot ROM,
         though certain bits in bytes 0x9C and 0x9E are variable.
       - 12 bytes for the game title.
       - 4 bytes for the game code (a unique ID for the game itself).
       - 2 bytes for the maker code
       - 1 byte with a fixed value of 0x96.
       - 1 byte indicating the minimum required hardware revision.
       - 1 byte indicating the device type.
       - 7 reserved bytes which must be 0x00.
       - 1 byte for software version number.
       - 1 byte for a header checksum.
       - 2 reserved bytes which must be 0x00.

       When validating the header, this class checks that:

       - The header is exactly 0xBF bytes long.
       - The Nintendo logo at offset 0x04 is correct.
       - The fixed value byte at offset 0xb2 has a value of 0x96.
       - The header checksum is correct.'''
    META = HeaderMeta(
        name='Game Boy Advance cartridge header',
        offset=0,
        size=192,
        little_endian=False,
        required=True,
        fields=(
            HeaderFieldMeta(
                name='Reset Vector',
                fmt='4s',
            ),
            HeaderFieldMeta(
                name='Nintendo Logo',
                fmt='156s',
            ),
            HeaderFieldMeta(
                name='Game Title',
                fmt='12s',
            ),
            HeaderFieldMeta(
                name='Game Code',
                fmt='4s',
            ),
            HeaderFieldMeta(
                name='Manufacturer Code',
                fmt='2s',
            ),
            HeaderFieldMeta(
                name='Fixed Flag',
                fmt='B',
            ),
            HeaderFieldMeta(
                name='Main Unit Code',
                fmt='B',
            ),
            HeaderFieldMeta(
                name='Device Type',
                fmt='B',
            ),
            HeaderFieldMeta(
                name='Padding 1',
                fmt='7s',
            ),
            HeaderFieldMeta(
                name='ROM Version',
                fmt='B',
            ),
            HeaderFieldMeta(
                name='Header Checksum',
                fmt='B',
            ),
            HeaderFieldMeta(
                name='Padding 2',
                fmt='2s',
            ),
        ),
        data=(
            HeaderDataMeta(
                name='Reset Vector',
            ),
            HeaderDataMeta(
                name='Nintendo Logo',
                validate=_gba_validate_nintendo_logo,
                must_validate=True,
            ),
            HeaderDataMeta(
                name='Game Title',
                parse=parse_decode('ascii', 'Game Title'),
            ),
            HeaderDataMeta(
                name='Game Code',
                parse=parse_decode('ascii', 'Game Code'),
            ),
            HeaderDataMeta(
                name='Manufacturer Code',
                parse=parse_decode('ascii', 'Manufacturer Code'),
            ),
            HeaderDataMeta(
                name='Fixed Flag',
                validate=lambda x, _1, _2: (True, '') if x == 0x96 else (False, 'Fixed flag at 0xB2 is not valid'),
                must_validate=True,
            ),
            HeaderDataMeta(
                name='Main Unit Code',
            ),
            HeaderDataMeta(
                name='Device Type',
            ),
            HeaderDataMeta(
                name='ROM Version',
            ),
            HeaderDataMeta(
                name='Header Checksum',
                validate=_gba_validate_header_checksum,
                must_validate=True,
            ),
        ),
    )


class GameBoyAdvance(FlatHeaderROM):
    '''Class for GameBoy Advance format ROMs.

       GBA ROMs have a mandatory 192 byte header starting at the beginning
       of the ROM file.

       Most commercial ROM images are at least 512 KiB in size, though
       in it’s possible for a valid ROM image to be much smaller. The
       class limits things to at least 4 KiB, but it’s technically
       possible to have an even smaller ROM file (though you couldn’t
       do much with it).'''
    META = FormatInfo(
        name='Nintendo Game Boy Advance Cartridge Dump',
        id='nintendo-gameboy-advance',
        aliases=frozenset({
            'agb',
            'gameboy-advance',
            'gba',
        }),
        file_extensions=frozenset({'.gba', '.agb'}),
        preferred_file_extension='.gba',
        bin_valid=False,
        platform='Nintendo Game Boy Advance',
        minimum_size=4 * 1024,
        headers=(
            GBAHeader,
        ),
        ra_hash=RAMD5,
        lr_crc=LibretroCRC,
    )

    @staticmethod
    def _header_valid(header: ROMHeader, rom: ROMFile) -> bool:
        '''Header validity is an implicit part of the checks done when loading the header.'''
        return True
