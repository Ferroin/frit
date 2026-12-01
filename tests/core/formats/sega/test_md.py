# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.sega.md'''

from typing import TYPE_CHECKING
lazy import hashlib
lazy import zlib

lazy from io import BytesIO

import pytest

from frit.core.formats.sega import md
from frit.core.formats.sega.md import MegaDrive, Pico, Sega32X
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy import frit.core.formats.sega.md as format_module

lazy from frit.core.file import file_source, open_file

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    from frit.core.rom.flat import FlatROM
    from tests.core.formats.conftest import HeaderFactory

MD_ROMS: Final = (
    '240pSuite_emu.md',
)

S32X_ROMS: Final = ('synthetic.32x',)
PICO_ROMS: Final = ('synthetic-pico.md',)


@pytest.fixture
def get_test_data(get_test_data: Callable[[str], Path], tmp_path: Path) -> Callable[[str], Path]:
    '''Generate zero-filled cartridges using https://plutiedev.com/rom-header.'''
    def get_rom(name: str) -> Path:
        if name not in S32X_ROMS + PICO_ROMS:
            return get_test_data(name)

        data = bytearray(0x400)
        data[0x100:0x200] = b' ' * 0x100
        system = b'SEGA 32X' if name in S32X_ROMS else b'SEGA PICO'
        data[0x100:0x110] = system.ljust(16, b' ')
        data[0x110:0x120] = b'(C)TEST 2026.NOV'
        data[0x120:0x150] = b'SYNTHETIC CARTRIDGE'.ljust(48, b' ')
        data[0x150:0x180] = b'SYNTHETIC CARTRIDGE'.ljust(48, b' ')
        data[0x180:0x18e] = b'GM 00000000-00'
        data[0x18e:0x190] = b'\0\0'  # The checksum covers the zero-filled payload at 0x200 onwards.
        data[0x190:0x1a0] = b'J'.ljust(16, b' ')
        data[0x1a0:0x1a4] = b'\0' * 4
        data[0x1a4:0x1a8] = (len(data) - 1).to_bytes(4, 'big')
        data[0x1a8:0x1ac] = bytes.fromhex('00ff0000')
        data[0x1ac:0x1b0] = bytes.fromhex('00ffffff')
        data[0x1f0:0x1f3] = b'JUE'
        path = tmp_path / name
        path.write_bytes(data)
        return path

    return get_rom


@pytest.mark.romtest
@pytest.mark.parametrize('n', MD_ROMS)
def test_MegaDrive_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that MegaDrive.file_match() identifies valid ROMs.'''
    assert MegaDrive.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', MD_ROMS)
def test_MegaDrive_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating MegaDrive ROM instances works and that their IDs match rcheevos and RetroArch.'''
    path = get_test_data(n)
    rom = MegaDrive(path)
    data = path.read_bytes()
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(data, usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(data):08X}|crc'


@pytest.mark.romtest
@pytest.mark.parametrize('n', S32X_ROMS)
def test_Sega32X_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that Sega32X.file_match() identifies valid ROMs.'''
    assert Sega32X.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', S32X_ROMS)
def test_Sega32X_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating Sega32X ROM instances works.'''
    path = get_test_data(n)
    rom = Sega32X(path)
    data = path.read_bytes()
    check_ids(rom, data, ra_data=data)
    header = rom.headers['Sega Mega Drive / Genesis / 32X cartridge header']
    assert header['System Type'].value == 'Sega 32X'
    assert header['ROM End Address'].value == 0x3ff
    assert header['ROM Checksum'].valid is True


@pytest.mark.romtest
@pytest.mark.parametrize('n', PICO_ROMS)
def test_Pico_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that Pico.file_match() identifies valid ROMs.'''
    assert Pico.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', PICO_ROMS)
def test_Pico_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating Pico ROM instances works.'''
    path = get_test_data(n)
    rom = Pico(path)
    check_ids(rom, path.read_bytes())
    header = rom.headers['Sega Mega Drive / Genesis / 32X cartridge header']
    assert header['System Type'].value == 'Sega Pico'
    assert header['ROM End Address'].value == 0x3ff
    assert header['ROM Checksum'].valid is True


