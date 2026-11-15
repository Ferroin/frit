# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.atari.jaguar.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.atari',
    'frit.core.formats.atari.jaguar',
    'frit.core.registry',
    'frit.core.rom.base',
    'frit.core.types.format',
    'hashlib',
    'pytest',
    'struct',
    'typing',
    'zlib',
)

import hashlib
import struct
import zlib

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.atari import (ATARI_JAGUAR, AtariJaguarDRI, AtariJaguarJ64, AtariJaguarServer,
                                     JaguarCartHeader, JaguarDRIHeader, JaguarServerHeader)
from frit.core.registry import FORMAT_REGISTRY
from frit.core.rom.base import ROMMedia
from frit.core.types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_MIB: Final = 1024 * 1024


def _build_j64(size: int, *, rom_config: int = 0x04040404, entry: int = 0x00802000, boot_flags: int = 0) -> bytes:
    buf = bytearray(size)
    struct.pack_into('>III', buf, 0x400, rom_config, entry, boot_flags)
    return bytes(buf)


def _build_dri(*, text_size: int = 16, data_size: int = 8, bss_size: int = 4, sym_size: int = 0, payload: bytes | None = None) -> bytes:
    header = struct.pack('>HIIIIIIH', 0x601a, text_size, data_size, bss_size, sym_size, 0, 0, 1)
    body = payload if payload is not None else bytes(text_size + data_size + sym_size)
    return header + body


def _build_jagr(*, command: int = 2, load_addr: int = 0x00004000, payload: bytes = b'\x4e\x75' * 8) -> bytes:
    stub = struct.pack('>HIIIIIIH', 0x601a, 0, 0, 0, 0, 0, 0, 0)
    jagr = struct.pack('>4sHII', b'JAGR', command, load_addr, len(payload))
    return stub + jagr + payload


def test_registry_and_compound() -> None:
    assert FORMAT_REGISTRY['atari-jaguar'] is ATARI_JAGUAR
    assert FORMAT_REGISTRY['jaguar'] is ATARI_JAGUAR
    assert FORMAT_REGISTRY['atari-jaguar-j64'] is AtariJaguarJ64
    assert FORMAT_REGISTRY['jaguar-j64'] is AtariJaguarJ64
    assert FORMAT_REGISTRY['atari-jaguar-server'] is AtariJaguarServer
    assert FORMAT_REGISTRY['jaguar-server'] is AtariJaguarServer
    assert FORMAT_REGISTRY['atari-jaguar-dri'] is AtariJaguarDRI
    assert FORMAT_REGISTRY['jaguar-dri'] is AtariJaguarDRI
    assert AtariJaguarJ64.META.priority < AtariJaguarServer.META.priority


@pytest.mark.parametrize('ext', ('.j64', '.jag'))
def test_j64_valid_and_hashes(tmp_path: Path, ext: str) -> None:
    data = _build_j64(_MIB + 2, rom_config=0x02020202, entry=0x00802000, boot_flags=1)
    rom_path = tmp_path / f'game{ext}'
    rom_path.write_bytes(data)

    assert AtariJaguarJ64.file_match(rom_path) is FormatMatch.FULL_MATCH
    assert ATARI_JAGUAR.file_match(rom_path) is FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(rom_path)[0] == (AtariJaguarJ64, FormatMatch.FULL_MATCH)

    rom = AtariJaguarJ64(rom_path)
    assert rom.META.platform == 'Atari Jaguar'
    assert rom.META.media == (ROMMedia.CARTRIDGE,)
    header = rom.headers[JaguarCartHeader.META.name]
    assert header['ROM Width'].value == '16-bit'
    assert header['Entry Point'].value == 0x00802000
    assert header['Skip Boot Logo'].value is True

    expected_md5 = hashlib.md5(data, usedforsecurity=False).hexdigest()
    expected_crc = f'{zlib.crc32(data):08x}|crc'
    assert rom.hashes['retroachievements_hash'] == expected_md5
    assert rom.hashes['libretro_crc'] == expected_crc


