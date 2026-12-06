# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''PICO-8 cartridges exist in a text format, a PNG format that hides the cartridge data in a picture, and a raw format.

   The three formats and their extensions, the raw format being the 32 KiB of cartridge data, and the code area
   that starts at 0x4300 of it:
   https://www.lexaloffle.com/dl/docs/pico-8_manual.txt

   Header and section delimiter lines of the text format:
   https://github.com/dansanderson/picotool/blob/main/pico8/game/formatter/p8.py

   Encoding of the cartridge data in the two lowest bits of the alpha, red, green, and blue channels of each
   pixel, the version byte at 0x8000, and the header of a program compressed in the legacy format:
   https://github.com/dansanderson/picotool/blob/main/pico8/game/formatter/p8png.py

   Markers of both compression formats, and the header of a program compressed in the PXA format:
   https://github.com/dansanderson/lexaloffle/blob/main/pxa_compress_snippets.c

   Structure of PNG files, and the filters that are applied to their scanlines:
   https://www.w3.org/TR/png-3/

   The heuristic checks of raw cartridges, and the limits on file sizes other than that of raw cartridges, are
   not documented properties of the formats, so their tests are based on the implementation.

   RetroAchievements does not support PICO-8:
   https://github.com/RetroAchievements/rcheevos/blob/master/src/rhash/hash.c
