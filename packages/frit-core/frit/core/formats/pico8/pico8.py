# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for PICO-8 cartridges.

   Cartridges for the PICO-8 fantasy console exist in three formats:

   - a text format (`.p8`), which starts with a header naming the
     console and the version of the format, followed by the assets of
     the game in sections;
   - a PNG format (`.p8.png`), which is a picture of a cartridge that
     hides the cartridge data in the lowest bits of its pixels;
   - a raw format (`.p8.rom`), which is the 32 KiB of cartridge data
     on its own.

   The cartridge data of the latter two holds the assets of the game
   in the layout of the memory of the console, followed from 0x4300
   by the program, which may be compressed.'''

import re

from typing import TYPE_CHECKING, cast
lazy import os
lazy import zlib

from .._platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import BaseHeader, FixedHeader, VariableHeader
from ...rom.header.data import HeaderDataMeta, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...types.format import PRIORITY_HEURISTIC
lazy from ...file.expansion import check_expanded_size

if TYPE_CHECKING:
    from typing import Final

    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary

PLATFORM: Final = Platform.PICO_8

PICO8_TEXT_HEADER_REGEX: Final = re.compile(rb'''
\A(
pico-8\ cartridge\ //\ http://www\.pico-8\.com\r?\n # Signature
version\ \d+\r?\n   # Version of the format
)
''', re.VERBOSE)

PICO8_PNG_HEADER_REGEX: Final = re.compile(rb'''
\x89PNG\r\n\x1a\n   # PNG signature
\0\0\0\x0dIHDR      # Length and type of the image header chunk
\0\0\0\xa0          # Width (160)
\0\0\0\xcd          # Height (205)
\x08                # Bit depth (8)
\x06                # Color type (truecolor with alpha)
\0                  # Compression method (deflate)
\0                  # Filter method (adaptive)
\0                  # Interlace method (none)
.{4}                # CRC of the image header chunk
''', re.VERBOSE | re.DOTALL)

# The largest text or PNG cartridge that is read. Neither format has a
# documented limit, but the amount of data that a cartridge can hold
# keeps both far below this.
_MAX_FILE_SIZE: Final = 1024 * 1024

# Delimiter line of a section of a text cartridge.
_SECTION_REGEX: Final = re.compile(rb'^__(\w+)__\r?$', re.MULTILINE)

# The size of the cartridge data, which holds the assets and the program.
_CART_SIZE: Final = 0x8000

# The offset of the program in the cartridge data.
_CODE_OFFSET: Final = 0x4300

# The offset of the version of the format, which follows the cartridge
# data in a PNG cartridge.
_VERSION_OFFSET: Final = 0x8000

# The dimensions of the picture of a PNG cartridge, which has four
# channels of eight bits each. Every pixel hides one byte.
_PNG_WIDTH: Final = 160
_PNG_HEIGHT: Final = 205
_PNG_CHANNELS: Final = 4
_PNG_STRIDE: Final = _PNG_WIDTH * _PNG_CHANNELS
_PNG_SIGNATURE_SIZE: Final = 8

# Markers that start a compressed program.
_LEGACY_COMPRESSION_MARKER: Final = b':c:\0'
_PXA_COMPRESSION_MARKER: Final = b'\0pxa'

# The size of the header of a compressed program: the marker, and two
# big-endian 16-bit integers.
_COMPRESSION_HEADER_SIZE: Final = 8

_FORMAT_PLAIN: Final = 'Plain text'
_FORMAT_LEGACY: Final = 'Compressed (legacy)'
_FORMAT_PXA: Final = 'Compressed (PXA)'

# Bytes of a program stored as plain text that are control characters
# other than a tab, a line feed, or a carriage return.
_CONTROL_CHARACTERS: Final = re.compile(rb'[\x01-\x08\x0b\x0c\x0e-\x1f]')


def _code_format(code: bytes) -> str:
    '''Determine how the program in the code area of the cartridge data is stored.'''
    if code.startswith(_LEGACY_COMPRESSION_MARKER):
        return _FORMAT_LEGACY

    if code.startswith(_PXA_COMPRESSION_MARKER):
        return _FORMAT_PXA

    return _FORMAT_PLAIN


def _parse_text_signature(header: BaseHeader) -> str:
    '''Parse the signature line of a text cartridge.'''
    return header.fields.get_value(bytes, 'Signature').decode('ascii').rstrip('\r')


def _parse_text_version(header: BaseHeader) -> int:
    '''Parse the version of the format from the version line of a text cartridge.'''
    return int(header.fields.get_value(bytes, 'Version').split(b' ', 1)[1])


def _parse_sections(_header: BaseHeader, file: ROBinary) -> list[str]:
    '''Parse the names of the sections of a text cartridge, in the order that they are found in.'''
    file.seek(0, os.SEEK_SET)

    return [x[1].decode('ascii', errors='replace') for x in _SECTION_REGEX.finditer(file.read(_MAX_FILE_SIZE))]


class PICO8TextHeader(
    VariableHeader,
    name='PICO-8 text cartridge header',
    regex=PICO8_TEXT_HEADER_REGEX,
    min_offset=0,
    min_size=52,
    max_size=64,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Signature',
            type=FieldType.VARIABLE_STRING,
            extra=b'\n',
        ),
        HeaderFieldMeta(
            name='Version',
            type=FieldType.VARIABLE_STRING,
            extra=b'\n',
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Signature',
            parser=_parse_text_signature,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Version',
            parser=_parse_text_version,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Sections',
            parser=_parse_sections,
        ),
    ),
):
    '''Class for the headers of PICO-8 cartridges in text format.

       The header consists of the first two lines of the file:

       - the signature ‘pico-8 cartridge // http://www.pico-8.com’;
       - the word ‘version’ followed by the version of the format
         as a decimal number.

       Both must be present for the class to recognize the header.
       Lines may end with a line feed, or with a carriage return
       followed by one.

       The header is followed by the sections of the cartridge, each
       of which starts with a line holding its name between pairs of
       underscores, such as ‘__lua__’ for the program. They are not
       part of the header, but their names are parsed as the
       ‘Sections’ data entry.'''
    __slots__ = ()


def _unfilter_png(data: bytes) -> bytes | None:
    '''Reverse the filtering of the scanlines of the picture of a PNG cartridge.

       `data` is the decompressed image data, in which every scanline
       is preceded by a byte giving the type of its filter. Returns
       the pixels of the picture, or None if a scanline uses a filter
       type that is not defined.'''
    pixels = bytearray()
    previous = bytes(_PNG_STRIDE)

    for start in range(0, len(data), _PNG_STRIDE + 1):
        line = bytearray(data[start + 1:start + 1 + _PNG_STRIDE])

        match data[start]:
            case 0:  # None
                pass
            case 1:  # Sub
                for i in range(_PNG_CHANNELS, _PNG_STRIDE):
                    line[i] = (line[i] + line[i - _PNG_CHANNELS]) & 0xff
            case 2:  # Up
                for i in range(_PNG_STRIDE):
                    line[i] = (line[i] + previous[i]) & 0xff
            case 3:  # Average
                for i in range(_PNG_STRIDE):
                    left = line[i - _PNG_CHANNELS] if i >= _PNG_CHANNELS else 0
                    line[i] = (line[i] + ((left + previous[i]) >> 1)) & 0xff
            case 4:  # Paeth
                for i in range(_PNG_STRIDE):
                    left = line[i - _PNG_CHANNELS] if i >= _PNG_CHANNELS else 0
                    upper_left = previous[i - _PNG_CHANNELS] if i >= _PNG_CHANNELS else 0
                    estimate = left + previous[i] - upper_left
                    distances = (abs(estimate - left), abs(estimate - previous[i]), abs(estimate - upper_left))
                    predictor = (left, previous[i], upper_left)[distances.index(min(distances))]
                    line[i] = (line[i] + predictor) & 0xff
            case _:
                return None

        pixels += line
        previous = bytes(line)

    return bytes(pixels)


def _read_png_cart(file: ROBinary) -> bytes | None:
    '''Read the data that is hidden in the picture of a PNG cartridge.

       Every pixel of the picture hides one byte in the two lowest
       bits of each of its channels, which from the highest bits of
       the byte to the lowest are those of the alpha, red, green, and
       blue channels. Returns one byte for every pixel, or None if
       the picture cannot be decoded.

       The caller is expected to have checked the image header.'''
    file.seek(_PNG_SIGNATURE_SIZE, os.SEEK_SET)
    data = file.read(_MAX_FILE_SIZE)
    compressed = bytearray()
    pos = 0

    # Each chunk is a big-endian 32-bit length, a four byte type, its
    # data, and a CRC of its type and data.
    while pos + 12 <= len(data):
        length = int.from_bytes(data[pos:pos + 4], 'big')
        chunk_type = data[pos + 4:pos + 8]
        chunk_end = pos + 8 + length
        if chunk_end + 4 > len(data):
            return None

        if chunk_type == b'IEND':
            break

        if chunk_type == b'IDAT':
            if zlib.crc32(data[pos + 4:chunk_end]) != int.from_bytes(data[chunk_end:chunk_end + 4], 'big'):
                return None

            compressed += data[pos + 8:chunk_end]

        pos = chunk_end + 4
    else:
        return None

    expected = _PNG_HEIGHT * (_PNG_STRIDE + 1)

    try:
        check_expanded_size(expected)
        raw = zlib.decompressobj().decompress(bytes(compressed), expected)
    except zlib.error:
        return None

    if len(raw) != expected:
        return None

    pixels = _unfilter_png(raw)

    if pixels is None:
        return None

    return bytes(
        (pixels[i + 3] & 0x03) << 6 | (pixels[i] & 0x03) << 4 | (pixels[i + 1] & 0x03) << 2 | (pixels[i + 2] & 0x03)
        for i in range(0, len(pixels), _PNG_CHANNELS)
    )


def _png_cart(header: BaseHeader, file: ROBinary) -> bytes | None:
    '''Return the file data shared by the header's field hooks.'''
    return cast('FixedHeader', header)._parse_file_once(file, _read_png_cart)