def test_public_format_alias() -> None:
    '''Original imports MUST resolve to the same registered format.'''
    assert format_module.TeraDrive is format_module.TERA_DRIVE
    with pytest.raises(AttributeError, match='has no attribute'):
        getattr(format_module, 'missing_format')


@pytest.mark.parametrize('name, expected', (('synthetic.32x', Sega32X), ('synthetic-pico.md', Pico)))
def test_system_type_discrimination(name: str, expected: type[Sega32X] | type[Pico], get_test_data: Callable[[str], Path]) -> None:
    '''Each cartridge class MUST reject headers naming a different system.'''
    path = get_test_data(name)
    for candidate in (MegaDrive, Sega32X, Pico):
        match = candidate.file_match(path)
        assert match == (FormatMatch.FULL_MATCH if candidate is expected else FormatMatch.BAD_STRUCTURE)


# All byte encodings below follow https://plutiedev.com/rom-header.
@pytest.mark.parametrize('encoded, expected', (
    (b' MEGA DRIVE ', md.MDSystemType.MEGA_DRIVE),
    (b' GENESIS    ', md.MDSystemType.MEGA_DRIVE),
    (b' EVERDRIVE  ', md.MDSystemType.EVERDRIVE),
    (b' SSF        ', md.MDSystemType.SSF),
    (b' MEGAWIFI   ', md.MDSystemType.MEGAWIFI),
    (b' TERA68K    ', md.MDSystemType.TERA68K),
    (b' TERA286    ', md.MDSystemType.TERA286),
    (b' UNKNOWN    ', md.MDSystemType.UNKNOWN),
))
def test_system_codes(encoded: bytes, expected: md.MDSystemType, header_factory: HeaderFactory) -> None:
    '''System identifiers MUST decode after trimming space padding.'''
    assert md._parse_md_system_type(header_factory(frozendict({'Sega Logo': b'SEGA', 'System Type': encoded}))) is expected


@pytest.mark.parametrize('prefix, expected', (
    (b'GM', md.MDSoftwareType.GAME),
    (b'AI', md.MDSoftwareType.AID),
    (b'OS', md.MDSoftwareType.TMSS_BOOT),
    (b'BR', md.MDSoftwareType.MCD_BOOT),
    (b'XX', md.MDSoftwareType.UNKNOWN),
))
def test_software_codes(prefix: bytes, expected: md.MDSoftwareType, header_factory: HeaderFactory) -> None:
    '''Serial prefixes MUST distinguish games, aids, and boot ROMs.'''
    header = header_factory(frozendict({'Serial Number': prefix + b' 00000000-03'}))
    assert md._parse_md_software_type(header) is expected
    assert md._parse_md_rom_version(header) == 3


@pytest.mark.parametrize('raw, expected', (
    (b'   ', 0),
    (b'J  ', 1),
    (b'U  ', 4),
    (b'E  ', 8),
    (b'5  ', 5),
    (b'JUE', 13),
    (b'J E', 9),
    (b'?  ', 2),
    (b'J?E', 11),
    (b'F  ', 13),
    (b'A  ', 8),
    (b'2  ', 0),
))
def test_regions(raw: bytes, expected: int, header_factory: HeaderFactory) -> None:
    '''Both region formats MUST decode their documented flags and reject invalid codes.'''
    actual = md._parse_region(header_factory(frozendict({'Region Support': raw})))
    assert actual == md.MDRegion(expected)
    assert md._validate_region(actual)[0] is (expected != 0 and expected & 2 == 0)
    assert str(actual) == ', '.join(name for bit, name in ((1, 'Japan'), (2, 'Invalid'), (4, 'Americas'), (8, 'Europe')) if expected & bit)


