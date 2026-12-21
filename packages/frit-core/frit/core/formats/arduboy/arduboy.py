# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Compound formats for Arduboy games, combining the formats of the Arduboy ROM format modules.

   All Arduboy formats are provided by one plugin, which registers the formats listed in `FORMATS` here.'''

import re
import zipfile
import zlib

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast
lazy import hashlib
lazy import json
lazy import os

lazy from collections import Counter
lazy from io import BytesIO

from ..platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import DeferredHash, LibRetroCRC, RANotSupported, RATextMD5
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...types.format import PRIORITY_DIRECTORY, PRIORITY_HEURISTIC
lazy from ...file.expansion import open_zip_entry
lazy from ...types.format import FormatMatch
lazy from ...util import file_size

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from typing import Final, Self

    from ...file import FileObjectInfo
    from ...rom.base import ROM, ROMPart
    from ...rom.header.core import VariableHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary

# ROM classes for Arduboy and Arduboy FX programs in Intel HEX format.
#  Games for the Arduboy are distributed as the program for its
# ATmega32U4 microcontroller in Intel HEX format, which is a text
# format that is not specific to the console. The Arduboy FX adds a
# flash memory chip that games can keep their data in. Programs for
# it are in the same format, and are told apart from other programs by
# driving the pin that selects that chip.

# The size of the flash memory of the ATmega32U4.
_FLASH_SIZE: Final = 0x8000

# The largest file that is examined. A program that fills the flash
# memory takes less than half of this in records of 16 bytes.
_MAX_HEX_SIZE: Final = 256 * 1024

# The smallest record: the start code, the count of data bytes, the
# address, the record type, and the checksum.
_MIN_RECORD_SIZE: Final = 11

# The number of bytes of a record other than its data: the count of
# data bytes, the address, the record type, and the checksum.
_RECORD_OVERHEAD: Final = 5

# The number of interrupt vectors of the ATmega32U4, each of which is
# four bytes in size.
_VECTOR_COUNT: Final = 43
_VECTOR_SIZE: Final = 4

# The first two bytes of a JMP instruction to an address within the
# flash memory, which every interrupt vector holds.
_JMP: Final = b'\x0c\x94'

# A RETI instruction, which tools that write a program to a flash cart
# place in two unused interrupt vectors, followed by the location of the
# data and of the saved data of the program.
_RETI: Final = b'\x18\x95'
_FX_VECTORS: Final = frozenset({5, 6})

# The pins that select the flash memory chip, as pairs of the I/O
# address of their port and their bit: PD1 on the Arduboy FX, PD2 on
# development kits and homemade consoles, and PE2 on the Arduboy Mini.
_FX_SELECT_PINS: Final = ((0x0b, 1), (0x0b, 2), (0x0e, 2))

# The high bytes of the CBI and SBI instructions, which clear and set
# a bit of an I/O port. Their low byte holds the address of the port in
# its upper five bits and the bit in its lower three.
_CBI: Final = 0x98
_SBI: Final = 0x9a

# Minimum number of instructions driving one of the pins that select
# the flash memory chip needed for a program to be for the Arduboy FX.
_MIN_FX_SELECTS: Final = 4


def _read_program(data: bytes) -> bytes | None:
    '''Decode the program held by a file in Intel HEX format.

       Returns the contents of the flash memory up to the last byte
       that is written, with 0xFF for bytes that are not, or None if
       the file is not valid, does not end with an end of file record,
       or holds no data or data outside of the flash memory.'''
    image = bytearray(b'\xff' * _FLASH_SIZE)
    base = 0
    end = 0
    terminated = False

    for line in data.split():
        if terminated or len(line) < _MIN_RECORD_SIZE or not line.startswith(b':'):
            return None

        try:
            record = bytes.fromhex(line[1:].decode('ascii'))
        except ValueError:
            return None

        if len(record) != record[0] + _RECORD_OVERHEAD or sum(record) & 0xff:
            return None

        payload = record[4:-1]

        match record[3]:
            case 0x00:  # Data
                start = base + int.from_bytes(record[1:3], 'big')

                if start + len(payload) > _FLASH_SIZE:
                    return None

                image[start:start + len(payload)] = payload
                end = max(end, start + len(payload))
            case 0x01:  # End of file
                terminated = True
            case 0x02 | 0x04 if len(payload) == 2:  # Extended segment address and extended linear address
                base = int.from_bytes(payload, 'big') << (4 if record[3] == 0x02 else 16)
            case 0x03 | 0x05:  # Start segment address and start linear address
                pass
            case _:
                return None

    if not terminated or not end:
        return None

    return bytes(image[:end])


def _has_vector_table(program: bytes) -> bool:
    '''Check whether a program starts with the interrupt vector table of the ATmega32U4.'''
    if len(program) < _VECTOR_COUNT * _VECTOR_SIZE:
        return False

    for vector in range(_VECTOR_COUNT):
        opcode = program[vector * _VECTOR_SIZE:vector * _VECTOR_SIZE + 2]

        if opcode != _JMP and not (vector in _FX_VECTORS and opcode == _RETI):
            return False

    return True


def _uses_fx(program: bytes) -> bool:
    '''Check whether a program uses the flash memory chip of the Arduboy FX.

       A program does if a tool has recorded the location of its data
       in the interrupt vector that is reserved for it, or if it
       repeatedly clears and sets one of the pins that select the
       chip.'''
    data_vector = min(_FX_VECTORS) * _VECTOR_SIZE

    if program[data_vector:data_vector + 2] == _RETI:
        return True

    words = Counter(zip(program[0::2], program[1::2]))

    for port, bit in _FX_SELECT_PINS:
        cleared = words[(port << 3 | bit, _CBI)]
        set_ = words[(port << 3 | bit, _SBI)]

        if cleared and set_ and cleared + set_ >= _MIN_FX_SELECTS:
            return True

    return False


def _looks_like_arduboy(data: bytes, fx: bool) -> bool:
    '''Heuristically check whether data looks like a program for the Arduboy, or for the Arduboy FX if `fx` is set.

       This checks that the data is a valid file in Intel HEX format
       holding a program that fits the flash memory of the ATmega32U4
       and starts with its interrupt vector table, and that the use
       of the flash memory chip of the Arduboy FX by the program is as
       indicated by `fx`. Programs for other devices that are built
       around the same microcontroller are indistinguishable.

       The pins and the required number of instructions driving them
       were chosen by examining published games. They are not
       documented properties of the format.'''
    program = _read_program(data)

    return program is not None and _has_vector_table(program) and _uses_fx(program) is fx


_HEX_FILE_SIZE: Final = FileSizeConstraint(
    minimum=_MIN_RECORD_SIZE,
    maximum=_MAX_HEX_SIZE,
)


class ArduboyHex(
    FlatROM,
    name='Arduboy Program in Intel HEX Format',
    id='arduboy-arduboy-hex',
    priority=PRIORITY_HEURISTIC,
    aliases=frozenset({
        'arduboy-hex',
    }),
    file_extensions=frozenset({
        '.hex',
    }),
    platform=Platform.ARDUBOY,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=_HEX_FILE_SIZE,
    ra_hash=RATextMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Arduboy programs in Intel HEX format.

       These are text files holding the program for the
       microcontroller of the console as a sequence of records, and
       have no header that identifies them as being for the Arduboy.

       Files with a matching extension are therefore checked
       heuristically for being valid files in Intel HEX format that
       hold a program for the ATmega32U4 which does not use the flash
       memory chip of the Arduboy FX, reporting
       FormatMatch.HEURISTIC_MATCH if the check passes.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[ArduboyHex], file: ROBinary, size: int) -> bool:
        return _looks_like_arduboy(file.read(size), False)


class ArduboyFXHex(
    FlatROM,
    name='Arduboy FX Program in Intel HEX Format',
    id='arduboy-arduboy-fx-hex',
    priority=PRIORITY_HEURISTIC,
    aliases=frozenset({
        'arduboy-fx-hex',
    }),
    file_extensions=frozenset({
        '.hex',
    }),
    platform=Platform.ARDUBOY_FX,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=_HEX_FILE_SIZE,
    ra_hash=RATextMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Arduboy FX programs in Intel HEX format.

       These have the same structure as Arduboy programs, and only
       hold the program of a game. The data that the program reads
       from the flash memory chip is kept in a separate file.

       Files with a matching extension are checked heuristically in
       the same way as Arduboy programs, but only pass the check if
       the program uses the flash memory chip.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[ArduboyFXHex], file: ROBinary, size: int) -> bool:
        return _looks_like_arduboy(file.read(size), True)

# ROM class for Arduboy FX flash cart images.
#  A flash cart image is the contents of the flash memory chip of an
# Arduboy FX, which holds a whole collection of games for the
# bootloader of the console to choose from. It is a chain of slots,
# each of which starts with a 256 byte header and a title screen, and
# holds either a category of the collection or a game with its
# program, data, and saved data. The format is defined by the tool
# that builds the images:
# https://github.com/MrBlinky/Arduboy-Python-Utilities/blob/main/flashcart-builder.py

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


def _chain_info(header: BaseHeader, file: ROBinary) -> _Chain:
    '''Return the file data shared by the header's field hooks.'''
    return cast('FixedHeader', header)._parse_file_once(file, _read_chain)


