# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Nintendo GameBoy ROMs.'''

from __future__ import annotations

import logging

from struct import Struct
from typing import TYPE_CHECKING, Final, Never

from ..base import RAMD5, FlatHeaderROM, FormatInfo, FormatMatch, HeaderField, HeaderFieldMeta, HeaderMeta, LibretroCRC, ROMHeader, parse_decode

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ...file import ROMFile

_logger: Final = logging.getLogger(__name__)


def _gb_validate_nintendo_logo(data: bytes, _: bytes) -> tuple[bool, str]:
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


def _gb_parse_game_title(data: bytes, _: bytes) -> tuple[str, list[HeaderField]]:
    '''Parse the game title in a GB/GBC header.

       The last byte represents GBC support status. If it’s 0x80,
       then both GBC and original GB are supported. If it’s 0xC0 then
       only GBC is supported. Otherwise only original GB is supported.

       If GBC is supported, then the title may be either 11 or 15
       characters eepending on how old the cartridge is.'''
    match data[-1]:
        case 0x80 | 0xC0:
            mfg_valid = False
            mfg_invalid_msg = ''
            parsed_mfg = parse_decode('ascii')(data[12:15], data)[0]

            if isinstance(parsed_mfg, str):
                mfg_valid = all([(x in range(0x41, 0x5B) or x in range(0x30, 0x3A)) for x in data[12:16]])

            if not mfg_valid:
                mfg_invalid_msg = 'Manufacturer code is not uppercase ASCII'

            headers = [
                HeaderField(
                    name='CGB',
                    raw=data[-1],
                    parsed='CGB and GB' if data[-1] == 0x80 else 'CGB Only',
                    valid=None,
                    validation_status='',
                ),
                HeaderField(
                    name='Manufacturer Code',
                    raw=data[12:16],
                    parsed=parsed_mfg,
                    valid=mfg_valid,
                    validation_status=mfg_invalid_msg,
                ),
            ]

            if any([x < 0x20 for x in data[11:15]]):
                v = data[0:11].decode('ascii').rstrip('\0 ')
            else:
                try:
                    v = data[0:15].decode('ascii').rstrip('\0 ')
                except UnicodeDecodeError:
                    v = data[0:11].decode('ascii').rstrip('\0 ')

            return (
                v,
                headers,
            )
        case _:
            return (
                data.decode('ascii').rstrip('\0 '),
                [
                    HeaderField(
                        name='CGB',
                        raw=data[-1],
                        parsed='Unsupported',
                        valid=None,
                        validation_status='',
                    ),
                ],
            )


def _gb_parse_cart_type(field: int, data: bytes) -> tuple[str, list[Never]]:
    '''Parse the cartridge type for a GB/GBC cartridge.'''
    match field:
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
            ret = f'Unknown ({field})'

    return (ret, [])


def _gb_parse_ram_size(field: int, _: bytes) -> tuple[int, list[Never]]:
    '''Parse the RAM size value for a GB/GBC game.'''
    match field:
        case 0x01:
            return (2 * 1024, [])
        case 0x02:
            return (8 * 1024, [])
        case 0x03:
            return (32 * 1024, [])
        case 0x04:
            return (128 * 1024, [])
        case 0x05:
            return (64 * 1024, [])
        case _:
            return (0, [])


def _gb_parse_dest_code(field: int, _: bytes) -> tuple[str, list[Never]]:
    '''Parse the destination code for a GB/GBC header.'''
    if field & 0x01 == 0:
        return ('Japan (and possibly overseas)', [])

    return ('Overseas only', [])


def gb_header_checksum(data: bytes) -> int:
    '''Compute the header checksum for a GB/GBC header.'''
    _logger.debug('Computing GameBoy cartridge header checksum.')
    csum = 0

    for i in range(0x34, 0x4d):
        csum = csum - data[i] - 1

    return csum & 0xff


def _gb_validate_header_checksum(csum: bytes, data: bytes) -> tuple[bool, str]:
    '''Validate the GB/GBC cartridge header checksum.'''
    actual = gb_header_checksum(data)

    if csum == actual:
        return (True, '')

    return (False, f'Invalid header checksum (expected: 0x{csum.hex()}, actual: {actual:#x})')


