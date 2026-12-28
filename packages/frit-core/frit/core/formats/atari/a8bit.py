# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Atari 8-bit computer (400/800/XL/XE) ROMs.'''

import re

from typing import TYPE_CHECKING

from ..platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMMedia
from ...rom.convert import ROMConverter
from ...rom.flat import FlatROM, HeaderROM
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta, ValidationStatus
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.magnetic.base import MagneticMedia, MagneticROM, _MagneticROMMeta
from ...types.format import PRIORITY_HEURISTIC, FormatMatch
lazy from ...util import file_size, new_output, preserve_stream_position, stream_lock

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any, BinaryIO, Final, Self

    from ...file import FileObjectInfo
    from ...rom.base import ROM
    from ...rom.header.core import VariableHeader
    from ...types.file import ROBinary

# DiskComm (DCM) compressed Atari 8-bit disk image decoder.

DCM_DENSITIES: Final = frozendict({
    0: ('Single', 720, 128),
    1: ('Double', 720, 256),
    2: ('Enhanced', 1040, 128),
})

_ATR_MAGIC: Final = b'\x96\x02'


def _read_byte(source: ROBinary) -> int:
    data = source.read(1)
    if len(data) != 1:
        raise ValueError('Unexpected end of DCM stream')
    return data[0]


def _read_exact(source: ROBinary, count: int) -> bytes:
    data = source.read(count)
    if len(data) != count:
        raise ValueError('Unexpected end of DCM stream')
    return data


def _build_atr_header(sector_count: int, sector_size: int) -> bytes:
    '''Build a 16-byte ATR header for the given sector count and sector size.'''
    if sector_size != 256 or sector_count <= 3:
        paragraphs = sector_count << 3
    else:
        paragraphs = (sector_count << 4) - 0x18

    return (
        _ATR_MAGIC
        + (paragraphs & 0xffff).to_bytes(2, 'little')
        + sector_size.to_bytes(2, 'little')
        + ((paragraphs >> 16) & 0xff).to_bytes(1, 'little')
        + ((paragraphs >> 24) & 0xff).to_bytes(1, 'little')
        + b'\x00' * 8
    )


def _decode_sector_record(
    source: ROBinary,
    sector_type: int,
    sector_buf: bytearray,
    sector_size: int,
) -> None:
    '''Decode a single DCM sector record into `sector_buf`.'''
    code = sector_type & 0x7f

    if code == 0x41:
        idx = _read_byte(source)
        if idx >= sector_size:
            raise ValueError(f'DCM type 0x41 index {idx} exceeds sector size {sector_size}')
        for pos in range(idx, -1, -1):
            sector_buf[pos] = _read_byte(source)
    elif code == 0x42:
        tail = _read_exact(source, 5)
        sector_buf[123:128] = tail
        sector_buf[0:123] = bytes([tail[0]]) * 123
    elif code == 0x43:
        pos = 0
        while pos < sector_size:
            end = _read_byte(source)
            if end < pos:
                if end != 0:
                    raise ValueError('Invalid DCM RLE uncompressed end offset')
                end = 256
            if end > sector_size:
                raise ValueError('DCM RLE uncompressed end exceeds sector size')
            if pos < end:
                sector_buf[pos:end] = _read_exact(source, end - pos)
            if end >= sector_size:
                break
            pos = _read_byte(source)
            if pos < end:
                if pos != 0:
                    raise ValueError('Invalid DCM RLE fill end offset')
                pos = 256
            if pos > sector_size:
                raise ValueError('DCM RLE fill end exceeds sector size')
            fill = _read_byte(source)
            sector_buf[end:pos] = bytes([fill]) * (pos - end)
    elif code == 0x44:
        idx = _read_byte(source)
        if idx >= sector_size:
            raise ValueError(f'DCM type 0x44 index {idx} exceeds sector size {sector_size}')
        sector_buf[idx:sector_size] = _read_exact(source, sector_size - idx)
    elif code == 0x46:
        pass
    elif code == 0x47:
        sector_buf[0:sector_size] = _read_exact(source, sector_size)
    else:
        raise ValueError(f'Unrecognized DCM sector coding type 0x{sector_type:02x}')


