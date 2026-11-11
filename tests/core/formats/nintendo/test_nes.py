# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.nintendo.nes'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.nintendo',
    'frit.core.formats.nintendo.nes',
    'frit.core.registry',
    'frit.core.types.format',
    'frit.core.types.frozen',
    'io',
    'pytest',
    'typing',
)

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.formats.nintendo import nes
from frit.core.formats.nintendo.nes import NES, NES2, NESRaw, iNES
from frit.core.registry import FORMAT_REGISTRY
from frit.core.types.format import FormatMatch
from frit.core.types.frozen import frozendict

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    from frit.core.rom.header.fields import ImmutableHeaderFieldMap
    from frit.core.types.info import InfoProp
    from tests.core.formats.conftest import HeaderFactory

INES_ROMS: Final = (
    '240pee.nes',
)

NES2_ROMS: Final = ('synthetic-nes2-16k.nes', 'synthetic-nes2-32k.nes')

NES_ROMS: Final = INES_ROMS + NES2_ROMS


@pytest.fixture
def get_test_data(get_test_data: Callable[[str], Path], tmp_path: Path) -> Callable[[str], Path]:
    '''Generate NES 2.0 headers from https://www.nesdev.org/wiki/NES_2.0.'''
    def get_rom(name: str) -> Path:
        if name not in NES2_ROMS:
            return get_test_data(name)

        # NESdev specifies 16 KiB PRG units, 8 KiB CHR units, and identifier bits 0x08 at byte 7.
        prg_banks = NES2_ROMS.index(name) + 1
        header = b'NES\x1a' + bytes((prg_banks, 1, 0, 0x08)) + b'\0' * 8
        path = tmp_path / name
        path.write_bytes(header + b'\0' * (prg_banks * 0x4000 + 0x2000))
        return path

    return get_rom


@pytest.mark.romtest
@pytest.mark.parametrize('n', NES_ROMS)
def test_NES_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that NES.file_match() identifies valid ROMs.'''
    assert NES.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', NES_ROMS)
def test_NESRaw_file_match_headered(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that NESRaw.file_match() reports only an extension match for headered ROMs.'''
    assert NESRaw.file_match(get_test_data(n)) == FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', NES_ROMS)
def test_NES_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating NES ROM instances works.'''
    NES(get_test_data(n))


@pytest.mark.romtest
@pytest.mark.parametrize('n', INES_ROMS)
def test_iNES_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that iNES.file_match() identifies valid ROMs.'''
    assert iNES.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', INES_ROMS)
def test_iNES_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating iNES ROM instances works.'''
    iNES(get_test_data(n))


@pytest.mark.romtest
@pytest.mark.parametrize('n', NES2_ROMS)
def test_NES2_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that NES2.file_match() identifies valid ROMs.'''
    assert NES2.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', NES2_ROMS)
