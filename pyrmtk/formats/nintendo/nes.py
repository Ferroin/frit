# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Nintendo Entertainment System ROMs.'''

from __future__ import annotations

import logging
import re

from typing import TYPE_CHECKING, Final

from ..base import BaseROM, CompoundROMFormat, FlatHeaderROM, FormatConverter, FormatInfo, LibretroCRC, RAHeaderlessMD5, convert_strip_header
from ..header import (FixedHeaderFieldMeta, FixedHeaderMeta, HeaderDataMeta, HeaderFieldMap, HeaderFieldValue,
                      HeaderSubFieldMeta, ROMHeader, parse_direct, simple_parser, validate_via_header_regex)
from ...types.format import FormatMatch
from ...util import file_size

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from ...file import ROMFile
    from ...types.file import ROBinaryFile
    from ...types.info import infoprop

_logger: Final = logging.getLogger(__name__)

INES_HEADER_REGEX: Final = re.compile(rb'''
NES\x1a # Header magic number
.{12}   # Header fields
''', re.VERBOSE | re.DOTALL)


def __is_nes2(fields: HeaderFieldMap, data: bytes, file: ROBinaryFile) -> bool:
    '''Check if a header appears to be in NES 2.0 format.

       This verifies that bits 2-3 of byte 8 of the header are correct
       (they should have a value of 2) and that the file size is at
       least as large as the decoded PRG ROM and CHR ROM sizes indicate
       it should be.'''
    assert isinstance(fields['Flags 6'], dict)
    assert isinstance(fields['Flags 6']['512-Byte Trainer at 0x7000'], bool)
    assert isinstance(fields['Flags 7'], dict)
    assert isinstance(fields['Flags 7']['NES 2.0 Identifier'], int)
    assert isinstance(fields['PRG ROM Size'], int)
    assert isinstance(fields['CHR ROM Size'], int)
    assert isinstance(fields['PRG/CHR ROM Size MSB'], dict)
    assert isinstance(fields['PRG/CHR ROM Size MSB']['PRG ROM Size MSB'], int)
    assert isinstance(fields['PRG/CHR ROM Size MSB']['CHR ROM Size MSB'], int)

    actual_sz = file_size(file)
    expected_sz = 16

    if fields['Flags 6']['512-Byte Trainer at 0x7000']:
        expected_sz += 512

    expected_sz += __compute_nes2_rom_size(
        value=fields['PRG ROM Size'],
        msn=fields['PRG/CHR ROM Size MSB']['PRG ROM Size MSB'],
        mult=0x4000,
    )

    expected_sz += __compute_nes2_rom_size(
        value=fields['CHR ROM Size'],
        msn=fields['PRG/CHR ROM Size MSB']['CHR ROM Size MSB'],
        mult=0x2000,
    )

    return (fields['Flags 7']['NES 2.0 Identifier'] == 0x2 and actual_sz >= expected_sz)


def __parse_nes2_exp_size(value: int) -> int:
    '''Parse a NES 2.0 style exponential size value.'''
    mult = (value & 0x3) * 2 - 1
    exp = (value ^ 0x3) >> 2

    return int((2 ** exp) * mult)


def __compute_nes2_rom_size(value: int, msn: int, mult: int) -> int:
    '''Compute the expected ROM size value for an NES 2.0 style header.'''
    if msn != 0xf:
        val = value
        val += (msn << 8)
        return (mult * val)
    else:
        return __parse_nes2_exp_size(value)


def _parse_require_nes2(
    field: str,
    subfield: str | None = None,
) -> Callable[[HeaderFieldMap, bytes, int, ROBinaryFile], infoprop]:
    '''Parse a given field only if the header is a NES 2.0 header.'''
    def f(fields: HeaderFieldMap, data: bytes, _offset: int, file: ROBinaryFile) -> None | HeaderFieldValue:
        if not __is_nes2(fields, data, file):
            return None

        raw = fields[field]

        if subfield is not None:
            assert isinstance(raw, dict)
            raw = raw[subfield]

        assert not isinstance(raw, dict)
        assert not isinstance(raw, list)
        return raw

    return f


def _parse_nes2_shift_count(
    field: str,
    subfield: str,
) -> Callable[[HeaderFieldMap, bytes, int, ROBinaryFile], infoprop]:
    '''Parse a shift-count encoded NES 2.0 value.'''
    def f(fields: HeaderFieldMap, data: bytes, _offset: int, file: ROBinaryFile) -> None | HeaderFieldValue:
        if not __is_nes2(fields, data, file):
            return None

        raw = fields[field]

        assert isinstance(raw, dict)
        raw = raw[subfield]

        assert isinstance(raw, int)
        return 64 << raw

    return f