def decode_dcm_to_atr(source: ROBinary, output: BinaryIO | None = None) -> tuple[int, int]:
    '''Validate a DCM stream and optionally write the decompressed ATR image to `output`.

       Returns `(sector_count, sector_size)` on success, or raises `ValueError`
       if the stream is not a valid complete DCM archive.'''
    archive_type = _read_byte(source)
    if archive_type not in {0xf9, 0xfa}:
        raise ValueError(f'Invalid DCM archive type 0x{archive_type:02x}')

    archive_flags = _read_byte(source)
    if (archive_flags & 0x1f) != 1:
        raise ValueError('DCM archive must begin with pass 1')

    density_code = (archive_flags >> 5) & 0x03
    density_info = DCM_DENSITIES.get(density_code)
    if density_info is None:
        raise ValueError(f'Unrecognized DCM density code {density_code}')

    _, sector_count, sector_size = density_info
    current_sector = 1
    zero_buf = bytes(256)

    def write_sector(buf: bytes | bytearray) -> None:
        nonlocal current_sector
        size = 128 if current_sector <= 3 else sector_size
        current_sector += 1
        if output is not None:
            output.write(buf[:size])

    if output is not None:
        output.write(_build_atr_header(sector_count, sector_size))

    pass_flags = archive_flags
    sector_buf = bytearray(256)
    while True:
        while True:
            sector_no = int.from_bytes(_read_exact(source, 2), 'little')
            sector_type = _read_byte(source)
            if sector_type == 0x45:
                break
            if sector_no < current_sector:
                raise ValueError(f'DCM sector {sector_no} precedes current sector {current_sector}')
            while current_sector < sector_no:
                write_sector(zero_buf)
            while True:
                _decode_sector_record(source, sector_type, sector_buf, sector_size)
                write_sector(sector_buf)
                if not (sector_type & 0x80):
                    break
                sector_type = _read_byte(source)
                if sector_type == 0x45:
                    break
            if sector_type == 0x45:
                break

        if pass_flags & 0x80:
            break

        block_type = _read_byte(source)
        if block_type != archive_type:
            raise ValueError('Mismatched or truncated multi-pass DCM archive')
        pass_flags = _read_byte(source)
        if (pass_flags ^ archive_flags) & 0x60:
            raise ValueError('Density changed between DCM passes')

    last_sector = current_sector - 1
    if last_sector <= sector_count:
        while current_sector <= sector_count:
            write_sector(zero_buf)
    else:
        sector_count = last_sector
        if output is not None:
            output.seek(0)
            output.write(_build_atr_header(sector_count, sector_size))

    return (sector_count, sector_size)


PLATFORM: Final = Platform.ATARI_8BIT

CAR_HEADER_REGEX: Final = re.compile(rb'''
CART   # Magic text
.{12}  # Cartridge type, checksum, and reserved bytes
''', re.VERBOSE | re.DOTALL)

_KB: Final = 1024
_MB: Final = 1024 * 1024

