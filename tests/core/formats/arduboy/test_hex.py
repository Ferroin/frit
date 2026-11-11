# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Arduboy and Arduboy FX programs are distributed in Intel HEX format, which has no header that identifies them.

   Structure of records (start code, byte count, address, record type, data, and checksum), the record types,
   and the computation of the checksum:
   https://en.wikipedia.org/wiki/Intel_HEX

   The 32 KiB of flash memory of the ATmega32U4, its 43 interrupt vectors of four bytes each, and the encoding
   of the JMP, RETI, CBI, and SBI instructions:
   https://ww1.microchip.com/downloads/en/DeviceDoc/Atmel-7766-8-bit-AVR-ATmega16U4-32U4_Datasheet.pdf
   https://ww1.microchip.com/downloads/en/DeviceDoc/AVR-InstructionSet-Manual-DS40002198.pdf

   The RETI instruction and page number that are written to the interrupt vector at 0x14 of a program with
   data in the flash memory chip of the Arduboy FX:
   https://github.com/MrBlinky/Arduboy-Python-Utilities/blob/main/flashcart-builder.py

   The pins that select the flash memory chip and the number of instructions driving them that is required are
   not documented properties of the format, so their tests are based on the implementation.

   RetroAchievements identifies programs by the MD5 of the file with its line endings normalized:
   https://docs.retroachievements.org/developer-docs/game-identification.html
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.arduboy',
    'frit.core.registry',
    'frit.core.types.format',
    'hashlib',
    'pytest',
    'typing',
)

import hashlib

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.arduboy import ARDUBOY, ARDUBOY_FX, ArduboyFXHex, ArduboyHex
from frit.core.registry import FORMAT_REGISTRY
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_JMP: Final = b'\x0c\x94'
_RETI: Final = b'\x18\x95'
_NOP: Final = b'\x00\x00'
_END: Final = b':00000001FF'

# CBI and SBI instructions for bit 1 of PORTD (0x0B), bit 2 of PORTD, bit 2 of PORTE (0x0E), and bit 6 of PORTD.
_CBI_PD1: Final = b'\x59\x98'
_SBI_PD1: Final = b'\x59\x9a'
_CBI_PD2: Final = b'\x5a\x98'
_SBI_PD2: Final = b'\x5a\x9a'
_CBI_PE2: Final = b'\x72\x98'
_SBI_PE2: Final = b'\x72\x9a'
_CBI_PD6: Final = b'\x5e\x98'
_SBI_PD6: Final = b'\x5e\x9a'


def _record(record_type: int, address: int = 0, data: bytes = b'', *, checksum: int | None = None) -> bytes:
    '''Build a record, with a correct checksum unless given.'''
    body = bytes((len(data),)) + address.to_bytes(2, 'big') + bytes((record_type,)) + data
    checksum = -sum(body) & 0xff if checksum is None else checksum

    return b':' + (body + bytes((checksum,))).hex().upper().encode('ascii')


def _build_program(*, vectors: int = 43, code: bytes = b'', size: int = 0x400) -> bytes:
    '''Build a synthetic program that starts with interrupt vectors holding JMP instructions, followed by `code`.'''
    table = b''.join(_JMP + (0x80 + vector).to_bytes(2, 'little') for vector in range(vectors))

    return (table + code).ljust(size, _NOP[:1])


def _build_hex(program: bytes | None = None, *, newline: bytes = b'\n', record_size: int = 16, end: bytes = _END) -> bytes:
    '''Build a file holding `program` from address zero in data records, followed by an end of file record.'''
    program = _build_program() if program is None else program
    records = [_record(0x00, address, program[address:address + record_size]) for address in range(0, len(program), record_size)]

    return newline.join((*records, end)) + newline