@pytest.mark.parametrize('code, expected', (
    (160, '16-bit SRAM'),
    (176, '8-bit SRAM'),
    (184, '8-bit SRAM'),
    (224, '16-bit NVRAM'),
    (232, 'EEPROM'),
    (240, '8-bit NVRAM'),
    (248, '8-bit NVRAM'),
))
def test_extra_memory(code: int, expected: str, header_factory: HeaderFactory) -> None:
    '''Extra-memory records MUST decode memory type and big-endian address bounds.'''
    raw = b'RA' + bytes((code, 0x20)) + bytes.fromhex('002000010020ffff')
    value = md._parse_extra_mem(header_factory(frozendict({'Extra Memory': raw})))
    assert isinstance(value, str)
    assert value.startswith(expected + ' from 0X200001 to 0X20FFFF')


@pytest.mark.parametrize('raw, expected', (
    (b' ' * 12, None),
    (b'  \x00\x00' + b' ' * 8, None),
    (b'RA\x00\x00' + b'\x00' * 8, "Unknown (b'RA\\x00\\x00\\x00\\x00\\x00\\x00\\x00\\x00\\x00\\x00')"),
    (b'?' * 12, "Unknown (b'????????????')"),
))
def test_missing_extra_memory(raw: bytes, expected: str | None, header_factory: HeaderFactory) -> None:
    '''Absent and unknown extra-memory descriptors MUST remain distinguishable.'''
    assert md._parse_extra_mem(header_factory(frozendict({'Extra Memory': raw}))) == expected


@pytest.mark.parametrize('code, label', (
    (b'00', 'Japan only (no mic)'),
    (b'10', 'Japan only (with mic)'),
    (b'20', 'Overseas only (no mic)'),
    (b'30', 'Overseas only (with mic)'),
    (b'40', 'Japan (no mic) and Overseas (no mic)'),
    (b'50', 'Japan (with mic) and Overseas (with mic)'),
    (b'60', 'Japan (no mic) and Overseas (with mic)'),
    (b'70', 'Japan (with mic) and Overseas (no mic)'),
    (b'80', 'Unknown'),
))
def test_modem_metadata(code: bytes, label: str, header_factory: HeaderFactory) -> None:
    '''Modem metadata MUST use the yy,zww suffix, including the comma separator.'''
    raw = b'MOTEST12,3' + code
    header = header_factory(frozendict({'Modem Support': raw}))
    assert md._parse_modem_game_id(header) == 12
    assert md._parse_modem_game_version(header) == 3
    assert str(md._parse_modem_region(header)) == label


@pytest.mark.parametrize('raw', (b' ' * 12, b'?' * 12, b'MOXXXXXX,XXX', b'\xff' * 12))
def test_missing_modem(raw: bytes, header_factory: HeaderFactory) -> None:
    '''Absent or malformed modem metadata MUST NOT raise decoding errors.'''
    header = header_factory(frozendict({'Modem Support': raw}))
    assert md._parse_modem_game_id(header) == (None if raw == b' ' * 12 else f'Unknown ({raw!r})')
    assert md._parse_modem_game_version(header) == (None if raw == b' ' * 12 else f'Unknown ({raw!r})')
    assert str(md._parse_modem_region(header)) == ('None' if raw == b' ' * 12 else 'Unknown')
    assert str(md.MDModemRegion.JAPAN_MIC) == 'Unknown'


@pytest.mark.parametrize('valid', (False, True))
def test_word_checksum(valid: bool, header_factory: HeaderFactory) -> None:
    '''Mega Drive checksums MUST sum big-endian words from offset 0x200.'''
    source = BytesIO(b'\0' * 0x200 + b'\x01\x02\x03\x04')
    source.seek(0x3)
    result = md._validate_md_checksum(0x0406 if valid else 0, header_factory(frozendict()), source)
    assert result[0] is valid
    assert source.tell() == 0x3


def test_unknown_devices(header_factory: HeaderFactory) -> None:
    '''Unknown controller codes MUST fail validation while known controller codes validate.'''
    assert md._validate_md_dev_support(['Unknown (63)'])[0] is False
    assert md._validate_md_dev_support(['3-button controller'])[0] is True
    assert md._parse_md_dev_support(header_factory(frozendict({'Device Support': b'Z'.ljust(16)}))) == ['Unknown (90)']