def _parse_programs(header: BaseHeader, file: ROBinary) -> int:
    '''Parse the number of slots that hold a game.'''
    return len(_chain_info(header, file).titles)


def _validate_programs(_programs: int, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that the chain of slots is intact.'''
    error = _chain_info(header, file).error

    return (False, error) if error else (True, '')


def _parse_categories(header: BaseHeader, file: ROBinary) -> int:
    '''Parse the number of slots that hold a category.'''
    return _chain_info(header, file).categories


def _parse_titles(header: BaseHeader, file: ROBinary) -> list[str]:
    '''Parse the titles of the games, in the order of their slots.'''
    return list(_chain_info(header, file).titles)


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

# ROM classes for Arduboy and Arduboy FX games in `.arduboy` packages.
#  A package is a ZIP archive holding a file named `info.json` that
# describes a game, along with the files that it refers to: one or
# more programs in Intel HEX format, each built for a particular
# device, the data that those programs read from the flash memory
# chip of the Arduboy FX, and pictures. Packages whose programs use
# that chip are for the Arduboy FX, and all others for the Arduboy.

ARDUBOY_PACKAGE_HEADER_REGEX: Final = re.compile(rb'PK\x03\x04')

# The file that describes the game of a package.
_INFO_NAME: Final = 'info.json'

# The largest package that is read.
_MAX_PACKAGE_SIZE: Final = 64 * 1024 * 1024

# The largest description of a game that is read.
_MAX_INFO_SIZE: Final = 1024 * 1024

# The keys of a binary that name the data and the saved data that its
# program keeps in the flash memory chip of the Arduboy FX.
_FLASH_KEYS: Final = ('flashdata', 'flashsave')

# The general purpose flag of an archive member that marks its name as
# being encoded in UTF-8 instead of code page 437.
_UTF8_NAME_FLAG: Final = 0x800

# The bit of the external attributes of an archive member that marks
# a directory.
_DIRECTORY_ATTRIBUTE: Final = 0x10

# The extensions of the archive members that RetroAchievements hashes.
_HASHED_EXTENSIONS: Final = ('.hex', '.bin')

# Translation of the upper case ASCII letters and the backslash in the
# name of an archive member for the RetroAchievements hash.
_HASH_NAME_TRANSLATION: Final = bytes.maketrans(b'ABCDEFGHIJKLMNOPQRSTUVWXYZ\\', b'abcdefghijklmnopqrstuvwxyz/')

# Errors that reading a damaged or unsupported archive can raise.
_ARCHIVE_ERRORS: Final = (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError, ValueError, OSError)


@dataclass(kw_only=True, frozen=True, slots=True)
class _Package:
    '''The parts of a package that identify and describe a game.

       `info` holds the description of the game, `binaries` the
       entries of its list of binaries that name a program, and
       `members` the names of the files in the archive.'''
    info: Mapping[str, object] = frozendict()
    binaries: tuple[Mapping[str, object], ...] = ()
    members: frozenset[str] = frozenset()


def _open_archive(file: ROBinary | ROMPart) -> zipfile.ZipFile:
    '''Open a package as an archive, from a copy of its data that is limited in size.'''
    file.seek(0, os.SEEK_SET)

    return zipfile.ZipFile(BytesIO(file.read(_MAX_PACKAGE_SIZE)))


def _read_package(file: ROBinary) -> _Package:
    '''Read the description of the game of a package, which is empty if the package does not hold a usable one.'''
    try:
        with _open_archive(file) as archive:
            member = archive.getinfo(_INFO_NAME)

            if member.file_size > _MAX_INFO_SIZE:
                return _Package()

            with open_zip_entry(archive, member) as stream:
                info = json.load(stream)
            members = frozenset(archive.namelist())
    except (*_ARCHIVE_ERRORS, KeyError, RecursionError):
        return _Package()

    binaries = info.get('binaries') if isinstance(info, dict) else None

    if not isinstance(binaries, list):
        return _Package()

    return _Package(
        info=info,
        binaries=tuple([x for x in binaries if isinstance(x, dict) and isinstance(x.get('filename'), str)]),
        members=members,
    )


def _package_info(header: BaseHeader, file: ROBinary) -> _Package:
    '''Return the file data shared by the header's field hooks.'''
    return cast('FixedHeader', header)._parse_file_once(file, _read_package)


def _parse_binaries(header: BaseHeader, file: ROBinary) -> list[str]:
    '''Parse the names of the programs of the package.'''
    return [str(x['filename']) for x in _package_info(header, file).binaries]


def _validate_binaries(binaries: list[str]) -> ValidationStatus:
    '''Validate that the package describes at least one program.'''
    if binaries:
        return (True, '')

    return (False, f'Package has no {_INFO_NAME} that lists a program')


def _parse_text(key: str) -> Callable[[BaseHeader, ROBinary], str | None]:
    '''Factory function for creating parsing functions for values of the description of the game.'''
    def f(header: BaseHeader, file: ROBinary) -> str | None:
        value = _package_info(header, file).info.get(key)

        return str(value) if isinstance(value, (str, int, float)) else None

    return f


def _parse_devices(header: BaseHeader, file: ROBinary) -> list[str]:
    '''Parse the devices that the programs of the package are built for, without duplicates.'''
    return list(dict.fromkeys([str(x['device']) for x in _package_info(header, file).binaries if isinstance(x.get('device'), str)]))


def _parse_flash_data(header: BaseHeader, file: ROBinary) -> bool:
    '''Parse whether a program of the package keeps data in the flash memory chip of the Arduboy FX.'''
    return any(isinstance(x.get(k), str) for x in _package_info(header, file).binaries for k in _FLASH_KEYS)


def _parse_missing_files(header: BaseHeader, file: ROBinary) -> list[str]:
    '''Parse the names of the programs and flash memory data that the package refers to but does not hold.'''
    package = _package_info(header, file)
    names = [x[k] for x in package.binaries for k in ('filename', *_FLASH_KEYS) if isinstance(x.get(k), str)]

    return list(dict.fromkeys([str(x) for x in names if x not in package.members]))


def _validate_missing_files(missing: list[str]) -> ValidationStatus:
    '''Validate that the package holds every file that it refers to.'''
    if missing:
        return (False, f'Package does not hold {", ".join(missing)}')

    return (True, '')


class ArduboyPackageHeader(
    FixedHeader,
    name='Arduboy package header',
    regex=ARDUBOY_PACKAGE_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Signature',
            type=FieldType.FIXED_STRING,
            size=4,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Signature',
            type=bytes,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Binaries',
            parser=_parse_binaries,
            validator=_validate_binaries,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Schema Version',
            parser=_parse_text('schemaVersion'),
        ),
        HeaderDataMeta(
            name='Title',
            parser=_parse_text('title'),
        ),
        HeaderDataMeta(
            name='Author',
            parser=_parse_text('author'),
        ),
        HeaderDataMeta(
            name='Version',
            parser=_parse_text('version'),
        ),
        HeaderDataMeta(
            name='Date',
            parser=_parse_text('date'),
        ),
        HeaderDataMeta(
            name='Devices',
            parser=_parse_devices,
        ),
        HeaderDataMeta(
            name='Flash Data',
            parser=_parse_flash_data,
        ),
        HeaderDataMeta(
            name='Missing Files',
            parser=_parse_missing_files,
            validator=_validate_missing_files,
        ),
    ),
):
    '''Class for the headers of Arduboy packages.

       A package is a ZIP archive, so the only header that it has is
       the signature of the first file in the archive, which must be
       present for the class to recognize the header.

       The remaining data entries are parsed from the file
       `info.json` in the archive, which describes the game:

       - ‘Binaries’ lists the names of the programs of the package,
         from the `filename` of each entry of the list `binaries`. A
         package that does not list a program is not recognized.
       - ‘Schema Version’, ‘Title’, ‘Author’, ‘Version’, and ‘Date’
         are the values of the same names, and are None if the
         description does not hold them.
       - ‘Devices’ lists the devices that the programs are built for,
         from the `device` of each binary.
       - ‘Flash Data’ indicates whether any binary names data
         (`flashdata`) or saved data (`flashsave`) that its program
         keeps in the flash memory chip of the Arduboy FX.
       - ‘Missing Files’ lists the programs and flash memory data
         that the description names but the archive does not hold,
         and is validated to be empty.'''
    __slots__ = ()