def _parse_prg_rom_size(fields: HeaderFieldMap, data: bytes, _offset: int, file: ROBinaryFile) -> int:
    '''Parse the PRG ROM size.'''
    assert isinstance(fields['PRG ROM Size'], int)
    assert isinstance(fields['PRG/CHR ROM Size MSB'], dict)
    assert isinstance(fields['PRG/CHR ROM Size MSB']['PRG ROM Size MSB'], int)

    if __is_nes2(fields, data, file):
        return __compute_nes2_rom_size(
            value=fields['PRG ROM Size'],
            msn=fields['PRG/CHR ROM Size MSB']['PRG ROM Size MSB'],
            mult=0x4000,
        )
    else:
        return (0x4000 * fields['PRG ROM Size'])


def _parse_chr_rom_size(fields: HeaderFieldMap, data: bytes, _offset: int, file: ROBinaryFile) -> int:
    '''Parse the CHR ROM size.'''
    assert isinstance(fields['CHR ROM Size'], int)
    assert isinstance(fields['PRG/CHR ROM Size MSB'], dict)
    assert isinstance(fields['PRG/CHR ROM Size MSB']['CHR ROM Size MSB'], int)

    if __is_nes2(fields, data, file):
        return __compute_nes2_rom_size(
            value=fields['CHR ROM Size'],
            msn=fields['PRG/CHR ROM Size MSB']['CHR ROM Size MSB'],
            mult=0x2000,
        )
    else:
        return (0x2000 * fields['CHR ROM Size'])


def _parse_mapper_id(fields: HeaderFieldMap, data: bytes, _offset: int, file: ROBinaryFile) -> int:
    '''Parse the Mapper ID.'''
    assert isinstance(fields['Flags 6'], dict)
    assert isinstance(fields['Flags 6']['Mapper ID Low Nybble'], int)
    assert isinstance(fields['Flags 7'], dict)
    assert isinstance(fields['Flags 7']['Mapper ID Mid Nybble'], int)
    assert isinstance(fields['Mapper/Submapper'], dict)
    assert isinstance(fields['Mapper/Submapper']['Mapper ID High Nybble'], int)

    if __is_nes2(fields, data, file):
        return (
            fields['Flags 6']['Mapper ID Low Nybble'] +
            (fields['Flags 7']['Mapper ID Mid Nybble'] << 4) +
            (fields['Mapper/Submapper']['Mapper ID High Nybble'] << 8)
        )
    elif data[12:16] == b'\0\0\0\0':
        return (
            fields['Flags 6']['Mapper ID Low Nybble'] +
            (fields['Flags 7']['Mapper ID Mid Nybble'] << 4)
        )
    else:
        return fields['Flags 6']['Mapper ID Low Nybble']