@pytest.mark.parametrize('format_class, field, value', (
    (md.TMSSBoot, 'Software Type', md.MDSoftwareType.TMSS_BOOT),
    (md.MCDBoot, 'Software Type', md.MDSoftwareType.MCD_BOOT),
    (md.TeraDrive68k, 'System Type', md.MDSystemType.TERA68K),
    (md.TeraDrivex86, 'System Type', md.MDSystemType.TERA286),
))
@pytest.mark.parametrize('matches', (False, True))
def test_special_platform_selection(format_class: type[FlatROM], field: str, value: md.MDSystemType | md.MDSoftwareType,
                                    matches: bool, header_factory: HeaderFactory, tmp_path: Path) -> None:
    '''Boot and TeraDrive formats MUST compare parsed metadata values when selecting a platform.'''
    selected = value if matches else 'Unknown'
    header = header_factory(frozendict(), data=frozendict({field: selected}))
    path = tmp_path / 'unused.bin'
    path.touch()
    result = format_class._extra_match_checks(frozendict({md.MDHeader.META.name: header}), open_file(path), FormatMatch.FULL_MATCH)
    assert result == (FormatMatch.FULL_MATCH if matches else FormatMatch.BAD_STRUCTURE)


def _write_md(tmp_path: Path, copyright: bytes = b'(C)TEST 2026.NOV', serial: bytes = b'GM 00000000-00', system: bytes = b'SEGA MEGA DRIVE ',
              devices: bytes = b'J'.ljust(16, b' '), extra_memory: bytes = b' ' * 12, ram_start: bytes = bytes.fromhex('00ff0000'),
              region: bytes = b'JUE', name: str = 'synthetic.md', ram_end: bytes = bytes.fromhex('00ffffff'),
              modem: bytes = b' ' * 12) -> Path:
    '''Write a zero-filled Mega Drive cartridge with the given header field values.'''
    data = bytearray(0x400)
    data[0x100:0x200] = b' ' * 0x100
    data[0x100:0x110] = system
    data[0x110:0x120] = copyright
    data[0x120:0x150] = b'SYNTHETIC CARTRIDGE'.ljust(48, b' ')
    data[0x150:0x180] = b'SYNTHETIC CARTRIDGE'.ljust(48, b' ')
    data[0x180:0x18e] = serial
    data[0x18e:0x190] = b'\0\0'
    data[0x190:0x1a0] = devices
    data[0x1a0:0x1a4] = b'\0' * 4
    data[0x1a4:0x1a8] = (len(data) - 1).to_bytes(4, 'big')
    data[0x1a8:0x1ac] = ram_start
    data[0x1ac:0x1b0] = ram_end
    data[0x1b0:0x1bc] = extra_memory
    data[0x1bc:0x1c8] = modem
    data[0x1f0:0x1f3] = region
    path = tmp_path / name
    path.write_bytes(data)
    return path


