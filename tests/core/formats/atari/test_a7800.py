# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for runtime availability of declared public exports.'''

from typing import TYPE_CHECKING
lazy from io import BytesIO

import pytest

from tests.upstream_ids import check_ids
lazy from frit.core.formats.atari import a7800 as a78
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.format import FormatMatch
lazy from tests.helpers import canonical_files

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from tests.core.formats.conftest import HeaderFactory

lazy import frit.core.formats.atari.a7800 as format_module


def test_public_format_alias() -> None:
    '''Original imports MUST resolve to the same registered format.'''
    assert format_module.Atari7800 is format_module.ATARI_7800
    with pytest.raises(AttributeError, match='has no attribute'):
        getattr(format_module, 'missing_format')


# Field definitions: https://7800.8bitdev.org/index.php/A78_Header_Specification
@pytest.mark.parametrize('version, valid', ((1, True), (3, True), (4, True), (0, False), (2, False), (255, False)))
def test_header_versions(version: int, valid: bool) -> None:
    '''Only supported A78 header revisions MUST validate.'''
    assert a78._validate_header_version(version)[0] is valid


@pytest.mark.parametrize('size, actual, valid', ((0, 128, False), (4096, 4224, True), (4096, 4225, False)))
def test_rom_size(size: int, actual: int, valid: bool, header_factory: HeaderFactory) -> None:
    '''Reported size MUST exclude the 128-byte copier header.'''
    assert a78._a78_validate_rom_size(size, header_factory(frozendict()), BytesIO(b'\0' * actual))[0] is valid


@pytest.mark.parametrize('value, expected', (
    (0, 'NTSC, component, single-region'),
    (1, 'PAL, component, single-region'),
    (2, 'NTSC, composite, single-region'),
    (4, 'NTSC, component, multi-region'),
    (7, 'PAL, composite, multi-region'),
    (8, 'Unknown (8)'),
))
def test_tv_type(value: int, expected: str, header_factory: HeaderFactory) -> None:
    '''TV flags MUST independently describe frequency, video output, and region support.'''
    assert a78._parse_tv_type(header_factory(frozendict({'TV Type': value}))) == expected


@pytest.mark.parametrize('mapper, expected', (
    (0, 'Linear'),
    (1, 'SuperGame'),
    (2, 'Activision'),
    (3, 'Absolute'),
    (4, 'Souper'),
    (255, 'Unknown (255)'),
))
def test_v4_mapper(mapper: int, expected: str, header_factory: HeaderFactory) -> None:
    '''Mapper codes MUST retain their documented names.'''
    value = a78._parse_v4_mapper(header_factory(frozendict({'Header Version': 4, 'v4+ Mapper': mapper})))
    assert str(value) == expected


@pytest.mark.parametrize('mapper, options, expected', (
    (0, 0, ''),
    (0, 128, 'Bankset ROM'),
    (0, 1, '16 KiB RAM at 0x4000'),
    (0, 2, '8 KiB EXRAM/A8 at 0x4000'),
    (0, 3, '32K EXRAM/M2 at 0x4000'),
    (1, 0, ''),
    (1, 128, 'Bankset ROM'),
    (1, 1, '16 KiB RAM at 0x4000'),
    (1, 2, '8 KiB EXRAM/A8 at 0x4000'),
    (1, 3, '32K EXRAM/M2 at 0x4000'),
    (1, 4, 'EXROM at 0x4000'),
    (1, 5, 'EXFIX at 0x4000'),
    (1, 6, '32K EXRAM/X2 at 0x4000'),
    (2, 0, None),
))
def test_mapper_options(mapper: int, options: int, expected: str | None, header_factory: HeaderFactory) -> None:
    '''Mapper-specific options MUST use the documented bit layout.'''
    header = header_factory(frozendict({'Header Version': 4, 'v4+ Mapper': mapper, 'v4+ Mapper Options': options}))
    assert a78._parse_v4_mapper_options(header) == expected