def test_NES2_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating NES2 ROM instances works.'''
    rom = NES2(get_test_data(n))
    assert rom.copier_header['NES 2.0'].value is True
    assert rom.copier_header['PRG ROM Size'].value == (NES2_ROMS.index(n) + 1) * 0x4000
    assert rom.copier_header['CHR ROM Size'].value == 0x2000
    assert rom['data'].size == (NES2_ROMS.index(n) + 1) * 0x4000 + 0x2000


@pytest.mark.parametrize('identifier', (0x00, 0x04, 0x0c))
def test_NES2_rejects_other_header_identifiers(identifier: int, tmp_path: Path) -> None:
    '''NES 2.0 MUST reject other values of byte 7 bits 2 and 3.'''
    path = tmp_path / 'other.nes'
    header = b'NES\x1a' + bytes((1, 1, 0, identifier)) + b'\0' * 8
    path.write_bytes(header + b'\0' * 0x6000)
    assert NES2.file_match(path) == FormatMatch.BAD_STRUCTURE


# Size, console, timing, and device encodings: https://www.nesdev.org/wiki/NES_2.0
@pytest.mark.parametrize('value, expected', ((0, 1), (1, 3), (2, 5), (3, 7), (0x14, 32), (0x17, 224)))
def test_exponential_sizes(value: int, expected: int) -> None:
    '''Exponential sizes MUST multiply 2**E by the positive odd multiplier 2*M+1.'''
    assert nes.__parse_nes2_exp_size(value) == expected
    assert nes.__compute_nes2_rom_size(value, 0xf, 0x4000) == expected
    assert nes.__compute_nes2_rom_size(value, 1, 0x4000) == (256 + value) * 0x4000


@pytest.mark.parametrize('nes2', (False, True))
@pytest.mark.parametrize('shift, expected', ((0, 0), (1, 128), (7, 8192)))
def test_ram_shift_sizes(nes2: bool, shift: int, expected: int, header_factory: HeaderFactory) -> None:
    '''Zero shift means no RAM; NES 2.0-only fields MUST be absent in older headers.'''
    fields: ImmutableHeaderFieldMap = frozendict({
        'RAM': frozendict({'Shift': shift}),
        'Value': 7,
        'PRG ROM Size': 1,
        'CHR ROM Size': 1,
        'PRG/CHR ROM Size MSB': frozendict({'PRG ROM Size MSB': 0, 'CHR ROM Size MSB': 0}),
    })
    header = header_factory(fields, data=frozendict({'NES 2.0': nes2}))
    assert nes._parse_nes2_shift_count('RAM', 'Shift')(header, BytesIO()) == (expected if nes2 else None)
    assert nes._parse_require_nes2(int, 'Value')(header, BytesIO()) == (7 if nes2 else None)
    assert nes._parse_prg_rom_size(header, BytesIO()) == 0x4000
    assert nes._parse_chr_rom_size(header, BytesIO()) == 0x2000


@pytest.mark.parametrize('nes2, tail, expected', ((True, b'\0' * 4, 0x321), (False, b'\0' * 4, 0x21), (False, b'junk', 1)))
def test_mapper_id(nes2: bool, tail: bytes, expected: int, header_factory: HeaderFactory) -> None:
    '''Dirty legacy headers MUST ignore the unreliable upper mapper nibble.'''
    fields = frozendict({
        'Flags 6': frozendict({'Mapper ID Low Nybble': 1}),
        'Flags 7': frozendict({'Mapper ID Mid Nybble': 2}),
        'Mapper/Submapper': frozendict({'Mapper ID High Nybble': 3}),
    })
    assert nes._parse_mapper_id(header_factory(fields, raw=b'\0' * 12 + tail, data=frozendict({'NES 2.0': nes2}))) == expected


@pytest.mark.parametrize('code, expected', (
    (0, nes.NESConsoleType.NES),
    (2, nes.NESConsoleType.PC10),
    (1, nes.NESConsoleType.VS_SYSTEM),
    (3, nes.NESConsoleType.UNKNOWN_EXTENDED),
))
def test_legacy_console_types(code: int, expected: nes.NESConsoleType, header_factory: HeaderFactory) -> None:
    '''Legacy console bits MUST NOT interpret NES 2.0 extension bytes.'''
    fields: ImmutableHeaderFieldMap = frozendict({'Flags 7': frozendict({'Console Type': code})})
    assert nes._parse_console_type(header_factory(fields, data=frozendict({'NES 2.0': False}))) is expected


@pytest.mark.parametrize('code, expected', tuple(enumerate((
    nes.NESConsoleType.NES, nes.NESConsoleType.VS_SYSTEM, nes.NESConsoleType.PC10, nes.NESConsoleType.FAMICLONE_DECIMAL,
    nes.NESConsoleType.EPSM, nes.NESConsoleType.VR_VT01, nes.NESConsoleType.VR_VT02, nes.NESConsoleType.VR_VT03,
    nes.NESConsoleType.VR_VT09, nes.NESConsoleType.VR_VT32, nes.NESConsoleType.VR_VT369, nes.NESConsoleType.UMC_UM6578,
    nes.NESConsoleType.FAMINET, nes.NESConsoleType.UNKNOWN,
))))
def test_extended_consoles(code: int, expected: nes.NESConsoleType, header_factory: HeaderFactory) -> None:
    '''Extended console codes MUST decode independently of the Vs. System byte layout.'''
    fields: ImmutableHeaderFieldMap = frozendict({'Flags 7': frozendict({'Console Type': 3}), 'Extended Console Type': code})
    assert nes._parse_console_type(header_factory(fields, data=frozendict({'NES 2.0': True}))) is expected


@pytest.mark.parametrize('hardware', tuple(range(8)))
@pytest.mark.parametrize('ppu', tuple(range(16)))
def test_vs_system_variants(hardware: int, ppu: int, header_factory: HeaderFactory) -> None:
    '''Vs. protection and PPU nibbles MUST decode independently, including reserved values.'''
    fields: ImmutableHeaderFieldMap = frozendict({'Flags 7': frozendict({'Console Type': 1}), 'Extended Console Type': hardware * 16 + ppu})
    actual = nes._parse_console_type(header_factory(fields, data=frozendict({'NES 2.0': True})))
    assert nes.NESConsoleType.VS_SYSTEM in actual
    hardware_flags = (nes.NESConsoleType.PROT_NORMAL, nes.NESConsoleType.PROT_RBI, nes.NESConsoleType.PROT_TKO,
                      nes.NESConsoleType.PROT_XEVIOUS, nes.NESConsoleType.PROT_ICE_CLIMBER,
                      nes.NESConsoleType.PROT_NORMAL, nes.NESConsoleType.PROT_BUNGELING_BAY, nes.NESConsoleType.VS_UNKNOWN)
    assert hardware_flags[hardware] in actual
    ppu_flags = frozendict({
        0: nes.NESConsoleType.PPU_RP2C02,
        2: nes.NESConsoleType.PPU_RP2C04_1,
        3: nes.NESConsoleType.PPU_RP2C04_2,
        4: nes.NESConsoleType.PPU_RP2C04_3,
        5: nes.NESConsoleType.PPU_RP2C04_4,
        8: nes.NESConsoleType.PPU_RP2C05_1,
        9: nes.NESConsoleType.PPU_RP2C05_2,
        10: nes.NESConsoleType.PPU_RP2C05_3,
        11: nes.NESConsoleType.PPU_RP2C05_4,
    })
    assert ppu_flags.get(ppu, nes.NESConsoleType.PPU_UNKNOWN) in actual
    assert str(actual)


def test_console_labels() -> None:
    '''Console flag names MUST be printable, including composite Vs. System descriptions.'''
    for flag in nes.NESConsoleType:
        assert str(flag)
    basic = nes.NESConsoleType.VS_SYSTEM | nes.NESConsoleType.VS_UNISYSTEM | nes.NESConsoleType.PPU_RP2C02
    assert str(basic | nes.NESConsoleType.PROT_NORMAL) == 'Nintendo Vs. Unisystem with RP2C02/RP2C03 PPU'
    assert str(basic | nes.NESConsoleType.PROT_RBI) == 'Nintendo Vs. Unisystem (RBI Baseball protection) with RP2C02/RP2C03 PPU'
    assert str(nes.NESConsoleType.NES | nes.NESConsoleType.PC10)


@pytest.mark.parametrize('timing, expected', (
    (0, nes.NESPPUTiming.RP2C02),
    (1, nes.NESPPUTiming.RP2C07),
    (2, nes.NESPPUTiming.MULTI_REGION),
    (3, nes.NESPPUTiming.UA6538),
    (4, nes.NESPPUTiming.UNKNOWN),
))
def test_timing_codes(timing: int, expected: nes.NESPPUTiming, header_factory: HeaderFactory) -> None:
    '''Timing codes MUST distinguish NTSC, PAL, multi-region, Dendy, and reserved modes.'''
    fields = frozendict({'CPU/PPU Timing': timing})
    assert nes._parse_nes2_cpu_timing(header_factory(fields, data=frozendict({'NES 2.0': True}))) is expected
    assert nes._parse_nes2_cpu_timing(header_factory(fields, data=frozendict({'NES 2.0': False}))) is None


@pytest.mark.parametrize('code', tuple(range(0x41)))
def test_expansion_device_codes(code: int, header_factory: HeaderFactory) -> None:
    '''Published device codes MUST produce labels while reserved code 6 remains unknown.'''
    header = header_factory(frozendict({'Default Expansion Device': code}), data=frozendict({'NES 2.0': True}))
    value = nes._parse_nes2_ded(header)
    assert isinstance(value, str) and value
    assert value.startswith('Unknown') is (code == 6)


def test_legacy_expansion_devices(header_factory: HeaderFactory) -> None:
    '''Older headers MUST NOT expose extension-device metadata.'''
    header = header_factory(frozendict(), data=frozendict({'NES 2.0': False}))
    assert nes._parse_nes2_ded(header) is None


@pytest.mark.parametrize('mapper, console, extra', (
    (0, nes.NESConsoleType.NES, 0),
    (0, nes.NESConsoleType.PC10, 8256),
    (0, nes.NESConsoleType.VR_VT369, 4096),
    (86, nes.NESConsoleType.NES, 262144),
    (355, nes.NESConsoleType.NES, 1024),
    (561, nes.NESConsoleType.NES, 0),
))
def test_total_rom_size(mapper: int, console: nes.NESConsoleType, extra: int, header_factory: HeaderFactory) -> None:
    '''Total sizes MUST include trainers and console- or mapper-specific extra ROM data.'''
    fields: ImmutableHeaderFieldMap = frozendict({
        'Flags 6': frozendict({'512-Byte Trainer at 0x7000': True}),
        'Mapper/Submapper': frozendict({'Submapper ID': 1}),
    })
    data: frozendict[str, InfoProp] = frozendict({
        'NES 2.0': True,
        'Console Type': console,
        'Mapper ID': mapper,
        'PRG ROM Size': 16384,
        'CHR ROM Size': 8192,
    })
    header = header_factory(fields, data=data)
    expected = 0x10 + 0x200 + 0x4000 + 0x2000 + extra
    actual = nes._parse_expected_rom_size(header, BytesIO())
    assert actual == (f'At least {expected}' if mapper == 561 else expected)
    assert nes._validate_nes_rom_size(actual, header, BytesIO(b'\0' * expected))[0] is True
    assert nes._validate_nes_rom_size(actual, header, BytesIO())[0] is False


def test_size_validation_on_rom_parts(get_test_data: Callable[[str], Path], header_factory: HeaderFactory) -> None:
    '''Size validation MUST support the project's ROM part streams as well as ordinary files.'''
    part = NES2(get_test_data(NES2_ROMS[0]))['raw']
    assert nes._validate_nes_rom_size(part.size, header_factory(frozendict()), part) == (True, '')