def _parse_png_version(header: BaseHeader, file: ROBinary) -> int | None:
    '''Parse the version of the format, which is None if the picture cannot be decoded.'''
    cart = _png_cart(header, file)

    return None if cart is None else cart[_VERSION_OFFSET]


def _validate_png_version(version: int | None) -> ValidationStatus:
    '''Validate that the data hidden in the picture could be read.'''
    if version is None:
        return (False, 'Cartridge data could not be decoded from the picture')

    return (True, '')


def _parse_png_code_format(header: BaseHeader, file: ROBinary) -> str | None:
    '''Parse how the program is stored, which is None if the picture cannot be decoded.'''
    cart = _png_cart(header, file)

    return None if cart is None else _code_format(cart[_CODE_OFFSET:_CART_SIZE])


class PICO8PNGHeader(
    FixedHeader,
    name='PICO-8 PNG cartridge image header',
    regex=PICO8_PNG_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='PNG Signature',
            type=FieldType.FIXED_STRING,
            size=_PNG_SIGNATURE_SIZE,
        ),
        HeaderFieldMeta(
            name='Chunk Length',
            type=FieldType.INTEGER,
            size=4,
        ),
        HeaderFieldMeta(
            name='Chunk Type',
            type=FieldType.FIXED_STRING,
            size=4,
        ),
        HeaderFieldMeta(
            name='Width',
            type=FieldType.INTEGER,
            size=4,
        ),
        HeaderFieldMeta(
            name='Height',
            type=FieldType.INTEGER,
            size=4,
        ),
        HeaderFieldMeta(
            name='Bit Depth',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Color Type',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Compression Method',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Filter Method',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Interlace Method',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Chunk CRC',
            type=FieldType.INTEGER,
            size=4,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='PNG Signature',
            type=bytes,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Width',
            type=int,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Height',
            type=int,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Version',
            parser=_parse_png_version,
            validator=_validate_png_version,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Code Format',
            parser=_parse_png_code_format,
        ),
    ),
):
    '''Class for the image headers of PICO-8 cartridges in PNG format.

       A PNG cartridge is an ordinary PNG file, which starts with the
       signature of the format followed by the image header chunk.
       The picture is always 160 by 205 pixels with four channels of
       eight bits each, which along with the lack of interlacing is
       what the class requires to recognize the header.

       The cartridge itself is hidden in the picture and is not part
       of the header. Every pixel holds one byte in the two lowest
       bits of each of its channels, which gives room for the 32 KiB
       of cartridge data and 32 more bytes. The remaining data
       entries are parsed from it instead:

       - ‘Version’ is the version of the format, which is the byte
         that follows the cartridge data. A picture that cannot be
         decoded is not recognized.
       - ‘Code Format’ indicates whether the program of the
         cartridge is stored as plain text, or compressed in the
         legacy or the PXA format.'''
    __slots__ = ()