@pytest.mark.parametrize('value, expected', (
    (0, None),
    (1, 'POKEY at 0x440'),
    (2, 'POKEY at 0x450'),
    (3, 'POKEY at 0x450 and 0x440'),
    (4, 'POKEY at 0x800'),
    (5, 'POKEY at 0x4000'),
    (6, 'POKEY at unknown address'),
    (8, 'YM2151 at 0x460'),
    (16, 'COVOX at 0x430'),
    (32, 'ADPCM Audio Stream at 0x420'),
    (64, 'Unknown Audio Device'),
))
def test_audio(value: int, expected: str | None, header_factory: HeaderFactory) -> None:
    '''Audio bits MUST distinguish supported devices and reserved values.'''
    assert a78._parse_v4_audio(header_factory(frozendict({'Header Version': 4, 'v4+ Audio': value}))) == expected


@pytest.mark.parametrize('value, expected', (
    (0, None),
    (1, 'POKEY 1 (at 0x450, 0x800, or 0x4000)'),
    (2, 'POKEY 2 (at 0x440)'),
    (4, 'YM2151'),
    (8, 'Unknown Interrupt'),
))
def test_interrupts(value: int, expected: str | None, header_factory: HeaderFactory) -> None:
    '''Interrupt flags MUST report each device independently.'''
    assert a78._parse_v4_interrupt(header_factory(frozendict({'Header Version': 4, 'v4+ Interrupt': value}))) == expected


def test_pre_v4_fields(header_factory: HeaderFactory) -> None:
    '''Earlier headers MUST leave v4 extension fields uninterpreted.'''
    header = header_factory(frozendict({'Header Version': 3}))
    assert a78._parse_v4_mapper(header) is None
    assert a78._parse_v4_mapper_options(header) is None
    assert a78._parse_v4_audio(header) is None
    assert a78._parse_v4_interrupt(header) is None


def test_synthetic_headered_cartridge(tmp_path: Path) -> None:
    '''Documented A78 offsets MUST parse together in an actual headered cartridge.'''
    raw = bytearray(0x1080)
    raw[0] = 4
    raw[0x1:0x11] = b'ATARI7800'.ljust(16, b'\0')
    raw[0x11:0x31] = b'SYNTHETIC A78'.ljust(32, b'\0')
    raw[0x31:0x35] = (0x1000).to_bytes(4, 'big')
    raw[0x64:0x80] = b'ACTUAL CART DATA STARTS HERE'
    path = tmp_path / 'synthetic.a78'
    path.write_bytes(raw)
    assert a78.Atari7800Headered.file_match(path) == FormatMatch.FULL_MATCH
    rom = a78.Atari7800Headered(path)
    assert rom.copier_header['Cart Title'].value == 'SYNTHETIC A78'
    assert rom.copier_header['ROM Size'].value == 0x1000
    assert rom['data'].size == 0x1000
    # rc_hash_7800() ignores the 128-byte header when ATARI7800 follows its first byte.
    check_ids(rom, bytes(raw), ra_data=bytes(raw[0x80:]))
    assert canonical_files(rom) == {'.bin': bytes(raw[0x80:])}


# Synthetic headerless ROMs below follow the 7800 memory map from the
# Atari 7800 ProSystem Software Guide: the 6502 reset vector at $FFFC,
# cartridge ROM ending at $FFFF, and MARIA CTRL, DPPH, and DPPL at $3C,
# $2C, and $30.
_A78_INIT: Final = b'\x78\xd8\x85\x3c\x8d\x2c\x00'


def _a78_rom(size: int, *, vector: int = 0xc000, entry: int = 0x78, code: bytes = _A78_INIT[1:]) -> bytes:
    '''Build a synthetic headerless ROM with `entry` and `code` at the reset vector.'''
    data = bytearray(b'\xea') * size
    offset = size - (0x10000 - vector) if vector >= 0x10000 - size else 0
    body = bytes([entry]) + code
    data[offset:offset + len(body)] = body
    data[-4:-2] = vector.to_bytes(2, 'little')
    return bytes(data)


@pytest.mark.parametrize('size, vector', (
    (8 * 1024, 0xe000),
    (16 * 1024, 0xc000),
    (32 * 1024, 0x8000),
    (48 * 1024, 0x4000),
    (128 * 1024, 0xc000),
    (128 * 1024, 0xfff0),
))
@pytest.mark.parametrize('name', ('game.a78', 'game.bin'))
def test_headerless_heuristic(size: int, vector: int, name: str, tmp_path: Path) -> None:
    '''Headerless ROMs that start properly and set up MARIA MUST be heuristic matches.'''
    path = tmp_path / name
    data = _a78_rom(size, vector=vector)
    path.write_bytes(data)
    assert a78.Atari7800Headerless.file_match(path) == FormatMatch.HEURISTIC_MATCH
    check_ids(a78.Atari7800Headerless(path), data, ra_data=data)


