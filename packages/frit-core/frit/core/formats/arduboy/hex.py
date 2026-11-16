# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Arduboy and Arduboy FX programs in Intel HEX format.

   Games for the Arduboy are distributed as the program for its
   ATmega32U4 microcontroller in Intel HEX format, which is a text
   format that is not specific to the console. The Arduboy FX adds a
   flash memory chip that games can keep their data in. Programs for
   it are in the same format, and are told apart from other programs by
   driving the pin that selects that chip.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'collections',
    'frit.core.formats._platform',
    'frit.core.rom.base',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    'typing',
)

from collections import Counter
from typing import TYPE_CHECKING

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RATextMD5

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary

# The size of the flash memory of the ATmega32U4.
_FLASH_SIZE: Final = 0x8000

# The largest file that is examined. A program that fills the flash
# memory takes less than half of this in records of 16 bytes.
_MAX_FILE_SIZE: Final = 256 * 1024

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


_FILE_SIZE: Final = FileSizeConstraint(
    minimum=_MIN_RECORD_SIZE,
    maximum=_MAX_FILE_SIZE,
)


class ArduboyHex(
    FlatROM,
    name='Arduboy Program in Intel HEX Format',
    id='arduboy-arduboy-hex',
    aliases=frozenset({
        'arduboy-hex',
    }),
    file_extensions=frozenset({
        '.hex',
    }),
    platform=Platform.ARDUBOY,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=_FILE_SIZE,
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
    aliases=frozenset({
        'arduboy-fx-hex',
    }),
    file_extensions=frozenset({
        '.hex',
    }),
    platform=Platform.ARDUBOY_FX,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=_FILE_SIZE,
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