def test_mapper_without_extra_audio_rom(header_factory: HeaderFactory) -> None:
    '''Mapper 86 submapper zero MUST NOT add the submapper-one auxiliary ROM.'''
    fields: ImmutableHeaderFieldMap = frozendict({
        'Flags 6': frozendict({'512-Byte Trainer at 0x7000': False}),
        'Mapper/Submapper': frozendict({'Submapper ID': 0}),
    })
    data: frozendict[str, InfoProp] = frozendict({
        'NES 2.0': True,
        'Console Type': nes.NESConsoleType.NES,
        'Mapper ID': 86,
        'PRG ROM Size': 1,
        'CHR ROM Size': 1,
    })
    assert nes._parse_expected_rom_size(header_factory(fields, data=data), BytesIO()) == 18


def test_header_nibble_positions() -> None:
    '''Actual NES 2.0 bytes MUST assign high and low nibbles in the documented order.'''
    raw = b'NES\x1a' + bytes((1, 1, 0xa5, 0xb8, 0xc3, 0xd4, 0xe5, 0xf6, 0, 0, 0, 0))
    fields = nes.iNESHeader(BytesIO(raw)).fields
    assert fields.get_value(int, 'Flags 6', 'Mapper ID Low Nybble') == 0xa
    assert fields.get_value(bool, 'Flags 6', '512-Byte Trainer at 0x7000') is True
    assert fields.get_value(bool, 'Flags 6', 'Nametable Layout') is True
    assert fields.get_value(int, 'Flags 7', 'Mapper ID Mid Nybble') == 0xb
    assert fields.get_value(int, 'Flags 7', 'NES 2.0 Identifier') == 2
    assert fields.get_value(int, 'Mapper/Submapper', 'Submapper ID') == 0xc
    assert fields.get_value(int, 'Mapper/Submapper', 'Mapper ID High Nybble') == 3
    assert fields.get_value(int, 'PRG/CHR ROM Size MSB', 'CHR ROM Size MSB') == 0xd
    assert fields.get_value(int, 'PRG/CHR ROM Size MSB', 'PRG ROM Size MSB') == 4
    assert fields.get_value(int, 'PRG RAM/EEPROM Size', 'PRG NVRAM/EEPROM Shift Count') == 0xe
    assert fields.get_value(int, 'PRG RAM/EEPROM Size', 'PRG RAM Shift Count') == 5
    assert fields.get_value(int, 'CHR RAM Size', 'CHR NVRAM Shift Count') == 0xf
    assert fields.get_value(int, 'CHR RAM Size', 'CHR RAM Shift Count') == 6


