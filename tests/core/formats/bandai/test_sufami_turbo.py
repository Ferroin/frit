# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Sufami Turbo cartridge parsing based on the documented 64-byte header:
   https://problemkaputt.de/fullsnes.htm#snescartsufamiturboromramheaders

   BIOS exclusion also follows Snes9x's is_SufamiTurbo_Cart:
   https://github.com/snes9xgit/snes9x/blob/master/memmap.cpp

   SNES RetroAchievements header stripping:
   https://github.com/RetroAchievements/rcheevos/blob/master/src/rhash/hash_rom.c

   No redistributable Sufami Turbo homebrew with a suitable license was
   found, so these tests construct synthetic headers. Size bounds and
   alignment are implementation policy based on the 128 KiB size unit
   and the hardware's 1 MiB per-slot memory limit.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.bandai',
    'frit.core.registry',
    'frit.core.rom.header.exceptions',
    'frit.core.types.format',
    'hashlib',
    'io',
    'pytest',
    'typing',
)

import hashlib

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.formats.bandai import SUFAMI_TURBO, SufamiTurboHeader, SufamiTurboHeadered, SufamiTurboRaw
from frit.core.registry import FORMAT_REGISTRY
from frit.core.rom.header.exceptions import BadHeader
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


def _build_rom(size: int = 0x8_0000) -> bytes:
    '''Build a minimal synthetic cartridge using the documented offsets.'''
    data = bytearray(size)
    data[:14] = b'BANDAI SFC-ADX'
    data[0x10:0x1e] = b'TEST CARTRIDGE'
    for i in range(6):
        data[0x20 + 2 * i:0x22 + 2 * i] = (0x8040 + i * 4).to_bytes(2, 'little')
    data[0x30:0x38] = bytes((0x12, 0x34, 0x56, 2, 1, 3, size // 0x2_0000, 4))
    return bytes(data)


@pytest.mark.parametrize('prefix', (b'', b'H' * 512))
def test_header_metadata(prefix: bytes) -> None:
    '''The cartridge header MUST parse at the correct offset with byte-sized units converted to bytes.'''
    header = SufamiTurboHeader(BytesIO(prefix + _build_rom()))
    assert header.offset == len(prefix)
    assert header.raw == _build_rom()[:0x40]
    assert header['Title'].value == 'TEST CARTRIDGE'
    for i, name in enumerate(('Entry Point', 'NMI Vector', 'IRQ Vector', 'COP Vector', 'BRK Vector', 'ABT Vector')):
        assert header[name].value == 0x8040 + i * 4
    assert header['Game ID'].value == 0x563412
    assert header['Series Index'].value == 2
    assert header['ROM Speed'].value == 1
    assert header['Features'].value == 3
    assert header['ROM Size'].value == 0x8_0000
    assert header['ROM Size'].valid is True
    assert header['SRAM Size'].value == 8192


@pytest.mark.parametrize('title, expected', ((b'\xb6\xc0\xb6\xc5          ', 'ｶﾀｶﾅ'), (b'\x81' + b' ' * 13, "Unknown (b'\\x81             ')")))
def test_title_decoding(title: bytes, expected: str) -> None:
    '''Titles MUST support single-byte Japanese and report undecodable bytes without failing detection.'''
    data = bytearray(_build_rom())
    data[0x10:0x1e] = title
    assert SufamiTurboHeader(BytesIO(data))['Title'].value == expected


@pytest.mark.parametrize('prefix', (b'', bytes(512), b'X' * 512))
@pytest.mark.parametrize('extension', ('.st', '.sfc', '.smc', '.fig', '.swc', '.bin'))
def test_detection(prefix: bytes, extension: str, tmp_path: Path) -> None:
    '''Internal signatures MUST detect dumps with arbitrary copier data, including unknown extensions.'''
    path = tmp_path / f'game{extension}'
    path.write_bytes(prefix + _build_rom())
    fmt = SufamiTurboHeadered if prefix else SufamiTurboRaw
    other = SufamiTurboRaw if prefix else SufamiTurboHeadered
    expected = FormatMatch.STRUCTURE_MATCH if extension == '.bin' else FormatMatch.FULL_MATCH
    assert fmt.file_match(path) == expected
    assert other.file_match(path) == FormatMatch.INVALID
    rom = SUFAMI_TURBO(path)
    assert isinstance(rom, fmt)
    assert rom['data'].read() == _build_rom()
    assert rom.headers_ok is True
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(_build_rom(), usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{rom.hashes["crc32"]}|crc'
    assert fmt in tuple(match[0] for match in FORMAT_REGISTRY.detect_format(path))


@pytest.mark.parametrize('size', (0x2_0000, 0x8_0000, 0x10_0000))
@pytest.mark.parametrize('prefix', (b'', bytes(512)))
def test_size_limits(size: int, prefix: bytes, tmp_path: Path) -> None:
    '''Dumps at the supported size bounds MUST match in both layouts.'''
    path = tmp_path / 'game.st'
    path.write_bytes(prefix + _build_rom(size))
    fmt = SufamiTurboHeadered if prefix else SufamiTurboRaw
    assert fmt.file_match(path) == FormatMatch.FULL_MATCH


@pytest.mark.parametrize('size', (0x1_0000, 0x2_0001, 0x12_0000))
@pytest.mark.parametrize('prefix', (b'', bytes(512)))
def test_invalid_sizes(size: int, prefix: bytes, tmp_path: Path) -> None:
    '''Undersized, oversized, and misaligned images MUST be rejected.'''
    path = tmp_path / 'game.st'
    path.write_bytes(prefix + _build_rom(size))
    assert SufamiTurboRaw.file_match(path) == FormatMatch.INVALID
    assert SufamiTurboHeadered.file_match(path) == FormatMatch.INVALID


@pytest.mark.parametrize('prefix', (b'', bytes(512)))
@pytest.mark.parametrize('kind', ('magic', 'bios', 'location', 'truncated'))
def test_invalid_headers(prefix: bytes, kind: str) -> None:
    '''Missing signatures, BIOS data, misplaced headers, and short headers MUST fail to parse.'''
    data = bytearray(_build_rom())
    match kind:
        case 'magic':
            data[0] = 0
        case 'bios':
            data[0x10:0x1e] = b'SFC-ADX BACKUP'
        case 'location':
            data = bytearray(bytes(512) + data[:-512])
        case 'truncated':
            data = data[:0x3f]
    with pytest.raises(BadHeader):
        SufamiTurboHeader(BytesIO(prefix + data))


@pytest.mark.parametrize('prefix', (b'', bytes(512)))
def test_size_disagreement(prefix: bytes, tmp_path: Path) -> None:
    '''An incorrect declared ROM size MUST be reported as a size mismatch without preventing parsing.'''
    data = bytearray(_build_rom())
    data[0x36] = 8
    data[0x37] = 0
    path = tmp_path / 'game.st'
    path.write_bytes(prefix + data)
    fmt = SufamiTurboHeadered if prefix else SufamiTurboRaw
    assert fmt.file_match(path) == FormatMatch.SIZE_MISMATCH
    rom = fmt(path)
    header = rom.headers[SufamiTurboHeader.META.name]
    assert header['ROM Size'].valid is False
    assert header['SRAM Size'].value == 0
    assert rom.headers_ok is False


def test_strip_copier_header(tmp_path: Path) -> None:
    '''Converting to raw MUST remove exactly the 512-byte prefix and preserve the cartridge header.'''
    source = tmp_path / 'source.st'
    target = tmp_path / 'target.st'
    source.write_bytes(b'H' * 512 + _build_rom())
    SufamiTurboRaw.convert(SufamiTurboHeadered(source), target)
    assert target.read_bytes() == _build_rom()


@pytest.mark.parametrize('fmt', (SUFAMI_TURBO, SufamiTurboRaw, SufamiTurboHeadered))
def test_registration(fmt: object) -> None:
    '''The public IDs and short aliases MUST resolve to the registered formats.'''
    assert fmt in (FORMAT_REGISTRY['bandai-sufami-turbo'], FORMAT_REGISTRY['bandai-sufami-turbo-raw'],
                   FORMAT_REGISTRY['bandai-sufami-turbo-copier'])
    assert FORMAT_REGISTRY['sufami-turbo'] is SUFAMI_TURBO
    assert FORMAT_REGISTRY['sufami-turbo-raw'] is SufamiTurboRaw
    assert FORMAT_REGISTRY['sufami-turbo-copier'] is SufamiTurboHeadered