def _looks_like_pico8_rom(data: bytes) -> bool:
    '''Heuristically check whether data looks like PICO-8 cartridge data.

       The assets of a cartridge have no structure that can be
       checked, so this only examines the code area, which runs from
       0x4300 to the end of the data. A compressed program starts
       with one of two markers followed by the size of the program
       and, in the PXA format, the size of the compressed data, which
       have to be possible. A program in plain text ends at the first
       zero byte, has to be followed by nothing but zero bytes, and may
       not hold control characters other than tabs and line endings.
       Cartridges without a program are not matched.

       The checks of the sizes and of plain text are not documented
       properties of the format.'''
    code = data[_CODE_OFFSET:_CART_SIZE]
    code_format = _code_format(code)

    if code_format == _FORMAT_PLAIN:
        text = code.rstrip(b'\0')

        return bool(text) and b'\0' not in text and _CONTROL_CHARACTERS.search(text) is None

    code_size = int.from_bytes(code[4:6], 'big')
    compressed_size = int.from_bytes(code[6:8], 'big')

    # The legacy format stores two zero bytes in place of the size of
    # the compressed data.
    if code_format == _FORMAT_LEGACY:
        return code_size > 0 and compressed_size == 0

    # The size of the compressed data includes the header, and a program
    # is only compressed if that does not make it larger.
    return _COMPRESSION_HEADER_SIZE < compressed_size <= min(len(code), code_size)


