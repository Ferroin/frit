# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the generic ELF executable fallback format.'''

from typing import TYPE_CHECKING
lazy import struct

import pytest

from frit.core.formats import REGISTRY as FORMAT_REGISTRY
from frit.core.formats.fallback.elf import GenericELF
from frit.core.formats.platform import Platform
from frit.core.formats.sony.ps2 import PlayStation2ELF
from frit.core.types.format import FormatMatch
lazy from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path


def _build_elf(
    *,
    bits: int = 64,
    endian: str = '<',
    os_abi: int = 3,
    elf_type: int = 2,
    machine: int = 62,
    flags: int = 0,
    entry: int = 0x40_1000,
    with_load: bool = True,
) -> bytes:
    ident = b'\x7fELF' + bytes((1 if bits == 32 else 2, 1 if endian == '<' else 2, 1, os_abi, 0)) + bytes(7)
    phnum = 1 if with_load else 0
    if bits == 32:
        phoff = 52 if with_load else 0
        header = struct.pack(f'{endian}2H5I6H', elf_type, machine, 1, entry, phoff, 0, flags, 52, 32 if with_load else 0, phnum, 0, 0, 0)
        segment = struct.pack(f'{endian}8I', 1, 84, entry, entry, 4, 4, 5, 4) if with_load else b''
    else:
        phoff = 64 if with_load else 0
        header = struct.pack(f'{endian}HHI3QI6H', elf_type, machine, 1, entry, phoff, 0, flags, 64, 56 if with_load else 0, phnum, 0, 0, 0)
        segment = struct.pack(f'{endian}2I6Q', 1, 5, 120, entry, entry, 4, 4, 8) if with_load else b''
    payload = b'\x01\x02\x03\x04' if with_load else b''
    return ident + header + segment + payload


@pytest.mark.parametrize(('elf_type', 'expected_name'), (
    (0, 'ET_NONE'),
    (1, 'ET_REL'),
    (2, 'ET_EXEC'),
    (3, 'ET_DYN'),
    (4, 'ET_CORE'),
    (0xfe00, '0xfe00'),
))
def test_generic_elf_object_types_and_metadata(tmp_path: Path, elf_type: int, expected_name: str) -> None:
    path = tmp_path / f'sample_{elf_type}.elf'
    path.write_bytes(_build_elf(elf_type=elf_type, os_abi=3, machine=62))

    assert FORMAT_REGISTRY.detect_format(path) == [(GenericELF, FormatMatch.FULL_MATCH)]
    rom = GenericELF(path)
    check_ids(rom, path.read_bytes())
    assert rom.META.platform is Platform.UNKNOWN
    assert rom.META.fallback is True
    header = rom.headers['ELF header']
    assert header['Object Type'].value == expected_name
    assert header['Bits'].value == 64
    assert header['Byte Order'].value == 'little'
    assert header['OS/ABI'].value == 'Linux'
    assert header['Machine'].value == 'EM_X86_64'
    assert header['Entry Point'].value == 0x40_1000
    assert header['Flags'].value == 0
    segments = header['Load Segments'].value
    assert isinstance(segments, tuple)
    assert len(segments) == 1


def test_generic_elf_unknown_os_abi_and_machine(tmp_path: Path) -> None:
    path = tmp_path / 'unknown.elf'
    path.write_bytes(_build_elf(bits=32, endian='>', os_abi=0x42, machine=0x1234, with_load=False))

    rom = GenericELF(path)
    header = rom.headers['ELF header']
    assert header['Bits'].value == 32
    assert header['Byte Order'].value == 'big'
    assert header['OS/ABI'].value == '0x42'
    assert header['Machine'].value == '0x1234'
    assert header['Load Segments'].value == ()


def test_ps2_elf_takes_precedence_over_generic(tmp_path: Path) -> None:
    # 32-bit little-endian MIPS R5900 ELF in Emotion Engine RAM
    path = tmp_path / 'ps2.elf'
    path.write_bytes(_build_elf(bits=32, endian='<', os_abi=0, elf_type=2, machine=8, flags=0x2092_4001, entry=0x10_0000))

    assert FORMAT_REGISTRY.detect_format(path) == [(PlayStation2ELF, FormatMatch.FULL_MATCH)]


def test_generic_elf_invalid_structure(tmp_path: Path) -> None:
    bad = tmp_path / 'bad.elf'
    # Valid ELF magic but invalid class byte (0x03)
    bad.write_bytes(b'\x7fELF\x03' + bytes(60))

    assert GenericELF.file_match(bad) is FormatMatch.BAD_STRUCTURE