'''

import zlib

from functools import cache
from typing import TYPE_CHECKING
lazy from io import BytesIO

import pytest

from frit.core.formats.pico8 import PICO8, PICO8PNG, PICO8ROM, PICO8PNGHeader, PICO8Text, PICO8TextHeader
from frit.core.types.format import FormatMatch
lazy from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path
    from typing import Final

_TEXT_HEADER_NAME: Final = PICO8TextHeader.META.name
_PNG_HEADER_NAME: Final = PICO8PNGHeader.META.name
_SIGNATURE: Final = b'pico-8 cartridge // http://www.pico-8.com'
_PROGRAM: Final = b'print("frit")\n'
_WIDTH: Final = 160
_HEIGHT: Final = 205
_CART_SIZE: Final = 0x8000
_CODE_OFFSET: Final = 0x4300
_CART_PREFIX: Final = bytes(index * 13 % 251 for index in range(_CODE_OFFSET))
_PICTURE: Final = bytes((index * 7) & 0xfc for index in range(_WIDTH * _HEIGHT))
_BITS_0_1: Final = bytes(value & 3 for value in range(0x100))
_BITS_2_3: Final = bytes(value >> 2 & 3 for value in range(0x100))
_BITS_4_5: Final = bytes(value >> 4 & 3 for value in range(0x100))
_BITS_6_7_OPAQUE: Final = bytes(0xfc | value >> 6 for value in range(0x100))


def _build_text(
    *,
    signature: bytes = _SIGNATURE,
    version: bytes = b'version 41',
    newline: bytes = b'\n',
    sections: Sequence[str] = ('lua', 'gfx', 'sfx'),
) -> bytes:
    '''Build a synthetic text cartridge with the given header lines and a line of content in each section.'''
    lines = [signature, version]

    for section in sections:
        lines += [f'__{section}__'.encode('ascii'), _PROGRAM.rstrip(b'\n') if section == 'lua' else b'0123456789abcdef']

    return newline.join(lines) + newline


@cache
def _build_cart(code: bytes = _PROGRAM, *, version: int = 41) -> bytes:
    '''Build the data that a PNG cartridge hides: the cartridge data, the version, and padding to one byte per pixel.'''
    data = _CART_PREFIX + code.ljust(_CART_SIZE - _CODE_OFFSET, b'\0')
    assert len(data) == _CART_SIZE

    return data + bytes((version,)) + bytes(_WIDTH * _HEIGHT - _CART_SIZE - 1)


def _repeat(value: int, size: int) -> int:
    '''Return an integer whose `size` bytes all have the given value.'''
    return int.from_bytes(bytes((value,)) * size)


def _subtract(minuend: bytes, subtrahend: bytes) -> bytes:
    '''Subtract each byte of `subtrahend` from the byte of `minuend` at the same position, modulo 256.

       The bytes are packed into integers, and the highest bit of each byte is
       handled separately, so that no borrow crosses from one byte into the next.'''
    size = len(minuend)
    high, low = _repeat(0x80, size), _repeat(0x7f, size)
    x, y = int.from_bytes(minuend), int.from_bytes(subtrahend)

    return (((x | high) - (y & low)) ^ ((x ^ y ^ high) & high)).to_bytes(size)


def _average(first: bytes, second: bytes) -> bytes:
    '''Return the mean of the bytes at each position of `first` and `second`, rounded down.

       The bytes are packed into integers, and the sum of each pair is split into
       the bits they share and half of the bits they do not, which cannot carry.'''
    size = len(first)
    x, y = int.from_bytes(first), int.from_bytes(second)

    return ((x & y) + ((x ^ y) >> 1 & _repeat(0x7f, size))).to_bytes(size)


def _paeth(left: int, up: int, upper_left: int) -> int:
    '''The Paeth predictor of the PNG specification.'''
    estimate = left + up - upper_left
    distance_left, distance_up, distance_upper_left = abs(estimate - left), abs(estimate - up), abs(estimate - upper_left)

    if distance_left <= distance_up and distance_left <= distance_upper_left:
        return left

    return up if distance_up <= distance_upper_left else upper_left


def _filter_scanline(filter_type: int, line: bytes, previous: bytes) -> bytes:
    '''Apply one of the filters of the PNG specification to a scanline of pixels of four bytes each.

       Scanlines are left as they are for filter types that the specification does not define.'''
    left, upper_left = bytes(4) + line[:-4], bytes(4) + previous[:-4]
    predictors = {
        1: lambda: left,
        2: lambda: previous,
        3: lambda: _average(left, previous),
        4: lambda: bytes(map(_paeth, left, previous, upper_left)),
    }

    return _subtract(line, predictors[filter_type]()) if filter_type in predictors else line


def _png_chunk(chunk_type: bytes, data: bytes, *, crc: int | None = None) -> bytes:
    '''Build a PNG chunk, with a correct CRC unless given.'''
    crc = zlib.crc32(chunk_type + data) if crc is None else crc

    return len(data).to_bytes(4, 'big') + chunk_type + data + crc.to_bytes(4, 'big')


@cache
def _hide(cart: bytes) -> bytes:
    '''Hide `cart` in the pixels of a picture, one byte in each pixel of four channels.

       Every byte is split over the two lowest bits of the alpha, red, green, and blue channels of a pixel, from
       its highest bits to its lowest. The other bits of the channels hold the picture, which is arbitrary here.
       The two bits for each channel are picked out of all bytes at once with translation tables, and are combined
       with the picture by packing both into integers, as the lowest two bits of the picture are always clear.'''
    assert len(cart) == _WIDTH * _HEIGHT
    size = len(cart)
    picture = int.from_bytes(_PICTURE)
    channels = (
        (picture | int.from_bytes(cart.translate(_BITS_4_5))).to_bytes(size),
        (picture ^ _repeat(0x54, size) | int.from_bytes(cart.translate(_BITS_2_3))).to_bytes(size),
        (picture ^ _repeat(0xa8, size) | int.from_bytes(cart.translate(_BITS_0_1))).to_bytes(size),
        cart.translate(_BITS_6_7_OPAQUE),
    )
    pixels = bytearray(size * 4)

    for index, channel in enumerate(channels):
        pixels[index::4] = channel

    return bytes(pixels)


@cache
def _build_png(
    cart: bytes | None = None,
    *,
    width: int = _WIDTH,
    height: int = _HEIGHT,
    bit_depth: int = 8,
    color_type: int = 6,
    interlace: int = 0,
    filters: tuple[int, ...] = (0, 1, 2, 3, 4),
    idat_count: int = 1,
    idat_crc: int | None = None,
    image_data: bytes | None = None,
    excess: bytes = b'',
) -> bytes:
    '''Build a synthetic PNG cartridge that hides `cart` in a picture, using the given filters for its scanlines in turn.

       `image_data` replaces the compressed image data, and `excess` is added to the image data before compression.
       The result is cached, as many tests use the same cartridges.'''
    pixels = _hide(_build_cart() if cart is None else cart)
    stride = _WIDTH * 4
    raw = bytearray()
    previous = bytes(stride)

    for row in range(len(pixels) // stride):
        line = pixels[row * stride:(row + 1) * stride]
        filter_type = filters[row % len(filters)]
        raw += bytes((filter_type,)) + _filter_scanline(filter_type, line, previous)
        previous = line

    compressed = zlib.compress(bytes(raw) + excess) if image_data is None else image_data
    step = max(-(-len(compressed) // idat_count), 1)
    header = width.to_bytes(4, 'big') + height.to_bytes(4, 'big') + bytes((bit_depth, color_type, 0, 0, interlace))

    return (
        b'\x89PNG\r\n\x1a\n'
        + _png_chunk(b'IHDR', header)
        + _png_chunk(b'tEXt', b'Comment\0frit')
        + b''.join(_png_chunk(b'IDAT', compressed[i:i + step], crc=idat_crc) for i in range(0, max(len(compressed), 1), step))
        + _png_chunk(b'IEND', b'')
    )


def _build_rom(code: bytes = _PROGRAM) -> bytes:
    '''Build a synthetic raw cartridge, which is the cartridge data on its own.'''
    return _build_cart(code)[:_CART_SIZE]


def _compressed(marker: bytes, code_size: int, compressed_size: int) -> bytes:
    '''Build the header of a compressed program, followed by arbitrary compressed data.'''
    return marker + code_size.to_bytes(2, 'big') + compressed_size.to_bytes(2, 'big') + bytes(range(1, 0x40))


def test_text_header_fields() -> None:
    '''The signature and the version MUST be read from the first two lines.'''
    header = PICO8TextHeader(BytesIO(_build_text()))
    assert header.offset == 0
    assert header.raw == _SIGNATURE + b'\nversion 41\n'
    assert header['Signature'].value == _SIGNATURE.decode('ascii')
    assert header['Version'].value == 41
    assert header['Sections'].value == ['lua', 'gfx', 'sfx']


@pytest.mark.parametrize('ext, expected', (('.p8', FormatMatch.FULL_MATCH), ('.txt', FormatMatch.STRUCTURE_MATCH)))
@pytest.mark.parametrize('newline', (b'\n', b'\r\n'))
@pytest.mark.parametrize('version', (0, 5, 8, 41, 1234))
def test_text_detection(ext: str, expected: FormatMatch, newline: bytes, version: int, tmp_path: Path) -> None:
    '''Text cartridges MUST be detected by their header, with either kind of line ending.'''
    path = tmp_path / f'game{ext}'
    path.write_bytes(_build_text(version=f'version {version}'.encode('ascii'), newline=newline))
    assert PICO8Text.file_match(path) == expected
    assert PICO8.file_match(path) == expected
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (PICO8Text,)
    rom = PICO8Text(path)
    assert rom.headers[_TEXT_HEADER_NAME]['Signature'].value == _SIGNATURE.decode('ascii')
    assert rom.headers[_TEXT_HEADER_NAME]['Version'].value == version
    assert rom.headers[_TEXT_HEADER_NAME]['Sections'].value == ['lua', 'gfx', 'sfx']
    assert rom.hashes['retroachievements_hash'] == 'Not Supported'
    assert rom.hashes['libretro_crc'] == f'{str(rom.hashes["crc32"]).upper()}|crc'


@pytest.mark.parametrize('sections', (
    (),
    ('lua',),
    ('lua', 'gfx', 'label', 'gff', 'map', 'sfx', 'music'),
    ('gfx', 'lua'),
))
def test_text_sections(sections: tuple[str, ...]) -> None:
    '''The names of all sections MUST be parsed in the order that they are found in.'''
    assert PICO8TextHeader(BytesIO(_build_text(sections=sections)))['Sections'].value == list(sections)


def test_text_section_delimiters() -> None:
    '''Only lines that consist of nothing but a name between pairs of underscores MUST be parsed as sections.'''
    data = _build_text(sections=('lua',)) + b'x=__gfx__\n __map__\n__sfx__ \n__music__\n'
    assert PICO8TextHeader(BytesIO(data))['Sections'].value == ['lua', 'music']


@pytest.mark.parametrize('data', (
    _build_text(signature=b'pico-8 cartridge'),
    _build_text(signature=b'PICO-8 CARTRIDGE // HTTP://WWW.PICO-8.COM'),
    _build_text(signature=b' ' + _SIGNATURE),
    _build_text(signature=b'pico-8 cartridge // http://www_pico-8_com'),
    _build_text(version=b'version'),
    _build_text(version=b'version '),
    _build_text(version=b'version x'),
    _build_text(version=b'version 4.1'),
    _build_text(version=b'Version 41'),
    _build_text(version=b'__lua__'),
    _build_text(newline=b'\r'),
))
def test_text_bad_header(data: bytes, tmp_path: Path) -> None:
    '''Files that do not start with both header lines MUST NOT match.'''
    path = tmp_path / 'game.p8'
    path.write_bytes(data)
    assert PICO8Text.file_match(path) == FormatMatch.BAD_STRUCTURE


def test_text_header_not_at_start(tmp_path: Path) -> None:
    '''A header that is not at the start of the file MUST NOT match.'''
    path = tmp_path / 'game.p8'
    path.write_bytes(b'\n' + _build_text())
    assert PICO8Text.file_match(path) == FormatMatch.BAD_STRUCTURE


def test_png_header_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The image header MUST be read from the start of the file, and the version from the byte hidden after the cartridge data.'''
    from unittest.mock import Mock

    import frit.core.formats.pico8.pico8 as implementation

    source = BytesIO(_build_png(_build_cart(version=8)))
    source.seek(3)
    parse = Mock(wraps=implementation._read_png_cart)
    monkeypatch.setattr(implementation, '_read_png_cart', parse)
    header = PICO8PNGHeader(source)
    assert header.offset == 0
    assert len(header.raw) == 33
    assert header['PNG Signature'].value == b'\x89PNG\r\n\x1a\n'
    assert header['Width'].value == 160
    assert header['Height'].value == 205
    assert header.fields['Bit Depth'] == 8
    assert header.fields['Color Type'] == 6
    assert header['Version'].value == 8
    assert header['Version'].valid is True
    assert header['Code Format'].value == 'Plain text'
    parse.assert_called_once_with(source)
    assert source.tell() == 3