@pytest.mark.parametrize('vector, entry, code', (
    (0xbfff, 0x78, _A78_INIT[1:]),           # banked ROM, vector outside the fixed bank
    (0xc000, 0xea, _A78_INIT[1:]),           # implausible first instruction
    (0xc000, 0x78, b'\xd8\x85\x3c'),         # a single MARIA store
    (0xc000, 0x78, b'\xd8\xa5\x3c\xad\x2c\x00'),  # reads, not stores
))
def test_headerless_heuristic_rejected(vector: int, entry: int, code: bytes, tmp_path: Path) -> None:
    '''Headerless ROMs failing any heuristic check MUST NOT be heuristic matches.'''
    path = tmp_path / 'game.a78'
    path.write_bytes(_a78_rom(128 * 1024, vector=vector, entry=entry, code=code))
    assert a78.Atari7800Headerless.file_match(path) == FormatMatch.EXTENSION_MATCH


def test_headerless_vector_below_rom(tmp_path: Path) -> None:
    '''A reset vector below the start of a linear ROM MUST NOT be a heuristic match.'''
    path = tmp_path / 'game.a78'
    path.write_bytes(_a78_rom(16 * 1024, vector=0xbfff))
    assert a78.Atari7800Headerless.file_match(path) == FormatMatch.EXTENSION_MATCH


def test_headered_beats_heuristic(tmp_path: Path) -> None:
    '''A headered ROM MUST still be detected as headered, even when its data looks headerless.'''
    raw = bytearray(128) + _a78_rom(16 * 1024)
    raw[0] = 4
    raw[0x1:0x11] = b'ATARI7800'.ljust(16, b'\0')
    raw[0x11:0x31] = b'SYNTHETIC A78'.ljust(32, b'\0')
    raw[0x31:0x35] = (16 * 1024).to_bytes(4, 'big')
    raw[0x64:0x80] = b'ACTUAL CART DATA STARTS HERE'
    path = tmp_path / 'game.a78'
    path.write_bytes(raw)
    assert a78.Atari7800Headerless.file_match(path) == FormatMatch.HEURISTIC_MATCH
    detected = tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path)))
    assert detected == (a78.Atari7800Headered,)


def test_cdf_basic_and_convert(tmp_path: Path) -> None:
    '''A valid ProSystem CDF descriptor MUST match, expose its parts, and convert to raw.'''
    rom_data = _a78_rom(32 * 1024, vector=0x8000)
    (tmp_path / 'game.bin').write_bytes(rom_data)
    cdf = tmp_path / 'game.cdf'
    cdf.write_text('ProSystem\nNormal\nSynthetic Game\ngame.bin\n', encoding='utf-8')

    assert a78.Atari7800CDF.file_match(cdf) == FormatMatch.FULL_MATCH
    rom = a78.Atari7800CDF(cdf)
    # RetroArch does not list `.cdf` in extension_to_file_type(), so it identifies the descriptor and not the ROM file.
    check_ids(rom, cdf.read_bytes())
    assert rom.hashes['crc32'] is None
    assert rom.hashes['retroachievements_hash'] == 'Not Supported'
    assert rom.cartridge_type == 'Normal'
    assert rom.title == 'Synthetic Game'
    assert rom.rom_part_name == 'game.bin'
    assert set(rom) == {'game.cdf', 'game.bin'}
    assert rom.primary_path == cdf
    assert rom.secondary_paths == (tmp_path / 'game.bin',)
    assert rom.info['title'] == 'Synthetic Game'

    out = tmp_path / 'converted.a78'
    a78.Atari7800Headerless.convert(rom, out)
    assert out.read_bytes() == rom_data
    out.write_bytes(b'existing output')
    with pytest.raises(FileExistsError):
        a78.Atari7800Headerless.convert(rom, out)
    assert out.read_bytes() == b'existing output'


