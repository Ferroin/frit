# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.nintendo.nes'''

from typing import TYPE_CHECKING
lazy import zlib

lazy from io import BytesIO

import pytest

from frit.core.formats.nintendo import nes
from frit.core.formats.nintendo.nes import (
    _PRG_UNIT,
    NES,
    NES2,
    TNES,
    UNIF,
    NESPPUTiming,
    NESRaw,
    TNESHeader,
    TNESMirroring,
    UNIFControllers,
    UNIFMirroring,
    UNIFTVStandard,
    iNES,
)
from tests.upstream_ids import check_ids
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROMFile
lazy from frit.core.rom.header.exceptions import BadHeader
lazy from frit.core.types.format import FormatMatch
lazy from tests.helpers import canonical_files

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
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
    path = get_test_data(n)
    assert canonical_files(iNES(path)) == {'.nes': path.read_bytes()[0x10:]}


@pytest.mark.romtest
@pytest.mark.parametrize('n', NES2_ROMS)
def test_NES2_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that NES2.file_match() identifies valid ROMs.'''
    assert NES2.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', NES2_ROMS)
def test_NES2_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating NES2 ROM instances works.'''
    path = get_test_data(n)
    rom = NES2(path)
    assert canonical_files(rom) == {'.nes': path.read_bytes()[0x10:]}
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
    value = nes._parse_nes2_expansion_device(header)
    assert isinstance(value, str) and value
    assert value.startswith('Unknown') is (code == 6)


def test_legacy_expansion_devices(header_factory: HeaderFactory) -> None:
    '''Older headers MUST NOT expose extension-device metadata.'''
    header = header_factory(frozendict(), data=frozendict({'NES 2.0': False}))
    assert nes._parse_nes2_expansion_device(header) is None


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


@pytest.mark.parametrize('fmt', (iNES, NES2))
def test_trainer_has_no_canonical_data(fmt: type[iNES | NES2], tmp_path: Path) -> None:
    '''The data after the header MUST NOT be called canonical if a trainer comes first, as that is not in the cartridge.'''
    path = tmp_path / 'trainer.nes'
    path.write_bytes(b'NES\x1a' + bytes((1, 1, 0x04, 0x08 if fmt is NES2 else 0)) + b'\0' * 8 + b'T' * 0x200 + b'\0' * 0x6000)
    assert canonical_files(fmt(path)) is None


def test_tnes_canonical_data(tmp_path: Path) -> None:
    '''The canonical data of a TNES cartridge MUST be what follows the header.'''
    raw = _make_tnes()
    path = tmp_path / 'game.tnes'
    path.write_bytes(raw)
    assert canonical_files(TNES(path)) == {'.nes': raw[0x10:]}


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
    data = _nes_rom(prg_size, chr_size, vector=vector, entry=entry)
    path.write_bytes(data)
    assert NESRaw.file_match(path) == FormatMatch.HEURISTIC_MATCH
    # rc_hash_nes() hashes files without an iNES or FDS header as a whole.
    check_ids(NESRaw(path), data, ra_data=data)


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


def _make_unif(chunks: Sequence[tuple[bytes, bytes]], *, version: int = 1) -> bytes:
    '''Build a synthetic UNIF file from a sequence of (tag, payload) tuples.'''
    header = b'UNIF' + version.to_bytes(4, 'little') + b'\0' * 24
    body = bytearray(header)
    for tag, payload in chunks:
        body.extend(tag)
        body.extend(len(payload).to_bytes(4, 'little'))
        body.extend(payload)
    return bytes(body)


def test_unif_format_registry() -> None:
    '''UNIF format MUST be registered with expected ID and aliases.'''
    assert FORMAT_REGISTRY['nintendo-entertainment-system-unif'] is UNIF
    assert FORMAT_REGISTRY['nintendo-family-computer-unif'] is UNIF
    assert FORMAT_REGISTRY['nes-unif'] is UNIF
    assert FORMAT_REGISTRY['famicom-unif'] is UNIF
    assert FORMAT_REGISTRY['unif'] is UNIF
    assert UNIF in NES.formats


@pytest.mark.parametrize('ext', ('.nes', '.unf', '.unif'))
def test_unif_file_match_extensions(ext: str, tmp_path: Path) -> None:
    '''UNIF format MUST match valid files with .nes, .unf, or .unif extension.'''
    prg0_data = b'TESTPRG0'
    prg0_crc = zlib.crc32(prg0_data).to_bytes(4, 'little')
    raw = _make_unif((
        (b'MAPR', b'NROM\0'),
        (b'PRG0', prg0_data),
        (b'PCK0', prg0_crc),
    ))
    path = tmp_path / f'game{ext}'
    path.write_bytes(raw)
    assert UNIF.file_match(path) == FormatMatch.FULL_MATCH


def test_unif_compound_format_detection(tmp_path: Path) -> None:
    '''UNIF format MUST be detected when querying the NES compound format.'''
    prg0_data = b'TESTPRG0'
    raw = _make_unif((
        (b'MAPR', b'NROM\0'),
        (b'PRG0', prg0_data),
    ))
    path = tmp_path / 'game.unf'
    path.write_bytes(raw)
    detected = tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path)))
    assert detected == (UNIF,)
    check_ids(UNIF(path), raw)