class RAArduboyPackageMD5(
    DeferredHash,
    name='Custom (MD5 of names, CRC32s, and sizes of programs and flash data)',
):
    '''Deferred hash for the RetroAchievements hash of Arduboy packages.

       This is the MD5 of a record for each file in the archive whose
       name ends with `.hex` or `.bin`, with the records sorted as
       bytes. A record is the name of the file with upper case ASCII
       letters made lower case and backslashes replaced by slashes,
       a zero byte, the CRC32 of the file as a little-endian 32-bit
       integer, and its size as a little-endian 64-bit integer.

       The value is empty for packages that cannot be read.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        records = []

        try:
            with _open_archive(rom['patched']) as archive:
                members = archive.infolist()
        except _ARCHIVE_ERRORS:
            return

        for member in members:
            name = member.orig_filename.encode('utf-8' if member.flag_bits & _UTF8_NAME_FLAG else 'cp437')

            if name.endswith((b'/', b'\\')) or member.external_attr & _DIRECTORY_ATTRIBUTE:
                continue

            if len(name) > 4 and member.orig_filename.lower().endswith(_HASHED_EXTENSIONS):
                records.append(
                    name.translate(_HASH_NAME_TRANSLATION) + b'\0' + member.CRC.to_bytes(4, 'little') + member.file_size.to_bytes(8, 'little')
                )

        self.__value = hashlib.md5(b''.join(sorted(records)), usedforsecurity=False).hexdigest()

    @property
    def value(self: Self) -> str:
        return self.__value


def _match_flash_data(
    flash_data: bool,
    headers: Mapping[str, FixedHeader | VariableHeader],
    result: FormatMatch,
) -> FormatMatch:
    '''Decide whether a package is for the Arduboy FX, if `flash_data` is set, or for the Arduboy otherwise.'''
    if headers[ArduboyPackageHeader.META.name]['Flash Data'].value is not flash_data:
        return FormatMatch.BAD_STRUCTURE

    return result


_PACKAGE_FILE_SIZE: Final = FileSizeConstraint(
    minimum=ArduboyPackageHeader.META.size + 1,
    maximum=_MAX_PACKAGE_SIZE,
)


class ArduboyPackage(
    FlatROM,
    name='Arduboy Game Package',
    id='arduboy-arduboy-package',
    priority=PRIORITY_DIRECTORY,
    aliases=frozenset({
        'arduboy-package',
    }),
    file_extensions=frozenset({
        '.arduboy',
    }),
    platform=Platform.ARDUBOY,
    media_types=(ROMMedia.DIGITAL_ARCHIVE,),
    file_size=_PACKAGE_FILE_SIZE,
    headers=(
        ArduboyPackageHeader,
    ),
    ra_hash=RAArduboyPackageMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Arduboy games in `.arduboy` packages.

       These are ZIP archives holding a description of the game in
       the file `info.json` along with the programs that it lists.

       Packages with a program that keeps data in the flash memory
       chip of the Arduboy FX do not match.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        return _match_flash_data(False, headers, result)


class ArduboyFXPackage(
    FlatROM,
    name='Arduboy FX Game Package',
    id='arduboy-arduboy-fx-package',
    priority=PRIORITY_DIRECTORY,
    aliases=frozenset({
        'arduboy-fx-package',
    }),
    file_extensions=frozenset({
        '.arduboy',
    }),
    platform=Platform.ARDUBOY_FX,
    media_types=(ROMMedia.DIGITAL_ARCHIVE,),
    file_size=_PACKAGE_FILE_SIZE,
    headers=(
        ArduboyPackageHeader,
    ),
    ra_hash=RAArduboyPackageMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Arduboy FX games in `.arduboy` packages.

       These have the same structure as Arduboy packages, and
       additionally hold the data that their programs keep in the
       flash memory chip of the console.

       Packages without a program that keeps data in the flash memory
       chip do not match.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        return _match_flash_data(True, headers, result)


ARDUBOY: Final = CompoundROMFormat(
    name='Arduboy Game',
    id='arduboy-arduboy',
    aliases=frozenset({
        'arduboy',
    }),
    platform=ArduboyHex.META.platform,
    formats=(
        ArduboyHex,
        ArduboyPackage,
    ),
)

ARDUBOY_FX: Final = CompoundROMFormat(
    name='Arduboy FX Game',
    id='arduboy-arduboy-fx',
    aliases=frozenset({
        'arduboy-fx',
    }),
    platform=ArduboyFXHex.META.platform,
    formats=(
        ArduboyFXHex,
        ArduboyFXPackage,
        ArduboyFXFlashCart,
    ),
)


#: The formats provided by this module.
FORMATS: Final = (
    ARDUBOY,
    ARDUBOY_FX,
    ArduboyFXFlashCart,
    ArduboyFXHex,
    ArduboyFXPackage,
    ArduboyHex,
    ArduboyPackage,
)

__all__: Final = (
    'ARDUBOY',
    'ARDUBOY_FX',
)
