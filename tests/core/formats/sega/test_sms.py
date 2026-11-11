# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.sega.sms'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.sega',
    'frit.core.formats.sega.sms',
    'frit.core.registry',
    'frit.core.types.format',
    'frit.core.types.frozen',
    'io',
    'itertools',
    'pytest',
    'tests.core.formats.sega',
    'typing',
)

from io import BytesIO
from itertools import combinations
from typing import TYPE_CHECKING

import pytest

from frit.core.formats.sega import sms
from frit.core.formats.sega.sms import SMS, GameGear, SMSLegacy, SMSModern
from frit.core.registry import FORMAT_REGISTRY
from frit.core.types.format import FormatMatch
from frit.core.types.frozen import frozendict
from tests.core.formats.sega import z80

if TYPE_CHECKING:
    import re

    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    from tests.core.formats.conftest import HeaderFactory

SMS_ROMS: Final = (
    'synthetic.sms',
)

GG_ROMS: Final = ('synthetic-japan.gg', 'synthetic-export.gg', 'synthetic-international.gg')


@pytest.fixture
def get_test_data(get_test_data: Callable[[str], Path], tmp_path: Path) -> Callable[[str], Path]:
    '''Generate Game Gear headers using https://www.smspower.org/Development/ROMHeader.'''
    def get_rom(name: str) -> Path:
        if name not in GG_ROMS:
            return get_test_data(name)

        # Regions 5, 6, and 7 identify Japanese, export, and international Game Gear cartridges.
        region = 0x5 + GG_ROMS.index(name)
        data = bytearray(0x8000)
        data[0x7ff0:0x7ff8] = b'TMR SEGA'
        data[0x7fff] = (region << 4) | 0xc  # Size code 0xc means 32 KiB.
        path = tmp_path / name
        path.write_bytes(data)
        return path

    return get_rom


@pytest.mark.parametrize('n', SMS_ROMS)
def test_MasterSystem_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that SMSModern.file_match() identifies valid ROMs.'''
    assert SMSModern.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.parametrize('n', SMS_ROMS)
def test_MasterSystem_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating SMSModern ROM instances works.'''
    SMSModern(get_test_data(n))


@pytest.mark.parametrize('n', GG_ROMS)
def test_GameGear_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that GameGear.file_match() identifies valid ROMs.'''
    assert GameGear.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.parametrize('n', GG_ROMS)
def test_GameGear_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating GameGear ROM instances works.'''
    rom = GameGear(get_test_data(n))
    header = rom.headers['Sega Master System / Game Gear cartridge header']
    assert header['System Type'].value == 'Game Gear'
    assert header['Region'].value == ('Japan', 'Export', 'International')[GG_ROMS.index(n)]
    assert header['ROM Size'].value == 0x8000
    assert header['Checksum'].valid is True


@pytest.mark.parametrize('region', (0x3, 0x4))
def test_GameGear_rejects_master_system_headers(region: int, tmp_path: Path) -> None:
    '''The same header structure MUST NOT make an SMS cartridge match Game Gear.'''
    data = bytearray(0x8000)
    data[0x7ff0:0x7ff8] = b'TMR SEGA'
    data[0x7fff] = (region << 4) | 0xc
    path = tmp_path / 'master-system.gg'
    path.write_bytes(data)
    assert GameGear.file_match(path) == FormatMatch.BAD_STRUCTURE