def test_unif_header_parses_once(monkeypatch: pytest.MonkeyPatch) -> None:
    '''UNIF header fields reuse the parsed banks and checksum results.'''
    from unittest.mock import Mock

    prg = b'contents'
    source = BytesIO(_make_unif((
        (b'MAPR', b'NES-NROM-128\0'),
        (b'PRG0', prg),
        (b'PCK0', zlib.crc32(prg).to_bytes(4, 'little')),
    )))
    source.seek(3)
    parse = Mock(wraps=nes._parse_unif_file)
    monkeypatch.setattr(nes, '_parse_unif_file', parse)
    header = nes.UNIFHeader(source)
    assert header['Board Identifier'].value == 'NES-NROM-128'
    assert header['PRG ROM Size'].value == len(prg)
    assert header['Bank CRC Errors'].value == []
    assert header['Bank CRC Errors'].valid
    parse.assert_called_once_with(source)
    assert source.tell() == 3


def test_unif_header_fields_and_metadata(tmp_path: Path) -> None:
    '''UNIF headers MUST parse all standard chunks and validate cleanly.'''
    prg0_data = b'P0' * 16
    prg1_data = b'P1' * 16
    chr0_data = b'C0' * 16
    pck0 = zlib.crc32(prg0_data).to_bytes(4, 'little')
    pck1 = zlib.crc32(prg1_data).to_bytes(4, 'little')
    cck0 = zlib.crc32(chr0_data).to_bytes(4, 'little')

    dinf_payload = (
        b'TestDumper\0'.ljust(100, b'\0') +
        bytes((15, 8)) +
        (2003).to_bytes(2, 'little') +
        b'CopyNES\0'.ljust(100, b'\0')
    )

    ctrl_byte = (
        UNIFControllers.STANDARD.value |
        UNIFControllers.ZAPPER.value |
        UNIFControllers.ROB.value |
        UNIFControllers.ARKANOID.value |
        UNIFControllers.POWER_PAD.value |
        UNIFControllers.FOUR_SCORE.value
    )

    raw = _make_unif((
        (b'MAPR', b'NES-NROM-128\0'),
        (b'NAME', b'Test NES Game\0'),
        (b'WRTR', b'Author Person\0'),
        (b'READ', b'Some comments\0'),
        (b'DINF', dinf_payload),
        (b'MIRR', b'\x01'),
        (b'TVCI', b'\x02'),
        (b'CTRL', bytes((ctrl_byte,))),
        (b'BATR', b''),
        (b'VROR', b''),
        (b'PRG0', prg0_data),
        (b'PCK0', pck0),
        (b'PRG1', prg1_data),
        (b'PCK1', pck1),
        (b'CHR0', chr0_data),
        (b'CCK0', cck0),
    ), version=7)

    path = tmp_path / 'game.unif'
    path.write_bytes(raw)

    rom = UNIF(path)
    header = rom.headers['UNIF header']
    assert header['UNIF magic number'].value == b'UNIF'
    assert header['Minimum Version'].value == 7
    assert header['Board Identifier'].value == 'NES-NROM-128'
    assert header['PRG ROM Size'].value == len(prg0_data) + len(prg1_data)
    assert header['CHR ROM Size'].value == len(chr0_data)
    assert header['Game Name'].value == 'Test NES Game'
    assert header['Writer'].value == 'Author Person'
    assert header['Read Me'].value == 'Some comments'
    assert header['Dumper Name'].value == 'TestDumper'
    assert header['Dump Date'].value == '2003-08-15'
    assert header['Dump Tool'].value == 'CopyNES'
    assert header['Mirroring'].value == UNIFMirroring.VERTICAL
    assert header['TV Standard'].value == UNIFTVStandard.DUAL
    assert header['Controllers'].value == UNIFControllers(ctrl_byte)
    assert str(header['Controllers'].value) == (
        'Standard Controller, NES Zapper, R.O.B., Arkanoid Controller, Power Pad, Four Score'
    )
    assert header['Battery-Backed RAM'].value is True
    assert header['VRAM Override'].value is True
    assert header['Bank CRC Errors'].value == []
    assert header['Duplicate ROM Banks'].value == []

    # Verify validations succeed
    assert header['Board Identifier'].valid is True
    assert header['PRG ROM Size'].valid is True
    assert header['Bank CRC Errors'].valid is True
    assert header['Duplicate ROM Banks'].valid is True


@pytest.mark.parametrize('mirror_byte, expected_mirror', (
    (0, UNIFMirroring.HORIZONTAL),
    (1, UNIFMirroring.VERTICAL),
    (2, UNIFMirroring.ONE_SCREEN_LOWER),
    (3, UNIFMirroring.ONE_SCREEN_UPPER),
    (4, UNIFMirroring.FOUR_SCREEN),
    (5, UNIFMirroring.MAPPER_CONTROLLED),
    (99, UNIFMirroring.UNKNOWN),
))
def test_unif_mirroring_variants(mirror_byte: int, expected_mirror: UNIFMirroring, tmp_path: Path) -> None:
    '''UNIF MIRR chunks MUST map to corresponding UNIFMirroring enum members.'''
    raw = _make_unif((
        (b'MAPR', b'NROM\0'),
        (b'PRG0', b'DATA'),
        (b'MIRR', bytes((mirror_byte,))),
    ))
    path = tmp_path / 'game.unf'
    path.write_bytes(raw)
    rom = UNIF(path)
    header = rom.headers['UNIF header']
    assert header['Mirroring'].value == expected_mirror
    if expected_mirror == UNIFMirroring.UNKNOWN:
        assert header['Mirroring'].valid is False
    else:
        assert header['Mirroring'].valid is True