@pytest.mark.parametrize('name, expected', (
    ('game.p8.png', FormatMatch.FULL_MATCH),
    ('game.png', FormatMatch.STRUCTURE_MATCH),
    ('game.p8', FormatMatch.STRUCTURE_MATCH),
))
@pytest.mark.parametrize('filters', ((0,), (1,), (2,), (3,), (4,), (0, 1, 2, 3, 4), (4, 3, 2, 1, 0)))
def test_png_detection(name: str, expected: FormatMatch, filters: tuple[int, ...], tmp_path: Path) -> None:
    '''PNG cartridges MUST be detected by their image header, and decoded whichever filters their scanlines use.'''
    path = tmp_path / name
    path.write_bytes(_build_png(_build_cart(version=0x29), filters=filters))
    assert PICO8PNG.file_match(path) == expected
    assert PICO8.file_match(path) == expected
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (PICO8PNG,)
    rom = PICO8PNG(path)
    assert rom.headers[_PNG_HEADER_NAME]['Version'].value == 0x29
    assert rom.headers[_PNG_HEADER_NAME]['Code Format'].value == 'Plain text'
    assert rom.hashes['retroachievements_hash'] == 'Not Supported'
    assert rom.hashes['libretro_crc'] == f'{str(rom.hashes["crc32"]).upper()}|crc'