# Publisher IDs follow https://plutiedev.com/rom-header, which documents the `(C)XXXX YYYY.MMM` layout and notes Sega-assigned
# T-series codes. The other layouts are not covered by that documentation, so these cases follow the implementation.
@pytest.mark.parametrize('copyright, publisher, year, month', (
    (b'(C)TEST 2026.NOV', 'TEST', '2026', 'NOV'),
    (b'(C)T-99 1994.APR', 'T-99', '1994', 'APR'),
    (b'(C)TEST 1994 NOV', 'TEST', '1994', 'NOV'),
    (b'(C)TEST 1994,NOV', 'TEST', '1994', 'NOV'),
    (b'(C)TEST 1994\0SEP', 'TEST', '1994', 'SEP'),
    (b'(C)TEST 1994.Nov', 'TEST', '1994', 'Nov'),
    (b'(C)TEST 1994JULY', 'TEST', '1994', 'JULY'),
    (b'(C)TEST 1994.???', 'TEST', '1994', '???'),
    (b'(C)T-9991993.DEC', 'T-999', '1993', 'DEC'),
    (b'(C)T-999 1996.07', 'T-999', '1996', '07'),
    (b'(C)ABCD1997.JUNE', 'ABCD', '1997', 'JUNE'),
    (b'(C)ABC 1991 MARC', 'ABC', '1991', 'MARC'),
    (b'(C) T-99        ', 'T-99', None, None),
    (b'(C)ABCD         ', 'ABCD', None, None),
    (b'T-99 1991.JUL   ', 'T-99', '1991', 'JUL'),
    (b'T-9991993.DEC   ', 'T-999', '1993', 'DEC'),
    (b'ABCD            ', 'ABCD', None, None),
))
def test_copyright_variants(
    copyright: bytes, publisher: str, year: str | None, month: str | None, tmp_path: Path, header_factory: HeaderFactory,
) -> None:
    '''Real-world copyright field layouts MUST be accepted and split into publisher, year, and month.'''
    assert MegaDrive.file_match(_write_md(tmp_path, copyright=copyright)) == FormatMatch.FULL_MATCH
    header = header_factory(frozendict({'Copyright and Release Date': copyright}))
    assert md._parse_md_copyright_part('publisher')(header) == publisher
    assert md._parse_md_copyright_part('year')(header) == year
    assert md._parse_md_copyright_part('month')(header) == month

    with _write_md(tmp_path, copyright=copyright).open('rb') as file:
        parsed = md.MDHeader(file)

    assert (parsed['Publisher'].value, parsed['Copyright Year'].value, parsed['Release Month'].value) == (publisher, year, month)


def test_copyright_unmatched(header_factory: HeaderFactory) -> None:
    '''Copyright fields matching no known layout MUST parse as None.'''
    header = header_factory(frozendict({'Copyright and Release Date': b'(C)???? ????.???'}))
    assert md._parse_md_copyright_part('publisher')(header) is None


@pytest.mark.parametrize('copyright', (
    b'(C)T_99 1994.APR', b'(C)TEST 1994.N1V', b'T-99 1991.JULXYZ', b'(c)TEST 1994.APR',
    b'(C)TEST 1994-NOV', b'(C)T-9991993.D3C', b'(C)SEGA 1994.05 ', b'(C)ABCD   1994  ',
))
def test_copyright_rejected(copyright: bytes, tmp_path: Path) -> None:
    '''Copyright fields outside the accepted variants MUST NOT match.'''
    assert MegaDrive.file_match(_write_md(tmp_path, copyright=copyright)) == FormatMatch.BAD_STRUCTURE


# The documented layout follows https://plutiedev.com/rom-header. The other layouts are not covered by that documentation,
# so these cases follow the implementation.
@pytest.mark.parametrize('serial, number, revision', (
    (b'GM 00001051-00', '00001051', 0),
    (b'GM MK-1234 -01', 'MK-1234', 1),
    (b'GM T-123456-02', 'T-123456', 2),
    (b'GM T-12345-03 ', 'T-12345', 3),
    (b'GM T-12345  04', 'T-12345', 4),
    (b'GM T-1234,0.0 ', 'T-1234,0.0', None),
    (b'GM T-12345    ', 'T-12345', None),
    (b'GM  T-12345 \0 ', 'T-12345', None),
))
def test_serial_variants(serial: bytes, number: str, revision: int | None, tmp_path: Path, header_factory: HeaderFactory) -> None:
    '''Real-world serial number layouts MUST be accepted, with the revision parsed when present.'''
    assert MegaDrive.file_match(_write_md(tmp_path, serial=serial)) == FormatMatch.FULL_MATCH
    header = header_factory(frozendict({'Serial Number': serial}))
    assert md._parse_md_serial(header) == number
    assert md._parse_md_rom_version(header) == revision