@pytest.mark.parametrize('tv_byte, expected_tv', (
    (0, UNIFTVStandard.NTSC),
    (1, UNIFTVStandard.PAL),
    (2, UNIFTVStandard.DUAL),
    (99, UNIFTVStandard.UNKNOWN),
))
def test_unif_tv_standard_variants(tv_byte: int, expected_tv: UNIFTVStandard, tmp_path: Path) -> None:
    '''UNIF TVCI chunks MUST map to corresponding UNIFTVStandard enum members.'''
    raw = _make_unif((
        (b'MAPR', b'NROM\0'),
        (b'PRG0', b'DATA'),
        (b'TVCI', bytes((tv_byte,))),
    ))
    path = tmp_path / 'game.unf'
    path.write_bytes(raw)
    rom = UNIF(path)
    header = rom.headers['UNIF header']
    assert header['TV Standard'].value == expected_tv
    if expected_tv == UNIFTVStandard.UNKNOWN:
        assert header['TV Standard'].valid is False
    else:
        assert header['TV Standard'].valid is True


def test_unif_crc_mismatch(tmp_path: Path) -> None:
    '''UNIF bank CRC mismatches MUST be detected and reported as invalid.'''
    raw = _make_unif((
        (b'MAPR', b'NROM\0'),
        (b'PRG0', b'CORRECT_DATA'),
        (b'PCK0', (12345678).to_bytes(4, 'little')),
        (b'CHR0', b'CHR_DATA'),
        (b'CCK0', (87654321).to_bytes(4, 'little')),
    ))
    path = tmp_path / 'game.unf'
    path.write_bytes(raw)
    rom = UNIF(path)
    header = rom.headers['UNIF header']
    assert header['Bank CRC Errors'].value == ['PRG0 CRC mismatch', 'CHR0 CRC mismatch']
    assert header['Bank CRC Errors'].valid is False


def test_unif_duplicate_banks(tmp_path: Path) -> None:
    '''Duplicate UNIF ROM banks MUST be flagged as invalid.'''
    raw = _make_unif((
        (b'MAPR', b'NROM\0'),
        (b'PRG0', b'DATA1'),
        (b'PRG0', b'DATA2'),
    ))
    path = tmp_path / 'game.unf'
    path.write_bytes(raw)
    rom = UNIF(path)
    header = rom.headers['UNIF header']
    assert header['Duplicate ROM Banks'].value == ['PRG0']
    assert header['Duplicate ROM Banks'].valid is False


def test_unif_missing_mapr(tmp_path: Path) -> None:
    '''UNIF image lacking a MAPR chunk MUST be rejected as BAD_STRUCTURE.'''
    raw = _make_unif((
        (b'PRG0', b'DATA'),
    ))
    path = tmp_path / 'game.unf'
    path.write_bytes(raw)
    assert UNIF.file_match(path) == FormatMatch.BAD_STRUCTURE


def test_unif_missing_prg(tmp_path: Path) -> None:
    '''UNIF image lacking PRG ROM chunks MUST be rejected as BAD_STRUCTURE.'''
    raw = _make_unif((
        (b'MAPR', b'NROM\0'),
    ))
    path = tmp_path / 'game.unf'
    path.write_bytes(raw)
    assert UNIF.file_match(path) == FormatMatch.BAD_STRUCTURE


def test_unif_truncated_chunk_header(tmp_path: Path) -> None:
    '''Truncated UNIF chunk header MUST be rejected as BAD_STRUCTURE.'''
    raw = _make_unif((
        (b'MAPR', b'NROM\0'),
        (b'PRG0', b'DATA'),
    ))
    # Append incomplete chunk header (e.g. 4 bytes instead of 8)
    truncated = raw + b'JUNK'
    path = tmp_path / 'game.unf'
    path.write_bytes(truncated)
    assert UNIF.file_match(path) == FormatMatch.BAD_STRUCTURE


def test_unif_truncated_chunk_payload(tmp_path: Path) -> None:
    '''Truncated UNIF chunk payload MUST be rejected as BAD_STRUCTURE.'''
    header = b'UNIF' + (1).to_bytes(4, 'little') + b'\0' * 24
    chunk = b'MAPR' + (100).to_bytes(4, 'little') + b'SHORT'
    path = tmp_path / 'game.unf'
    path.write_bytes(header + chunk)
    assert UNIF.file_match(path) == FormatMatch.BAD_STRUCTURE


def test_unif_unknown_chunks(tmp_path: Path) -> None:
    '''Unknown UNIF chunks MUST be recognized without breaking parsing.'''
    raw = _make_unif((
        (b'MAPR', b'NROM\0'),
        (b'PRG0', b'DATA'),
        (b'UNKN', b'SOME_DATA'),
    ))
    path = tmp_path / 'game.unf'
    path.write_bytes(raw)
    assert UNIF.file_match(path) == FormatMatch.FULL_MATCH
    info = nes._parse_unif_file(BytesIO(raw))
    assert 'UNKN' in info.unknown_chunks


