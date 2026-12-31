# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.nintendo.ds

   Header layouts and values are taken from GBATEK, DS Cartridge Header and DSi Cartridge Header:
   https://problemkaputt.de/gbatek-ds-cartridge-header.htm
   https://problemkaputt.de/gbatek-dsi-cartridge-header.htm

   The RetroAchievements hash follows rc_hash_nintendo_ds() in rcheevos:
   https://github.com/RetroAchievements/rcheevos/blob/develop/src/hash/rc_hash_rom.c'''

from typing import TYPE_CHECKING
lazy import hashlib

lazy from io import BytesIO

import pytest

from frit.core.formats.nintendo.ds import (
    NDSHeader,
    NintendoDS,
    NintendoDSi,
    NintendoDSiDigital,
    NintendoDSiDigitalSuperCard,
    NintendoDSiSuperCard,
    NintendoDSSuperCard,
)
from tests.upstream_ids import check_ids
lazy from frit.core.formats.nintendo import ds
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROMFile, ROMFSFile, ROMFSImage
lazy from frit.core.rom.fs.nitro import NitroARCFile, NitroROMImage
lazy from frit.core.rom.trim import Padding
lazy from frit.core.types.format import FormatMatch
lazy from tests.helpers import (
    NINTENDO_LOGO,
    SYNTHETIC_NDS_ARM7,
    SYNTHETIC_NDS_ARM9,
    SYNTHETIC_NDS_ICON,
    SYNTHETIC_NDS_SIZE,
    canonical_files,
    gbatek_crc16,
    synthetic_nds_rom,
    synthetic_supercard_header,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    from frit.core.rom.flat import FlatROM
    from tests.core.formats.conftest import HeaderFactory

_CLASSES: Final = (
    NintendoDS, NintendoDSi, NintendoDSiDigital, NintendoDSSuperCard, NintendoDSiSuperCard, NintendoDSiDigitalSuperCard,
)

# Expected class for each test ROM; every other class MUST reject it.
_ROMS: Final = (
    ('GodMode9i.nds', NintendoDS),
    ('synthetic-ds.nds', NintendoDS),
    ('synthetic-dsi.nds', NintendoDSi),
    ('synthetic-dsiware.nds', NintendoDSiDigital),
    ('synthetic-dsiware-nds-mode.nds', NintendoDSiDigital),
    ('synthetic-ds-supercard.nds', NintendoDSSuperCard),
    ('synthetic-dsi-supercard.nds', NintendoDSiSuperCard),
    ('synthetic-dsiware-supercard.nds', NintendoDSiDigitalSuperCard),
)


def _write(tmp_path: Path, data: bytes | bytearray, name: str = 'test.nds') -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def _rehash(data: bytearray) -> bytearray:
    '''Recompute the header checksum after modifying header data.'''
    data[0x15e:0x160] = gbatek_crc16(bytes(data[:0x15e])).to_bytes(2, 'little')
    return data


def _expected_ra_hash(data: bytes) -> str:
    '''Compute the RetroAchievements hash as described by rcheevos for an unpadded synthetic ROM.'''
    arm9, arm7 = SYNTHETIC_NDS_ARM9, SYNTHETIC_NDS_ARM7
    parts = (
        data[:0x160],
        data[arm9[0]:arm9[0] + arm9[1]],
        data[arm7[0]:arm7[0] + arm7[1]],
        data[SYNTHETIC_NDS_ICON:SYNTHETIC_NDS_ICON + 0xa00],
    )
    return hashlib.md5(b''.join(parts), usedforsecurity=False).hexdigest()


@pytest.mark.romtest
@pytest.mark.parametrize('name, expected', _ROMS)
@pytest.mark.parametrize('cls', _CLASSES)
def test_file_match(name: str, expected: type[FlatROM], cls: type[FlatROM], get_test_data: Callable[[str], Path]) -> None:
    '''Each ROM MUST fully match exactly the class for its unit code and file type.'''
    result = cls.file_match(get_test_data(name))

    if cls is expected:
        assert result == FormatMatch.FULL_MATCH
    else:
        assert result == FormatMatch.BAD_STRUCTURE


@pytest.mark.romtest
@pytest.mark.parametrize('name, cls', _ROMS)
def test_instantiate(name: str, cls: type[FlatROM], get_test_data: Callable[[str], Path]) -> None:
    '''Creating ROM instances MUST work, the headers MUST validate, and RetroArch MUST identify them by the CRC32 of the file.'''
    path = get_test_data(name)
    rom = cls(path)
    ending = '.nds' if 'dsi' not in name else '.dsi'
    assert canonical_files(rom) == ({ending: path.read_bytes()[0x200:]} if 'supercard' in name else None)
    assert rom.headers_ok is True
    check_ids(rom, path.read_bytes())


def test_godmode9i_header(get_test_data: Callable[[str], Path]) -> None:
    '''GodMode9i is a DSi-enhanced homebrew cartridge with a DSi extended header.'''
    rom = NintendoDS(get_test_data('GodMode9i.nds'))
    header = rom.headers[NDSHeader.META.name]
    assert header['Game Title'].value == 'HOMEBREW'
    assert header['Unit Code'].value == 'Nintendo DS with DSi enhancements'
    assert header['NDS Region'].value is None
    assert header['DSi Flags'].value == 0x01
    assert header['DSi Permit Jump'].value == 0x00
    assert rom.headers[ds.DSiEnhancedHeader.META.name]['Title ID File Type'].value == 'Cartridge'


def test_synthetic_headers(get_test_data: Callable[[str], Path]) -> None:
    '''Header fields MUST be parsed from their documented locations.'''
    rom = NintendoDS(get_test_data('synthetic-ds.nds'))
    assert ds.DSiEnhancedHeader.META.name not in rom.headers
    header = rom.headers[NDSHeader.META.name]
    assert header['Game Title'].value == 'FRIT TEST'
    assert header['Game Code'].value == 'AFRE'
    assert header['Category'].value == 'NDS game'
    assert header['Destination / Language'].value == 'English/USA'
    assert header['Maker Code'].value == '00'
    assert header['Unit Code'].value == 'Nintendo DS'
    assert header['Device Capacity'].value == 128 * 1024
    assert header['NDS Region'].value == 'Normal'
    assert header['DSi Flags'].value is None
    assert header['DSi Permit Jump'].value is None
    assert header['ARM9 ROM Offset'].value == SYNTHETIC_NDS_ARM9[0]
    assert header['ARM9 Size'].value == SYNTHETIC_NDS_ARM9[1]
    assert header['ARM7 ROM Offset'].value == SYNTHETIC_NDS_ARM7[0]
    assert header['ARM7 Size'].value == SYNTHETIC_NDS_ARM7[1]
    assert header['Icon/Title Offset'].value == SYNTHETIC_NDS_ICON
    assert header['ROM Header Size'].value == 0x4000

    dsi = NintendoDSi(get_test_data('synthetic-dsi.nds')).headers[ds.DSiHeader.META.name]
    assert dsi['Region Flags'].value == ['Region Free']
    assert dsi['Flags'].value == 0x01
    assert dsi['Title ID Emagcode'].valid is True
    assert dsi['Title ID File Type'].value == 'Cartridge'
    assert dsi['Total Used ROM Size'].value == SYNTHETIC_NDS_ICON + 0xa00

    dsiware = NintendoDSiDigital(get_test_data('synthetic-dsiware.nds')).headers[ds.DSiHeader.META.name]
    assert dsiware['Title ID File Type'].value == 'DSiWare'


@pytest.mark.parametrize('name, cls', (
    ('synthetic-ds.nds', NintendoDS), ('synthetic-dsi.nds', NintendoDSi), ('synthetic-dsiware.nds', NintendoDSiDigital),
))
def test_ra_hash(name: str, cls: type[FlatROM], get_test_data: Callable[[str], Path]) -> None:
    '''The RetroAchievements hash MUST cover the header, ARM9 and ARM7 binaries, and icon/title data.'''
    path = get_test_data(name)
    rom = cls(path)
    assert rom.hashes['retroachievements_hash'] == _expected_ra_hash(path.read_bytes())


def test_ra_hash_padding() -> None:
    '''Icon/title data past the end of the ROM MUST be hashed as zeros.'''
    data = synthetic_nds_rom(0x00, b'AFRE')[:SYNTHETIC_NDS_ICON + 0x100]
    expected = _expected_ra_hash(data + bytes(0x900))
    assert ds.ra_nds_hash(BytesIO(data)) == expected


def test_ra_hash_large_binary() -> None:
    '''Binaries larger than a single read MUST be hashed in full.'''
    data = bytearray(synthetic_nds_rom(0x00, b'AFRE')) + bytes(0x2_0000)
    data[0x2c:0x30] = (0x1_8000).to_bytes(4, 'little')
    arm9 = data[0x4000:0x1_c000]
    arm7 = data[0x8000:0x8800]
    icon = data[SYNTHETIC_NDS_ICON:SYNTHETIC_NDS_ICON + 0xa00]
    expected = hashlib.md5(bytes(data[:0x160]) + arm9 + arm7 + icon, usedforsecurity=False).hexdigest()
    assert ds.ra_nds_hash(BytesIO(bytes(data))) == expected


@pytest.mark.parametrize('format_id, cls', (
    ('nintendo-ds-decrypted', NintendoDS),
    ('nintendo-ds', NintendoDS),
    ('nds', NintendoDS),
    ('nds-decrypted', NintendoDS),
    ('nintendo-dsi-decrypted', NintendoDSi),
    ('nintendo-dsi', NintendoDSi),
    ('ndsi', NintendoDSi),
    ('ndsi-decrypted', NintendoDSi),
    ('nintendo-dsi-digital-decrypted', NintendoDSiDigital),
    ('nintendo-dsi-digital', NintendoDSiDigital),
    ('dsi-digital', NintendoDSiDigital),
    ('dsi-digital-decrypted', NintendoDSiDigital),
    ('nintendo-dsiware-decrypted', NintendoDSiDigital),
    ('nintendo-dsiware', NintendoDSiDigital),
    ('dsiware', NintendoDSiDigital),
    ('dsiware-decrypted', NintendoDSiDigital),
    ('nintendo-ds-decrypted-supercard', NintendoDSSuperCard),
    ('nintendo-ds-supercard', NintendoDSSuperCard),
    ('nds-supercard', NintendoDSSuperCard),
    ('nds-decrypted-supercard', NintendoDSSuperCard),
    ('nintendo-dsi-decrypted-supercard', NintendoDSiSuperCard),
    ('nintendo-dsi-supercard', NintendoDSiSuperCard),
    ('ndsi-supercard', NintendoDSiSuperCard),
    ('ndsi-decrypted-supercard', NintendoDSiSuperCard),
    ('nintendo-dsi-digital-decrypted-supercard', NintendoDSiDigitalSuperCard),
    ('nintendo-dsi-digital-supercard', NintendoDSiDigitalSuperCard),
    ('dsi-digital-supercard', NintendoDSiDigitalSuperCard),
    ('dsi-digital-decrypted-supercard', NintendoDSiDigitalSuperCard),
    ('nintendo-dsiware-decrypted-supercard', NintendoDSiDigitalSuperCard),
    ('nintendo-dsiware-supercard', NintendoDSiDigitalSuperCard),
    ('dsiware-supercard', NintendoDSiDigitalSuperCard),
    ('dsiware-decrypted-supercard', NintendoDSiDigitalSuperCard),
))
def test_format_ids(format_id: str, cls: type[FlatROM]) -> None:
    '''Format IDs and aliases MUST resolve to the expected classes.'''
    assert FORMAT_REGISTRY[format_id] is cls


def test_crc16() -> None:
    '''The CRC-16 MUST yield the fixed Nintendo logo checksum documented by GBATEK.'''
    assert ds.nds_crc16(NINTENDO_LOGO) == 0xcf56
    assert ds.nds_crc16(b'123456789') == gbatek_crc16(b'123456789')


def test_bad_header_checksum(tmp_path: Path) -> None:
    '''A wrong header checksum MUST reject the header.'''
    data = bytearray(synthetic_nds_rom(0x00, b'AFRE'))
    data[0x15e] ^= 0x01
    assert NintendoDS.file_match(_write(tmp_path, data)) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('offset, value', (
    (0x012, 0x01),  # Unit code
    (0x013, 0x08),  # Encryption seed select
    (0x015, 0x01),  # Reserved
    (0x15c, 0x00),  # Nintendo logo checksum
))
def test_bad_header_fields(offset: int, value: int, tmp_path: Path) -> None:
    '''Invalid values in strictly checked header fields MUST reject the header.'''
    data = bytearray(synthetic_nds_rom(0x00, b'AFRE'))
    data[offset] = value
    assert NintendoDS.file_match(_write(tmp_path, _rehash(data))) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('field', (0x2c, 0x3c))
def test_oversized_binary(field: int, tmp_path: Path) -> None:
    '''ARM9 and ARM7 binaries larger than 0x3bfe00 bytes MUST reject the header.'''
    data = bytearray(synthetic_nds_rom(0x00, b'AFRE'))
    data[field:field + 4] = (0x3b_fe01).to_bytes(4, 'little')
    assert NintendoDS.file_match(_write(tmp_path, _rehash(data))) == FormatMatch.BAD_STRUCTURE


def test_bad_logo(tmp_path: Path) -> None:
    '''A wrong logo with the correct logo checksum MUST only fail non-mandatory validation.'''
    data = bytearray(synthetic_nds_rom(0x00, b'AFRE'))
    data[0xc0] ^= 0x01
    path = _write(tmp_path, _rehash(data))
    assert NintendoDS.file_match(path) == FormatMatch.PARTIAL_STRUCTURE_MATCH
    assert NintendoDS(path).headers[NDSHeader.META.name]['Nintendo Logo'].valid is False


@pytest.mark.parametrize('field', (0x20, 0x30))
def test_binary_past_end(field: int, tmp_path: Path) -> None:
    '''A binary extending past the end of the ROM MUST fail non-mandatory validation.'''
    data = bytearray(synthetic_nds_rom(0x00, b'AFRE'))
    data[field:field + 4] = (SYNTHETIC_NDS_SIZE - 0x10).to_bytes(4, 'little')
    assert NintendoDS.file_match(_write(tmp_path, _rehash(data))) == FormatMatch.PARTIAL_STRUCTURE_MATCH


def test_size_mismatch(tmp_path: Path) -> None:
    '''ROMs larger than the device capacity, or smaller than the used ROM size, MUST be size mismatches.'''
    data = synthetic_nds_rom(0x00, b'AFRE')
    assert NintendoDS.file_match(_write(tmp_path, data + bytes(1))) == FormatMatch.SIZE_MISMATCH
    assert NintendoDS.file_match(_write(tmp_path, data[:SYNTHETIC_NDS_ICON])) == FormatMatch.SIZE_MISMATCH


def test_dsi_size_mismatch(tmp_path: Path) -> None:
    '''DSi ROMs smaller than the used ROM size including the DSi area MUST be size mismatches.'''
    data = bytearray(synthetic_nds_rom(0x03, b'DFRJ', 0x00))
    data[0x210:0x214] = (SYNTHETIC_NDS_SIZE + 1).to_bytes(4, 'little')
    assert NintendoDSi.file_match(_write(tmp_path, data)) == FormatMatch.SIZE_MISMATCH


def test_bad_emagcode(tmp_path: Path) -> None:
    '''A title ID that does not match the game code MUST fail non-mandatory validation.'''
    data = bytearray(synthetic_nds_rom(0x03, b'DFRJ', 0x00))
    data[0x230] ^= 0x01
    path = _write(tmp_path, data)
    assert NintendoDSi.file_match(path) == FormatMatch.PARTIAL_STRUCTURE_MATCH
    assert NintendoDSi(path).headers[ds.DSiHeader.META.name]['Title ID Emagcode'].valid is False


@pytest.mark.parametrize('platform', (b'\x00\x04\x00', b'\x01\x03\x00', b'\x00\x03\x01'))
def test_bad_title_id_platform(platform: bytes, tmp_path: Path) -> None:
    '''DSi ROMs MUST have a title ID platform of 0x03 surrounded by zeros.'''
    data = bytearray(synthetic_nds_rom(0x03, b'DFRJ', 0x00))
    data[0x235:0x238] = platform
    assert NintendoDSi.file_match(_write(tmp_path, data)) == FormatMatch.BAD_STRUCTURE


def test_dsi_too_small(tmp_path: Path) -> None:
    '''DSi ROMs MUST be large enough to hold the DSi extended header.'''
    data = synthetic_nds_rom(0x03, b'DFRJ', 0x00)[:0xfff]
    assert NintendoDSi.file_match(_write(tmp_path, data)) == FormatMatch.INVALID


@pytest.mark.parametrize('value, expected', (
    (0x00, 'Nintendo DS'),
    (0x02, 'Nintendo DS with DSi enhancements'),
    (0x03, 'Nintendo DSi'),
    (0x01, 'Unknown'),
))
def test_unit_codes(value: int, expected: str, header_factory: HeaderFactory) -> None:
    '''Unit codes MUST be parsed as documented.'''
    assert ds._parse_unit_code(header_factory(frozendict({'Unit Code': value}))) == expected


@pytest.mark.parametrize('code, category, destination', (
    (b'AXXA', 'NDS game', 'Asian'),
    (b'BXXC', 'NDS game', 'Chinese'),
    (b'CXXD', 'NDS game', 'German'),
    (b'DXXE', 'DSi-exclusive game', 'English/USA'),
    (b'HXXF', 'DSiWare system utility', 'French'),
    (b'IXXH', 'NDS or DSi-enhanced game with infrared port', 'Dutch'),
    (b'KXXI', 'DSiWare', 'Italian'),
    (b'NXXJ', 'NDS Nintendo Channel demo', 'Japanese'),
    (b'TXXK', 'NDS game', 'Korean'),
    (b'UXXL', 'NDS or DSi game with extra hardware', 'USA #2'),
    (b'VXXM', 'DSi-enhanced game', 'Swedish'),
    (b'YXXN', 'NDS game', 'Norwegian'),
    (b'ZXXO', 'Unknown', 'International'),
    (b'AXXP', 'NDS game', 'Europe'),
    (b'AXXQ', 'NDS game', 'Danish'),
    (b'AXXR', 'NDS game', 'Russian'),
    (b'AXXS', 'NDS game', 'Spanish'),
    (b'AXXT', 'NDS game', 'USA and Australia'),
    (b'AXXU', 'NDS game', 'Australian'),
    (b'AXXV', 'NDS game', 'Europe and Australia'),
    (b'AXXW', 'NDS game', 'Europe (Other)'),
    (b'AXXX', 'NDS game', 'Europe (Other)'),
    (b'AXXY', 'NDS game', 'Europe (Other)'),
    (b'AXXZ', 'NDS game', 'Europe (Other)'),
    (b'AXXB', 'NDS game', 'Unknown'),
    (b'####', 'Unknown', 'Unknown'),
))
def test_game_codes(code: bytes, category: str, destination: str, header_factory: HeaderFactory) -> None:
    '''The first and last characters of the game code MUST be parsed as documented.'''
    header = header_factory(frozendict({'Game Code': code}))
    assert ds._parse_category(header) == category
    assert ds._parse_destination(header) == destination


@pytest.mark.parametrize('unit, value, expected', (
    (0x00, 0x00, 'Normal'),
    (0x00, 0x40, 'Korea'),
    (0x00, 0x80, 'China'),
    (0x00, 0x01, 'Unknown'),
    (0x02, 0x00, None),
    (0x03, 0x00, None),
))
def test_nds_region(unit: int, value: int, expected: str | None, header_factory: HeaderFactory) -> None:
    '''The NDS region MUST only be parsed for ROMs without DSi support.'''
    header = header_factory(frozendict({'Unit Code': unit, 'Region / Permit Jump': value}))
    assert ds._parse_nds_region(header) == expected


@pytest.mark.parametrize('value, expected', (
    (0x00, 'Cartridge'),
    (0x04, 'DSiWare'),
    (0x05, 'System Fun Tools'),
    (0x0f, 'Non-executable data file'),
    (0x15, 'System Base Tools'),
    (0x17, 'System Menu'),
    (0x01, 'Unknown'),
))
def test_file_types(value: int, expected: str, header_factory: HeaderFactory) -> None:
    '''Title ID file types MUST be parsed as documented.'''
    assert ds._parse_file_type(header_factory(frozendict({'Title ID File Type': value}))) == expected


@pytest.mark.parametrize('flags, expected', (
    (0xffff_ffff, ['Region Free']),
    (0x0000_0000, []),
    (0x0000_0001, ['Japan']),
    (0x0000_003f, ['Japan', 'USA', 'Europe', 'Australia', 'China', 'Korea']),
    (0x0000_0042, ['USA']),
))
def test_dsi_regions(flags: int, expected: list[str], header_factory: HeaderFactory) -> None:
    '''DSi region flags MUST be parsed as documented, ignoring reserved bits.'''
    assert ds._parse_dsi_regions(header_factory(frozendict({'Region Flags': flags}))) == expected


@pytest.mark.parametrize('value, expected', ((0, 0x2_0000), (7, 16 * 1024 * 1024), (12, 512 * 1024 * 1024)))
def test_device_capacity(value: int, expected: int, header_factory: HeaderFactory) -> None:
    '''The device capacity MUST be 128 KiB shifted left by the field value.'''
    assert ds._parse_device_capacity(header_factory(frozendict({'Device Capacity': value}))) == expected


@pytest.mark.parametrize('cls, extensions', (
    (NintendoDS, {'.nds', '.srl'}),
    (NintendoDSi, {'.dsi', '.nds', '.ndsi', '.srl'}),
    (NintendoDSiDigital, {'.dsi', '.nds', '.srl'}),
    (NintendoDSSuperCard, {'.nds', '.srl'}),
    (NintendoDSiSuperCard, {'.dsi', '.nds', '.ndsi', '.srl'}),
    (NintendoDSiDigitalSuperCard, {'.dsi', '.nds', '.srl'}),
))
def test_file_extensions(cls: type[FlatROM], extensions: set[str]) -> None:
    '''Each format MUST be matched by its documented file extensions.'''
    assert cls.META.file_extensions == extensions


def test_dsi_extension(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''DSi titles with the .dsi extension MUST fully match.'''
    for name, cls in (('synthetic-dsi.nds', NintendoDSi), ('synthetic-dsiware.nds', NintendoDSiDigital)):
        # Each title gets its own file, as a rewrite of the same size would only change its modification time.
        path = _write(tmp_path, get_test_data(name).read_bytes(), f'{cls.__name__}.dsi')
        assert cls.file_match(path) == FormatMatch.FULL_MATCH


def test_godmode9i_supercard(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''A real ROM with a SuperCard header MUST only match the SuperCard variant of its format.'''
    path = _write(tmp_path, synthetic_supercard_header() + get_test_data('GodMode9i.nds').read_bytes())

    for cls in _CLASSES:
        assert cls.file_match(path) == (FormatMatch.FULL_MATCH if cls is NintendoDSSuperCard else FormatMatch.BAD_STRUCTURE)


@pytest.mark.parametrize('name, plain, supercard', (
    ('synthetic-ds.nds', NintendoDS, NintendoDSSuperCard),
    ('synthetic-dsi.nds', NintendoDSi, NintendoDSiSuperCard),
    ('synthetic-dsiware.nds', NintendoDSiDigital, NintendoDSiDigitalSuperCard),
))
def test_supercard_ra_hash_and_conversion(
    name: str, plain: type[FlatROM], supercard: type[FlatROM], get_test_data: Callable[[str], Path], tmp_path: Path,
) -> None:
    '''The SuperCard header MUST be excluded from the RetroAchievements hash, and MUST be stripped by conversion.'''
    data = get_test_data(name).read_bytes()
    rom = supercard(_write(tmp_path, synthetic_supercard_header() + data, 'supercard.nds'))
    assert rom.hashes['retroachievements_hash'] == _expected_ra_hash(data)
    assert rom['data'].read() == data

    target = tmp_path / 'stripped.nds'
    plain.convert(rom, target)
    assert target.read_bytes() == data
    assert plain.file_match(target) == FormatMatch.FULL_MATCH


def test_supercard_size_mismatch(tmp_path: Path) -> None:
    '''ROM size checks MUST exclude the SuperCard header.'''
    data = synthetic_supercard_header() + synthetic_nds_rom(0x00, b'AFRE')
    assert NintendoDSSuperCard.file_match(_write(tmp_path, data + bytes(1))) == FormatMatch.SIZE_MISMATCH


@pytest.mark.parametrize('offset', (0x00, 0x03, 0xb0, 0xb3))
def test_bad_supercard_header(offset: int, tmp_path: Path) -> None:
    '''A SuperCard header without the expected bytes MUST NOT match.'''
    data = bytearray(synthetic_supercard_header() + synthetic_nds_rom(0x00, b'AFRE'))
    data[offset] ^= 0x01
    assert NintendoDSSuperCard.file_match(_write(tmp_path, data)) == FormatMatch.BAD_STRUCTURE


def test_nitrorom_filesystem(tmp_path: Path) -> None:
    '''Nintendo DS ROMs MUST expose NitroROM and embedded NitroARC filesystems when present, and None when absent.'''
    no_fs = NintendoDS(_write(tmp_path, synthetic_nds_rom(0x00, b'AFRE'), 'no_fs.nds'))
    assert 'fs0' not in no_fs
    assert no_fs.filesystem is None
    assert isinstance(no_fs['data'], ROMFile)

    narc_data = (
        b'NARC\xfe\xff\x00\x01' + (0x38).to_bytes(4, 'little') + (0x10).to_bytes(2, 'little') + (3).to_bytes(2, 'little')
        + b'BTAF' + (0x14).to_bytes(4, 'little') + (1).to_bytes(2, 'little') + b'\x00\x00'
        + (0).to_bytes(4, 'little') + (4).to_bytes(4, 'little')
        + b'BTNF' + (0x08).to_bytes(4, 'little')
        + b'GMIF' + (0x0c).to_bytes(4, 'little') + b'item'
    )
    fnt = (8).to_bytes(4, 'little') + (0).to_bytes(2, 'little') + (1).to_bytes(2, 'little') + b'\x09data.narc\x00'

    base = bytearray(synthetic_nds_rom(0x00, b'AFRE'))
    fnt_off = len(base)
    fat_off = fnt_off + len(fnt)
    data_off = fat_off + 8
    fat = data_off.to_bytes(4, 'little') + (data_off + len(narc_data)).to_bytes(4, 'little')
    full = bytearray(base + fnt + fat + narc_data)
    full[0x40:0x50] = (
        fnt_off.to_bytes(4, 'little')
        + len(fnt).to_bytes(4, 'little')
        + fat_off.to_bytes(4, 'little')
        + len(fat).to_bytes(4, 'little')
    )
    full[0x80:0x84] = len(full).to_bytes(4, 'little')
    full[0x15e:0x160] = gbatek_crc16(bytes(full[:0x15e])).to_bytes(2, 'little')

    rom = NintendoDS(_write(tmp_path, full, 'with_fs.nds'))
    assert isinstance(rom.filesystem, NitroROMImage)
    assert rom['fs0'] is rom['data'] is rom.filesystem
    assert rom['data'].read() == bytes(full)
    narc = rom.filesystem.children['data.narc']
    assert isinstance(narc, NitroARCFile)
    assert 'fs1' not in rom
    assert isinstance(narc, ROMFSFile)
    assert isinstance(narc, ROMFSImage)
    inner = narc.children['0000']
    assert isinstance(inner, ROMFSFile)
    assert inner.read() == b'item'

    sc_rom = NintendoDSSuperCard(_write(tmp_path, synthetic_supercard_header() + full, 'sc_fs.nds'))
    assert isinstance(sc_rom.filesystem, NitroROMImage)
    assert sc_rom['data'] is sc_rom.filesystem
    sc_narc = sc_rom.filesystem.children['data.narc']
    assert isinstance(sc_narc, ROMFSFile)
    assert sc_narc.read() == narc_data


@pytest.mark.parametrize('cls, capacity, size', (
    (NintendoDS, 2, None),
    (NintendoDS, 3, 1024 * 1024),
    (NintendoDS, 9, 64 * 1024 * 1024),
    (NintendoDS, 12, 512 * 1024 * 1024),
    (NintendoDS, 13, None),
    (NintendoDS, 255, None),
    (NintendoDSi, 7, None),
    (NintendoDSi, 8, 32 * 1024 * 1024),
    (NintendoDSi, 12, 512 * 1024 * 1024),
    (NintendoDSi, 13, None),
))
def test_padding_candidates(cls: type[FlatROM], capacity: int, size: int | None, tmp_path: Path) -> None:
    '''Only the device capacity MUST be tried, if it is that of a cartridge, and files of that size are accepted.'''
    dsi = cls is NintendoDSi
    data = bytearray(synthetic_nds_rom(0x03 if dsi else 0x00, b'DTEE' if dsi else b'ATEE', 0x00 if dsi else None))
    data[0x14] = capacity
    rom = cls(_write(tmp_path, _rehash(data)))
    assert rom.padding_candidates() == (() if size is None else tuple(Padding(size=size, byte=byte) for byte in (0x00, 0xff)))


def test_padding_candidates_of_full_dump(tmp_path: Path) -> None:
    '''A dump with the size of the device capacity MUST NOT have candidates, and one byte less MUST have them.'''
    data = bytearray(synthetic_nds_rom(0x00, b'ATEE'))
    data[0x14] = 3
    full = bytes(_rehash(data)).ljust(1024 * 1024, b'\xff')
    assert NintendoDS(_write(tmp_path, full, 'full.nds')).padding_candidates() == ()

    rom = NintendoDS(_write(tmp_path, full[:-1], 'trimmed.nds'))
    assert len(rom.padding_candidates()) == 2
    assert rom['untrimmed-1048576-ff'].read() == full


@pytest.mark.parametrize('cls', (NintendoDSiDigital, NintendoDSSuperCard, NintendoDSiSuperCard, NintendoDSiDigitalSuperCard))
def test_no_trimming_rules(cls: type[FlatROM]) -> None:
    '''Digital titles, and ROMs with a SuperCard header, MUST NOT be treated as trimmed.'''
    assert cls.META.trimming is None