def test_serial_rejects_non_ascii(tmp_path: Path) -> None:
    '''Serial numbers containing bytes outside printable ASCII and NUL MUST NOT match.'''
    assert MegaDrive.file_match(_write_md(tmp_path, serial=b'GM T-12345\xff-00')) == FormatMatch.BAD_STRUCTURE


# The layouts below are not covered by https://plutiedev.com/rom-header, so these cases follow the implementation.
@pytest.mark.parametrize('system, logo, expected', (
    (b'SEGA MEGA DRIVE ', 'SEGA', md.MDSystemType.MEGA_DRIVE),
    (b'SEGA_MEGA_DRIVE ', 'SEGA', md.MDSystemType.MEGA_DRIVE),
    (b' SEGA MEGA DRIVE', 'SEGA', md.MDSystemType.MEGA_DRIVE),
    (b' SEGA GENESIS   ', 'SEGA', md.MDSystemType.MEGA_DRIVE),
    (b' SEGA_GENESIS   ', 'SEGA', md.MDSystemType.MEGA_DRIVE),
))
def test_system_field_variants(system: bytes, logo: str, expected: md.MDSystemType, tmp_path: Path) -> None:
    '''Underscores in place of spaces and SEGA text shifted by 1 byte MUST be accepted and normalized.'''
    path = _write_md(tmp_path, system=system)
    assert MegaDrive.file_match(path) == FormatMatch.FULL_MATCH

    with path.open('rb') as file:
        header = md.MDHeader(file)

    assert header['Sega Logo'].value == logo
    assert header['System Type'].value is expected


@pytest.mark.parametrize('system', (b'  SEGA GENESIS  ', b'SEGA-MEGA-DRIVE ', b' SEGAMEGA DRIVE '))
def test_system_field_rejected(system: bytes, tmp_path: Path) -> None:
    '''SEGA text shifted by more than 1 byte or followed by an invalid separator MUST NOT match.'''
    assert MegaDrive.file_match(_write_md(tmp_path, system=system)) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('devices, expected', (
    (b'J'.ljust(16), ['3-button controller']),
    (b' ' * 16, []),
    (b'\xb6\x13'.ljust(16), None),
    (b'j'.ljust(16), None),
))
def test_optional_device_support(devices: bytes, expected: list[str] | None, tmp_path: Path) -> None:
    '''Device support lists that are not uppercase ASCII letters, digits, and spaces MUST be treated as absent.'''
    path = _write_md(tmp_path, devices=devices)
    assert MegaDrive.file_match(path) == FormatMatch.FULL_MATCH

    with path.open('rb') as file:
        assert md.MDHeader(file)['Supported Devices'].value == expected

    assert md._validate_md_dev_support(None) == (None, '')


@pytest.mark.parametrize('extra_memory, matches', (
    (b' ' * 12, True),
    (b'\0' * 12, True),
    (b'\0' * 11 + b' ', False),
    (b'\0\0' + b' ' * 10, False),
))
def test_null_extra_memory(extra_memory: bytes, matches: bool, tmp_path: Path) -> None:
    '''An extra memory field of all NUL bytes MUST be accepted and treated like one of all spaces.'''
    path = _write_md(tmp_path, extra_memory=extra_memory)
    assert MegaDrive.file_match(path) == (FormatMatch.FULL_MATCH if matches else FormatMatch.BAD_STRUCTURE)

    if matches:
        with path.open('rb') as file:
            assert md.MDHeader(file)['Extra Memory'].value is None


# The layouts below are not covered by https://plutiedev.com/rom-header, so these cases follow the implementation.
# The layouts below are not covered by https://plutiedev.com/rom-header, so these cases follow the implementation.
@pytest.mark.parametrize('ram_start, ram_end, match', (
    ('00ff0000', '00ffffff', FormatMatch.FULL_MATCH),
    ('ffff0000', 'ffffffff', FormatMatch.FULL_MATCH),
    ('12ff0000', '34ffffff', FormatMatch.FULL_MATCH),
    ('00fe0000', '00ffffff', FormatMatch.BAD_STRUCTURE),
    ('00ff0001', '00ffffff', FormatMatch.BAD_STRUCTURE),
    ('00ff0000', '00fffffe', FormatMatch.BAD_STRUCTURE),
))
def test_ram_address_high_byte_ignored(ram_start: str, ram_end: str, match: FormatMatch, tmp_path: Path) -> None:
    '''RAM addresses MUST have correct low 3 bytes, while the high byte is ignored.'''
    path = _write_md(tmp_path, ram_start=bytes.fromhex(ram_start), ram_end=bytes.fromhex(ram_end))
    assert MegaDrive.file_match(path) == match


