# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ELF header and program header fixtures based on the System V ELF ABI.'''

from typing import TYPE_CHECKING
lazy import struct

lazy from concurrent.futures import ThreadPoolExecutor
lazy from io import BytesIO

import pytest

lazy from frit.core.rom.helpers.executable.elf import InvalidELF, parse_elf

if TYPE_CHECKING:
    from typing import Final

_ELF32: Final = bytes.fromhex(
    '7f454c46010101000000000000000000'
    '020008000100000000001000340000000000000001409220340020000100000000000000'
    '0100000054000000000010000000100004000000080000000500000004000000'
    '01020304'
)


@pytest.mark.parametrize('endian', ('<', '>'))
@pytest.mark.parametrize('bits', (32, 64))
def test_elf_layouts(bits: int, endian: str) -> None:
    ident = b'\x7fELF' + bytes((1 if bits == 32 else 2, 1 if endian == '<' else 2, 1, 9, 4)) + bytes(7)
    if bits == 32:
        header = struct.pack(f'{endian}2H5I6H', 2, 20, 1, 0x8000, 52, 0, 0, 52, 32, 1, 0, 0, 0)
        segment = struct.pack(f'{endian}8I', 1, 84, 0x8000, 0x9000, 5, 10, 5, 4)
    else:
        header = struct.pack(f'{endian}HHI3QI6H', 2, 62, 1, 0x1_0000_8000, 64, 0, 0, 64, 56, 1, 0, 0, 0)
        segment = struct.pack(f'{endian}2I6Q', 1, 5, 120, 0x1_0000_8000, 0x1_0000_9000, 5, 10, 8)
    source = BytesIO(ident + header + segment + b'hello')
    source.seek(6)

    elf = parse_elf(source)

    assert source.tell() == 6
    assert (elf.bits, elf.byte_order, elf.os_abi, elf.abi_version) == (bits, 'little' if endian == '<' else 'big', 9, 4)
    assert (elf.type, elf.machine, elf.flags) == (2, 20 if bits == 32 else 62, 0)
    assert elf.entry_point == (0x8000 if bits == 32 else 0x1_0000_8000)
    load, = elf.segments
    assert (load.type, load.flags, load.file_size, load.memory_size, load.alignment) == (1, 5, 5, 10, 4 if bits == 32 else 8)
    assert load.physical_address == elf.entry_point + 0x1000
    assert load.file_offset(elf.entry_point + 1, 4) == load.offset + 1
    assert load.file_offset(elf.entry_point - 1) is None
    assert load.file_offset(elf.entry_point + 5) is None
    assert load.file_offset(elf.entry_point, -1) is None


@pytest.mark.parametrize(('offset', 'replacement'), (
    (0, b'\x00'),
    (0x04, b'\x03'),
    (0x05, b'\x00'),
    (0x06, b'\x00'),
    (0x14, b'\x02'),
    (0x1C, b'\x33'),
    (0x28, b'\x33'),
    (0x28, b'\xff\xff'),
    (0x2A, b'\x1f'),
    (0x2C, b'\x02'),
    (0x2C, b'\xff\xff'),
    (0x38, b'\xff'),
    (0x44, b'\x09'),
))
def test_invalid_elf_layout(offset: int, replacement: bytes) -> None:
    source = BytesIO(_ELF32[:offset] + replacement + _ELF32[offset + len(replacement):])
    source.seek(5)
    with pytest.raises(InvalidELF):
        parse_elf(source)
    assert source.tell() == 5


@pytest.mark.parametrize('length', (0, 15, 51, 83, 87))
def test_truncated_elf(length: int) -> None:
    with pytest.raises(InvalidELF):
        parse_elf(BytesIO(_ELF32[:length]))


def test_elf_without_program_headers() -> None:
    source = BytesIO(_ELF32[:0x1C] + bytes(4) + _ELF32[0x20:0x2A] + bytes(4) + _ELF32[0x2E:0x34])
    assert parse_elf(source).segments == ()


def test_elf_shared_stream_position() -> None:
    source = BytesIO(_ELF32)
    source.seek(7)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = tuple(pool.map(parse_elf, (source,) * 16))

    assert all(header.entry_point == 0x10_0000 for header in results)
    assert source.tell() == 7