@pytest.mark.parametrize('version', (0x00, 0x01, 0x1b, 0x40, 0x6c, 0x80, 0xff))
def test_png_channel_order(version: int) -> None:
    '''Bytes MUST be assembled from the alpha, red, green, and blue channels, from their highest bits to their lowest.'''
    assert PICO8PNGHeader(BytesIO(_build_png(_build_cart(version=version))))['Version'].value == version


@pytest.mark.parametrize('code, expected', (
    (_PROGRAM, 'Plain text'),
    (b'', 'Plain text'),
    (_compressed(b':c:\0', 0x1234, 0), 'Compressed (legacy)'),
    (_compressed(b'\0pxa', 0x1234, 0x0047), 'Compressed (PXA)'),
    (b':c:x', 'Plain text'),
    (b'\0px', 'Plain text'),
))
def test_png_code_format(code: bytes, expected: str) -> None:
    '''The format of the program MUST be determined from the marker that starts the code area.'''
    assert PICO8PNGHeader(BytesIO(_build_png(_build_cart(code))))['Code Format'].value == expected


@pytest.mark.parametrize('idat_count', (1, 2, 7))
def test_png_split_image_data(idat_count: int) -> None:
    '''Image data MUST be read from all of the chunks that it is split over.'''
    assert PICO8PNGHeader(BytesIO(_build_png(_build_cart(version=8), idat_count=idat_count)))['Version'].value == 8