def _parse_console_type(fields: HeaderFieldMap, data: bytes, _offset: int, file: ROBinaryFile) -> str:
    '''Parse the Console Type fields.'''
    assert isinstance(fields['Flags 7'], dict)
    assert isinstance(fields['Flags 7']['Console Type'], int)
    assert isinstance(fields['Extended Console Type'], int)

    match fields['Flags 7']['Console Type']:
        case 0x0:
            return 'Nintendo Entertainment System/Family Computer'
        case 0x2:
            return 'Nintendo PlayChoice 10'
        case 0x1:
            if not __is_nes2(fields, data, file):
                return 'Nintendo Vs. System'

            ppu_id = fields['Extended Console Type'] & 0xf
            hw_id = fields['Extended Console Type'] >> 4

            ret = 'Nintendo Vs. '

            match hw_id:
                case 0x0:
                    ret += 'Unisystem (normal)'
                case 0x1:
                    ret += 'Unisystem (RBI Baseball protection)'
                case 0x2:
                    ret += 'Unisystem (TKO Boxing protection)'
                case 0x3:
                    ret += 'Unisystem (Super Xevious protection)'
                case 0x4:
                    ret += 'Unisystem (Vs. Ice Climber Japan protection)'
                case 0x5:
                    ret += 'Dual System (normal)'
                case 0x6:
                    ret += 'Dual System (Raid on Bungeling Bay protection)'
                case _:
                    ret = 'System (Unknown Variant {hw_id:#X})'

            ret += ' with '

            match ppu_id:
                case 0x0:
                    ret += 'RP2C02/RP2C03 PPU'
                case 0x2 | 0x3 | 0x4 | 0x5:
                    ret += f'RP2C04-000{ppu_id - 1} PPU'
                case 0x8 | 0x9 | 0xA | 0xB:
                    ret += f'RP2C05-0{ppu_id - 7} PPU'
                case _:
                    ret += 'Unknown PPU ({ppu_id:#X})'

            return ret
        case 0x3:
            if not __is_nes2(fields, data, file):
                return 'Unknown (NES 2.0 extended console in iNES header)'

            match fields['Extended Console Type'] & 0xf:
                case 0x0:
                    return 'Nintendo Entertainment System/Family Computer'
                case 0x1:
                    return 'Nintendo Vs. System'
                case 0x2:
                    return 'Nintendo PlayChoice 10'
                case 0x3:
                    return 'Famicom Clone with CPU Decimal Mode'
                case 0x4:
                    return 'Nintendo Entertainment System/Family Computer with EPSM or plug-through cartridge'
                case 0x5:
                    return 'V.R. Technology VT01 with red/cyan STN palette'
                case 0x6:
                    return 'V.R. Technology VT02'
                case 0x7:
                    return 'V.R. Technology VT03'
                case 0x8:
                    return 'V.R. Technology VT09'
                case 0x9:
                    return 'V.R. Technology VT32'
                case 0xA:
                    return 'V.R. Technology VT369'
                case 0xB:
                    return 'UMC UM6578'
                case 0xC:
                    return 'Famicom Network System'
                case _:
                    return f'Unknown ({fields["Extended Console Type"] & 0xf:#X})'

        case _:
            raise RuntimeError


def _parse_nes2_cpu_timing(fields: HeaderFieldMap, data: bytes, _offset: int, file: ROBinaryFile) -> str | None:
    '''Parse the NES 2.0 CPU/PPU timing mode'''
    if not __is_nes2(fields, data, file):
        return None

    assert isinstance(fields['CPU/PPU Timing'], int)

    match fields['CPU/PPU Timing']:
        case 0x00:
            return 'RP2C02'
        case 0x01:
            return 'RP2C07'
        case 0x02:
            return 'Multi-Region'
        case 0x03:
            return 'UA6538'
        case _:
            return f'Unknown ({fields["CPU/PPU Timing"]:#02X})'