def test_cdf_with_coretone(tmp_path: Path) -> None:
    '''A CDF descriptor with a CORETONE block MUST include all referenced audio files.'''
    (tmp_path / 'game.bin').write_bytes(_a78_rom(16 * 1024, vector=0xc000))
    (tmp_path / 'samples.dat').write_bytes(b'SAMPLES')
    (tmp_path / 'instruments.dat').write_bytes(b'INSTRUMENTS')
    (tmp_path / 'song1.dat').write_bytes(b'SONG1')
    cdf = tmp_path / 'game.cdf'
    cdf.write_text(
        'ProSystem\nSuperGame\nCoretone Title\ngame.bin\nCORETONE\nsamples.dat\ninstruments.dat\nsong1.dat\n',
        encoding='utf-8',
    )

    assert a78.Atari7800CDF.file_match(cdf) == FormatMatch.FULL_MATCH
    rom = a78.Atari7800CDF(cdf)
    check_ids(rom, cdf.read_bytes())
    assert set(rom) == {'game.cdf', 'game.bin', 'samples.dat', 'instruments.dat', 'song1.dat'}
    assert {view.name: view.path for view in rom.match_views} == {name: tmp_path / name for name in rom}
    assert not any(view.derivations for view in rom.match_views)


@pytest.mark.parametrize('content', (
    'NotProSystem\nNormal\nTitle\ngame.bin\n',
    'ProSystem\nNormal\nTitle\n',
    'ProSystem\nNormal\nTitle\nmissing.bin\n',
    'ProSystem\nNormal\nTitle\ngame.bin\nUNKNOWN\n',
    'ProSystem\nNormal\nTitle\ngame.bin\nCORETONE\nsamples.dat\n',
    'ProSystem\nNormal\nTitle\n/abs/game.bin\n',
))
def test_cdf_rejected(content: str, tmp_path: Path) -> None:
    '''Malformed or incomplete CDF descriptors MUST NOT match.'''
    (tmp_path / 'game.bin').write_bytes(_a78_rom(16 * 1024, vector=0xc000))
    (tmp_path / 'samples.dat').write_bytes(b'SAMPLES')
    cdf = tmp_path / 'bad.cdf'
    cdf.write_text(content, encoding='utf-8')
    assert a78.Atari7800CDF.file_match(cdf) == FormatMatch.BAD_STRUCTURE


def test_a7800_cdf_edge_cases(tmp_path: Path) -> None:
    # Oversized CDF (> 64 KiB)
    big = tmp_path / 'big.cdf'
    big.write_bytes(b'ProSystem\n' + b'A' * (64 * 1024 + 10))
    assert a78.Atari7800CDF.file_match(big) is FormatMatch.BAD_STRUCTURE

    # Latin-1 title (non-UTF-8) + duplicate referenced file in CORETONE
    rom_file = tmp_path / 'game.bin'
    rom_file.write_bytes(bytes(0x4000))
    sfx = tmp_path / 'sfx.bin'
    sfx.write_bytes(b'sfx')
    latin = tmp_path / 'latin.cdf'
    latin.write_bytes(b'ProSystem\n16K\nCaf\xe9\ngame.bin\nCORETONE\nsfx.bin\nsfx.bin\n')
    cdf_rom = a78.Atari7800CDF(latin)
    assert cdf_rom.info['title'] == 'Café'

    # _convert_cdf_to_raw rejects non-Atari7800CDF
    raw_rom = a78.Atari7800Headerless(rom_file)
    with pytest.raises(TypeError, match='Expected Atari7800CDF'):
        a78._convert_cdf_to_raw(raw_rom, tmp_path / 'out.bin')


@pytest.mark.parametrize(('format_id', 'old', 'new', 'refresh'), (
    ('atari-7800-cdf', '0.2.0', '0.4.0', True),
    ('atari-7800-cdf', '0.3.0', '0.3.1', True),
    ('atari-7800-cdf', '0.4.0', '0.3.0', True),
    ('atari-7800-cdf', '0.4.0', '0.5.0', False),
    ('atari-7800-a78', '0.3.0', '0.4.0', False),
))
def test_cdf_cache_action(format_id: str, old: str, new: str, refresh: bool) -> None:
    '''CDF descriptors MUST be hashed again for the release that gives them a libretro ID.'''
    from frit.core.formats import _Atari7800Plugin
    from frit.core.plugin import ROMInfoCacheAction

    expected = ROMInfoCacheAction.REFRESH_ALL if refresh else ROMInfoCacheAction.KEEP
    assert _Atari7800Plugin(None).rom_info_cache_action(format_id, old, new) is expected