def test_unif_file_too_small(tmp_path: Path) -> None:
    '''Files smaller than 32 bytes MUST return error in _parse_unif_file.'''
    info = nes._parse_unif_file(BytesIO(b'UNIF\x01\x00\x00\x00'))
    assert info.error == 'Truncated UNIF header'


def test_unif_validators_with_file_error(header_factory: HeaderFactory) -> None:
    '''UNIF validators MUST report false when parsing reports an error.'''
    raw = b'UNIF' + b'\0' * 28 + b'JUNK'
    truncated = BytesIO(raw)
    header = header_factory(frozendict())
    assert nes._validate_unif_board(None, header, truncated) == (False, 'Truncated UNIF chunk header')
    assert nes._validate_unif_prg_rom_size(0, header, truncated) == (False, 'Truncated UNIF chunk header')
    assert nes._validate_unif_crc_errors([], header, truncated) == (False, 'Truncated UNIF chunk header')
    assert nes._validate_unif_duplicate_banks([], header, truncated) == (False, 'Truncated UNIF chunk header')


def test_unif_empty_optional_chunks() -> None:
    '''Empty optional chunks MUST not crash parser or populate values.'''
    raw = _make_unif((
        (b'MAPR', b'NROM\0'),
        (b'PRG0', b'DATA'),
        (b'DINF', b'SHORT'),
        (b'MIRR', b''),
        (b'TVCI', b''),
        (b'CTRL', b''),
    ))
    info = nes._parse_unif_file(BytesIO(raw))
    assert info.dumper_name is None
    assert info.mirroring is None
    assert info.tv_standard is None
    assert info.controllers is None


@pytest.mark.parametrize('ctrl_bit', (1, 2, 4, 8, 16, 32))
def test_unif_single_controller_flags(ctrl_bit: int) -> None:
    '''Individual controller flag bits MUST be parsed correctly.'''
    raw = _make_unif((
        (b'MAPR', b'NROM\0'),
        (b'PRG0', b'DATA'),
        (b'CTRL', bytes((ctrl_bit,))),
    ))
    info = nes._parse_unif_file(BytesIO(raw))
    assert info.controllers == UNIFControllers(ctrl_bit)


def test_unif_extra_match_checks_success(tmp_path: Path) -> None:
    '''UNIF extra match checks MUST return original result when valid.'''
    raw = _make_unif((
        (b'MAPR', b'NROM\0'),
        (b'PRG0', b'DATA'),
    ))
    path = tmp_path / 'game.unf'
    path.write_bytes(raw)
    assert UNIF.file_match(path) == FormatMatch.FULL_MATCH


def test_unif_conversion_to_raw(tmp_path: Path) -> None:
    '''Converting UNIF to NESRaw MUST output raw PRG + CHR concatenated.'''
    prg0 = b'PRG0' * 4096
    prg1 = b'PRG1' * 4096
    chr0 = b'CHR0' * 2048
    chr1 = b'CHR1' * 2048
    raw = _make_unif((
        (b'MAPR', b'NES-NROM-256\0'),
        (b'PRG1', prg1),
        (b'PRG0', prg0),
        (b'CHR1', chr1),
        (b'CHR0', chr0),
    ))
    source_path = tmp_path / 'game.unf'
    source_path.write_bytes(raw)
    rom = UNIF(source_path)

    target_path = tmp_path / 'out.nes'
    NESRaw.convert(rom, target_path)

    expected = prg0 + prg1 + chr0 + chr1
    assert target_path.read_bytes() == expected


def test_unif_conversion_to_ines_success(tmp_path: Path) -> None:
    '''Converting UNIF to iNES MUST write valid iNES header and payload.'''
    prg0 = b'P0' * 8192  # 16 KiB
    chr0 = b'C0' * 4096  # 8 KiB
    raw = _make_unif((
        (b'MAPR', b'NES-NROM-128\0'),
        (b'PRG0', prg0),
        (b'CHR0', chr0),
        (b'MIRR', b'\x01'),  # Vertical
        (b'BATR', b''),
    ))
    source_path = tmp_path / 'game.unf'
    source_path.write_bytes(raw)
    rom = UNIF(source_path)

    target_path = tmp_path / 'out.nes'
    iNES.convert(rom, target_path)

    converted = iNES(target_path)
    header = converted.headers['iNES/NES 2.0 ROM header']
    assert header['PRG ROM Size'].value == 16 * 1024
    assert header['CHR ROM Size'].value == 8 * 1024
    assert header['Mapper ID'].value == 0
    assert header['Nametable Layout'].value == 'Mirrored Vertically'
    assert header['Persistent Memory'].value is True
    assert target_path.read_bytes()[16:] == prg0 + chr0