def _parse_nes2_ded(fields: HeaderFieldMap, data: bytes, _offset: int, file: ROBinaryFile) -> str | None:
    '''Parse the NES 2.0 Default Expansion Device'''
    if not __is_nes2(fields, data, file):
        return None

    assert isinstance(fields['Default Expansion Device'], int)

    match fields['Default Expansion Device']:
        case 0x00:
            return 'Unspecified'
        case 0x01:
            return 'Standard NES/Famicom controllers'
        case 0x02:
            return 'NES Four Score/Satellite with two additional standard controllers'
        case 0x03:
            return 'Famicom Four Players Adapter with two additional standard controllers using the "simple" protocol'
        case 0x04:
            return 'Vs. System (1P via 0x4016)'
        case 0x05:
            return 'Vs. System (1P via 0x4017)'
        case 0x07:
            return 'Vs. Zapper'
        case 0x08:
            return 'Zapper (0x4017)'
        case 0x09:
            return 'Two Zappers'
        case 0x0A:
            return 'Bandai Hyper Shot Lightgun'
        case 0x0B:
            return 'Power Pad Side A'
        case 0x0C:
            return 'Power Pad Side B'
        case 0x0D:
            return 'Family Trainer Side A'
        case 0x0E:
            return 'Family Trainer Side B'
        case 0x0F:
            return 'Arkanoid Vaus Controller (NES)'
        case 0x10:
            return 'Arkanoid Vaus Controller (Famicom)'
        case 0x11:
            return 'Two Vaus Controllers plus Famicom Data Recorder'
        case 0x12:
            return 'Konami Hyper Shot Controller'
        case 0x13:
            return 'Coconuts Pachinko Controller'
        case 0x14:
            return 'Exciting Boxing Punching Bag (Blowup Doll)'
        case 0x15:
            return 'Jissen Mahjong Controller'
        case 0x16:
            return 'Party Tap'
        case 0x17:
            return 'Oeka Kids Tablet'
        case 0x18:
            return 'Sunsoft Barcode Battler'
        case 0x19:
            return 'Miracle Piano Keyboard'
        case 0x1A:
            return 'Pokkun Moguraa (Whack-a-Mole Mat and Mallet)'
        case 0x1B:
            return 'Top Rider (Inflatable Bicycle)'
        case 0x1C:
            return 'Double-Fisted (Requires or allows use of two controllers by one player)'
        case 0x1D:
            return 'Famicom 3D System'
        case 0x1E:
            return 'Doremikko Keyboard'
        case 0x1F:
            return 'R.O.B. Gyro Set'
        case 0x20:
            return 'Famicom Data Recorder ("silent" keyboard)'
        case 0x21:
            return 'ASCII Turbo File'
        case 0x22:
            return 'IGS Storage Battle Box'
        case 0x23:
            return 'Family BASIC Keyboard plus Famicom Data Recorder'
        case 0x24:
            return '东达 (Dōngdá) PEC Keyboard'
        case 0x25:
            return '普澤 (Pǔzé, a.k.a. Bit Corp.) Bit-79 Keyboard'
        case 0x26:
            return '小霸王 (Xiǎobàwáng, a.k.a. Subor) Keyboard'
        case 0x27:
            return '小霸王 (Xiǎobàwáng, a.k.a. Subor) Keyboard plus mouse (3x8-bit protocol)'
        case 0x28:
            return '小霸王 (Xiǎobàwáng, a.k.a. Subor) Keyboard plus mouse (24-bit protocol via 0x4016)'
        case 0x29:
            return 'SNES Mouse (0x4017.d0)'
        case 0x2A:
            return 'Multicart'
        case 0x2B:
            return 'Two SNES controllers replacing the two standard NES controllers'
        case 0x2C:
            return 'RacerMate Bicycle'
        case 0x2D:
            return 'U-Force'
        case 0x2E:
            return 'R.O.B. Stack-Up'
        case 0x2F:
            return 'City Patrolman Lightgun'
        case 0x30:
            return 'Sharp C1 Cassette Interface'
        case 0x31:
            return 'Standard Controller with swapped Left-Right/Up-Down/B-A'
        case 0x32:
            return 'Excalibur Sudoku Pad'
        case 0x33:
            return 'ABL Pinball'
        case 0x34:
            return 'Golden Nugget Casino extra buttons'
        case 0x35:
            return '科达 (Kēdá) Keyboard'
        case 0x36:
            return '小霸王 (Xiǎobàwáng, a.k.a. Subor) Keyboard plus mouse (24-bit protocol via 0x4017)'
        case 0x37:
            return 'Port test controller'
        case 0x38:
            return 'Bandai Multi Game Player Gamepad buttons'
        case 0x39:
            return 'Venom TV Dance Mat'
        case 0x3A:
            return 'LG TV Remote Control'
        case 0x3B:
            return 'Famicom Network Controller'
        case 0x3C:
            return 'King Fishing Controller'
        case 0x3D:
            return 'Croaky Karaoke Controller'
        case 0x3E:
            return '科王 (Kēwáng, a.k.a. Kingwon) Keyboard'
        case 0x3F:
            return '泽诚 (Zéchéng) Keyboard'
        case 0x40:
            return '小霸王 (Xiǎobàwáng, a.k.a. Subor) Keyboard plus PS/2 mouse and adapter via 0x4017'
        case _:
            return f'Unknown ({fields["Default Expansion Device"]:#02X})'


def _parse_expected_rom_size(fields: HeaderFieldMap, data: bytes, offset: int, file: ROBinaryFile) -> str | int:
    '''Compute the expected total size of the ROM file based on the header fields.'''
    assert isinstance(fields['Flags 6'], dict)
    assert isinstance(fields['Flags 6']['512-Byte Trainer at 0x7000'], bool)

    expected_sz = 16
    expected_sz += 512 if fields['Flags 6']['512-Byte Trainer at 0x7000'] else 0
    expected_sz += _parse_prg_rom_size(fields, data, offset, file)
    expected_sz += _parse_chr_rom_size(fields, data, offset, file)

    match _parse_console_type(fields, data, offset, file):
        case 'Nintendo PlayChoice 10':
            expected_sz += 8256
        case 'V.R. Technology VT369':
            expected_sz += 4096

    match _parse_mapper_id(fields, data, offset, file):
        case 86:
            if _parse_require_nes2('Mapper/Submapper', 'Submapper ID')(fields, data, offset, file) == 1:
                expected_sz += 256 * 1024
        case 355:
            expected_sz += 1024
        case 561 | 562:
            return 'At least {expected_sz}'

    return expected_sz


