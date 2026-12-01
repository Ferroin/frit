# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Arduboy FX flash cart images are a chain of slots that each start with a 256 byte header.

   Layout of the header of a slot, the title screen, program, data, and saved data that follow it, the page
   numbers that link the slots, and the blank header that ends an image:
   https://github.com/MrBlinky/Arduboy-Python-Utilities/blob/main/flashcart-builder.py

   What makes a chain of slots intact is not a documented property of the format, so its tests are based on
   the implementation.

   RetroAchievements does not support flash cart images:
   https://github.com/RetroAchievements/rcheevos/blob/master/src/rhash/hash.c
'''

from typing import TYPE_CHECKING
lazy import hashlib

lazy from io import BytesIO

import pytest

from frit.core.formats.arduboy import ARDUBOY_FX, ArduboyFXFlashCart, ArduboyFXFlashCartHeader
from frit.core.types.format import FormatMatch
lazy from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path
    from typing import Final

_HEADER_NAME: Final = ArduboyFXFlashCartHeader.META.name
_PAGE: Final = 0x100
_NO_PAGE: Final = 0xffff
_PROGRAM: Final = bytes(index * 3 % 251 for index in range(0x300))
_DATA: Final = bytes(index * 5 % 251 for index in range(0x200))

# A category, a game with data, and a game without, as tuples of the list number, the text, the program, and the data.
_SLOTS: Final = (
    (0, (b'Games', b'A category'), b'', b''),
    (0, (b'FRIT Test', b'1.2', b'FRIT Authors', b'A synthetic game'), _PROGRAM, _DATA),
    (0, (b'Caf\xc3\xa9', b'1.0', b'FRIT Authors', b''), _PROGRAM, b''),
)


def _put(header: bytearray, offset: int, page: int) -> None:
    '''Store a big-endian 16-bit page number in a header.'''
    header[offset:offset + 2] = page.to_bytes(2, 'big')


def _build_image(
    slots: Sequence[tuple[int, tuple[bytes, ...], bytes, bytes]] = _SLOTS,
    *,
    magic: bytes = b'ARDUBOY',
    terminator: bytes = b'\xff' * _PAGE,
    first_previous: int = _NO_PAGE,
    next_offset: int = 0,
    size_offset: int = 0,
) -> bytes:
    '''Build a synthetic image as the flash cart builder does, ending with a blank header unless given.

       `next_offset` and `size_offset` are added to the next page and the slot size of the last slot.'''
    image = bytearray()
    previous = first_previous

    for index, (list_number, text, program, data) in enumerate(slots):
        page = len(image) // _PAGE
        slot_size = (len(program) + len(data)) // _PAGE + 5
        last = index == len(slots) - 1
        header = bytearray(magic + b'\xff' * (_PAGE - len(magic)))
        header[7] = list_number
        _put(header, 8, previous)
        _put(header, 10, page + slot_size + (next_offset if last else 0))
        _put(header, 12, slot_size + (size_offset if last else 0))
        header[14] = len(program) >> 7

        if program:
            _put(header, 15, page + 5)
            header[25:57] = hashlib.sha256(program + data).digest()

            if data:
                _put(header, 17, page + 5 + len(program) // _PAGE)
                _put(header, 21, len(data) // _PAGE)

        strings = b''.join(x + b'\0' for x in text)
        header[57:57 + len(strings)] = strings
        image += header + bytes(0x400) + program + data
        previous = page

    return bytes(image) + terminator


def test_header_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Every field of the first slot MUST be read from its offset, and the slots of the image MUST be counted.'''
    from unittest.mock import Mock

    import frit.core.formats.arduboy.flashcart as implementation

    source = BytesIO(_build_image(_SLOTS[1:]))
    source.seek(3)
    parse = Mock(wraps=implementation._read_chain)
    monkeypatch.setattr(implementation, '_read_chain', parse)
    header = ArduboyFXFlashCartHeader(source)
    assert len(header.raw) == _PAGE
    assert header.fields['Magic'] == b'ARDUBOY'
    assert header.fields['List'] == 0
    assert header.fields['Previous Page'] == _NO_PAGE
    assert header.fields['Next Page'] == 10
    assert header.fields['Slot Size'] == 10
    assert header.fields['Program Size'] == 6
    assert header.fields['Program Page'] == 5
    assert header.fields['Data Page'] == 8
    assert header.fields['Save Page'] == _NO_PAGE
    assert header.fields['Data Size'] == 2
    assert header.fields['Hash'] == hashlib.sha256(_PROGRAM + _DATA).digest()
    assert header['Programs'].value == 2
    assert header['Programs'].valid is True
    assert header['Categories'].value == 0
    assert header['Titles'].value == ['FRIT Test', 'Café']
    parse.assert_called_once_with(source)
    assert source.tell() == 3