@pytest.mark.parametrize('newline', (b'\n', b'\r\n'))
@pytest.mark.parametrize('record_size', (16, 32, 255))
def test_heuristic(newline: bytes, record_size: int, tmp_path: Path) -> None:
    '''Programs that start with the vector table and do not use the flash memory chip MUST be heuristic matches for the Arduboy.'''
    path = tmp_path / 'game.hex'
    path.write_bytes(_build_hex(newline=newline, record_size=record_size))
    assert ArduboyHex.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert ArduboyFXHex.file_match(path) == FormatMatch.EXTENSION_MATCH
    assert ARDUBOY.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (ArduboyHex,)
    rom = ArduboyHex(path)
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(_build_hex(record_size=record_size), usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{rom.hashes["crc32"]}|crc'


@pytest.mark.parametrize('program', (
    _build_program(code=(_CBI_PD1 + _NOP + _SBI_PD1) * 2),  # Arduboy FX
    _build_program(code=(_CBI_PD2 + _NOP + _SBI_PD2) * 2),  # development kits and homemade consoles
    _build_program(code=(_CBI_PE2 + _NOP + _SBI_PE2) * 2),  # Arduboy Mini
    _build_program(code=_CBI_PD1 + _SBI_PD1 * 3),
    _build_program(code=_CBI_PD1 * 3 + _SBI_PD1),
    _build_program(code=(_CBI_PD1 + _SBI_PD1) * 40),
    _build_program()[:0x14] + _RETI + b'\x12\x34' + _build_program()[0x18:],  # location of the data
    _build_program()[:0x14] + _RETI + b'\x12\x34' + _RETI + b'\x12\x40' + _build_program()[0x1c:],  # and of the saved data
))
def test_fx_heuristic(program: bytes, tmp_path: Path) -> None:
    '''Programs that drive a pin selecting the flash memory chip, or hold the location of their data, MUST match the Arduboy FX.'''
    path = tmp_path / 'game.hex'
    path.write_bytes(_build_hex(program))
    assert ArduboyFXHex.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert ArduboyHex.file_match(path) == FormatMatch.EXTENSION_MATCH
    assert ARDUBOY_FX.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (ArduboyFXHex,)
    rom = ArduboyFXHex(path)
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(_build_hex(program), usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{rom.hashes["crc32"]}|crc'


@pytest.mark.parametrize('code', (
    _CBI_PD1 + _SBI_PD1 * 2,  # too few instructions
    _CBI_PD1 * 4,  # the pin is never set
    _SBI_PD1 * 4,  # the pin is never cleared
    _CBI_PD1 * 2 + _SBI_PD2 * 2,  # different pins
    (_CBI_PD6 + _SBI_PD6) * 4,  # a pin that does not select the chip
    b'\x00' + (_CBI_PD1 + _SBI_PD1) * 4 + b'\x00',  # not aligned to instructions
))
def test_fx_heuristic_rejected(code: bytes, tmp_path: Path) -> None:
    '''Programs that do not repeatedly clear and set one pin that selects the flash memory chip MUST match the Arduboy.'''
    path = tmp_path / 'game.hex'
    path.write_bytes(_build_hex(_build_program(code=code)))
    assert ArduboyHex.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert ArduboyFXHex.file_match(path) == FormatMatch.EXTENSION_MATCH


def test_reti_in_other_vector(tmp_path: Path) -> None:
    '''A RETI instruction in a vector that tools do not use for the Arduboy FX MUST NOT be part of a vector table.'''
    program = _build_program()
    path = tmp_path / 'game.hex'
    path.write_bytes(_build_hex(program[:0x1c] + _RETI + program[0x1e:]))
    assert ArduboyHex.file_match(path) == FormatMatch.EXTENSION_MATCH
    assert ArduboyFXHex.file_match(path) == FormatMatch.EXTENSION_MATCH


def test_saved_data_without_data(tmp_path: Path) -> None:
    '''A program that only holds the location of saved data MUST have a vector table, but MUST NOT match the Arduboy FX by it.'''
    program = _build_program()
    path = tmp_path / 'game.hex'
    path.write_bytes(_build_hex(program[:0x18] + _RETI + program[0x1a:]))
    assert ArduboyHex.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert ArduboyFXHex.file_match(path) == FormatMatch.EXTENSION_MATCH


@pytest.mark.parametrize('data', (
    b''.join((
        _record(0x02, 0, b'\x00\x00') + b'\n',  # extended segment address
        _record(0x00, 0, _build_program(size=0xac)) + b'\n',
        _record(0x03, 0, b'\x00\x00\x00\x00') + b'\n',  # start segment address
        _END + b'\n',
    )),
    b''.join((
        _record(0x04, 0, b'\x00\x00') + b'\n',  # extended linear address
        _record(0x00, 0, _build_program(size=0xac)) + b'\n',
        _record(0x05, 0, b'\x00\x00\x00\x00') + b'\n',  # start linear address
        _END + b'\n',
    )),
    b''.join((
        _record(0x02, 0, b'\x00\x10') + b'\n',  # segment at 0x100
        _record(0x00, 0, b'\x00' * 0x10) + b'\n',
        _record(0x02, 0, b'\x00\x00') + b'\n',
        _record(0x00, 0, _build_program(size=0xac)) + b'\n',
        _END + b'\n',
    )),
    b''.join((  # records out of order
        _record(0x00, 0x80, _build_program(size=0xac)[0x80:]) + b'\n',
        _record(0x00, 0x00, _build_program(size=0xac)[:0x80]) + b'\n',
        _END + b'\n',
    )),
    _build_hex(_build_program(size=0x8000), record_size=64),  # fills the flash memory
    _build_hex().lower(),
    _build_hex().rstrip(b'\n'),  # no final line ending
    b'\n\n' + _build_hex(newline=b'\n\n'),  # blank lines
))
def test_record_types(data: bytes, tmp_path: Path) -> None:
    '''Every record type and any order of data records MUST be accepted.'''
    path = tmp_path / 'game.hex'
    path.write_bytes(data)
    assert ArduboyHex.file_match(path) == FormatMatch.HEURISTIC_MATCH


@pytest.mark.parametrize('data', (
    _build_hex(end=b''),  # no end of file record
    _build_hex() + _record(0x00, 0x400, b'\x00') + b'\n',  # data after the end of file record
    _build_hex(end=_record(0x00, 0x400, b'\x00', checksum=0x00) + b'\n' + _END),  # wrong checksum
    _build_hex(end=_record(0x06) + b'\n' + _END),  # undefined record type
    _build_hex(end=_record(0x02, 0, b'\x00') + b'\n' + _END),  # address records of the wrong size
    _build_hex(end=_record(0x04, 0, b'\x00\x00\x00') + b'\n' + _END),
    _build_hex(end=_record(0x00, 0x400, b'\x00')[:-2] + b'\n' + _END),  # truncated record
    _build_hex(end=_record(0x00, 0x400, b'\x00') + b'00\n' + _END),  # record with excess data
    _build_hex(end=_record(0x00, 0x400, b'\x00')[1:] + b'\n' + _END),  # no start code
    _build_hex(end=b':0004000G00FB\n' + _END),  # not hexadecimal
    _build_hex(end=b':000400\xff00FB\n' + _END),  # not ASCII
    _build_hex(end=b':0\n' + _END),
    _build_hex(end=_record(0x00, 0x7fff, b'\x00\x00') + b'\n' + _END),  # data past the end of the flash memory
    _build_hex(end=_record(0x04, 0, b'\x00\x01') + b'\n' + _record(0x00, 0, b'\x00') + b'\n' + _END),
    _END + b'\n',  # no data
    _build_hex(_build_program()[:0xab]),  # too small for the vector table
    _build_hex(_build_program(vectors=42)),  # too few vectors
    _build_hex(_build_program(vectors=0)),
    _build_hex(b'\xff' * 0x400),
    _record(0x00, 0x100, _build_program(size=0xac)) + b'\n' + _END + b'\n',  # vector table not at the start
    b'This is not a program.\n',
    bytes(0x400),
))
def test_heuristic_rejected(data: bytes, tmp_path: Path) -> None:
    '''Files that are not valid, or do not hold a program that starts with the vector table, MUST only match by extension.'''
    path = tmp_path / 'game.hex'
    path.write_bytes(data)
    assert ArduboyHex.file_match(path) == FormatMatch.EXTENSION_MATCH
    assert ArduboyFXHex.file_match(path) == FormatMatch.EXTENSION_MATCH
    assert isinstance(ArduboyHex(path), ArduboyHex)


def test_other_extension(tmp_path: Path) -> None:
    '''Programs MUST NOT match without their extension, as they have no header to identify them by.'''
    path = tmp_path / 'game.txt'
    path.write_bytes(_build_hex())
    assert ArduboyHex.file_match(path) == FormatMatch.NO_MATCH
    assert ArduboyFXHex.file_match(path) == FormatMatch.NO_MATCH


@pytest.mark.parametrize('fmt', (ArduboyHex, ArduboyFXHex))
@pytest.mark.parametrize('size, expected', ((10, False), (11, True), (0x4_0000, True), (0x4_0001, False)))
def test_size_limits(fmt: type[ArduboyHex | ArduboyFXHex], size: int, expected: bool) -> None:
    '''Programs MUST hold at least one record, and MUST be no more than 256 KiB in size.'''
    assert (size in fmt.META.file_size) is expected