# Sega, Codemasters, and SDSC layouts: SMS Power!'s Development documentation.
# https://www.smspower.org/Development/ROMHeader
# https://www.smspower.org/Development/CodemastersHeader
# https://www.smspower.org/Development/SDSCHeader
@pytest.mark.parametrize('code, size', (
    (10, 8192),
    (11, 16384),
    (12, 32768),
    (13, 49152),
    (14, 65536),
    (15, 131072),
    (0, 262144),
    (1, 524288),
    (2, 1048576),
))
def test_checksum_regions(code: int, size: int, header_factory: HeaderFactory) -> None:
    '''Sega checksums MUST include bytes immediately before the excluded header region.'''
    raw = bytearray(size)
    boundary = min(size, 0x8000) - 0x11
    raw[boundary] = 1
    header_start = min(size, 0x8000) - 0x10
    raw[header_start:header_start + 0x10] = b'X' * 0x10
    expected = 1
    if size > 0x8000:
        raw[-1] = 2
        expected += 2
    stream = BytesIO(raw + b'\xff')
    stream.seek(0x3)
    assert sms._compute_sms_checksum(stream, code) == expected
    assert stream.tell() == 0x3
    header = header_factory(frozendict({'Data 1': frozendict({'ROM Size': code})}))
    assert sms._validate_sms_checksum(expected, header, stream) == (True, '')
    assert sms._validate_sms_checksum(0, header, stream)[0] is False


def test_unrecognized_size_checksums(header_factory: HeaderFactory) -> None:
    '''Reserved size codes MUST remain unvalidated and unsupported computations MUST fail.'''
    header = header_factory(frozendict({'Data 1': frozendict({'ROM Size': 3})}))
    assert sms._validate_sms_checksum(0, header, BytesIO()) == (None, '')
    with pytest.raises(ValueError, match='Unsupported ROM size'):
        sms._compute_sms_checksum(BytesIO(), 3)


@pytest.mark.parametrize('code, expected', (
    (10, 8192),
    (11, 16384),
    (12, 32768),
    (13, 49152),
    (14, 65536),
    (15, 131072),
    (0, 262144),
    (1, 524288),
    (2, 1048576),
    (3, 'Unknown (3)'),
))
def test_rom_size_codes(code: int, expected: int | str, header_factory: HeaderFactory) -> None:
    '''Size codes MUST decode independently of the checksum algorithm.'''
    header = header_factory(frozendict({'Data 1': frozendict({'ROM Size': code})}))
    assert sms._parse_sms_rom_size(header) == expected
    assert sms._validate_sms_rom_size(expected, header, BytesIO(b'\0' * 8192))[0] is (expected == 8192)


@pytest.mark.parametrize('code, region, system', (
    (3, 'Japan', 'Master System'),
    (4, 'Export', 'Master System'),
    (5, 'Japan', 'Game Gear'),
    (6, 'Export', 'Game Gear'),
    (7, 'International', 'Game Gear'),
    (0, 'Unknown', 'Unknown'),
))
def test_system_and_region_codes(code: int, region: str, system: str, header_factory: HeaderFactory) -> None:
    '''Region flags MUST preserve the distinction between SMS and Game Gear.'''
    header = header_factory(frozendict({'Data 1': frozendict({'Region': code})}))
    assert sms._parse_region_code(header) == region
    assert sms._parse_system_type(header) == system


@pytest.mark.parametrize('year, month, expected', (
    (93, 8, '1993-08-31T10:59:00'),
    (26, 8, '2026-08-31T10:59:00'),
    (93, 13, 'Unknown (31 13 93 10 59)'),
))
def test_codemasters_dates(year: int, month: int, expected: str, header_factory: HeaderFactory) -> None:
    '''Codemasters dates MUST apply the century cutoff and reject invalid calendars.'''
    fields = frozendict({'Build Year': year, 'Build Month': month, 'Build Day': 31, 'Build Hour': 10, 'Build Minute': 59})
    assert sms._parse_cm_build_date(header_factory(fields)) == expected