@pytest.mark.parametrize('modem, match', (
    (b' ' * 12, FormatMatch.FULL_MATCH),
    (b'MOTEST12,320', FormatMatch.FULL_MATCH),
    (b'SEGAJUE     ', FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (b'    Multi La', FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (b'\0' * 12, FormatMatch.BAD_STRUCTURE),
    (b'\xff' + b' ' * 11, FormatMatch.BAD_STRUCTURE),
))
def test_modem_printable(modem: bytes, match: FormatMatch, tmp_path: Path) -> None:
    '''Any printable ASCII modem field MUST match, with undocumented values failing validation.'''
    assert MegaDrive.file_match(_write_md(tmp_path, modem=modem)) == match


@pytest.mark.parametrize('system, expected', (
    (b'SEGA 32X      JU', md.MDSystemType.SEGA32X),
    (b'SEGA 32X       U', md.MDSystemType.SEGA32X),
    (b'SEGA GENESIS   U', md.MDSystemType.MEGA_DRIVE),
    (b'SEGA MEGA DRIVE ', md.MDSystemType.MEGA_DRIVE),
    (b'SEGA 32XU       ', md.MDSystemType.UNKNOWN),
    (b'SEGA MEGAWIFIX  ', md.MDSystemType.UNKNOWN),
))
def test_system_type_trailing_characters(system: bytes, expected: md.MDSystemType, header_factory: HeaderFactory) -> None:
    '''Recognized system types MUST allow trailing characters only when separated by at least one space.'''
    header = header_factory(frozendict({'Sega Logo': system[:4], 'System Type': system[4:]}))
    assert md._parse_md_system_type(header) is expected


def test_system_type_trailing_detection(tmp_path: Path) -> None:
    '''A 32X header with a trailing region code in the system type MUST be detected as a 32X cartridge.'''
    path = _write_md(tmp_path, system=b'SEGA 32X       U', name='synthetic.32x')
    assert Sega32X.file_match(path) == FormatMatch.FULL_MATCH
    assert MegaDrive.file_match(path) < FormatMatch.POSSIBLE_MATCH


@pytest.mark.parametrize('region, expected, match', (
    (b'JUE', md.MDRegion.JAPAN | md.MDRegion.AMERICAS | md.MDRegion.EUROPE, FormatMatch.FULL_MATCH),
    (b'4  ', md.MDRegion.AMERICAS, FormatMatch.FULL_MATCH),
    (b'\x04  ', md.MDRegion.INVALID, FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (b'J\x04 ', md.MDRegion.JAPAN | md.MDRegion.INVALID, FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (b'jue', md.MDRegion.INVALID, FormatMatch.PARTIAL_STRUCTURE_MATCH),
))
def test_arbitrary_region(region: bytes, expected: md.MDRegion, match: FormatMatch, tmp_path: Path) -> None:
    '''Arbitrary region bytes MUST be accepted by the header, but parsed as an invalid region.'''
    path = _write_md(tmp_path, region=region)
    assert MegaDrive.file_match(path) == match

    with path.open('rb') as file:
        assert md.MDHeader(file)['Region'].value == expected


@pytest.mark.parametrize('serial, software_type, number, revision', (
    (b'GM 00001051-00', md.MDSoftwareType.GAME, '00001051', 0),
    (b'MK 00001234-01', md.MDSoftwareType.UNKNOWN, '00001234', 1),
    (b'Gk 00001234-00', md.MDSoftwareType.UNKNOWN, '00001234', 0),
    (b'T-12345-00    ', md.MDSoftwareType.UNKNOWN, 'T-12345', 0),
    (b'MK-1234       ', md.MDSoftwareType.UNKNOWN, 'MK-1234', None),
))
def test_unknown_software_type(
    serial: bytes, software_type: md.MDSoftwareType, number: str, revision: int | None, tmp_path: Path,
) -> None:
    '''Unknown or missing software types MUST fail validation, but MUST still identify the cartridge like a game.'''
    path = _write_md(tmp_path, serial=serial)
    expected = FormatMatch.FULL_MATCH if software_type is md.MDSoftwareType.GAME else FormatMatch.PARTIAL_STRUCTURE_MATCH
    assert MegaDrive.file_match(path) == expected

    with path.open('rb') as file:
        header = md.MDHeader(file)

    assert header['Software Type'].value is software_type
    assert header['Serial Number'].value == number
    assert header['ROM Version'].value == revision


def test_checksum_cached_by_source(tmp_path: Path) -> None:
    '''MD checksums MUST be cached for files from open_file(), and never for other file objects.'''
    path = _write_md(tmp_path)

    with open_file(path) as first:
        source = file_source(first.file)
        assert source is not None
        assert md._md_checksum(first.file) == 0
        assert md._MD_CHECKSUM_CACHE[source] == 0
        md._MD_CHECKSUM_CACHE[source] = 0x1234

    with open_file(path) as second:
        assert md._md_checksum(second.file) == 0x1234
        assert second.file.tell() == 0

    del md._MD_CHECKSUM_CACHE[source]
    size = len(md._MD_CHECKSUM_CACHE)
    assert md._md_checksum(BytesIO(path.read_bytes())) == 0
    assert len(md._MD_CHECKSUM_CACHE) == size


def test_checksum_cache_used_when_opening(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Opening a ROM after detection MUST reuse the cached checksum instead of computing it again.'''
    path = _write_md(tmp_path)
    assert MegaDrive.file_match(path) == FormatMatch.FULL_MATCH

    def fail(*args: object, **kwargs: object) -> int:
        raise AssertionError('checksum recomputed')

    monkeypatch.setattr(md, 'sum', fail, raising=False)
    MegaDrive(path).headers[md.MDHeader.META.name]['ROM Checksum']


@pytest.mark.parametrize('payload, expected', (
    (b'\x01\x02\x03\x04', 0x0406),
    (b'\x01\x02\x03', 0x0105),
    (b'\xff\xff\x00\x02', 0x0001),
))
def test_word_checksum_layouts(payload: bytes, expected: int) -> None:
    '''The checksum MUST sum big-endian words after offset 0x200, adding a trailing odd byte as its value.'''
    assert md._md_checksum(BytesIO(b'\0' * 0x200 + payload)) == expected


@pytest.mark.parametrize('format_class, name, system, serial', (
    (md.TMSSBoot, 'tmss.bin', b'SEGA MEGA DRIVE ', b'OS 00000000-00'),
    (md.MCDBoot, 'mcd.bin', b'SEGA MEGA DRIVE ', b'BR 00000000-00'),
    (md.TeraDrive68k, 'tera.68k', b'SEGA TERA68K    ', b'GM 00000000-00'),
    (md.TeraDrivex86, 'tera.bin', b'SEGA TERA286    ', b'GM 00000000-00'),
))
def test_special_platform_ids(format_class: type[FlatROM], name: str, system: bytes, serial: bytes, tmp_path: Path) -> None:
    '''Boot ROMs and Tera Drive cartridges MUST be identified by RetroArch by the CRC32 of the file.'''
    path = _write_md(tmp_path, system=system, serial=serial, name=name)
    minimum = format_class.META.file_size.minimum
    if minimum is not None and minimum > path.stat().st_size:
        path.write_bytes(path.read_bytes().ljust(minimum, b'\0'))
    assert format_class.file_match(path) == FormatMatch.FULL_MATCH
    check_ids(format_class(path), path.read_bytes())