@pytest.mark.parametrize('ext, expected', (('.bin', FormatMatch.FULL_MATCH), ('.img', FormatMatch.STRUCTURE_MATCH)))
@pytest.mark.parametrize('terminator', (b'\xff' * _PAGE, b'', b'\xff' * 0x1000, bytes(_PAGE)))
def test_detection(ext: str, expected: FormatMatch, terminator: bytes, tmp_path: Path) -> None:
    '''Images MUST be detected by the header of their first slot, whether or not a blank header ends them.'''
    path = tmp_path / f'flashcart{ext}'
    path.write_bytes(_build_image(terminator=terminator))
    assert ArduboyFXFlashCart.file_match(path) == expected
    assert ARDUBOY_FX.file_match(path) == expected
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (ArduboyFXFlashCart,)
    rom = ArduboyFXFlashCart(path)
    assert rom.headers[_HEADER_NAME]['Programs'].value == 2
    assert rom.headers[_HEADER_NAME]['Categories'].value == 1
    assert rom.headers[_HEADER_NAME]['Titles'].value == ['FRIT Test', 'Café']
    assert rom.hashes['retroachievements_hash'] == 'Not Supported'
    assert rom.hashes['libretro_crc'] == f'{str(rom.hashes["crc32"]).upper()}|crc'


@pytest.mark.parametrize('text, expected', (
    ((b'Title', b'1.0', b'Developer', b'Info'), 'Title'),
    ((b'', b'1.0', b'Developer', b'Info'), ''),
    ((b'T' * 198,), 'T' * 198),
    ((b'Bad \xff\xfe',), 'Bad ��'),
))
def test_titles(text: tuple[bytes, ...], expected: str) -> None:
    '''Titles MUST end at the first zero byte of the text, and be decoded as UTF-8.'''
    assert ArduboyFXFlashCartHeader(BytesIO(_build_image(((0, text, _PROGRAM, b''),))))['Titles'].value == [expected]


def test_title_without_terminator() -> None:
    '''A title that is not ended by a zero byte MUST end with the padding of the header.'''
    image = bytearray(_build_image(((0, (b'Title',), _PROGRAM, b''),)))
    image[57 + 5] = 0xff
    assert ArduboyFXFlashCartHeader(BytesIO(bytes(image)))['Titles'].value == ['Title']


@pytest.mark.parametrize('magic', (b'arduboy', b'ARDUBOX', b'\xff' * 7, b'\0' * 7))
def test_bad_magic(magic: bytes, tmp_path: Path) -> None:
    '''Files that do not start with the magic MUST NOT match.'''
    path = tmp_path / 'flashcart.bin'
    path.write_bytes(_build_image(magic=magic))
    assert ArduboyFXFlashCart.file_match(path) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('data, error', (
    (_build_image(first_previous=0), 'Slot at page 0 does not name the slot before it'),
    (_build_image(next_offset=1), 'Slot at page 15 is not followed by the slot that it names'),
    (_build_image(next_offset=-1), 'Slot at page 15 is not followed by the slot that it names'),
    (_build_image(size_offset=1, next_offset=1, terminator=b''), 'Slot at page 15 does not lie within the image'),
    (_build_image(size_offset=-8, next_offset=-8), 'Slot at page 15 does not lie within the image'),  # slot of no pages
    (_build_image()[:0x1600], 'Slot at page 15 does not lie within the image'),  # truncated image
    (_build_image(_SLOTS[:2], terminator=_build_image(_SLOTS[2:], terminator=b'')), 'Slot at page 15 does not name the slot before it'),
))
def test_broken_chain(data: bytes, error: str, tmp_path: Path) -> None:
    '''An image whose chain of slots is not intact MUST only be a partial match.'''
    path = tmp_path / 'flashcart.bin'
    path.write_bytes(data)
    assert ArduboyFXFlashCart.file_match(path) == FormatMatch.PARTIAL_STRUCTURE_MATCH
    header = ArduboyFXFlashCart(path).headers[_HEADER_NAME]
    assert header['Programs'].valid is False
    assert header['Programs'].validation_status == error
    assert header['Programs'].value == (0 if 'page 0' in error else 1)
    assert header['Categories'].value == (0 if 'page 0' in error else 1)


@pytest.mark.parametrize('size, expected', (
    (0xff, False),
    (0x100, True),
    (0x101, False),
    (0x1ff, False),
    (0x200, True),
    (0x100_0000, True),
    (0x100_0100, False),
))
def test_size_limits(size: int, expected: bool) -> None:
    '''Images MUST be a whole number of 256 byte pages, and MUST be no more than 16 MiB in size.'''
    assert (size in ArduboyFXFlashCart.META.file_size) is expected