@pytest.mark.parametrize('build', (
    lambda: _build_png(width=128),
    lambda: _build_png(width=161),
    lambda: _build_png(height=128),
    lambda: _build_png(height=204),
    lambda: _build_png(width=205, height=160),
    lambda: _build_png(bit_depth=16),
    lambda: _build_png(color_type=2),
    lambda: _build_png(color_type=3),
    lambda: _build_png(interlace=1),
))
def test_png_bad_image_header(build: Callable[[], bytes], tmp_path: Path) -> None:
    '''PNG files with other dimensions or pixel formats, or that are interlaced, MUST NOT match.'''
    path = tmp_path / 'game.p8.png'
    path.write_bytes(build())
    assert PICO8PNG.file_match(path) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('build', (
    lambda: _build_png(idat_crc=0x1234_5678),
    lambda: _build_png(image_data=b'not deflate data'),
    lambda: _build_png(image_data=zlib.compress(bytes(0x1000))),  # too little image data
    lambda: _build_png(image_data=zlib.compress(bytes(_HEIGHT * (_WIDTH * 4 + 1) - 1))),
    lambda: _build_png(image_data=b''),
    lambda: _build_png(filters=(5,)),  # undefined filter types
    lambda: _build_png(filters=(0, 0xff)),
    lambda: b'\x89PNG\r\n\x1a\n' + _png_chunk(b'IHDR', _build_png()[0x10:0x1d]),  # no image data at all
    lambda: b'\x89PNG\r\n\x1a\n' + _png_chunk(b'IHDR', _build_png()[0x10:0x1d]) + _png_chunk(b'IEND', b''),
))
def test_png_undecodable(build: Callable[[], bytes], tmp_path: Path) -> None:
    '''PNG files whose picture cannot be decoded MUST NOT match.'''
    path = tmp_path / 'game.p8.png'
    path.write_bytes(build())
    assert PICO8PNG.file_match(path) == FormatMatch.BAD_STRUCTURE


