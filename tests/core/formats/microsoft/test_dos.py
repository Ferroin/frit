# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for MS-DOS program formats.'''

import struct

from typing import TYPE_CHECKING

import pytest

from frit.core.formats import REGISTRY as FORMAT_REGISTRY
from frit.core.formats.microsoft.dos import DOSBatchScript, DOSCOMProgram, DOSMZExecutable
from frit.core.formats.platform import Platform
from frit.core.types.format import FormatMatch
lazy from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path

    from frit.core.rom.base import ROM


def _build_dos_mz(*, magic: bytes = b'MZ', relocs: int = 0) -> bytes:
    reloc_off = 0x1c if relocs else 0
    hdr = struct.pack('<2s13H', magic, 0x20, 1, relocs, 2, 0, 0xffff, 0x10, 0x200, 0, 0x100, 0, reloc_off, 0)
    return hdr + b'\x00' * (0x20 - len(hdr)) + b'\x90\x90\x90\x90'


def test_dos_mz_detection_and_metadata(tmp_path: Path) -> None:
    for sig in (b'MZ', b'ZM'):
        path = tmp_path / f'prog_{sig.decode()}.exe'
        path.write_bytes(_build_dos_mz(magic=sig, relocs=1))
        assert FORMAT_REGISTRY.detect_format(path) == [(DOSMZExecutable, FormatMatch.FULL_MATCH)]
        rom = DOSMZExecutable(path)
        assert rom.META.platform is Platform.MS_DOS
        header = rom.headers['DOS MZ header']
        assert header['Signature'].value == sig.decode()
        assert header['Pages'].value == 1
        assert header['Relocations'].value == 1
        assert header['Header Paragraphs'].value == 2
        assert header['Initial CS:IP'].value == '0000:0100'
        assert header['Initial SS:SP'].value == '0010:0200'


def test_dos_mz_invalid_header(tmp_path: Path) -> None:
    bad = tmp_path / 'bad.exe'
    # Invalid header paragraphs (0)
    bad.write_bytes(struct.pack('<2s13H', b'MZ', 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0) + bytes(16))
    assert DOSMZExecutable.file_match(bad) is FormatMatch.BAD_STRUCTURE


def test_dos_batch_script_detection(tmp_path: Path) -> None:
    script = tmp_path / 'START.BAT'
    script.write_bytes(b'@echo off\r\nREM \x82\r\n\x1a')
    assert (DOSBatchScript, FormatMatch.HEURISTIC_MATCH) in FORMAT_REGISTRY.detect_format(script)
    assert DOSBatchScript.file_match(script, ignore_extensions=True) is FormatMatch.NO_MATCH

    binary = tmp_path / 'binary.bat'
    binary.write_bytes(b'MZ\x00\x01')
    assert DOSBatchScript.file_match(binary) is FormatMatch.BAD_STRUCTURE


def test_dos_com_program_detection(tmp_path: Path) -> None:
    path = tmp_path / 'APP.COM'
    path.write_bytes(b'\xcd\x20')
    assert DOSCOMProgram.file_match(path) is FormatMatch.EXTENSION_MATCH
    assert DOSCOMProgram.file_match(path, ignore_extensions=True) is FormatMatch.NO_MATCH
    assert DOSCOMProgram(path)['raw'].read() == b'\xcd\x20'

    for signature in (b'MZ', b'ZM'):
        path = tmp_path / f'{signature.decode()}.com'
        path.write_bytes(_build_dos_mz(magic=signature))
        assert DOSCOMProgram.file_match(path) is FormatMatch.BAD_STRUCTURE

    oversized = tmp_path / 'oversized.com'
    oversized.write_bytes(bytes(0xff01))
    assert DOSCOMProgram.file_match(oversized) is FormatMatch.INVALID


def test_dos_batch_without_control_z(tmp_path: Path) -> None:
    path = tmp_path / 'regular.bat'
    path.write_bytes(b'rem Continue reading after one chunk\r\n' * 250 + b'echo Done\r\n')
    assert DOSBatchScript.file_match(path) is FormatMatch.HEURISTIC_MATCH


def test_batch_supports_bell_and_ansi_sequences(tmp_path: Path) -> None:
    path = tmp_path / 'console.bat'
    payload = b'@echo off\r\necho \x1b[2J\x07\r\n'
    path.write_bytes(payload)
    assert DOSBatchScript.file_match(path) is FormatMatch.HEURISTIC_MATCH
    assert DOSBatchScript(path)['raw'].read() == payload


@pytest.mark.parametrize(('name', 'format_class', 'data'), (
    ('program.exe', DOSMZExecutable, _build_dos_mz(relocs=1)),
    ('start.bat', DOSBatchScript, b'@echo off\r\nREM \x82\r\n\x1a\0'),
    ('program.com', DOSCOMProgram, b'\xb4\x4c\xcd\x21'),
))
def test_libretro_id(name: str, format_class: type[ROM], data: bytes, tmp_path: Path) -> None:
    '''The libretro ID MUST be the CRC32 of the file, as RetroArch does not list `.exe`, `.bat`, or `.com` in extension_to_file_type().'''
    path = tmp_path / name
    path.write_bytes(data)
    check_ids(format_class(path), data)
