# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Standalone PS2 ELF detection, including the ps2-packer stub layout.'''

from typing import TYPE_CHECKING, TypedDict
lazy import struct

lazy from zipfile import ZipFile

import pytest

lazy from frit.core.formats.sony.ps2 import PlayStation2ELF, PlayStation2ELFHeader
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.header.exceptions import BadHeader
lazy from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Self


@pytest.mark.romtest
def test_ps2_elf_detection(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    path = get_test_data('ps2autotests-alu.elf')
    data = path.read_bytes()
    assert FORMAT_REGISTRY.detect_format(path) == [(PlayStation2ELF, FormatMatch.FULL_MATCH)]
    renamed = tmp_path / 'executable.bin'
    renamed.write_bytes(data)
    assert PlayStation2ELF.file_match(renamed) is FormatMatch.STRUCTURE_MATCH
    assert PlayStation2ELF.file_match(path, ignore_extensions=True) is FormatMatch.STRUCTURE_MATCH

    archive = tmp_path / 'program.zip'
    with ZipFile(archive, 'w') as output:
        output.writestr('program.ELF', data)
    member = archive / 'program.ELF'
    assert FORMAT_REGISTRY.detect_format(member) == [(PlayStation2ELF, FormatMatch.FULL_MATCH)]

    rom = PlayStation2ELF(member)
    assert rom['raw'].read() == rom['data'].read() == data
    header = rom.headers[PlayStation2ELFHeader.META.name]
    assert isinstance(header, PlayStation2ELFHeader)
    assert header.elf.entry_point == 0x10_00E0
    segment, = header.load_segments
    assert (segment.offset, segment.virtual_address, segment.file_size, segment.memory_size) == (0x1000, 0x10_0000, 0x1_6544, 0x1_E580)
    assert '"Entry Point"' in rom.json and '"Load Segments"' in rom.json


def _packed_elf(
    *, elf_type: int = 2, machine: int = 8, flags: int = 0, entry: int = 0x10_001C, address: int = 0x10_0000,
    packed_base: int = 0x10_0000, signature: bytes = b'LZMA', nops: bytes = bytes(20),
) -> bytes:
    ident = b'\x7fELF\x01\x01\x01' + bytes(9)
    header = struct.pack('<2H5I6H', elf_type, machine, 1, entry, 52, 0, flags, 52, 32, 1, 0, 0, 0)
    segment = struct.pack('<8I', 1, 96, address, address, 32, 64, 7, 16)
    return (ident + header + segment).ljust(96, b'\0') + struct.pack('<4sI20sI', signature, packed_base, nops, 0x24020000)


def test_packed_elf(tmp_path: Path) -> None:
    path = tmp_path / 'packed.ELF'
    data = _packed_elf()
    path.write_bytes(data)
    assert PlayStation2ELF.file_match(path) is FormatMatch.FULL_MATCH
    assert PlayStation2ELF(path)['data'].read() == data


def test_ps2_elf_scratchpad_segment(tmp_path: Path) -> None:
    path = tmp_path / 'scratchpad.elf'
    path.write_bytes(_packed_elf(flags=0x0092_0000, address=0x7000_0000, entry=0x7000_001C))
    assert PlayStation2ELF.file_match(path) is FormatMatch.FULL_MATCH


class _PackedOptions(TypedDict, total=False):
    elf_type: int
    machine: int
    flags: int
    entry: int
    address: int
    packed_base: int
    signature: bytes
    nops: bytes


@pytest.mark.parametrize('changes', (
    {'elf_type': 1},
    {'machine': 20},
    {'flags': 0x008A_0000},
    {'entry': 0x10_001D},
    {'entry': 0x10_0020},
    {'entry': 0x10_0000},
    {'address': 0x4000},
    {'address': 0x01FF_FFE0, 'entry': 0x01FF_FFFC},
    {'address': 0x7000_3FE0, 'entry': 0x7000_3FFC},
    {'signature': b'NOPE'},
    {'nops': b'\xff' * 20},
    {'packed_base': 0x7000_0000},
    {'packed_base': 0x18_0000},
))
def test_reject_other_elf_files(tmp_path: Path, changes: _PackedOptions) -> None:
    path = tmp_path / 'other.elf'
    path.write_bytes(_packed_elf(**changes))
    assert PlayStation2ELF.file_match(path) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(BadHeader):
        PlayStation2ELF(path)


def test_ps2_elf_truncated_segment(tmp_path: Path) -> None:
    path = tmp_path / 'truncated.elf'
    path.write_bytes(_packed_elf()[:-1])
    assert PlayStation2ELF.file_match(path) is FormatMatch.BAD_STRUCTURE


def test_ps2_elf_unreadable_packer_stub() -> None:
    from io import BytesIO

    class UnreadableStub(BytesIO):
        __slots__ = ()

        def read(self: Self, size: int | None = -1) -> bytes:
            if self.tell() == 0x60:
                return b''
            return super().read(size)

    with pytest.raises(BadHeader, match='no identifiable Emotion Engine entry point'):
        PlayStation2ELFHeader(UnreadableStub(_packed_elf()))