def test_j64_constraints_and_jagr_rejection(tmp_path: Path) -> None:
    # Too small (< 1 MiB)
    small = tmp_path / 'small.j64'
    small.write_bytes(_build_j64(_MIB - 2))
    assert AtariJaguarJ64.file_match(small) is FormatMatch.INVALID

    # Odd size
    odd = tmp_path / 'odd.j64'
    odd.write_bytes(_build_j64(_MIB + 1))
    assert AtariJaguarJ64.file_match(odd) is FormatMatch.INVALID

    # Too large (> 6 MiB)
    large = tmp_path / 'large.j64'
    large.write_bytes(_build_j64(6 * _MIB + 2))
    assert AtariJaguarJ64.file_match(large) is FormatMatch.INVALID

    # Max size (6 MiB) is valid
    max_rom = tmp_path / 'max.j64'
    max_rom.write_bytes(_build_j64(6 * _MIB))
    assert AtariJaguarJ64.file_match(max_rom) is FormatMatch.FULL_MATCH

    # Custom/zeroed $800400 header matches by extension only, not on unrelated extensions
    custom_j64 = tmp_path / 'custom.j64'
    custom_j64.write_bytes(bytes(_MIB))
    assert AtariJaguarJ64.file_match(custom_j64) is FormatMatch.EXTENSION_MATCH
    custom_bin = tmp_path / 'custom.bin'
    custom_bin.write_bytes(bytes(_MIB))
    assert AtariJaguarJ64.file_match(custom_bin) is FormatMatch.NO_MATCH
    valid_bin = tmp_path / 'valid.bin'
    valid_bin.write_bytes(_build_j64(_MIB))
    assert AtariJaguarJ64.file_match(valid_bin) is FormatMatch.STRUCTURE_MATCH

    # J64 rejects files with JAGR executable headers even when 1 MiB+
    jagr_large = tmp_path / 'jagr_large.jag'
    jagr_large.write_bytes(_build_jagr(payload=bytes(_MIB)))
    assert AtariJaguarJ64.file_match(jagr_large) is FormatMatch.BAD_STRUCTURE
    assert AtariJaguarServer.file_match(jagr_large) is FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(jagr_large) == [(AtariJaguarServer, FormatMatch.FULL_MATCH)]


def test_jaguar_server_executable(tmp_path: Path) -> None:
    data = _build_jagr(command=3, load_addr=0x00010000, payload=b'\x00' * 64)
    jag_path = tmp_path / 'demo.jag'
    jag_path.write_bytes(data)

    assert AtariJaguarServer.file_match(jag_path) is FormatMatch.FULL_MATCH
    rom = AtariJaguarServer(jag_path)
    assert rom.META.media == (ROMMedia.DIGITAL_FILE,)
    header = rom.headers[JaguarServerHeader.META.name]
    assert header['Jaguar Server Magic'].value == b'JAGR'
    assert header['Command'].value == 3
    assert header['Load Address'].value == 0x00010000
    assert header['Payload Length'].value == 64

    expected_md5 = hashlib.md5(data, usedforsecurity=False).hexdigest()
    expected_crc = f'{zlib.crc32(data):08x}|crc'
    assert rom.hashes['retroachievements_hash'] == expected_md5
    assert rom.hashes['libretro_crc'] == expected_crc

    bad_jag = tmp_path / 'bad.jag'
    bad_jag.write_bytes(b'\x00' * 64)
    assert AtariJaguarServer.file_match(bad_jag) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        AtariJaguarServer(bad_jag)


def test_dri_alcyon_executable(tmp_path: Path) -> None:
    data = _build_dri(text_size=32, data_size=16, sym_size=8)
    abs_path = tmp_path / 'prog.abs'
    abs_path.write_bytes(data)

    assert AtariJaguarDRI.file_match(abs_path) is FormatMatch.FULL_MATCH
    rom = AtariJaguarDRI(abs_path)
    assert rom.META.media == (ROMMedia.DIGITAL_FILE,)
    header = rom.headers[JaguarDRIHeader.META.name]
    assert header['Magic'].value == 0x601a
    assert header['Text Size'].value == 32
    assert header['Data Size'].value == 16
    assert header['Symbol Table Size'].value == 8

    expected_md5 = hashlib.md5(data, usedforsecurity=False).hexdigest()
    expected_crc = f'{zlib.crc32(data):08x}|crc'
    assert rom.hashes['retroachievements_hash'] == expected_md5
    assert rom.hashes['libretro_crc'] == expected_crc

    # Truncated payload rejected
    truncated = tmp_path / 'truncated.abs'
    truncated.write_bytes(_build_dri(text_size=1024, payload=b'\x00' * 16))
    assert AtariJaguarDRI.file_match(truncated) is FormatMatch.BAD_STRUCTURE

    # JAGR file renamed to .abs rejected by DRI
    jagr_abs = tmp_path / 'jagr.abs'
    jagr_abs.write_bytes(_build_jagr())
    assert AtariJaguarDRI.file_match(jagr_abs) is FormatMatch.BAD_STRUCTURE