def _validate_nes_rom_size(value: str | int, _data: bytes, offset: int, file: ROBinaryFile) -> tuple[bool, str]:
    '''Cross-check the expected total ROM file size.'''
    actual = file_size(file)

    if isinstance(value, int):
        if actual == value:
            return (True, '')
    elif isinstance(value, str):
        if actual >= int(value.split()[-1]):
            return (True, '')

    return (False, f'Actual size {actual}')


class iNESHeader(ROMHeader):
    '''Class for iNES and NES 2.0 copier headers.

       These are the de-facto standard for NES ROMs, and most emulators
       functionally require this header to be present.

       The header block is 0xF bytes long and is located at offset 0x0
       within the file.

       This header consists of:

       - The exact 4 bytes 0x4E 0x45 0x51 0x1A.
       - 1 byte indicating the size of the PRG ROM in 16 kiB units.
       - 1 byte indicating the size of the CHR ROM in 8 kiB units (0
         means that RAM is used instead of ROM)
       - 1 byte for ‘Flags 6’:
         - Bit 0 indicates the nametable mirroring style (0 for vertical,
           1 for horizontal)
         - Bit 1 indicates that the cartridge contains persistent memory
           (usually battery-backed PRG RAM)
         - Bit 2 indicates the presence of a 512 byte trainer (stored
           in the file between the header and the ROM data)
         - Bit 3 indicates a mapper-specific alternative nametable layout
         - Bits 4-7 are the low nybble of the mapper ID number.
       - 1 byte for ‘Flags 7’:
         - Bits 0-1 are console type flags:
           - 0x0 means a regular NES console
           - 0x1 means a VS Unisystem arcade system
           - 0x2 means a PlayChoice-10 arcade system
           - 0x3 means to use bits 3-8 of byte 13 for the console type
         - Bits 2-3 are used to flag the ROM header as NES 2.0 instead of iNES
         - Bits 4-7 are the high nybble of the mapper ID number.
       - 8 bytes that are format-specific:
         - For iNES headers:
           - 1 byte for total PRG RAM size.
           - 1 byte to flag NTSC versus PAL dumps.
           - 1 byte unofficially used for a few additional flags.
           - 6 bytes of padding
         - For NES 2.0 headers:
           - 1 byte for further mapper identification:
             - Bits 0-3 are a further higher four bits of the mapper
               ID number.
             - Bits 4-7 indicate mapper variants within the specified
               mapper ID number.
           - 1 byte for extended bits for PRG and CHR ROM sizes.
           - 1 byte for shift-counted PRG RAM and PRG EEPROM sizes.
           - 1 byte for shift-counted CHR RAM and CHR NVRAM sizes.
           - 1 byte for CPU timing info.
           - 1 byte for extended console type information.
           - 1 byte to indicate the number of miscallaneous ROMs present.
           - 1 byte for indicating the default controller type the ROM expects.

       When validating the header, this class checks that:
       - The magic number at the start of the header is correct.'''
    META = FixedHeaderMeta(
        name='iNES/NES 2.0 ROM header',
        regex=INES_HEADER_REGEX,
        offset=0x0,
        little_endian=False,
        required=False,
        fields=(
            FixedHeaderFieldMeta(
                name='iNES magic number',
                fmt='4s',
            ),
            FixedHeaderFieldMeta(
                name='PRG ROM Size',
                fmt='B',
            ),
            FixedHeaderFieldMeta(
                name='CHR ROM Size',
                fmt='B',
            ),
            FixedHeaderFieldMeta(
                name='Flags 6',
                fmt='B',
                subfields=(
                    HeaderSubFieldMeta(
                        name='Nametable Layout',
                        size=1,
                    ),
                    HeaderSubFieldMeta(
                        name='Persistent Memory',
                        size=1,
                    ),
                    HeaderSubFieldMeta(
                        name='512-Byte Trainer at 0x7000',
                        size=1,
                    ),
                    HeaderSubFieldMeta(
                        name='Alternative Nametable Layout',
                        size=1,
                    ),
                    HeaderSubFieldMeta(
                        name='Mapper ID Low Nybble',
                        size=4,
                    ),
                ),
            ),
            FixedHeaderFieldMeta(
                name='Flags 7',
                fmt='B',
                subfields=(
                    HeaderSubFieldMeta(
                        name='Console Type',
                        size=2,
                    ),
                    HeaderSubFieldMeta(
                        name='NES 2.0 Identifier',
                        size=2,
                    ),
                    HeaderSubFieldMeta(
                        name='Mapper ID Mid Nybble',
                        size=4,
                    ),
                ),
            ),
            FixedHeaderFieldMeta(
                name='Mapper/Submapper',
                fmt='B',
                subfields=(
                    HeaderSubFieldMeta(
                        name='Mapper ID High Nybble',
                        size=4,
                    ),
                    HeaderSubFieldMeta(
                        name='Submapper ID',
                        size=4,
                    ),
                ),
            ),
            FixedHeaderFieldMeta(
                name='PRG/CHR ROM Size MSB',
                fmt='B',
                subfields=(
                    HeaderSubFieldMeta(
                        name='PRG ROM Size MSB',
                        size=4,
                    ),
                    HeaderSubFieldMeta(
                        name='CHR ROM Size MSB',
                        size=4,
                    ),
                ),
            ),
            FixedHeaderFieldMeta(
                name='PRG RAM/EEPROM Size',
                fmt='B',
                subfields=(
                    HeaderSubFieldMeta(
                        name='PRG RAM Shift Count',
                        size=4,
                    ),
                    HeaderSubFieldMeta(
                        name='PRG NVRAM/EEPROM Shift Count',
                        size=4,
                    ),
                ),
            ),
            FixedHeaderFieldMeta(
                name='CHR RAM Size',
                fmt='B',
                subfields=(
                    HeaderSubFieldMeta(
                        name='CHR RAM Shift Count',
                        size=4,
                    ),
                    HeaderSubFieldMeta(
                        name='CHR NVRAM Shift Count',
                        size=4,
                    ),
                ),
            ),
            FixedHeaderFieldMeta(
                name='CPU/PPU Timing',
                fmt='B',
            ),
            FixedHeaderFieldMeta(
                name='Extended Console Type',
                fmt='B',
            ),
            FixedHeaderFieldMeta(
                name='Miscellaneous ROMs',
                fmt='B',
            ),
            FixedHeaderFieldMeta(
                name='Default Expansion Device',
                fmt='B',
            ),
        ),
        data=(
            HeaderDataMeta(
                name='iNES magic number',
                validate=validate_via_header_regex,
                must_validate=True,
            ),
            HeaderDataMeta(
                name='PRG ROM Size',
                parse=_parse_prg_rom_size,
            ),
            HeaderDataMeta(
                name='CHR ROM Size',
                parse=_parse_chr_rom_size,
            ),
            HeaderDataMeta(
                name='Nametable Layout',
                parse=simple_parser(
                    lambda x: 'Mirrored Vertically' if x['Flags 6']['Nametable Layout'] else 'Mirrored Horizontally',  # type: ignore
                ),
            ),
            HeaderDataMeta(
                name='512-Byte Trainer at 0x7000',
                parse=parse_direct('Flags 6', '512-Byte Trainer at 0x7000'),
            ),
            HeaderDataMeta(
                name='Alternative Nametable Layout',
                parse=parse_direct('Flags 6', 'Alternative Nametable Layout'),
            ),
            HeaderDataMeta(
                name='Mapper ID',
                parse=_parse_mapper_id,
            ),
            HeaderDataMeta(
                name='Console Type',
                parse=_parse_console_type,
            ),
            HeaderDataMeta(
                name='NES 2.0 Identifier',
                parse=parse_direct('Flags 7', 'NES 2.0 Identifier'),
            ),
            HeaderDataMeta(
                name='Submapper ID',
                parse=_parse_require_nes2('Mapper/Submapper', 'Submapper ID'),
            ),
            HeaderDataMeta(
                name='PRG RAM Size',
                parse=_parse_nes2_shift_count('PRG RAM/EEPROM Size', 'PRG RAM Shift Count'),
            ),
            HeaderDataMeta(
                name='PRG NVRAM/EEPROM Size',
                parse=_parse_nes2_shift_count('PRG RAM/EEPROM Size', 'PRG NVRAM/EEPROM Shift Count'),
            ),
            HeaderDataMeta(
                name='CHR RAM Size',
                parse=_parse_nes2_shift_count('CHR RAM Size', 'CHR RAM Shift Count'),
            ),
            HeaderDataMeta(
                name='CHR NVRAM Size',
                parse=_parse_nes2_shift_count('CHR RAM Size', 'CHR NVRAM Shift Count'),
            ),
            HeaderDataMeta(
                name='CPU/PPU Timing',
                parse=_parse_nes2_cpu_timing,
            ),
            HeaderDataMeta(
                name='Miscellaneous ROMs',
                parse=_parse_require_nes2('Miscellaneous ROMs', None),
            ),
            HeaderDataMeta(
                name='Default Expansion Device',
                parse=_parse_nes2_ded,
            ),
            HeaderDataMeta(
                name='Expected ROM Size',
                parse=_parse_expected_rom_size,
                validate=_validate_nes_rom_size,
            ),
        ),
    )


