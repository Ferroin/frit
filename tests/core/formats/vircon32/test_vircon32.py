# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Vircon32 ROM layout from the reference emulator.

   https://github.com/vircon32/ComputerSoftware/blob/main/VirconDefinitions/FileFormats.hpp
   https://github.com/vircon32/ComputerSoftware/blob/main/DesktopEmulator/ConsoleLogic/V32Console.cpp
'''

from typing import TYPE_CHECKING
lazy from io import BytesIO
lazy from struct import pack

import pytest

from frit.core.formats.vircon32.vircon32 import Vircon32, Vircon32Header
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.header.exceptions import BadHeader

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Self


def _v32(signature: bytes, *, media: bool = True) -> bytes:
    program = pack('<8sI', b'V32-VBIN', 1) + bytes(4)
    video = pack('<8sII', b'V32-VTEX', 1, 1) + bytes(4) if media else b''
    audio = pack('<8sI', b'V32-VSND', 1) + bytes(4) if media else b''
    header = pack(
        '<8sII64s10I8x', signature, 1, 2, b'Example', 3, 4, bool(video), bool(audio),
        0x80, len(program), 0x80 + len(program), len(video), 0x80 + len(program) + len(video), len(audio),
    )
    return header + program + video + audio


@pytest.mark.parametrize(('signature', 'media'), ((b'V32-CART', True), (b'V32-CART', False), (b'V32-BIOS', True)))
def test_v32(signature: bytes, media: bool, tmp_path: Path) -> None:
    path = tmp_path / 'demo.v32'
    data = _v32(signature, media=media)
    path.write_bytes(data)
    assert FORMAT_REGISTRY.detect_format(path) == [(Vircon32, FormatMatch.FULL_MATCH)]
    rom = Vircon32(path)
    check_ids(rom, data)
    header = rom.headers[Vircon32Header.META.name]
    assert header['Title'].value == 'Example'
    assert header['Signature'].value == signature
    assert header['Console Revision'].value == 2
    assert header['ROM Version'].value == 3
    assert header['Textures'].value == int(media)
    assert header['Sounds'].value == int(media)
    assert header['Program Offset'].value == 0x80
    assert rom['data'].read() == data


@pytest.mark.parametrize(('offset', 'value'), (
    (0x58, b'\x01\x01\x00\x00'),  # Texture count
    (0x5c, b'\x01\x04\x00\x00'),  # Sound count
    (0x60, b'\x7c\x00\x00\x00'),  # Program offset
    (0x68, b'\x88\x00\x00\x00'),  # Video offset
    (0x70, b'\x00\x00\x00\x00'),  # Audio offset
    (0x74, b'\x00\x00\x00\x00'),  # Audio length
    (0x80, b'BAD!'),              # Program signature
    (0x88, b'\x00\x00\x00\x00'),  # Program word count
    (0x90, b'BAD!'),              # Texture signature
    (0x98, b'\x00\x00\x00\x00'),  # Texture width
    (0xa4, b'BAD!'),              # Audio signature
    (0xac, b'\x00\x00\x00\x00'),  # Audio sample count
))
def test_invalid_v32_section(offset: int, value: bytes, tmp_path: Path) -> None:
    data = bytearray(_v32(b'V32-CART'))
    data[offset:offset + len(value)] = value
    path = tmp_path / 'bad.v32'
    path.write_bytes(data)
    assert Vircon32.file_match(path) == FormatMatch.BAD_STRUCTURE


def test_invalid_bios(tmp_path: Path) -> None:
    path = tmp_path / 'bad.v32'
    path.write_bytes(_v32(b'V32-BIOS', media=False))
    assert Vircon32.file_match(path) == FormatMatch.BAD_STRUCTURE



@pytest.mark.parametrize('field', (0x58, 0x5c))
def test_unfulfilled_v32_media_count(field: int, tmp_path: Path) -> None:
    path = tmp_path / 'bad.v32'
    data = bytearray(_v32(b'V32-CART', media=False))
    data[field] = 1
    path.write_bytes(data)
    assert Vircon32.file_match(path) == FormatMatch.BAD_STRUCTURE


def test_undersized_v32_program_section(tmp_path: Path) -> None:
    path = tmp_path / 'bad.v32'
    data = bytearray(_v32(b'V32-CART', media=False))
    data[0x64:0x78] = pack('<5I', 8, 0x88, 0, 0x88, 0)
    path.write_bytes(data[:0x88])
    with pytest.raises(BadHeader):
        Vircon32(path)


def test_v32_short_section_read() -> None:
    class ShortProgram(BytesIO):
        __slots__ = ()

        def read(self: Self, size: int | None = -1) -> bytes:
            return super().read(4 if self.tell() == 0x80 else size)

    with pytest.raises(BadHeader):
        Vircon32Header(ShortProgram(_v32(b'V32-CART')))