@pytest.mark.parametrize('size', (0x10, 0x7ff0, 0x7ff2, 0x8000, 0x8002))
def test_codemasters_checksums(size: int, header_factory: HeaderFactory) -> None:
    '''Codemasters sums little-endian words, excluding only the Sega header.'''
    raw = b'\x01\x02' * (size // 2)
    included = min(size, 0x7ff0) + max(0, size - 0x8000)
    expected = (0x0201 * (included // 2)) & 0xffff
    assert sms._compute_cm_checksum(raw) == expected
    header = header_factory(frozendict(), data=frozendict({'Checksum': expected}))
    source = BytesIO(raw)
    source.seek(0x3)
    assert sms._validate_cm_checksum(expected, header, source)[0] is True
    assert sms._validate_cm_checksum(expected ^ 1, header, source)[0] is False
    assert source.tell() == 0x3
    assert sms._validate_cm_checksum_complement((-expected) & 0xffff, header, source)[0] is True
    assert sms._validate_cm_checksum_complement((-expected + 1) & 0xffff, header, source)[0] is False
    assert sms._validate_cm_rom_size(size, header, source)[0] is True
    assert sms._validate_cm_rom_size(size + 1, header, source)[0] is False


def test_sdsc_version_and_date(header_factory: HeaderFactory) -> None:
    '''SDSC release metadata MUST preserve decimal version and little-endian BCD year fields.'''
    header = header_factory(frozendict({
        'Major Version': 10,
        'Minor Version': 46,
        'Build Day': 27,
        'Build Month': 3,
        'Build Year 1': 11,
        'Build Year 2': 20,
    }))
    assert sms._parse_sdsc_version(header) == '10.46'
    assert sms._parse_sdsc_build_date(header) == '2011-03-27'


@pytest.mark.parametrize('pointer, raw, expected', (
    (0, b'', None),
    (65535, b'', None),
    (1, b'\x00hello\x00', 'hello'),
    (1, b'\x00\xff\x00', None),
    (1, b'\x00unterminated', None),
))
def test_sdsc_strings(pointer: int, raw: bytes, expected: str | None, header_factory: HeaderFactory) -> None:
    '''SDSC pointers MUST decode terminated UTF-8 without including the terminator or moving the cursor.'''
    header = header_factory(frozendict({'Pointer': pointer}))
    source = BytesIO(raw)
    assert sms._parse_sdsc_pointer('Pointer')(header, source) == expected
    assert source.tell() == 0


def test_master_system_rejects_game_gear(get_test_data: Callable[[str], Path]) -> None:
    '''A Game Gear header MUST NOT match the Master System format.'''
    assert SMSModern.file_match(get_test_data(GG_ROMS[0])) == FormatMatch.BAD_STRUCTURE


def cartridge_header(tmp_path: Path, product: bytes, suffix: str = '.sms') -> Path:
    '''Build a 32 KiB cartridge with a header from https://www.smspower.org/Development/ROMHeader.'''
    data = bytearray(0x8000)
    data[0x7ff0:0x7ff8] = b'TMR SEGA'
    data[0x7ffc:0x7ffe] = product
    data[0x7ffe] = 0x10  # Fifth product code digit 1, version 0.
    data[0x7fff] = 0x4c  # Export Master System region, 32 KiB size code.
    path = tmp_path / f'cartridge{suffix}'
    path.write_bytes(data)
    return path


# Non-BCD product codes are not covered by https://www.smspower.org/Development/ROMHeader, so these cases follow the implementation.
@pytest.mark.parametrize('product, expected', (
    (b'\xff\xff', 'Unknown (1ffff)'),
    (b'\x0a\x00', 'Unknown (1000a)'),
    (b'\x00\xa0', 'Unknown (1a000)'),
    (b'RK', 'Unknown (14b52)'),
))
def test_non_bcd_product_code(product: bytes, expected: str, tmp_path: Path) -> None:
    '''Product codes that are not packed BCD MUST be marked invalid without preventing the header from matching.'''
    path = cartridge_header(tmp_path, product)
    assert SMSModern.file_match(path) == FormatMatch.PARTIAL_STRUCTURE_MATCH
    assert [fmt for fmt, _ in FORMAT_REGISTRY.detect_format(path)] == [SMSModern]
    header = SMSModern(path).headers['Sega Master System / Game Gear cartridge header']
    assert header['Product Code'].value == expected
    assert header['Product Code'].valid is False


def test_bcd_product_code(tmp_path: Path) -> None:
    '''Product codes store their last two BCD digits first, then the fifth digit in 0x7FFE.'''
    rom = SMSModern(cartridge_header(tmp_path, b'\x34\x12'))
    assert rom.headers['Sega Master System / Game Gear cartridge header']['Product Code'].value == 11234
    assert rom.headers['Sega Master System / Game Gear cartridge header']['Product Code'].valid is True


CM_NAME: Final = 'Sega Master System / Game Gear Codemasters header'
SDSC_NAME: Final = 'Sega Master System / Game Gear SDSC header'


def test_sdsc_header(get_test_data: Callable[[str], Path]) -> None:
    '''The SDSC header in the synthetic ROM MUST be detected and decoded.'''
    path = get_test_data('synthetic.sms')
    rom = SMSModern(path)
    header = rom.headers[SDSC_NAME]
    assert {name: header[name].value for name in header} == {
        'SDSC Marker': 'SDSC',
        'Version': '1.05',
        'Build Date': '2026-11-10',
        'Author': 'FRIT Test Author',
        'Name': 'FRIT Test ROM',
        'Description': 'Synthetic ROM\nfor testing',
        'Sega Logo': 'TMR SEGA',
    }
    assert sms.SDSC_HEADER_REGEX.fullmatch(header.raw)
    assert SMSModern.file_match(path) == FormatMatch.FULL_MATCH


def codemasters_rom(tmp_path: Path, corrupt: bool = False, banks: int = 2) -> Path:
    '''Build a 32 KiB ROM with a Codemasters header from https://www.smspower.org/Development/ROMHeader.'''
    data = bytearray(bytes(range(256)) * 128)
    data[0x7fe0] = banks
    data[0x7fe1:0x7fe6] = b'\x31\x08\x93\x10\x59'  # 31 August 1993, 10:59, in BCD.
    data[0x7fe6:0x7ff0] = bytes(10)
    data[0x7ff0:0x8000] = b'TMR SEGA' + bytes(6) + b'\x10\x4c'
    # The checksum and its complement sum to 0x10000, so storing them leaves the checksum unchanged.
    checksum = sms._compute_cm_checksum(bytes(data))
    data[0x7fe6:0x7fe8] = checksum.to_bytes(2, 'little')
    data[0x7fe8:0x7fea] = ((0x10000 - checksum) & 0xffff).to_bytes(2, 'little')
    if corrupt:
        data[0x100] ^= 0xff
    path = tmp_path / 'codemasters.sms'
    path.write_bytes(data)
    return path


def test_codemasters_header(tmp_path: Path) -> None:
    '''A Codemasters header MUST be detected and decoded from ROM data.'''
    header = SMSModern(codemasters_rom(tmp_path)).headers[CM_NAME]
    assert header['ROM Size'].value == 0x8000
    assert header['ROM Size'].valid is True
    assert header['Build Date'].value == '1993-08-31T10:59:00'
    assert header['Checksum'].valid is True
    assert sms.CM_HEADER_REGEX.fullmatch(header.raw)


def test_codemasters_header_bad_checksum(tmp_path: Path) -> None:
    '''A Codemasters header with a wrong checksum MUST NOT be reported.'''
    assert CM_NAME not in SMSModern(codemasters_rom(tmp_path, corrupt=True)).headers


@pytest.mark.parametrize('regex, raw', (
    (sms.CM_HEADER_REGEX, b'\x02\x31\x08\x93\x10\x59' + bytes(10)),
    (sms.SDSC_HEADER_REGEX, b'SDSC\x01\x05\x10\x02\x25\x20' + bytes(6)),
))
def test_header_regex_logo(regex: re.Pattern[bytes], raw: bytes) -> None:
    '''Header regexes MUST require the literal TMR SEGA logo, including its space.'''
    assert regex.fullmatch(raw + b'TMR SEGA')
    assert not regex.fullmatch(raw[:-1] + b'TMRSEGA')


@pytest.mark.parametrize('major, minor, expected', ((1, 5, '1.05'), (0, 36, '0.36'), (10, 46, '10.46')))
def test_sdsc_version_minor_digits(major: int, minor: int, expected: str, header_factory: HeaderFactory) -> None:
    '''SDSC minor versions MUST keep both BCD digits (https://www.smspower.org/Development/SDSCHeader).'''
    header = header_factory(frozendict({'Major Version': major, 'Minor Version': minor}))
    assert sms._parse_sdsc_version(header) == expected


def test_codemasters_header_requires_banks(tmp_path: Path) -> None:
    '''A zero bank count MUST NOT identify a Codemasters header, even with a consistent checksum.'''
    assert CM_NAME not in SMSModern(codemasters_rom(tmp_path, banks=0)).headers
    blank = bytearray(0x8000)
    blank[0x7ff0:0x8000] = b'TMR SEGA' + bytes(6) + b'\x10\x4c'
    path = tmp_path / 'blank.sms'
    path.write_bytes(blank)
    assert CM_NAME not in SMSModern(path).headers


def test_sms_format_ids() -> None:
    '''The original Master System IDs MUST select the compound format, with suffixed IDs for each variant.'''
    for name in ('sega-master-system', 'sega-mark-iii', 'master-system', 'mark-iii', 'sms'):
        assert FORMAT_REGISTRY[name] is SMS

    for suffix, fmt in (('-modern', SMSModern), ('-legacy', SMSLegacy)):
        for name in ('sega-master-system', 'sega-mark-iii', 'master-system', 'mark-iii', 'sms'):
            assert FORMAT_REGISTRY[name + suffix] is fmt


def test_legacy_format_metadata() -> None:
    '''The legacy format MUST share the extensions and size limits of the modern format, without any headers.'''
    assert SMSLegacy.META.file_extensions == SMSModern.META.file_extensions
    assert SMSLegacy.META.file_size == SMSModern.META.file_size
    assert SMSLegacy.META.headers == ()


@pytest.mark.parametrize('name, size, expected', (
    ('legacy.sms', 0x8000, FormatMatch.EXTENSION_MATCH),
    ('bios.sms', 0x2000, FormatMatch.EXTENSION_MATCH),
    ('legacy.bin', 0x8000, FormatMatch.POSSIBLE_MATCH),
    ('legacy.gg', 0x8000, FormatMatch.NO_MATCH),
    ('tiny.sms', 0x1000, FormatMatch.INVALID),
))
def test_legacy_match(name: str, size: int, expected: FormatMatch, tmp_path: Path) -> None:
    '''Headerless BIOS images and early Japanese releases MUST be identified by extension and size only.'''
    path = tmp_path / name
    path.write_bytes(b'\xff' * size)
    assert SMSLegacy.file_match(path) == expected
    assert SMSModern.file_match(path) < FormatMatch.POSSIBLE_MATCH


def test_compound_selects_legacy(tmp_path: Path) -> None:
    '''A Master System ROM without a TMR SEGA header MUST be detected and opened as the legacy format.'''
    path = tmp_path / 'legacy.sms'
    path.write_bytes(b'\xff' * 0x8000)
    assert [fmt for fmt, _ in FORMAT_REGISTRY.detect_format(path)] == [SMSLegacy]
    assert SMS.file_match(path) == FormatMatch.EXTENSION_MATCH
    assert type(SMS(path)) is SMSLegacy


def test_compound_selects_modern(tmp_path: Path) -> None:
    '''A Master System ROM with a TMR SEGA header MUST be detected and opened as the modern format.'''
    path = cartridge_header(tmp_path, b'\x34\x12')
    assert [fmt for fmt, _ in FORMAT_REGISTRY.detect_format(path)] == [SMSModern]
    assert SMS.file_match(path) == SMSModern.file_match(path)
    assert type(SMS(path)) is SMSModern


@pytest.mark.parametrize('tail, expected', ((b'\x01\x02', 0x0201), (b'\x01\x02\x03', 0x0204)))
def test_codemasters_checksum_tail(tail: bytes, expected: int) -> None:
    '''Codemasters checksums MUST sum little-endian words outside the header, adding a trailing odd byte as its value.'''
    data = b'\0' * 0x7ff0 + b'\xff' * 0x10 + tail
    assert sms._compute_cm_checksum(data) == expected


# The synthetic dumps without headers below are described in tests/core/formats/sega/z80.py.
_SMS_CODE: Final = z80.VDP_CODE + b''.join(z80.SMS_TRAITS[:2])


@pytest.mark.parametrize('traits', tuple(combinations(z80.SMS_TRAITS, 2)) + (z80.SMS_TRAITS,))
def test_legacy_heuristic_traits(traits: tuple[bytes, ...], tmp_path: Path) -> None:
    '''Dumps that start properly, access the VDP, and have two or more Master System traits MUST be heuristic matches.'''
    path = tmp_path / 'game.sms'
    path.write_bytes(z80.build_rom(0x8000, code=z80.VDP_CODE + b''.join(traits)))
    assert SMSLegacy.file_match(path) is FormatMatch.HEURISTIC_MATCH


@pytest.mark.parametrize('size', (0x2000, 0x8000, 0x2_0000))
@pytest.mark.parametrize('name', ('game.sms', 'game.bms', 'game.rom', 'game.bin'))
def test_legacy_heuristic(size: int, name: str, tmp_path: Path) -> None:
    '''Dumps of any size with any of the extensions of the format MUST be checked heuristically.'''
    path = tmp_path / name
    path.write_bytes(z80.build_rom(size, code=_SMS_CODE))
    assert SMSLegacy.file_match(path) is FormatMatch.HEURISTIC_MATCH
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (SMSLegacy,)


@pytest.mark.parametrize('startup, code, offset', (
    (b'\x00', _SMS_CODE, 0x100),                             # implausible first instruction
    (z80.STARTUP, z80.SHORT_VDP_CODE + b''.join(z80.SMS_TRAITS[:2]), 0x100),  # too few VDP accesses
    (z80.STARTUP, z80.VDP_CODE, 0x100),                      # no Master System traits
    (z80.STARTUP, _SMS_CODE, 0xc000),                        # code outside of the inspected part
    (z80.STARTUP, _SMS_CODE, 0xc000 - len(z80.VDP_CODE)),    # traits outside of the inspected part
) + tuple(map(lambda x: (z80.STARTUP, z80.VDP_CODE + x, 0x100), z80.SMS_TRAITS)))
def test_legacy_heuristic_rejected(startup: bytes, code: bytes, offset: int, tmp_path: Path) -> None:
    '''Dumps failing any heuristic check, or with fewer than two Master System traits, MUST NOT be heuristic matches.'''
    path = tmp_path / 'game.sms'
    path.write_bytes(z80.build_rom(0x2_0000, startup=startup, code=code, offset=offset))
    assert SMSLegacy.file_match(path) is FormatMatch.EXTENSION_MATCH


def test_header_beats_legacy_heuristic(tmp_path: Path) -> None:
    '''A dump with a TMR SEGA header MUST still be detected as such, even when its code looks like a headerless dump.'''
    data = bytearray(z80.build_rom(0x8000, code=_SMS_CODE))
    data[0x7ff0:0x7ff8] = b'TMR SEGA'
    data[0x7fff] = 0x4c  # Region 4 (export Master System) and size code 0xc (32 KiB).
    path = tmp_path / 'game.sms'
    path.write_bytes(data)
    assert SMSLegacy.file_match(path) is FormatMatch.HEURISTIC_MATCH
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path)))[0] is SMSModern