class iNESRAHash(RAHeaderlessMD5):
    '''iNES RetroAchievements hash.

       RA looks for the exact byte string b'NES\\x1a' starting at offset
       0x00 within the file. If found it skips the first 16 bytes,
       if not it hashes the whole file.'''
    HEADER_SIZE = iNESHeader.META.size
    HEADER_REGEX = re.compile(b'NES\x1a')


class iNES(FlatHeaderROM):
    '''Class for NES ROMs with classic iNES headers.'''
    META = FormatInfo(
        name='Nintendo Entertainment System / Family Computer Cartridge Dump (iNES Format)',
        id='nintendo-entertainment-system-ines',
        aliases=frozenset({
            'famicom-ines',
            'ines',
            'nes-ines',
            'nintendo-family-computer-ines',
        }),
        file_extensions=frozenset({'.nes'}),
        preferred_file_extension='.nes',
        bin_valid=False,
        platform='Nintendo Entertainment System / Family Computer',
        minimum_size=16,
        headers=(
            iNESHeader,
        ),
        ra_hash=iNESRAHash,
        lr_crc=LibretroCRC,
    )


class NES2(FlatHeaderROM):
    '''Class for NES ROMs with NES 2.0 headers.'''
    META = FormatInfo(
        name='Nintendo Entertainment System / Family Computer Cartridge Dump (NES 2.0 format)',
        id='nintendo-entertainment-system-nes2.0',
        aliases=frozenset({
            'famicom-nes2.0',
            'nes2.0',
            'nes-nes2.0',
            'nintendo-family-computer-nes2.0',
        }),
        file_extensions=frozenset({'.nes'}),
        preferred_file_extension='.nes',
        bin_valid=False,
        platform='Nintendo Entertainment System / Family Computer',
        minimum_size=16,
        headers=(
            iNESHeader,
        ),
        ra_hash=iNESRAHash,
        lr_crc=LibretroCRC,
    )

    @classmethod
    def _extra_match_checks(
        cls: type[FlatHeaderROM],
        headers: Sequence[ROMHeader],
        rom: ROMFile,
        result: FormatMatch
    ) -> FormatMatch:
        if headers[0]['NES 2.0 Identifier'].value != 2:
            return FormatMatch.BAD_STRUCTURE

        return result


class NESRaw(BaseROM):
    '''Class for NES ROMs without headers.'''
    META = FormatInfo(
        name='Nintendo Entertainment System / Family Computer Cartridge Dump (Headerless)',
        id='nintendo-entertainment-system-raw',
        aliases=frozenset({
            'famicom-raw',
            'nes-raw',
            'nintendo-family-computer-raw',
        }),
        file_extensions=frozenset({'.nes'}),
        preferred_file_extension='.nes',
        bin_valid=False,
        platform='Nintendo Entertainment System / Family Computer',
        ra_hash=iNESRAHash,
        lr_crc=LibretroCRC,
        converter=FormatConverter({
            'nintendo-entertainment-system-ines': convert_strip_header(iNESHeader),
            'nintendo-entertainment-system-nes2': convert_strip_header(iNESHeader),
        }),
    )


NES: Final = CompoundROMFormat(
    name='Nintendo Entertainment System Cartridge Dump',
    id='nintendo-entertainment-system',
    aliases=frozenset({
        'famicom',
        'nes',
        'nintendo-family-computer',
    }),
    preferred_file_extension='.nes',
    platform='Nintendo Entertainment System / Family Computer',
    formats=(
        NES2,
        iNES,
        NESRaw,
    ),
)