def test_unif_conversion_to_ines_mirroring_four_screen(tmp_path: Path) -> None:
    '''Converting UNIF with 4-screen mirroring to iNES sets 4-screen flag.'''
    prg0 = b'P0' * 8192
    raw = _make_unif((
        (b'MAPR', b'UNROM\0'),  # mapper 2
        (b'PRG0', prg0),
        (b'MIRR', b'\x04'),  # 4-screen
    ))
    source_path = tmp_path / 'game.unf'
    source_path.write_bytes(raw)
    rom = UNIF(source_path)

    target_path = tmp_path / 'out.nes'
    iNES.convert(rom, target_path)

    converted = iNES(target_path)
    header = converted.headers['iNES/NES 2.0 ROM header']
    assert header['Mapper ID'].value == 2
    assert header['Alternative Nametable Layout'].value is True


def test_unif_conversion_to_ines_errors(tmp_path: Path) -> None:
    '''Converting UNIF to iNES MUST fail on invalid mapper or size.'''
    # 1. Unrecognized board
    bad_board = _make_unif(((b'MAPR', b'UNKNOWN_BOARD\0'), (b'PRG0', b'P' * 16384)))
    p1 = tmp_path / 'bad_board.unf'
    p1.write_bytes(bad_board)
    with pytest.raises(ValueError, match='Unsupported UNIF board'):
        iNES.convert(UNIF(p1), tmp_path / 'out1.nes')

    # 2. Mapper > 255 (e.g. KS7057 -> 302)
    high_mapper = _make_unif(((b'MAPR', b'UNL-KS7057\0'), (b'PRG0', b'P' * 16384)))
    p2 = tmp_path / 'high_mapper.unf'
    p2.write_bytes(high_mapper)
    with pytest.raises(ValueError, match='exceeds iNES 8-bit limit'):
        iNES.convert(UNIF(p2), tmp_path / 'out2.nes')

    # 3. PRG size not multiple of 16K
    bad_prg = _make_unif(((b'MAPR', b'NROM\0'), (b'PRG0', b'P' * 1000)))
    p3 = tmp_path / 'bad_prg.unf'
    p3.write_bytes(bad_prg)
    with pytest.raises(ValueError, match='PRG size .* is not a multiple of 16384'):
        iNES.convert(UNIF(p3), tmp_path / 'out3.nes')

    # 4. CHR size not multiple of 8K
    bad_chr = _make_unif(((b'MAPR', b'NROM\0'), (b'PRG0', b'P' * 16384), (b'CHR0', b'C' * 500)))
    p4 = tmp_path / 'bad_chr.unf'
    p4.write_bytes(bad_chr)
    with pytest.raises(ValueError, match='CHR size .* is not a multiple of 8192'):
        iNES.convert(UNIF(p4), tmp_path / 'out4.nes')

    # 5. Missing PRG ROM chunks
    no_prg = _make_unif(((b'MAPR', b'NROM\0'), (b'NAME', b'NoPRG\0')))
    p5 = tmp_path / 'no_prg.unf'
    p5.write_bytes(no_prg)
    with pytest.raises(BadHeader):
        UNIF(p5)

    # 6. Exceeds 8-bit iNES units
    huge_rom = UNIF(p1)
    huge_rom._parts['data'] = ROMFile(file=BytesIO(b'UNIF' + b'\0' * 28), name='ROM data')
    with pytest.raises(ValueError, match='Invalid UNIF ROM data'):
        nes._extract_unif_payload(huge_rom)


def test_unif_conversion_to_nes2(tmp_path: Path) -> None:
    '''Converting UNIF to NES2 MUST write valid NES 2.0 header and metadata.'''
    prg0 = b'P0' * 8192  # 16 KiB
    raw = _make_unif((
        (b'MAPR', b'UNL-KS7057\0'),  # Mapper 302
        (b'PRG0', prg0),
        (b'MIRR', b'\x01'),  # Vertical
        (b'TVCI', b'\x01'),  # PAL
        (b'CTRL', b'\x20'),  # Four Score
        (b'BATR', b''),      # Battery
    ))
    source_path = tmp_path / 'game.unf'
    source_path.write_bytes(raw)
    rom = UNIF(source_path)

    target_path = tmp_path / 'out.nes'
    NES2.convert(rom, target_path)

    converted = NES2(target_path)
    header = converted.headers['iNES/NES 2.0 ROM header']
    assert header['NES 2.0'].value is True
    assert header['Mapper ID'].value == 302
    assert header['Nametable Layout'].value == 'Mirrored Vertically'
    assert header['CPU/PPU Timing'].value == NESPPUTiming.RP2C07
    assert header['PRG NVRAM/EEPROM Size'].value == 8192
    assert header['CHR RAM Size'].value == 8192
    assert header['Default Expansion Device'].value == 'NES Four Score/Satellite with two additional standard controllers'


def test_unif_conversion_to_nes2_four_screen(tmp_path: Path) -> None:
    '''Converting UNIF with 4-screen mirroring to NES2 sets 4-screen flag.'''
    prg0 = b'P0' * 8192
    raw = _make_unif((
        (b'MAPR', b'NROM\0'),
        (b'PRG0', prg0),
        (b'MIRR', b'\x04'),
    ))
    source_path = tmp_path / 'game.unf'
    source_path.write_bytes(raw)
    rom = UNIF(source_path)

    target_path = tmp_path / 'out.nes'
    NES2.convert(rom, target_path)

    converted = NES2(target_path)
    header = converted.headers['iNES/NES 2.0 ROM header']
    assert header['Alternative Nametable Layout'].value is True