def test_png_truncated(tmp_path: Path) -> None:
    '''PNG files that end within their image data MUST NOT match.'''
    data = _build_png()
    path = tmp_path / 'game.p8.png'
    path.write_bytes(data[:len(data) // 2])
    assert PICO8PNG.file_match(path) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('tail', (
    b'\x00\x00\x00\x10tEXtshort',
    _png_chunk(b'tEXt', b'example')[:-2],
    _png_chunk(b'IEND', b'')[:-1],
))
def test_png_truncated_chunk_after_image(tail: bytes, tmp_path: Path) -> None:
    '''A complete image stream MUST still have complete chunks through IEND.'''
    path = tmp_path / 'game.p8.png'
    path.write_bytes(_build_png()[:-12] + tail)
    assert PICO8PNG.file_match(path) == FormatMatch.BAD_STRUCTURE

def test_png_excess_image_data() -> None:
    '''Image data beyond the size of the picture MUST be ignored.'''
    data = _build_png(_build_cart(version=8), excess=bytes(0x1000))
    assert PICO8PNGHeader(BytesIO(data))['Version'].value == 8


def test_png_data_after_end(tmp_path: Path) -> None:
    '''Chunks after the end of the image MUST be ignored.'''
    path = tmp_path / 'game.p8.png'
    path.write_bytes(_build_png() + _png_chunk(b'IDAT', b'not deflate data'))
    assert PICO8PNG.file_match(path) == FormatMatch.FULL_MATCH


@pytest.mark.parametrize('code', (
    _PROGRAM,
    b'x',
    b'-- comment\r\n\tprint("\xe2\x99\xa5")\n',
    bytes(range(0x20, 0x100)),
    b'a' * (_CART_SIZE - _CODE_OFFSET),  # a program that fills the code area
    _compressed(b':c:\0', 1, 0),
    _compressed(b':c:\0', 0xffff, 0),
    _compressed(b'\0pxa', 9, 9),
    _compressed(b'\0pxa', 0xffff, 0x3d00),
    _compressed(b'\0pxa', 0x3d00, 0x3d00),
))
def test_rom_heuristic(code: bytes, tmp_path: Path) -> None:
    '''Raw cartridges that hold a plausible program in their code area MUST be heuristic matches.'''
    path = tmp_path / 'game.p8.rom'
    path.write_bytes(_build_rom(code))
    assert PICO8ROM.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert PICO8.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (PICO8ROM,)
    rom = PICO8ROM(path)
    assert rom.hashes['retroachievements_hash'] == 'Not Supported'
    assert rom.hashes['libretro_crc'] == f'{str(rom.hashes["crc32"]).upper()}|crc'


@pytest.mark.parametrize('code', (
    b'',  # no program
    b'print(1)\0print(2)\n',  # data after the end of the program
    b'print(1)\x01\n',  # control characters
    b'\x1bprint(1)\n',
    _compressed(b':c:\0', 0, 0),  # empty program
    _compressed(b':c:\0', 0x1234, 1),  # bytes that the legacy format requires to be zero
    _compressed(b'\0pxa', 0x1234, 0),  # no compressed data
    _compressed(b'\0pxa', 0x1234, 8),  # nothing but the header
    _compressed(b'\0pxa', 0x3d01, 0x3d01),  # compressed data larger than the code area
    _compressed(b'\0pxa', 0x0100, 0x0101),  # compressed data larger than the program
))
def test_rom_heuristic_rejected(code: bytes, tmp_path: Path) -> None:
    '''Raw cartridges failing any heuristic check MUST only match by extension.'''
    path = tmp_path / 'game.p8.rom'
    path.write_bytes(_build_rom(code))
    assert PICO8ROM.file_match(path) == FormatMatch.EXTENSION_MATCH
    assert isinstance(PICO8ROM(path), PICO8ROM)


@pytest.mark.parametrize('name', ('game.rom', 'game.p8', 'game.bin'))
def test_rom_other_extension(name: str, tmp_path: Path) -> None:
    '''Raw cartridges MUST NOT match without their whole extension, as they have no header to identify them by.'''
    path = tmp_path / name
    path.write_bytes(_build_rom())
    assert PICO8ROM.file_match(path) == FormatMatch.NO_MATCH


@pytest.mark.parametrize('size', (_CART_SIZE - 1, _CART_SIZE + 1, _CART_SIZE + 0x20))
def test_rom_bad_size(size: int, tmp_path: Path) -> None:
    '''Files that are not exactly 32 KiB in size MUST NOT match as raw cartridges.'''
    path = tmp_path / 'game.p8.rom'
    path.write_bytes(_build_rom().ljust(size, b'\0')[:size])
    assert PICO8ROM.file_match(path) == FormatMatch.INVALID


@pytest.mark.parametrize('fmt, size, expected', (
    (PICO8Text, 51, False),
    (PICO8Text, 52, True),
    (PICO8Text, 0x10_0000, True),
    (PICO8Text, 0x10_0001, False),
    (PICO8PNG, 32, False),
    (PICO8PNG, 33, True),
    (PICO8PNG, 0x10_0000, True),
    (PICO8PNG, 0x10_0001, False),
    (PICO8ROM, 0x7fff, False),
    (PICO8ROM, 0x8000, True),
    (PICO8ROM, 0x8001, False),
))
def test_size_limits(fmt: type[PICO8Text | PICO8PNG | PICO8ROM], size: int, expected: bool) -> None:
    '''Text and PNG cartridges MUST hold their header and be no more than 1 MiB in size, and raw cartridges MUST be 32 KiB in size.'''
    assert (size in fmt.META.file_size) is expected