# Atari 8-bit (400/800/XL/XE) cartridge type IDs from the Atari800 CART
# specification (DOC/cart.txt), mapped to (description, expected raw ROM size
# in bytes). Atari 5200 types (4, 6, 7, 16, 19, 20, 71-74, 159) are excluded.
_CAR_8BIT_TYPES: Final = frozendict({
    1: ('Standard 8 KB cartridge', 8 * _KB),
    2: ('Standard 16 KB cartridge', 16 * _KB),
    3: ('OSS two chip 16 KB cartridge (034M)', 16 * _KB),
    5: ('DB 32 KB cartridge', 32 * _KB),
    8: ('64 KB Williams cartridge', 64 * _KB),
    9: ('Express 64 KB cartridge', 64 * _KB),
    10: ('Diamond 64 KB cartridge', 64 * _KB),
    11: ('SpartaDOS X 64 KB cartridge', 64 * _KB),
    12: ('XEGS 32 KB cartridge', 32 * _KB),
    13: ('XEGS 64 KB cartridge (banks 0-7)', 64 * _KB),
    14: ('XEGS 128 KB cartridge', 128 * _KB),
    15: ('OSS one chip 16 KB cartridge', 16 * _KB),
    17: ('Decoded Atrax 128 KB cartridge', 128 * _KB),
    18: ('Bounty Bob Strikes Back 40 KB cartridge', 40 * _KB),
    21: ('Right slot 8 KB cartridge', 8 * _KB),
    22: ('32 KB Williams cartridge', 32 * _KB),
    23: ('XEGS 256 KB cartridge', 256 * _KB),
    24: ('XEGS 512 KB cartridge', 512 * _KB),
    25: ('XEGS 1 MB cartridge', 1 * _MB),
    26: ('MegaCart 16 KB cartridge', 16 * _KB),
    27: ('MegaCart 32 KB cartridge', 32 * _KB),
    28: ('MegaCart 64 KB cartridge', 64 * _KB),
    29: ('MegaCart 128 KB cartridge', 128 * _KB),
    30: ('MegaCart 256 KB cartridge', 256 * _KB),
    31: ('MegaCart 512 KB cartridge', 512 * _KB),
    32: ('MegaCart 1 MB cartridge', 1 * _MB),
    33: ('Switchable XEGS 32 KB cartridge', 32 * _KB),
    34: ('Switchable XEGS 64 KB cartridge', 64 * _KB),
    35: ('Switchable XEGS 128 KB cartridge', 128 * _KB),
    36: ('Switchable XEGS 256 KB cartridge', 256 * _KB),
    37: ('Switchable XEGS 512 KB cartridge', 512 * _KB),
    38: ('Switchable XEGS 1 MB cartridge', 1 * _MB),
    39: ('Phoenix 8 KB cartridge', 8 * _KB),
    40: ('Blizzard 16 KB cartridge', 16 * _KB),
    41: ('Atarimax 128 KB Flash cartridge', 128 * _KB),
    42: ('Atarimax 1 MB Flash cartridge (old)', 1 * _MB),
    43: ('SpartaDOS X 128 KB cartridge', 128 * _KB),
    44: ('OSS 8 KB cartridge', 8 * _KB),
    45: ('OSS two chip 16 KB cartridge (043M)', 16 * _KB),
    46: ('Blizzard 4 KB cartridge', 4 * _KB),
    47: ('AST 32 KB cartridge', 32 * _KB),
    48: ('Atrax SDX 64 KB cartridge', 64 * _KB),
    49: ('Atrax SDX 128 KB cartridge', 128 * _KB),
    50: ('Turbosoft 64 KB cartridge', 64 * _KB),
    51: ('Turbosoft 128 KB cartridge', 128 * _KB),
    52: ('Ultracart 32 KB cartridge', 32 * _KB),
    53: ('Low bank 8 KB cartridge', 8 * _KB),
    54: ('SIC! 128 KB cartridge', 128 * _KB),
    55: ('SIC! 256 KB cartridge', 256 * _KB),
    56: ('SIC! 512 KB cartridge', 512 * _KB),
    57: ('Standard 2 KB cartridge', 2 * _KB),
    58: ('Standard 4 KB cartridge', 4 * _KB),
    59: ('Right slot 4 KB cartridge', 4 * _KB),
    60: ('Blizzard 32 KB cartridge', 32 * _KB),
    61: ('MegaMax 2 MB cartridge', 2 * _MB),
    62: ('The!Cart 128 MB cartridge', 128 * _MB),
    63: ('Flash MegaCart 4 MB cartridge', 4 * _MB),
    64: ('MegaCart 2 MB cartridge', 2 * _MB),
    65: ('The!Cart 32 MB cartridge', 32 * _MB),
    66: ('The!Cart 64 MB cartridge', 64 * _MB),
    67: ('XEGS 64 KB cartridge (banks 8-15)', 64 * _KB),
    68: ('Atrax 128 KB cartridge', 128 * _KB),
    69: ('aDawliah 32 KB cartridge', 32 * _KB),
    70: ('aDawliah 64 KB cartridge', 64 * _KB),
    75: ('Atarimax 1 MB Flash cartridge (new)', 1 * _MB),
    76: ('16 KB Williams cartridge', 16 * _KB),
    77: ('MIO diagnostics 8 KB cartridge', 8 * _KB),
    78: ('Telelink II cartridge', 8 * _KB),
    79: ('Pronto cartridge', 16 * _KB),
    80: ('JRC64 cartridge (linear)', 64 * _KB),
    81: ('MDDOS cartridge', 64 * _KB),
    82: ('COS32 cartridge', 32 * _KB),
    83: ('SIC+ 1024 KB cartridge', 1 * _MB),
    84: ('Corina 1M+8K EEPROM', 1032 * _KB),
    85: ('Corina 512K + 512K SRAM + 8K EEPROM', 520 * _KB),
    86: ('XE Multicart (8KB)', 8 * _KB),
    87: ('XE Multicart (16KB)', 16 * _KB),
    88: ('XE Multicart (32KB)', 32 * _KB),
    89: ('XE Multicart (64KB)', 64 * _KB),
    90: ('XE Multicart (128KB)', 128 * _KB),
    91: ('XE Multicart (256KB)', 256 * _KB),
    92: ('XE Multicart (512KB)', 512 * _KB),
    93: ('XE Multicart (1024KB)', 1 * _MB),
    94: ('Ram-Cart 64 KB cartridge', 64 * _KB),
    95: ('Ram-Cart 128 KB cartridge', 128 * _KB),
    96: ('Double Ram-Cart 2x128/256 KB cartridge', 256 * _KB),
    97: ('Ram-Cart 1 MB cartridge', 1 * _MB),
    98: ('Ram-Cart 2 MB cartridge', 2 * _MB),
    99: ('Ram-Cart 4 MB cartridge', 4 * _MB),
    100: ('Ram-Cart 8 MB cartridge', 8 * _MB),
    101: ('Ram-Cart 16 MB cartridge', 16 * _MB),
    102: ('Ram-Cart 32 MB cartridge', 32 * _MB),
    103: ('SiDiCar 32 KB cartridge', 32 * _KB),
    104: ('J(atari)Cart8(kB)', 8 * _KB),
    105: ('J(atari)Cart16(kB)', 16 * _KB),
    106: ('J(atari)Cart32(kB)', 32 * _KB),
    107: ('J(atari)Cart64(kB)', 64 * _KB),
    108: ('J(atari)Cart128(kB)', 128 * _KB),
    109: ('J(atari)Cart256(kB)', 256 * _KB),
    110: ('J(atari)Cart512(kB)', 512 * _KB),
    111: ('J(atari)Cart1024(kB)', 1 * _MB),
    112: ('DCart 512 KB', 512 * _KB),
    160: ('JRC64 cartridge (interleaved)', 64 * _KB),
})