def gb_cart_checksum(rom: ROMFile) -> int:
    '''Compute the GB/GBC cartridge checksum for a ROMFile.'''
    _logger.debug('Computing GameBoy cartridge data checksum')
    cur = rom.tell()
    rom.seek(0)
    data = rom.read(0x014d)
    rom.seek(0x0150)
    data += rom.read()
    rom.seek(cur)

    return sum(list(data)) & 0xffff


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
        required=True,
        structure=Struct('>4s48s16s2sc4Bc2BH'),
        fields=(
            HeaderFieldMeta(name='Reset Vector'),
            HeaderFieldMeta(
                name='Nintendo Logo',
                validate=_gb_validate_nintendo_logo,
                must_validate=True,
            ),
            HeaderFieldMeta(
                name='Game Title',
                parse=_gb_parse_game_title,
            ),
            HeaderFieldMeta(
                name='Maunfacturer Code',
                auto_unpack=False,
            ),
            HeaderFieldMeta(
                name='CGB',
                auto_unpack=False,
            ),
            HeaderFieldMeta(
                name='New Licensee Code',
                parse=parse_decode('ascii'),
            ),
            HeaderFieldMeta(name='SGB'),
            HeaderFieldMeta(
                name='Cartridge Type',
                parse=_gb_parse_cart_type,
            ),
            HeaderFieldMeta(
                name='ROM Size',
                parse=lambda x, _: (32768 * (1 << x), [])
            ),
            HeaderFieldMeta(
                name='RAM Size',
                parse=_gb_parse_ram_size,
            ),
            HeaderFieldMeta(
                name='Destination Code',
                parse=_gb_parse_dest_code,
            ),
            HeaderFieldMeta(name='Old Licensee Code'),
            HeaderFieldMeta(name='ROM Version'),
            HeaderFieldMeta(
                name='Header Checksum',
                validate=_gb_validate_header_checksum,
                must_validate=True,
            ),
            HeaderFieldMeta(name='Global Checksum'),
        ),
        title_field='Game Title',
        version_field=None,
        rom_size_field='ROM Size',
    )


class GBHeaderValidator:
    '''Mixin class for validation of GameBoy headers.'''
    @staticmethod
    def _header_valid(header: ROMHeader, rom: ROMFile) -> bool | None:
        if rom.size != header.data_size:
            return False

        if gb_cart_checksum(rom) != header['Global Checksum']:
            return False

        return True


class GameBoy(GBHeaderValidator, FlatHeaderROM):
    '''Class for GameBoy format ROMs

       The smallest official GameBoy ROM size is 32 KiB.

       This class will reject GBC ROMs based on the value of the CGB
       flag in the header.'''
    META = FormatInfo(
        name='Nintendo Game Boy Cartridge Dump',
        id='gb',
        file_extensions=frozenset({'.gb', '.sgb'}),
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
        if headers[0]['CGB'] == 'CGB Only':
            return FormatMatch.BAD_STRUCTURE

        return result


class GameBoyColor(GBHeaderValidator, FlatHeaderROM):
    '''Class for GameBoyColor format ROMs

       The smallest official GameBoyColor ROM size is 32 KiB.

       This class will reject GB ROMs based on the value of the CGB
       flag in the header.'''
    META = FormatInfo(
        name='Nintendo Game Boy Color Cartridge Dump',
        id='gbc',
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


def _gba_validate_nintendo_logo(field: bytes, _: bytes) -> tuple[bool, str]:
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
    _logger.debug('Computing GameBoy Advance cartridge header checksum')
    csum = 0

    for i in range(0xa0, 0xbd):
        csum = (csum - data[i])

    csum = (csum - 0x19) & 0xff

    return csum


def _gba_validate_header_checksum(csum: int, data: bytes) -> tuple[bool, str]:
    '''Validate the GBA header checkum.'''
    actual = gba_header_checksum(data)

    if csum == actual:
        return (True, '')

    return (False, f'Invalid header checksum (expected: 0x{csum.to_bytes().hex()}, actual: {actual:#x})')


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
        required=True,
        structure=Struct('>4s156s12s4s2s1B1B1c7x1B1B2x'),
        fields=(
            HeaderFieldMeta(name='Reset Vector'),
            HeaderFieldMeta(
                name='Nintendo Logo',
                validate=_gba_validate_nintendo_logo,
                must_validate=True,
            ),
            HeaderFieldMeta(
                name='Game Title',
                parse=parse_decode('ascii'),
            ),
            HeaderFieldMeta(
                name='Game Code',
                parse=parse_decode('ascii'),
            ),
            HeaderFieldMeta(
                name='Maker Code',
                parse=parse_decode('ascii'),
            ),
            HeaderFieldMeta(
                name='Fixed Flag',
                validate=lambda x, _: (True, '') if x == 0x96 else (False, 'Invalid magic number'),
                must_validate=True,
            ),
            HeaderFieldMeta(name='Main Unit Code'),
            HeaderFieldMeta(name='Device Type'),
            HeaderFieldMeta(name='ROM Version'),
            HeaderFieldMeta(
                name='Header Checksum',
                validate=_gba_validate_header_checksum,
                must_validate=True,
            ),
        ),
        title_field='Game Title',
        version_field=None,
        rom_size_field=None,
    )


class GameBoyAdvance(FlatHeaderROM):
    '''Class for GameBoy Advance format ROMs.

       GBA ROMs have a mandatory 196 byte header starting at the beginning
       of the ROM file.

       Most commercial ROM images are at least 512 KiB in size, though
       in theory it’s possible for a valid ROM image to be much
       smaller. The class limits things to at least 4 KiB, but it’s
       technically possible to have an even smaller ROM file (though
       you couldn’t do much with it).'''
    META = FormatInfo(
        name='Nintendo Game Boy Advance Cartridge Dump',
        id='gba',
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