class PICO8Text(
    FlatROM,
    name='PICO-8 Cartridge in Text Format',
    id='pico8-pico8-p8',
    aliases=frozenset({
        'p8',
    }),
    file_extensions=frozenset({
        '.p8',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(
        minimum=PICO8TextHeader.META.min_size,
        maximum=_MAX_FILE_SIZE,
    ),
    headers=(
        PICO8TextHeader,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for PICO-8 cartridges in text format.

       These are text files that start with a two line header naming
       the console and the version of the format, which is followed by
       the program and the other assets of the game in sections.'''
    __slots__ = ()


class PICO8PNG(
    FlatROM,
    name='PICO-8 Cartridge in PNG Format',
    id='pico8-pico8-png',
    aliases=frozenset({
        'p8.png',
        'p8png',
    }),
    file_extensions=frozenset({
        '.p8.png',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(
        minimum=PICO8PNGHeader.META.size,
        maximum=_MAX_FILE_SIZE,
    ),
    headers=(
        PICO8PNGHeader,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for PICO-8 cartridges in PNG format.

       These are PNG files holding a picture of a cartridge that is
       160 by 205 pixels in size, in the lowest bits of which the
       cartridge data is hidden.

       Other PNG files of the same dimensions and pixel format are
       indistinguishable from cartridges.'''
    __slots__ = ()


class PICO8ROM(
    FlatROM,
    name='PICO-8 Cartridge in Raw Format',
    id='pico8-pico8-rom',
    priority=PRIORITY_HEURISTIC,
    aliases=frozenset({
        'p8.rom',
        'p8rom',
    }),
    file_extensions=frozenset({
        '.p8.rom',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(
        minimum=_CART_SIZE,
        maximum=_CART_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for PICO-8 cartridges in raw format.

       These consist of the 32 KiB of cartridge data and nothing else,
       so they have no header.

       Files with a matching extension are additionally checked
       heuristically for holding a program in their code area that is
       either compressed in one of the two formats that the console
       uses or plain text, reporting FormatMatch.HEURISTIC_MATCH if the
       check passes.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[PICO8ROM], file: ROBinary, size: int) -> bool:
        return _looks_like_pico8_rom(file.read(size))


PICO8: Final = CompoundROMFormat(
    name='PICO-8 Cartridge',
    id='pico8-pico8',
    aliases=frozenset({
        'pico-8',
        'pico8',
    }),
    platform=PLATFORM,
    formats=(
        PICO8Text,
        PICO8PNG,
        PICO8ROM,
    ),
)


#: The formats provided by this module.
FORMATS: Final = (
    PICO8,
    PICO8Text,
    PICO8PNG,
    PICO8ROM,
)