def test_nes2_trainer(tmp_path: Path) -> None:
    '''A trainer MUST add 512 bytes before PRG-ROM when validating the NES 2.0 file size.'''
    path = tmp_path / 'trainer.nes'
    raw = b'NES\x1a' + bytes((1, 1, 0x04, 0x08)) + b'\0' * 8 + b'T' * 0x200 + b'\0' * 0x6000
    path.write_bytes(raw)
    assert NES2.file_match(path) == FormatMatch.FULL_MATCH
    rom = NES2(path)
    assert nes._parse_is_nes2(rom.copier_header, rom['raw']) is True
    assert nes._parse_is_nes2(rom.copier_header, BytesIO(raw[:-1])) is False


@pytest.mark.parametrize('n', NES_ROMS)
def test_raw_conversion(n: str, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Converting iNES and NES 2.0 ROMs to headerless dumps MUST strip the 16-byte header.'''
    source = get_test_data(n)
    rom = (NES2 if n in NES2_ROMS else iNES)(source)
    target = tmp_path / 'raw.nes'
    NESRaw.convert(rom, target)
    assert target.read_bytes() == source.read_bytes()[0x10:]


# Synthetic headerless ROMs below follow the NESdev wiki: PRG ROM in 16 KiB
# units followed by CHR ROM in 8 KiB units (https://www.nesdev.org/wiki/INES),
# PRG ROM mapped to end at $FFFF with the 6502 reset vector at $FFFC
# (https://www.nesdev.org/wiki/CPU_memory_map), and PPUCTRL, PPUMASK, and
# PPUSTATUS at $2000, $2001, and $2002 (https://www.nesdev.org/wiki/PPU_registers).
# The code is CLD, BIT $2002, STA $2000, STA $2001, after an initial SEI.
_NES_INIT: Final = b'\xd8\x2c\x02\x20\x8d\x00\x20\x8d\x01\x20'


def _nes_rom(prg_size: int, chr_size: int = 0, *, vector: int = 0xc000, entry: int = 0x78, code: bytes = _NES_INIT) -> bytes:
    '''Build a synthetic headerless ROM with `entry` and `code` at the reset vector.'''
    prg = bytearray(b'\xea') * prg_size
    offset = prg_size - (0x10000 - vector) if vector >= 0x10000 - prg_size else 0
    body = bytes([entry]) + code
    prg[offset:offset + len(body)] = body
    prg[-4:-2] = vector.to_bytes(2, 'little')
    return bytes(prg) + b'\0' * chr_size


@pytest.mark.parametrize('prg_size, chr_size, vector', (
    (0x4000, 0, 0xc000),
    (0x4000, 0x2000, 0xc000),
    (0x4000, 0x4000, 0xfff0),
    (0x8000, 0x2000, 0x8000),
    (0x8000, 0x6000, 0xc000),
    (0x2_0000, 0, 0x8000),
    (0x2_0000, 0x2_0000, 0xfff0),
))
@pytest.mark.parametrize('entry', (0x78, 0xad, 0xee))
def test_headerless_heuristic(prg_size: int, chr_size: int, vector: int, entry: int, tmp_path: Path) -> None:
    '''Headerless ROMs that start properly and access the PPU MUST be heuristic matches.'''
    path = tmp_path / 'game.nes'
    path.write_bytes(_nes_rom(prg_size, chr_size, vector=vector, entry=entry))
    assert NESRaw.file_match(path) == FormatMatch.HEURISTIC_MATCH


@pytest.mark.parametrize('prg_size, chr_size, vector, entry, code', (
    (0x4000, 0x1000, 0xc000, 0x78, _NES_INIT),                   # CHR ROM not in 8 KiB units
    (0x4000, 0, 0xbfff, 0x78, _NES_INIT),                        # vector below a 16 KiB PRG ROM
    (0x2_0000, 0, 0x7fff, 0x78, _NES_INIT),                      # vector below the mapped PRG ROM
    (0x6000, 0, 0xc000, 0x78, _NES_INIT),                        # PRG ROM size not a power of two
    (0x4000, 0, 0xc000, 0xea, _NES_INIT),                        # implausible first instruction
    (0x4000, 0, 0xc000, 0x78, b'\xd8\x8d\x00\x20\x8d\x01\x20'),  # no PPUSTATUS read
    (0x4000, 0, 0xc000, 0x78, b'\xd8\x2c\x02\x20\x8d\x00\x20'),  # a single PPU store
    (0x4000, 0, 0xc000, 0x78, b'\xd8\x2c\x02\x20\xad\x00\x20\xad\x01\x20'),  # reads, not stores
))
def test_headerless_heuristic_rejected(prg_size: int, chr_size: int, vector: int, entry: int, code: bytes, tmp_path: Path) -> None:
    '''Headerless ROMs failing any heuristic check MUST NOT be heuristic matches.'''
    path = tmp_path / 'game.nes'
    path.write_bytes(_nes_rom(prg_size, chr_size, vector=vector, entry=entry, code=code))
    assert NESRaw.file_match(path) == FormatMatch.EXTENSION_MATCH


def test_headerless_accesses_outside_prg(tmp_path: Path) -> None:
    '''PPU accesses that only appear after the PRG ROM MUST NOT count towards a heuristic match.'''
    path = tmp_path / 'game.nes'
    path.write_bytes(_nes_rom(0x4000, vector=0xc000, code=b'\xd8') + _NES_INIT.ljust(0x2000, b'\0'))
    assert NESRaw.file_match(path) == FormatMatch.EXTENSION_MATCH


def test_headered_beats_heuristic(tmp_path: Path) -> None:
    '''A headered ROM MUST still be detected as headered, even when its data looks headerless.'''
    path = tmp_path / 'game.nes'
    path.write_bytes(b'NES\x1a' + bytes((1, 1, 0, 0)) + b'\0' * 8 + _nes_rom(0x4000, 0x2000))
    assert NESRaw.file_match(path) == FormatMatch.EXTENSION_MATCH
    detected = tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path)))
    assert detected == (iNES,)