def _validate_car_type(cart_type: int) -> ValidationStatus:
    '''Validate that the CAR type ID is an Atari 8-bit cartridge type.'''
    if cart_type in _CAR_8BIT_TYPES:
        return (True, '')

    return (False, f'{cart_type} is not a recognized Atari 8-bit CAR cartridge type')


def _parse_car_type_name(header: BaseHeader) -> str:
    '''Return the human-readable name for the CAR cartridge type.'''
    cart_type = header.fields.get_value(int, 'Cartridge Type ID')
    entry = _CAR_8BIT_TYPES.get(cart_type)
    return entry[0] if entry is not None else f'Unknown ({cart_type})'


def _parse_car_rom_size(header: BaseHeader) -> int:
    '''Return the expected ROM size in bytes for the CAR cartridge type.'''
    cart_type = header.fields.get_value(int, 'Cartridge Type ID')
    entry = _CAR_8BIT_TYPES.get(cart_type)
    return entry[1] if entry is not None else 0


def _validate_car_rom_size(sz: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that the file payload matches the size implied by the CAR type.'''
    actual = file_size(file) - 16

    if sz == 0:
        return (False, 'Unrecognized Atari 8-bit CAR cartridge type')

    if actual == sz:
        return (True, '')

    return (False, f'Header indicates {sz} bytes of ROM data, but file has {actual} bytes')


class Atari8BitCARHeader(
    FixedHeader,
    name='CAR Header',
    regex=CAR_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Magic',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Cartridge Type ID',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Checksum',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Reserved',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Cartridge Type ID',
            type=int,
            validator=_validate_car_type,
        ),
        HeaderDataMeta(
            name='Cartridge Type',
            parser=_parse_car_type_name,
        ),
        HeaderDataMeta(
            name='ROM Size',
            parser=_parse_car_rom_size,
            validator=_validate_car_rom_size,
        ),
        HeaderDataMeta(
            name='Checksum',
            type=int,
        ),
    ),
):
    '''Class for Atari 8-bit CAR cartridge headers.'''
    __slots__ = ()


class Atari8BitCAR(
    HeaderROM,
    name='Atari 8-bit Computer Cartridge Image in CAR Format',
    id='atari-8bit-car',
    file_extensions=frozenset({
        '.car',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    copier_header=Atari8BitCARHeader,
    canonical_extension='.rom',
    file_size=FileSizeConstraint(
        minimum=16 + 2 * _KB,
        maximum=16 + 128 * _MB,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for Atari 8-bit computer cartridge dumps in CAR format.

       CAR images start with a 16-byte header containing the ASCII
       `CART` signature, a big-endian 32-bit Atari 8-bit cartridge type
       ID, a 32-bit ROM checksum, and 4 reserved bytes, followed by the
       raw cartridge ROM data.'''
    __slots__ = ()


ATR_HEADER_REGEX: Final = re.compile(rb'\x96\x02.{14}', re.DOTALL)
_ATR_SECTOR_SIZES: Final = frozenset({128, 256, 512})


def _validate_atr_sector_size(secsize: int) -> ValidationStatus:
    '''Validate that the ATR sector size is 128, 256, or 512 bytes.'''
    if secsize in _ATR_SECTOR_SIZES:
        return (True, '')

    return (False, f'{secsize} is not a valid ATR sector size')


def _parse_atr_data_size(header: BaseHeader) -> int:
    '''Return the declared disk image data size in bytes from the ATR header.'''
    pars_low = header.fields.get_value(int, 'Paragraphs Low')
    pars_high = header.fields.get_value(int, 'Paragraphs High')
    return (pars_low | (pars_high << 16)) * 16


def _validate_atr_data_size(sz: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that the file payload matches the ATR header paragraph count.'''
    actual = file_size(file) - 16

    if sz < 128:
        return (False, f'ATR data size {sz} is smaller than one sector')

    if actual == sz:
        return (True, '')

    return (False, f'Header indicates {sz} bytes of disk data, but file has {actual} bytes')


def _parse_atr_write_protected(header: BaseHeader) -> bool:
    '''Return whether the ATR write-protect flag (bit 0) is set.'''
    return bool(header.fields.get_value(int, 'Flags') & 0x01)


class Atari8BitATRHeader(
    FixedHeader,
    name='ATR Header',
    regex=ATR_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Magic',
            type=FieldType.INTEGER,
            size=2,
            little_endian=True,
        ),
        HeaderFieldMeta(
            name='Paragraphs Low',
            type=FieldType.INTEGER,
            size=2,
            little_endian=True,
        ),
        HeaderFieldMeta(
            name='Sector Size',
            type=FieldType.INTEGER,
            size=2,
            little_endian=True,
        ),
        HeaderFieldMeta(
            name='Paragraphs High',
            type=FieldType.INTEGER,
            size=1,
            little_endian=True,
        ),
        HeaderFieldMeta(
            name='CRC',
            type=FieldType.INTEGER,
            size=4,
            little_endian=True,
        ),
        HeaderFieldMeta(
            name='Unused',
            type=FieldType.INTEGER,
            size=4,
            little_endian=True,
        ),
        HeaderFieldMeta(
            name='Flags',
            type=FieldType.INTEGER,
            size=1,
            little_endian=True,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Sector Size',
            type=int,
            validator=_validate_atr_sector_size,
        ),
        HeaderDataMeta(
            name='Data Size',
            parser=_parse_atr_data_size,
            validator=_validate_atr_data_size,
        ),
        HeaderDataMeta(
            name='Write Protected',
            parser=_parse_atr_write_protected,
        ),
    ),
):
    '''Class for Atari 8-bit ATR disk image headers.'''
    __slots__ = ()


def _convert_dcm_to_atr(source: ROM, target: Path) -> None:
    '''Decompress a DiskComm (DCM) archive to an ATR disk image.'''
    data = source['patched']
    with new_output(target) as out, stream_lock(data), preserve_stream_position(data):
        data.seek(0)
        decode_dcm_to_atr(data, out)


class Atari8BitATR(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Atari 8-bit Computer Disk Image in ATR Format',
    id='atari-8bit-atr',
    file_extensions=frozenset({
        '.atr',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_525,),
    multi_image=True,
    headers=(Atari8BitATRHeader,),
    file_size=FileSizeConstraint(
        minimum=16 + 128,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'atari-8bit-dcm': _convert_dcm_to_atr,
    }),
):
    '''Class for Atari 8-bit computer disk images in ATR format.

       ATR images start with a 16-byte header beginning with the
       little-endian `0x0296` signature, followed by the image size in
       16-byte paragraphs, sector size (128, 256, or 512 bytes),
       optional CRC, and flags.'''
    __slots__ = ()

    @property
    def media(self: Self) -> str:
        '''Return the physical media type for this disk image.'''
        return MagneticMedia.FLOPPY_525


ATX_HEADER_REGEX: Final = re.compile(rb'AT8X.{44}', re.DOTALL)
_ATX_HEADER_SIZE: Final = 48
_ATX_DENSITIES: Final = frozendict({
    0: 'Single',
    1: 'Enhanced',
    2: 'Double',
})


def _validate_atx_version(version: int) -> ValidationStatus:
    '''Validate that the ATX format version is 1.'''
    if version == 1:
        return (True, '')

    return (False, f'Unsupported ATX version {version}')


def _validate_atx_density(density: int) -> ValidationStatus:
    '''Validate that the ATX density code is recognized.'''
    if density in _ATX_DENSITIES:
        return (True, '')

    return (False, f'Unrecognized ATX density code {density}')


def _parse_atx_density_name(header: BaseHeader) -> str:
    '''Return the human-readable density name for the ATX image.'''
    density = header.fields.get_value(int, 'Density Code')
    return _ATX_DENSITIES.get(density, f'Unknown ({density})')


def _validate_atx_start_offset(start: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that the ATX track data start offset lies within the file.'''
    size = file_size(file)

    if _ATX_HEADER_SIZE <= start <= size:
        return (True, '')

    return (False, f'ATX start offset {start} is outside valid range [{_ATX_HEADER_SIZE}, {size}]')


def _validate_atx_end_offset(end: int, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that the ATX end offset is zero or lies between start and file size.'''
    if end == 0:
        return (True, '')

    start = header.fields.get_value(int, 'Start Data Offset')
    size = file_size(file)

    if start <= end <= size:
        return (True, '')

    return (False, f'ATX end offset {end} is outside valid range [{start}, {size}]')


class Atari8BitATXHeader(
    FixedHeader,
    name='ATX Header',
    regex=ATX_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Version', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Min Version', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Creator', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Creator Version', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Flags', type=FieldType.INTEGER, size=4, little_endian=True),
        HeaderFieldMeta(name='Image Type', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Density Code', type=FieldType.INTEGER, size=1, little_endian=True),
        HeaderFieldMeta(name='Fill Byte', type=FieldType.INTEGER, size=1, little_endian=True),
        HeaderFieldMeta(name='Image ID', type=FieldType.INTEGER, size=4, little_endian=True),
        HeaderFieldMeta(name='Image Version', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Reserved 1', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Start Data Offset', type=FieldType.INTEGER, size=4, little_endian=True),
        HeaderFieldMeta(name='End Data Offset', type=FieldType.INTEGER, size=4, little_endian=True),
        HeaderFieldMeta(name='Reserved 2', type=FieldType.INTEGER, size=12, little_endian=True),
    ),
    data=(
        HeaderDataMeta(name='Version', type=int, validator=_validate_atx_version),
        HeaderDataMeta(name='Density Code', type=int, validator=_validate_atx_density),
        HeaderDataMeta(name='Density', parser=_parse_atx_density_name),
        HeaderDataMeta(name='Start Data Offset', type=int, validator=_validate_atx_start_offset),
        HeaderDataMeta(name='End Data Offset', type=int, validator=_validate_atx_end_offset),
    ),
):
    '''Class for Atari 8-bit VAPI/ATX disk image headers.'''
    __slots__ = ()


class Atari8BitATX(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Atari 8-bit Computer Disk Image in ATX Format',
    id='atari-8bit-atx',
    file_extensions=frozenset({
        '.atx',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_525,),
    multi_image=True,
    headers=(Atari8BitATXHeader,),
    file_size=FileSizeConstraint(
        minimum=_ATX_HEADER_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for Atari 8-bit computer disk images in VAPI/ATX format.

       ATX images start with a 48-byte header beginning with the ASCII
       `AT8X` signature, followed by version, density, and track data
       bounds.'''
    __slots__ = ()

    @property
    def media(self: Self) -> str:
        '''Return the physical media type for this disk image.'''
        return MagneticMedia.FLOPPY_525


DCM_HEADER_REGEX: Final = re.compile(rb'[\xf9\xfa].', re.DOTALL)
_DCM_ARCHIVE_TYPES: Final = frozendict({
    0xf9: 'Multi-file',
    0xfa: 'Single-file',
})


def _parse_dcm_archive_type(header: BaseHeader) -> str:
    '''Return the human-readable DCM archive type.'''
    archive_type = header.fields.get_value(int, 'Archive Type Code')
    return _DCM_ARCHIVE_TYPES.get(archive_type, f'Unknown (0x{archive_type:02x})')


def _parse_dcm_pass_number(header: BaseHeader) -> int:
    '''Return the pass number from the DCM flags byte.'''
    return header.fields.get_value(int, 'Flags') & 0x1f


def _validate_dcm_pass_number(pass_num: int) -> ValidationStatus:
    '''Validate that the first pass of a DCM archive is pass 1.'''
    if pass_num == 1:
        return (True, '')

    return (False, f'DCM archive must start at pass 1, got pass {pass_num}')


def _parse_dcm_density(header: BaseHeader) -> str:
    '''Return the human-readable density name from the DCM flags byte.'''
    code = (header.fields.get_value(int, 'Flags') >> 5) & 0x03
    info = DCM_DENSITIES.get(code)
    return info[0] if info is not None else f'Unknown ({code})'


def _validate_dcm_density(density: str) -> ValidationStatus:
    '''Validate that the DCM density code is recognized.'''
    if not density.startswith('Unknown'):
        return (True, '')

    return (False, f'Unrecognized DCM density: {density}')


def _parse_dcm_final_pass(header: BaseHeader) -> bool:
    '''Return whether the first pass is also the final pass.'''
    return bool(header.fields.get_value(int, 'Flags') & 0x80)


class Atari8BitDCMHeader(
    FixedHeader,
    name='DCM Header',
    regex=DCM_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(name='Archive Type Code', type=FieldType.INTEGER, size=1, little_endian=True),
        HeaderFieldMeta(name='Flags', type=FieldType.INTEGER, size=1, little_endian=True),
    ),
    data=(
        HeaderDataMeta(name='Archive Type', parser=_parse_dcm_archive_type),
        HeaderDataMeta(name='Pass Number', parser=_parse_dcm_pass_number, validator=_validate_dcm_pass_number),
        HeaderDataMeta(name='Density', parser=_parse_dcm_density, validator=_validate_dcm_density),
        HeaderDataMeta(name='Final Pass', parser=_parse_dcm_final_pass),
    ),
):
    '''Class for Atari 8-bit DiskComm (DCM) archive headers.'''
    __slots__ = ()


class Atari8BitDCM(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Atari 8-bit Computer Disk Image in DCM Format',
    id='atari-8bit-dcm',
    file_extensions=frozenset({
        '.dcm',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_525,),
    multi_image=True,
    headers=(Atari8BitDCMHeader,),
    file_size=FileSizeConstraint(
        minimum=5,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for Atari 8-bit computer disk images in DiskComm (DCM) format.

       DCM archives start with a `0xF9` (multi-file) or `0xFA` (single-file)
       archive type byte followed by a density/pass flags byte and
       compressed sector records.'''
    __slots__ = ()

    @classmethod
    def _header_valid(cls: type[Atari8BitDCM], header: FixedHeader | VariableHeader, rom: ROBinary) -> bool:
        with stream_lock(rom), preserve_stream_position(rom):
            rom.seek(0)
            try:
                decode_dcm_to_atr(rom, None)
            except ValueError:
                return False
            return True

    @property
    def media(self: Self) -> str:
        '''Return the physical media type for this disk image.'''
        return MagneticMedia.FLOPPY_525


CAS_HEADER_REGEX: Final = re.compile(rb'FUJI.{4}', re.DOTALL)
_CAS_CHUNK_HEADER_SIZE: Final = 8
_CAS_CHUNK_TYPES: Final = frozenset({
    b'FUJI',
    b'baud',
    b'data',
    b'fsk ',
    b'pwms',
    b'pwmc',
    b'pwmd',
    b'pwml',
})


def _validate_cas_desc_length(length: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that the FUJI header chunk fits within the file.'''
    size = file_size(file)

    if _CAS_CHUNK_HEADER_SIZE + length <= size:
        return (True, '')

    return (False, f'FUJI chunk length {length} exceeds file size {size}')


def _validate_cas_chunks(rom: ROBinary) -> bool:
    '''Validate that a CAS file consists solely of well-formed chunks to EOF.'''
    with stream_lock(rom), preserve_stream_position(rom):
        size = file_size(rom)
        offset = 0
        rom.seek(0)

        while offset < size:
            if size - offset < _CAS_CHUNK_HEADER_SIZE:
                return False
            hdr = rom.read(_CAS_CHUNK_HEADER_SIZE)
            chunk_type = hdr[0:4]
            if chunk_type not in _CAS_CHUNK_TYPES:
                return False
            chunk_len = int.from_bytes(hdr[4:6], 'little')
            offset += _CAS_CHUNK_HEADER_SIZE + chunk_len
            if offset > size:
                return False
            rom.seek(offset)

        return offset == size and size >= _CAS_CHUNK_HEADER_SIZE


class Atari8BitCASHeader(
    FixedHeader,
    name='CAS Header',
    regex=CAS_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Description Length', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Aux', type=FieldType.INTEGER, size=2, little_endian=True),
    ),
    data=(
        HeaderDataMeta(name='Description Length', type=int, validator=_validate_cas_desc_length),
    ),
):
    '''Class for Atari 8-bit CAS cassette image headers.'''
    __slots__ = ()


class Atari8BitCAS(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Atari 8-bit Computer Cassette Image in CAS Format',
    id='atari-8bit-cas',
    file_extensions=frozenset({
        '.cas',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    multi_image=True,
    headers=(Atari8BitCASHeader,),
    file_size=FileSizeConstraint(
        minimum=_CAS_CHUNK_HEADER_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for Atari 8-bit computer cassette images in CAS format.

       CAS images are chunk-based tape images starting with a `FUJI`
       header chunk followed by `baud`, `data`, and A8CAS signal chunks.'''
    __slots__ = ()

    @classmethod
    def _header_valid(cls: type[Atari8BitCAS], header: FixedHeader | VariableHeader, rom: ROBinary) -> bool:
        return _validate_cas_chunks(rom)

    @property
    def media(self: Self) -> str:
        '''Return the physical media type for this cassette image.'''
        return MagneticMedia.COMPACT_CASSETTE


XEX_HEADER_REGEX: Final = re.compile(rb'\xff\xff.{4}', re.DOTALL)


def _validate_xex_first_end(end: int, header: BaseHeader, _file: ROBinary) -> ValidationStatus:
    '''Validate that the first XEX segment start/end range is well-formed.'''
    start = header.fields.get_value(int, 'First Segment Start')

    if start == 0xffff:
        return (False, 'First XEX segment start address cannot be 0xFFFF')

    if start <= end:
        return (True, '')

    return (False, f'First XEX segment end 0x{end:04x} precedes start 0x{start:04x}')


def _validate_xex_segments(rom: ROBinary) -> bool:
    '''Validate that an XEX file consists of one or more complete load segments to EOF.'''
    with stream_lock(rom), preserve_stream_position(rom):
        size = file_size(rom)
        if size < 7:
            return False

        rom.seek(0)
        if rom.read(2) != b'\xff\xff':
            return False

        offset = 2
        segments = 0
        while offset < size:
            if size - offset < 2:
                return False
            word = int.from_bytes(rom.read(2), 'little')
            offset += 2
            if word == 0xffff:
                continue
            if size - offset < 2:
                return False
            end = int.from_bytes(rom.read(2), 'little')
            offset += 2
            if end < word:
                return False
            seg_len = end - word + 1
            offset += seg_len
            if offset > size:
                return False
            rom.seek(offset)
            segments += 1

        return segments > 0 and offset == size


class Atari8BitXEXHeader(
    FixedHeader,
    name='XEX Header',
    regex=XEX_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='First Segment Start', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='First Segment End', type=FieldType.INTEGER, size=2, little_endian=True),
    ),
    data=(
        HeaderDataMeta(name='First Segment Start', type=int),
        HeaderDataMeta(name='First Segment End', type=int, validator=_validate_xex_first_end),
    ),
):
    '''Class for Atari 8-bit XEX binary load executable headers.'''
    __slots__ = ()


class Atari8BitXEX(
    FlatROM,
    name='Atari 8-bit Computer Executable in XEX Format',
    id='atari-8bit-xex',
    file_extensions=frozenset({
        '.com',
        '.exe',
        '.xex',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(Atari8BitXEXHeader,),
    file_size=FileSizeConstraint(
        minimum=7,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for Atari 8-bit computer binary load executables in XEX format.

       XEX files start with the `0xFFFF` header word followed by one or
       more load segments with 16-bit little-endian start and end
       addresses and optional run (`0x02E0`) / init (`0x02E2`) vectors.'''
    __slots__ = ()

    @classmethod
    def _match_format(cls: type[Atari8BitXEX], file: Path | FileObjectInfo, *args: Any, **kwargs: Any) -> FormatMatch:
        result = super()._match_format(file, *args, **kwargs)
        return FormatMatch.BAD_STRUCTURE if result == FormatMatch.PARTIAL_STRUCTURE_MATCH else result

    @classmethod
    def _header_valid(cls: type[Atari8BitXEX], header: FixedHeader | VariableHeader, rom: ROBinary) -> bool:
        return _validate_xex_segments(rom)


_BAS_HEADER_SIZE: Final = 14


def _looks_like_atari_basic(data: bytes, size: int) -> bool:
    '''Heuristically check whether data is an Atari 8-bit tokenized BASIC program.

       Saved Atari BASIC files begin with seven 16-bit little-endian pointers
       (LOMEM, VNTP, VNTD, VVTP, STMTAB, STMCUR, STARP) followed by the
       variable name table, 8-byte-per-entry variable value table, and
       tokenized statement table up to STARP.'''
    if size < _BAS_HEADER_SIZE + 4 or len(data) < _BAS_HEADER_SIZE:
        return False

    lomem = int.from_bytes(data[0x00:0x02], 'little')
    vntp = int.from_bytes(data[0x02:0x04], 'little')
    vntd = int.from_bytes(data[0x04:0x06], 'little')
    vvtp = int.from_bytes(data[0x06:0x08], 'little')
    stmtab = int.from_bytes(data[0x08:0x0a], 'little')
    stmcur = int.from_bytes(data[0x0a:0x0c], 'little')
    starp = int.from_bytes(data[0x0c:0x0e], 'little')

    if lomem != 0:
        return False
    if not (vntp <= vntd <= vvtp <= stmtab < stmcur < starp):
        return False
    if (stmtab - vvtp) % 8 != 0:
        return False

    return _BAS_HEADER_SIZE + (starp - vntp) == size


class Atari8BitBAS(
    FlatROM,
    name='Atari 8-bit Computer Tokenized BASIC Program',
    id='atari-8bit-bas',
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({
        '.bas',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(
        minimum=_BAS_HEADER_SIZE + 4,
        maximum=64 * _KB,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for Atari 8-bit computer tokenized BASIC programs.

       Headerless Atari BASIC programs begin with a 14-byte pointer table
       (LOMEM, VNTP, VNTD, VVTP, STMTAB, STMCUR, STARP) used for heuristic
       identification.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[Atari8BitBAS], file: ROBinary, size: int) -> bool:
        with stream_lock(file):
            return _looks_like_atari_basic(file.read(_BAS_HEADER_SIZE), size)


ATARI_8BIT: Final = CompoundROMFormat(
    name='Atari 8-bit Computer ROM',
    id='atari-8bit',
    aliases=frozenset(),
    platform=PLATFORM,
    formats=(
        Atari8BitCAR,
        Atari8BitATR,
        Atari8BitATX,
        Atari8BitDCM,
        Atari8BitCAS,
        Atari8BitXEX,
        Atari8BitBAS,
    ),
)

#: The formats provided by this module.
FORMATS: Final = (
    ATARI_8BIT,
    Atari8BitCAR,
    Atari8BitATR,
    Atari8BitATX,
    Atari8BitDCM,
    Atari8BitCAS,
    Atari8BitXEX,
    Atari8BitBAS,
)