@pytest.mark.parametrize('ctrl_byte, expected_exp', (
    (0x02, 'Zapper (0x4017)'),
    (0x04, 'R.O.B. Gyro Set'),
    (0x08, 'Arkanoid Vaus Controller (NES)'),
    (0x10, 'Power Pad Side A'),
    (0x01, 'Standard NES/Famicom controllers'),
))
def test_unif_conversion_to_nes2_controller_variants(ctrl_byte: int, expected_exp: str, tmp_path: Path) -> None:
    '''Converting UNIF with different controllers to NES 2.0 maps to correct expansion device.'''
    prg0 = b'P0' * 8192
    raw = _make_unif((
        (b'MAPR', b'NROM\0'),
        (b'PRG0', prg0),
        (b'CTRL', bytes((ctrl_byte,))),
    ))
    source_path = tmp_path / 'game.unf'
    source_path.write_bytes(raw)
    rom = UNIF(source_path)

    target_path = tmp_path / 'out.nes'
    NES2.convert(rom, target_path)

    converted = NES2(target_path)
    header = converted.headers['iNES/NES 2.0 ROM header']
    assert header['Default Expansion Device'].value == expected_exp


def test_unif_conversion_to_nes2_errors(tmp_path: Path) -> None:
    '''NES 2.0 conversion MUST validate PRG/CHR sizing.'''
    bad_prg = _make_unif(((b'MAPR', b'NROM\0'), (b'PRG0', b'P' * 100)))
    p1 = tmp_path / 'bad_prg.unf'
    p1.write_bytes(bad_prg)
    with pytest.raises(ValueError, match='PRG size .* is not a multiple of 16384'):
        NES2.convert(UNIF(p1), tmp_path / 'out1.nes')

    bad_chr = _make_unif(((b'MAPR', b'NROM\0'), (b'PRG0', b'P' * 16384), (b'CHR0', b'C' * 50)))
    p2 = tmp_path / 'bad_chr.unf'
    p2.write_bytes(bad_chr)
    with pytest.raises(ValueError, match='CHR size .* is not a multiple of 8192'):
        NES2.convert(UNIF(p2), tmp_path / 'out2.nes')

    # Exceeds 8-bit units in iNES conversion
    prg_huge = b'P' * (_PRG_UNIT * 256)
    p_huge = tmp_path / 'huge_prg.unf'
    p_huge.write_bytes(_make_unif(((b'MAPR', b'NROM\0'), (b'PRG0', prg_huge))))
    with pytest.raises(ValueError, match='ROM size exceeds iNES 8-bit unit limits'):
        iNES.convert(UNIF(p_huge), tmp_path / 'out_huge.nes')


def _make_tnes(
    mapper: int = 0,
    prg_8k_units: int = 2,
    chr_8k_units: int = 1,
    wram: int = 0,
    mirroring: int = 1,
    battery: int = 0,
    fds_side: int = 0,
    fds_tot: int = 0,
    reserved: bytes = b'\0\0\0\0',
    prg_data: bytes | None = None,
    chr_data: bytes | None = None,
) -> bytes:
    '''Create raw bytes for a synthetic TNES cartridge dump.'''
    hdr = bytearray(16)
    hdr[0:4] = b'TNES'
    hdr[4] = mapper
    hdr[5] = prg_8k_units
    hdr[6] = chr_8k_units
    hdr[7] = wram
    hdr[8] = mirroring
    hdr[9] = battery
    hdr[10] = fds_side
    hdr[11] = fds_tot
    hdr[12:16] = reserved

    p_data = prg_data if prg_data is not None else b'P' * (prg_8k_units * 8192)
    c_data = chr_data if chr_data is not None else b'C' * (chr_8k_units * 8192)
    return bytes(hdr) + p_data + c_data


@pytest.mark.parametrize('mapper_code, expected_name', (
    (0, 'NROM'),
    (1, 'SxROM (MMC1)'),
    (2, 'PNROM (MMC2)'),
    (3, 'TxROM (MMC3)'),
    (4, 'FxROM (MMC4)'),
    (5, 'ExROM (MMC5)'),
    (6, 'UxROM'),
    (7, 'CNROM'),
    (9, 'AxROM'),
    (31, 'Jaleco JF-13'),
    (99, 'Unknown (99)'),
))
def test_tnes_header_mapper_parsing(mapper_code: int, expected_name: str) -> None:
    '''TNES mapper codes MUST map to the appropriate hardware board names.'''
    raw = _make_tnes(mapper=mapper_code)
    header = TNESHeader(BytesIO(raw))
    assert header['Mapper'].value == expected_name
    if mapper_code == 99:
        assert header['Mapper'].valid is False
    else:
        assert header['Mapper'].valid is True


@pytest.mark.parametrize('mirror_val, expected_enum, valid', (
    (0, TNESMirroring.MAPPER_CONTROLLED, True),
    (1, TNESMirroring.HORIZONTAL, True),
    (2, TNESMirroring.VERTICAL, True),
    (3, TNESMirroring.UNKNOWN, False),
    (99, TNESMirroring.UNKNOWN, False),
))
def test_tnes_header_mirroring_parsing(mirror_val: int, expected_enum: TNESMirroring, valid: bool) -> None:
    '''TNES mirroring codes MUST map to TNESMirroring enum values.'''
    raw = _make_tnes(mirroring=mirror_val)
    header = TNESHeader(BytesIO(raw))
    assert header['Mirroring'].value == expected_enum
    assert header['Mirroring'].valid is valid


