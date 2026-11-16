# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM class for Arduboy FX flash cart images.

   A flash cart image is the contents of the flash memory chip of an
   Arduboy FX, which holds a whole collection of games for the
   bootloader of the console to choose from. It is a chain of slots,
   each of which starts with a 256 byte header and a title screen, and
   holds either a category of the collection or a game with its
   program, data, and saved data. The format is defined by the tool
   that builds the images:
   https://github.com/MrBlinky/Arduboy-Python-Utilities/blob/main/flashcart-builder.py'''

from __future__ import annotations

__lazy_modules__: Final = (
    'dataclasses',
    'frit.core.formats._platform',
    'frit.core.rom.base',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    'frit.core.rom.header.core',
    'frit.core.rom.header.data',
    'frit.core.rom.header.fields',
    'frit.core.util',
    'os',
    're',
    'typing',
)

import os
import re

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...util import file_size

if TYPE_CHECKING:
    from typing import Final

    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary

ARDUBOY_FX_FLASH_CART_HEADER_REGEX: Final = re.compile(rb'ARDUBOY.{249}', re.DOTALL)

_MAGIC: Final = b'ARDUBOY'

# The size of the pages that the flash memory is addressed in, which
# is also the size of the header of a slot.
_PAGE_SIZE: Final = 0x100

# The largest image, which is the number of pages that the 16-bit
# page numbers of a header can address.
_MAX_IMAGE_SIZE: Final = 0x1_0000 * _PAGE_SIZE

# The page number that stands for no page.
_NO_PAGE: Final = 0xffff

# Offsets within the header of a slot of the big-endian 16-bit page
# numbers that are examined, and of the text that ends the header.
_PREVIOUS_PAGE_OFFSET: Final = 0x08
_NEXT_PAGE_OFFSET: Final = 0x0a
_SLOT_SIZE_OFFSET: Final = 0x0c
_PROGRAM_PAGE_OFFSET: Final = 0x0f
_TEXT_OFFSET: Final = 0x39


@dataclass(kw_only=True, frozen=True, slots=True)
class _Chain:
    '''The slots of a flash cart image.

       `titles` holds the title of each slot that holds a game,
       `categories` is the number of slots that hold a category, and
       `error` describes what is wrong with the chain of slots if it
       is not intact.'''
    titles: tuple[str, ...] = ()
    categories: int = 0
    error: str = ''


def _read_page_number(header: bytes, offset: int) -> int:
    '''Read a big-endian 16-bit page number from the header of a slot.'''
    return int.from_bytes(header[offset:offset + 2], 'big')


def _read_chain(file: ROBinary) -> _Chain:
    '''Follow the chain of slots of a flash cart image.

       The chain ends at the end of the file, or at a page that does
       not start with the header of a slot, which is blank in images
       that do not fill the flash memory. It is intact if every slot
       names the slot before it, lies within the file, and is
       directly followed by the page that it names as the next.'''
    size = file_size(file)
    page = 0
    previous = _NO_PAGE
    titles: list[str] = []
    categories = 0

    while (page + 1) * _PAGE_SIZE <= size:
        file.seek(page * _PAGE_SIZE, os.SEEK_SET)
        header = file.read(_PAGE_SIZE)

        if not header.startswith(_MAGIC):
            break

        slot_size = _read_page_number(header, _SLOT_SIZE_OFFSET)
        error = ''

        if _read_page_number(header, _PREVIOUS_PAGE_OFFSET) != previous:
            error = 'does not name the slot before it'
        elif slot_size == 0 or (page + slot_size) * _PAGE_SIZE > size:
            error = 'does not lie within the image'
        elif _read_page_number(header, _NEXT_PAGE_OFFSET) != page + slot_size:
            error = 'is not followed by the slot that it names'

        if error:
            return _Chain(titles=tuple(titles), categories=categories, error=f'Slot at page {page} {error}')

        if _read_page_number(header, _PROGRAM_PAGE_OFFSET) == _NO_PAGE:
            categories += 1
        else:
            titles.append(header[_TEXT_OFFSET:].split(b'\0', 1)[0].rstrip(b'\xff').decode('utf-8', errors='replace'))

        previous = page
        page += slot_size

    return _Chain(titles=tuple(titles), categories=categories)


def _parse_programs(_header: BaseHeader, file: ROBinary) -> int:
    '''Parse the number of slots that hold a game.'''
    return len(_read_chain(file).titles)