def test_tnes_header_and_metadata(tmp_path: Path) -> None:
    '''TNES header fields and metadata properties MUST be correctly parsed.'''
    raw = _make_tnes(
        mapper=1,
        prg_8k_units=4,  # 32 KiB
        chr_8k_units=2,  # 16 KiB
        wram=1,          # 8 KiB
        mirroring=2,     # Vertical
        battery=1,
    )
    path = tmp_path / 'game.nes'
    path.write_bytes(raw)

    rom = TNES(path)
    check_ids(rom, raw)
    header = rom.headers['TNES emulator header']

    assert header['TNES magic number'].value == b'TNES'
    assert header['Mapper ID'].value == 1
    assert header['Mapper'].value == 'SxROM (MMC1)'
    assert header['PRG ROM Size'].value == 32768
    assert header['CHR ROM Size'].value == 16384
    assert header['WRAM Size'].value == 8192
    assert header['Mirroring'].value == TNESMirroring.VERTICAL
    assert header['Battery'].value is True
    assert header['Expected ROM Size'].value == 16 + 32768 + 16384
    assert header['Expected ROM Size'].valid is True


def test_tnes_file_match_and_compound(tmp_path: Path) -> None:
    '''TNES matching MUST validate extension, header, size, and structure.'''
    raw = _make_tnes(prg_8k_units=2, chr_8k_units=1)

    # Valid .nes file
    p_nes = tmp_path / 'test.nes'
    p_nes.write_bytes(raw)
    assert TNES.file_match(p_nes) == FormatMatch.FULL_MATCH
    assert isinstance(NES(p_nes), TNES)

    # Valid .tnes file
    p_tnes = tmp_path / 'test.tnes'
    p_tnes.write_bytes(raw)
    assert TNES.file_match(p_tnes) == FormatMatch.FULL_MATCH
    assert isinstance(NES(p_tnes), TNES)

    # Non-matching extension (.bin) with valid structure -> STRUCTURE_MATCH
    p_bin = tmp_path / 'test.bin'
    p_bin.write_bytes(raw)
    assert TNES.file_match(p_bin) == FormatMatch.STRUCTURE_MATCH

    # Bad magic
    p_bad_magic = tmp_path / 'bad_magic.nes'
    p_bad_magic.write_bytes(b'XNES' + raw[4:])
    assert TNES.file_match(p_bad_magic) == FormatMatch.BAD_STRUCTURE

    # Size mismatch
    p_short = tmp_path / 'short.nes'
    p_short.write_bytes(raw[:-100])
    assert TNES.file_match(p_short) == FormatMatch.SIZE_MISMATCH

    # Bad mapper
    p_bad_mapper = tmp_path / 'bad_mapper.nes'
    p_bad_mapper.write_bytes(_make_tnes(mapper=99))
    assert TNES.file_match(p_bad_mapper) == FormatMatch.BAD_STRUCTURE

    # Bad mirroring
    p_bad_mirror = tmp_path / 'bad_mirror.nes'
    p_bad_mirror.write_bytes(_make_tnes(mirroring=99))
    assert TNES.file_match(p_bad_mirror) == FormatMatch.BAD_STRUCTURE

    # Zero PRG ROM size
    p_zero_prg = tmp_path / 'zero_prg.nes'
    p_zero_prg.write_bytes(_make_tnes(prg_8k_units=0))
    assert TNES.file_match(p_zero_prg) == FormatMatch.BAD_STRUCTURE


def test_tnes_convert_to_raw(tmp_path: Path) -> None:
    '''Converting TNES to NESRaw MUST strip the 16-byte header.'''
    prg = b'P' * 16384
    chr_rom = b'C' * 8192
    raw = _make_tnes(prg_8k_units=2, chr_8k_units=1, prg_data=prg, chr_data=chr_rom)
    src = tmp_path / 'cart.nes'
    src.write_bytes(raw)
    rom = TNES(src)

    out = tmp_path / 'cart.raw'
    NESRaw.convert(rom, out)
    assert out.read_bytes() == prg + chr_rom