def _validate_programs(_programs: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that the chain of slots is intact.'''
    error = _read_chain(file).error

    return (False, error) if error else (True, '')


def _parse_categories(_header: BaseHeader, file: ROBinary) -> int:
    '''Parse the number of slots that hold a category.'''
    return _read_chain(file).categories


def _parse_titles(_header: BaseHeader, file: ROBinary) -> list[str]:
    '''Parse the titles of the games, in the order of their slots.'''
    return list(_read_chain(file).titles)


class ArduboyFXFlashCartHeader(
    FixedHeader,
    name='Arduboy FX flash cart slot header',
    regex=ARDUBOY_FX_FLASH_CART_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Magic',
            type=FieldType.FIXED_STRING,
            size=7,
        ),
        HeaderFieldMeta(
            name='List',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Previous Page',
            type=FieldType.INTEGER,
            size=2,
        ),
        HeaderFieldMeta(
            name='Next Page',
            type=FieldType.INTEGER,
            size=2,
        ),
        HeaderFieldMeta(
            name='Slot Size',
            type=FieldType.INTEGER,
            size=2,
        ),
        HeaderFieldMeta(
            name='Program Size',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Program Page',
            type=FieldType.INTEGER,
            size=2,
        ),
        HeaderFieldMeta(
            name='Data Page',
            type=FieldType.INTEGER,
            size=2,
        ),
        HeaderFieldMeta(
            name='Save Page',
            type=FieldType.INTEGER,
            size=2,
        ),
        HeaderFieldMeta(
            name='Data Size',
            type=FieldType.INTEGER,
            size=2,
        ),
        HeaderFieldMeta(
            name='Reserved',
            type=FieldType.FIXED_STRING,
            size=2,
        ),
        HeaderFieldMeta(
            name='Hash',
            type=FieldType.FIXED_STRING,
            size=32,
        ),
        HeaderFieldMeta(
            name='Text',
            type=FieldType.FIXED_STRING,
            size=199,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Magic',
            type=bytes,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Programs',
            parser=_parse_programs,
            validator=_validate_programs,
        ),
        HeaderDataMeta(
            name='Categories',
            parser=_parse_categories,
        ),
        HeaderDataMeta(
            name='Titles',
            parser=_parse_titles,
        ),
    ),
):
    '''Class for the header of the first slot of Arduboy FX flash cart images.

       Every slot of an image starts with a header of one 256 byte
       page, which consists of:

       - the magic ‘ARDUBOY’;
       - the number of the list, or category, that the slot is part
         of;
       - the page numbers of the previous and of the next slot, and
         the size of the slot in pages, as big-endian 16-bit integers.
         The first slot has 0xFFFF as its previous page;
       - the size of the program in units of 128 bytes;
       - the pages at which the program, its data, and its saved data
         start, and the size of the data in pages, as big-endian
         16-bit integers. Pages that do not exist are 0xFFFF, so a
         slot without a program page holds a category;
       - 2 unused bytes;
       - the SHA-256 hash of the program and its data;
       - 199 bytes of text, in which the title, version, developer,
         and description of a game, or the title and description of a
         category, each end with a zero byte.

       The header is followed by a title screen of 1024 bytes, and by
       the program, data, and saved data of the slot.

       The magic must be present in the first slot for the class to
       recognize the header. The remaining data entries are parsed by
       following the chain of slots: ‘Programs’ and ‘Categories’ are
       the numbers of slots holding a game and a category, and
       ‘Titles’ lists the titles of the games. The chain is validated
       to be intact, which it is if every slot names the slot before
       it, lies within the image, and is directly followed by the slot
       that it names as the next.'''
    __slots__ = ()


class ArduboyFXFlashCart(
    FlatROM,
    name='Arduboy FX Flash Cart Image',
    id='arduboy-arduboy-fx-flashcart',
    aliases=frozenset({
        'arduboy-fx-flashcart',
    }),
    file_extensions=frozenset({
        '.bin',
    }),
    platform=Platform.ARDUBOY_FX,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(
        minimum=_PAGE_SIZE,
        maximum=_MAX_IMAGE_SIZE,
        alignment=_PAGE_SIZE,
    ),
    headers=(
        ArduboyFXFlashCartHeader,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for Arduboy FX flash cart images.

       These hold the contents of the flash memory chip of the
       console, which is a chain of slots that each start with a 256
       byte header. An image holds a whole collection of games, not
       a single one.

       Images are a whole number of 256 byte pages in size, and no
       larger than the 16 MiB that their page numbers can address.

       Files holding only the data of a single game, which use the
       same extension, have no header and are not supported.'''
    __slots__ = ()