def test_tnes_convert_to_ines(tmp_path: Path) -> None:
    '''Converting TNES to iNES MUST write valid iNES header and payload.'''
    prg = b'P' * 32768
    chr_rom = b'C' * 8192
    raw = _make_tnes(
        mapper=1,  # SxROM -> mapper 1
        prg_8k_units=4,
        chr_8k_units=1,
        mirroring=2,  # Vertical
        battery=1,
        prg_data=prg,
        chr_data=chr_rom,
    )
    src = tmp_path / 'cart.nes'
    src.write_bytes(raw)
    rom = TNES(src)

    out = tmp_path / 'out_ines.nes'
    iNES.convert(rom, out)

    converted = iNES(out)
    hdr = converted.headers['iNES/NES 2.0 ROM header']
    assert hdr['NES 2.0'].value is False
    assert hdr['Mapper ID'].value == 1
    assert hdr['PRG ROM Size'].value == 32768
    assert hdr['CHR ROM Size'].value == 8192
    assert hdr['Nametable Layout'].value == 'Mirrored Vertically'
    assert hdr['Persistent Memory'].value is True
    assert converted['data'].read() == prg + chr_rom

    # Also test horizontal mirroring and no battery
    raw_horiz = _make_tnes(mapper=0, prg_8k_units=2, chr_8k_units=1, mirroring=1, battery=0)
    src_h = tmp_path / 'cart_h.nes'
    src_h.write_bytes(raw_horiz)
    out_h = tmp_path / 'out_h.nes'
    iNES.convert(TNES(src_h), out_h)
    hdr_h = iNES(out_h).headers['iNES/NES 2.0 ROM header']
    assert hdr_h['Nametable Layout'].value == 'Mirrored Horizontally'
    assert hdr_h['Persistent Memory'].value is False


def test_tnes_convert_to_nes2(tmp_path: Path) -> None:
    '''Converting TNES to NES2 MUST write valid NES 2.0 header and payload.'''
    prg = b'P' * 16384
    chr_rom = b''  # CHR RAM
    raw = _make_tnes(
        mapper=9,  # AxROM -> mapper 7
        prg_8k_units=2,
        chr_8k_units=0,
        wram=1,
        mirroring=1,  # Horizontal
        battery=0,
        prg_data=prg,
        chr_data=chr_rom,
    )
    src = tmp_path / 'cart.nes'
    src.write_bytes(raw)
    rom = TNES(src)

    out = tmp_path / 'out_nes2.nes'
    NES2.convert(rom, out)

    converted = NES2(out)
    hdr = converted.headers['iNES/NES 2.0 ROM header']
    assert hdr['NES 2.0'].value is True
    assert hdr['Mapper ID'].value == 7
    assert hdr['PRG ROM Size'].value == 16384
    assert hdr['CHR ROM Size'].value == 0
    assert hdr['CHR RAM Size'].value == 8192
    assert hdr['PRG RAM Size'].value == 8192
    assert hdr['PRG NVRAM/EEPROM Size'].value == 0
    assert hdr['Nametable Layout'].value == 'Mirrored Horizontally'
    assert hdr['Persistent Memory'].value is False
    assert converted['data'].read() == prg


def test_tnes_convert_to_nes2_with_battery_wram(tmp_path: Path) -> None:
    '''Converting TNES with battery and WRAM to NES2 sets PRG NVRAM size.'''
    raw = _make_tnes(
        mapper=1,
        prg_8k_units=2,
        chr_8k_units=1,
        wram=1,
        mirroring=2,  # Vertical
        battery=1,
    )
    src = tmp_path / 'cart.nes'
    src.write_bytes(raw)
    rom = TNES(src)

    out = tmp_path / 'out_nes2.nes'
    NES2.convert(rom, out)

    converted = NES2(out)
    hdr = converted.headers['iNES/NES 2.0 ROM header']
    assert hdr['PRG NVRAM/EEPROM Size'].value == 8192
    assert hdr['PRG RAM Size'].value == 0
    assert hdr['Nametable Layout'].value == 'Mirrored Vertically'
    assert hdr['Persistent Memory'].value is True


def test_tnes_conversion_errors(tmp_path: Path) -> None:
    '''TNES conversions MUST raise ValueError on unmappable or invalid sizes.'''
    # Unsupported / unmappable mapper
    unsupported_mapper = _make_tnes(mapper=99)
    p_unsupported = tmp_path / 'unsupported.nes'
    p_unsupported.write_bytes(unsupported_mapper)
    rom_unsupported = TNES(p_unsupported)

    with pytest.raises(ValueError, match='TNES mapper 99 cannot be mapped to iNES'):
        iNES.convert(rom_unsupported, tmp_path / 'out1.nes')

    with pytest.raises(ValueError, match='TNES mapper 99 cannot be mapped to NES 2.0'):
        NES2.convert(rom_unsupported, tmp_path / 'out2.nes')

    # Non-multiple of 16 KiB PRG
    odd_prg = _make_tnes(prg_8k_units=3)  # 24 KiB
    p_odd = tmp_path / 'odd.nes'
    p_odd.write_bytes(odd_prg)
    rom_odd = TNES(p_odd)

    with pytest.raises(ValueError, match='PRG size 24576 is not a multiple of 16384'):
        iNES.convert(rom_odd, tmp_path / 'out3.nes')

    with pytest.raises(ValueError, match='PRG size 24576 is not a multiple of 16384'):
        NES2.convert(rom_odd, tmp_path / 'out4.nes')

    # PRG size exceeding 255 * 16 KiB for iNES (unit count exceeds 255)
    # TNES 1-byte field cannot exceed 255 * 8 KiB, but we can test ValueError by mocking or mutating header
    rom_oversized = TNES(p_odd)
    object.__setattr__(rom_oversized.headers['TNES emulator header']['PRG ROM Size'], 'value', 256 * _PRG_UNIT)
    with pytest.raises(ValueError, match='ROM size exceeds iNES 8-bit unit limits'):
        iNES.convert(rom_oversized, tmp_path / 'out5.nes')
