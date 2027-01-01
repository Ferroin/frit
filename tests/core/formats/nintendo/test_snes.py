# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.nintendo.snes'''

from typing import TYPE_CHECKING
lazy import hashlib
lazy import zlib

lazy from io import BytesIO
lazy from zipfile import ZipFile

import pytest

from frit.core.formats.nintendo import snes
from tests.upstream_ids import check_ids
lazy from frit.core.formats.nintendo.snes import SNES, SNESHeadered, SNESRaw
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.format import FormatMatch
lazy from tests.helpers import canonical_files

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    from tests.core.formats.conftest import HeaderFactory

SNES_SWC_ROMS: Final = ('synthetic-header.swc',)

SNES_RAW_ROMS: Final[tuple[str]] = (
    '240pSuite.sfc',
)

SNES_ROMS: Final = SNES_SWC_ROMS + SNES_RAW_ROMS


@pytest.fixture
def get_test_data(get_test_data: Callable[[str], Path], tmp_path: Path) -> Callable[[str], Path]:
    '''Wrap the bundled homebrew in a synthetic SWC header documented by Fullsnes.

       https://problemkaputt.de/fullsnes.htm#snescartcopierheaders
    '''
    def get_rom(name: str) -> Path:
        if name not in SNES_SWC_ROMS:
            return get_test_data(name)

        payload = get_test_data('240pSuite.sfc').read_bytes()
        header = bytearray(0x200)
        header[0:0x2] = (len(payload) // 0x2000).to_bytes(2, 'little')
        header[0x8:0xa] = b'\xaa\xbb'
        header[0xa] = 0x04
        path = tmp_path / name
        path.write_bytes(header + payload)
        return path

    return get_rom


@pytest.mark.romtest
@pytest.mark.parametrize('n', SNES_ROMS)
def test_SNES_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that SNES.file_match() identifies valid ROMs.'''
    assert SNES.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', SNES_ROMS)
def test_SNES_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating SNES ROM instances works.'''
    SNES(get_test_data(n))


@pytest.mark.romtest
@pytest.mark.parametrize('n', SNES_SWC_ROMS)
def test_SNESHeadered_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that SNESHeadered.file_match() identifies valid ROMs.'''
    assert SNESHeadered.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', SNES_SWC_ROMS)
def test_SNESHeadered_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating SNESHeadered ROM instances works.'''
    path = get_test_data(n)
    rom = SNESHeadered(path)
    header = rom.copier_header
    assert len(header.raw) == 0x200
    assert header.fields['File ID Code'] == b'\xaa\xbb'
    assert header['File ID Type'].value == 0x04
    assert header['Reported ROM Size'].value == len(path.read_bytes()) - 0x200
    assert header['External Cartridge Memory Image'].value is False
    assert rom['data'].size == len(path.read_bytes()) - 0x200
    assert rom['data'].read() == path.read_bytes()[0x200:]
    assert canonical_files(rom) == {'.sfc': path.read_bytes()[0x200:]}
    # rc_hash_snes() ignores the 512 bytes past a multiple of 8 KiB, and RetroArch's scanner CRCs the whole file.
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(path.read_bytes()[0x200:], usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(path.read_bytes()):08X}|crc'


@pytest.mark.romtest
@pytest.mark.parametrize('n', SNES_RAW_ROMS)
def test_SNESRaw_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that SNESRaw.file_match() identifies valid ROMs.'''
    assert SNESRaw.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', SNES_RAW_ROMS)
def test_SNESRaw_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating SNESRaw ROM instances works and that their IDs match rcheevos and RetroArch.'''
    path = get_test_data(n)
    rom = SNESRaw(path)
    data = path.read_bytes()
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(data, usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(data):08X}|crc'


@pytest.mark.romtest
@pytest.mark.parametrize('offset, replacement', ((0x8, b'XX'), (0xa, b'\0')))
def test_SNESHeadered_rejects_invalid_copier_header(
    offset: int, replacement: bytes, get_test_data: Callable[[str], Path], tmp_path: Path,
) -> None:
    '''SWC detection MUST require the documented file identifier and program type.'''
    data = bytearray(get_test_data(SNES_SWC_ROMS[0]).read_bytes())
    data[offset:offset + len(replacement)] = replacement
    path = tmp_path / 'invalid.swc'
    path.write_bytes(data)
    assert SNESHeadered.file_match(path) == FormatMatch.BAD_STRUCTURE


# Cartridge layout, mapper and chipset tables: https://problemkaputt.de/fullsnes.htm
@pytest.mark.parametrize('size, expected', (
    (4, (0, 1, 2, 3)),
    (6, (0, 1, 2, 3, 4, 5, 4, 5)),
    (7, (0, 1, 2, 3, 4, 5, 6, 0)),
))
def test_checksum_mirroring(size: int, expected: tuple[int, ...]) -> None:
    '''Non-power-of-two ROM tails MUST be padded and mirrored to the next addressable size.'''
    assert snes._mirrored_sum(memoryview(bytes(range(size)))) == sum(expected)


@pytest.mark.parametrize('size, header_offset, copier, expected', (
    (0x8000, 0x7fb0, False, 0x1fe),
    (0x8200, 0x81b0, True, 0x1fe),
    (0x500000, 0x40ffb0, False, (4 * 0x1fe) & 0xffff),
    (0x500200, 0x4101b0, True, (4 * 0x1fe) & 0xffff),
))
def test_checksum_header_normalization(size: int, header_offset: int, copier: bool, expected: int) -> None:
    '''The stored checksum words MUST be normalized wherever the header appears in the mirrored data, with copier headers skipped.'''
    data = bytearray(size)
    data[header_offset + 44:header_offset + 48] = b'\x12\x34\x56\x78'

    if copier:
        data[:0x200] = b'\xaa' * 0x200

    assert snes.snes_checksum(bytes(data), header_offset) == expected


@pytest.mark.parametrize('code, expected', ((0, 32768), (1, 8192), (2, 2048), (3, 0)))
def test_swc_sram_sizes(code: int, expected: int, header_factory: HeaderFactory) -> None:
    '''SWC SRAM size bits MUST decode in descending size order.'''
    header = header_factory(frozendict({'SWC Emulation Mode': frozendict({'Emulated SRAM Size': code})}))
    assert snes._parse_swc_sram_size(header) == expected


def _map_mode_fields(raw: int) -> frozendict[str, frozendict[str, int | bool]]:
    '''Split a raw ROM speed and map mode byte into the header subfields.'''
    return frozendict({'ROM Speed & Map Mode': frozendict({
        'Fixed Value': raw >> 5,
        'ROM Speed': bool(raw & 0x10),
        'Map Mode': raw & 0x0f,
    })})


# Documented map mode values follow https://problemkaputt.de/fullsnes.htm. Treating other ASCII characters as LoROM is not
# documented there, so those cases follow the implementation.
@pytest.mark.parametrize('raw, mode, offset', (
    (0x20, snes.SNESMapMode.LoROM, 0x7fb0),
    (0x30, snes.SNESMapMode.LoROM, 0x7fb0),
    (0x21, snes.SNESMapMode.HiROM, 0xffb0),
    (0x31, snes.SNESMapMode.HiROM, 0xffb0),
    (0x22, snes.SNESMapMode.SDD1, 0x7fb0),
    (0x32, snes.SNESMapMode.SDD1, 0x81b0),
    (0x23, snes.SNESMapMode.SA1, 0x7fb0),
    (0x25, snes.SNESMapMode.ExHiROM, 0x40ffb0),
    (0x2a, snes.SNESMapMode.SPC7110, 0xffb0),
    (0x3a, snes.SNESMapMode.SPC7110, 0x101b0),
    (0x53, snes.SNESMapMode.LoROM, 0x7fb0),
    (0x44, snes.SNESMapMode.LoROM, 0x81b0),
    (0x24, snes.SNESMapMode.LoROM, 0x7fb0),
))
def test_map_modes(raw: int, mode: snes.SNESMapMode, offset: int, header_factory: HeaderFactory) -> None:
    '''Map-mode values MUST agree with the location of the internal cartridge header.'''
    fields = _map_mode_fields(raw)
    header = header_factory(fields, offset=offset)
    assert snes._parse_snes_map_mode(header) is mode
    assert snes._validate_snes_map_mode(mode, header, BytesIO())[0] is True
    assert snes._validate_snes_map_mode(mode, header_factory(fields, offset=0x1234), BytesIO())[0] is False


@pytest.mark.parametrize('raw', (0x53, 0x44, 0x24))
def test_ascii_map_mode_requires_lorom_location(raw: int, header_factory: HeaderFactory) -> None:
    '''ASCII characters in the map mode byte MUST only be accepted at the LoROM header locations.'''
    for offset in (0xffb0, 0x101b0, 0x40ffb0, 0x4101b0):
        header = header_factory(_map_mode_fields(raw), offset=offset)
        assert snes._validate_snes_map_mode(snes._parse_snes_map_mode(header), header, BytesIO())[0] is False


@pytest.mark.parametrize('raw', (0x00, 0x1f, 0x7f, 0x80, 0xff))
def test_unknown_map_modes(raw: int, header_factory: HeaderFactory) -> None:
    '''Map mode bytes that are neither documented values nor printable ASCII MUST be unknown and fail validation.'''
    header = header_factory(_map_mode_fields(raw), offset=0x7fb0)
    assert snes._parse_snes_map_mode(header) is snes.SNESMapMode.UNKNOWN
    assert snes._validate_snes_map_mode(snes.SNESMapMode.UNKNOWN, header, BytesIO())[0] is False


@pytest.mark.parametrize('code, flags', (
    (0, snes.SNESChipset.ROM),
    (1, snes.SNESChipset.ROM | snes.SNESChipset.RAM),
    (2, snes.SNESChipset.ROM | snes.SNESChipset.RAM | snes.SNESChipset.BATTERY),
    (3, snes.SNESChipset.ROM | snes.SNESChipset.DSP),
    (20, snes.SNESChipset.ROM | snes.SNESChipset.RAM | snes.SNESChipset.SUPERFX),
    (0x1a, snes.SNESChipset.ROM | snes.SNESChipset.RAM | snes.SNESChipset.BATTERY | snes.SNESChipset.SUPERFX),
    (0x32, snes.SNESChipset.ROM | snes.SNESChipset.RAM | snes.SNESChipset.BATTERY | snes.SNESChipset.SA1),
    (37, snes.SNESChipset.ROM | snes.SNESChipset.RAM | snes.SNESChipset.BATTERY | snes.SNESChipset.OBC1),
    (54, snes.SNESChipset.ROM | snes.SNESChipset.BATTERY | snes.SNESChipset.SA1),
    (67, snes.SNESChipset.ROM | snes.SNESChipset.SDD1),
    (83, snes.SNESChipset.ROM | snes.SNESChipset.SRTC),
    (227, snes.SNESChipset.ROM | snes.SNESChipset.OTHER),
    (99, snes.SNESChipset.UNKNOWN),
    (7, snes.SNESChipset.UNKNOWN),
))
def test_chipsets(code: int, flags: snes.SNESChipset, header_factory: HeaderFactory) -> None:
    '''Chipset codes MUST retain ROM, RAM, battery, and coprocessor distinctions.'''
    assert snes._parse_snes_chipset(header_factory(frozendict({'Chipset': code}))) == flags
    assert str(flags)


def test_rtc_chipset(header_factory: HeaderFactory) -> None:
    '''Chipset x9h MUST indicate RAM, battery, and an RTC-4513 alongside the coprocessor, such as F9h for SPC7110 carts.'''
    header = header_factory(frozendict({'Chipset': 0xf9, 'Chipset Subtype': 0}))
    flags = snes._parse_snes_chipset(header)
    assert flags == (snes.SNESChipset.ROM | snes.SNESChipset.RAM | snes.SNESChipset.BATTERY | snes.SNESChipset.SPC7110 |
                     snes.SNESChipset.RTC4513)
    assert str(flags) == 'ROM + RAM + Battery + SPC7110 + RTC-4513'


@pytest.mark.parametrize('subtype, flag', (
    (0, snes.SNESChipset.SPC7110),
    (1, snes.SNESChipset.ST010),
    (2, snes.SNESChipset.ST018),
    (0x10, snes.SNESChipset.CX4),
    (3, snes.SNESChipset.UNKNOWN_COPROCESSOR),
    (255, snes.SNESChipset.UNKNOWN_COPROCESSOR),
))
def test_extended_chipsets(subtype: int, flag: snes.SNESChipset, header_factory: HeaderFactory) -> None:
    '''Extended chipset codes MUST select the specified coprocessor without losing base flags.'''
    header = header_factory(frozendict({'Chipset': 0xf3, 'Chipset Subtype': subtype}))
    assert snes._parse_snes_chipset(header) == snes.SNESChipset.ROM | flag
    assert str(snes.SNESChipset.ROM | flag)


@pytest.mark.parametrize('code, expected', (
    (0, 'Japan'),
    (1, 'North America (USA and Canada)'),
    (2, 'All of Europe'),
    (3, 'Scandinavia'),
    (6, 'Europe (French only)'),
    (7, 'Dutch'),
    (8, 'Spanish'),
    (9, 'German'),
    (10, 'Italian'),
    (11, 'Chinese'),
    (13, 'Korean'),
    (14, 'Common'),
    (15, 'Canada'),
    (16, 'Brazil'),
    (17, 'Australia'),
    (18, 'Other Variation (X)'),
    (19, 'Other Variation (Y)'),
    (20, 'Other Variation (Z)'),
    (255, 'Unknown'),
))
def test_destinations(code: int, expected: str, header_factory: HeaderFactory) -> None:
    '''Destination codes MUST retain their documented region labels.'''
    assert snes._parse_snes_destination_code(header_factory(frozendict({'Destination Code': code}))) == expected


@pytest.mark.parametrize('developer, maker, expected', (
    (1, b'XX', '1'),
    (51, b'AB', 'AB'),
    (51, b'\xff\xff', 'Unknown (0xffff)'),
    (51, b'\x00\x00', 'Unknown (0x0000)'),
))
def test_developer_codes(developer: int, maker: bytes, expected: str, header_factory: HeaderFactory) -> None:
    '''Extended maker strings MUST be printable ASCII, preserving raw bytes when unknown.'''
    assert snes._parse_snes_developer_id(header_factory(frozendict({'Developer ID': developer, 'Maker Code': maker}))) == expected


@pytest.mark.parametrize('extended', (False, True))
def test_extended_metadata(extended: bool, header_factory: HeaderFactory) -> None:
    '''Extra metadata MUST only be interpreted when the developer byte selects the extended header.'''
    header = header_factory(frozendict({
        'Developer ID': 51 if extended else 1,
        'Game Code': b'ABCD',
        'Expansion Flash Size': 3,
        'Expansion RAM Size': 2,
        'Interrupt Vectors': b'\x00' * 28 + b'4\x12\x00\x00',
    }))
    assert snes._parse_snes_game_code(header) == ('ABCD' if extended else None)
    assert snes._parse_snes_expansion_flash_size(header) == (8192 if extended else None)
    assert snes._parse_snes_expansion_ram_size(header) == (4096 if extended else None)
    assert snes._parse_snes_reset_vector(header) == 0x1234


@pytest.mark.parametrize('valid', (False, True))
def test_checksum_validation(valid: bool, header_factory: HeaderFactory) -> None:
    '''Checksum computation MUST normalize both stored checksum words before summing.'''
    source = BytesIO(b'\0' * 0x8000)
    source.seek(0x3)
    header = header_factory(frozendict({'ROM Checksum': 0x1fe}), offset=0x7fb0)
    assert snes.snes_checksum(source.getvalue(), 0x7fb0) == 0x1fe
    assert snes._validate_snes_checksum(0x1fe if valid else 0, header, source)[0] is valid
    assert snes._validate_snes_checksum_complement(0xfe01 if valid else 0, header, source)[0] is valid
    assert source.tell() == 0x3
    assert snes._validate_snes_rom_size(0x8000 if valid else 0x1000001, header, source)[0] is valid
    assert snes._validate_snes_rom_size(0x10000, header, BytesIO())[0] is False


# Valid entry points are documented as 8000h..FFFEh at https://problemkaputt.de/fullsnes.htm.
@pytest.mark.parametrize('vector, valid', (
    (0x7fff, False),
    (0x8000, True),
    (0xffbc, True),
    (0xffe0, True),
    (0xfff0, True),
    (0xfff2, True),
    (0xfffe, True),
    (0xffff, False),
))
def test_reset_vector_range(vector: int, valid: bool) -> None:
    '''Reset vectors MUST be accepted anywhere in the documented 0x8000-0xFFFE range, including the unused vector slots.'''
    assert snes._validate_snes_reset_vector(vector)[0] is valid


def test_rom_size_is_size_check() -> None:
    '''The SNES ROM size check MUST be a size check that does not prevent the header from matching.'''
    meta = next(filter(lambda x: x.name == 'ROM Size', snes.SNESCartHeader.META.data))
    assert meta.size_check is True
    assert meta.must_validate is False


@pytest.mark.romtest
def test_oversized_rom_still_matches(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''A ROM larger than its header reports, such as after an expanding patch, MUST still match.'''
    data = get_test_data(SNES_RAW_ROMS[0]).read_bytes()
    path = tmp_path / 'expanded.sfc'
    path.write_bytes(data * 3)
    rom = SNESRaw(path)
    assert rom.headers[snes.SNESCartHeader.META.name]['ROM Size'].valid is False
    assert SNESRaw.file_match(path) >= FormatMatch.PARTIAL_STRUCTURE_MATCH


def test_snes_minimum_sizes() -> None:
    from frit.core.formats.nintendo.snes import SNESHeadered, SNESRaw

    assert 0x8000 in SNESRaw.META.file_size
    assert 0x7fff not in SNESRaw.META.file_size
    assert 0x8200 in SNESHeadered.META.file_size
    assert 0x81ff not in SNESHeadered.META.file_size


def _game_doctor_header() -> bytes:
    # https://wiki.superfamicom.org/game-doctor
    return b'GAME DOCTOR SF 3\x80' + bytes(495)


def test_game_doctor_lorom(tmp_path: Path, get_test_data: Callable[[str], Path]) -> None:
    payload = get_test_data('240pSuite.sfc').read_bytes()
    path = tmp_path / 'linear.gd3'
    path.write_bytes(_game_doctor_header() + payload)
    target = tmp_path / 'linear.sfc'
    assert SNES.file_match(path) == FormatMatch.FULL_MATCH
    rom = snes.SNESGameDoctor(path)
    assert rom.copier_header['Copier ID'].value == 'GAME DOCTOR SF 3'
    assert canonical_files(rom) is None
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(payload, usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(path.read_bytes()):08X}|crc'
    SNESRaw.convert(rom, target)
    assert target.read_bytes() == payload


@pytest.mark.parametrize(('size', 'extended'), [(0x40000, False), (0x300000, False), (0x500000, True)])
def test_game_doctor_interleaved(size: int, extended: bool, tmp_path: Path) -> None:
    # HiROM stores each bank's upper halves before its lower halves. A 24 Mbit
    # dump stores upper halves of both regions before either set of lower halves.
    # ExHiROM stores the extra region ahead of the first 32 Mbit.
    bank = 0x8000
    raw = bytearray(b''.join(bytes([i]) * bank for i in range(size // bank)))
    offset = 0x40FFB0 if extended else 0xFFB0
    raw[offset:offset + 80] = bytes(80)
    raw[offset + 16:offset + 37] = b'INTERLEAVED TEST     '
    raw[offset + 37] = 0x25 if extended else 0x21
    raw[offset + 39] = (size - 1).bit_length() - 10
    raw[offset + 76:offset + 78] = b'\x00\x80'

    def halves(start: int, end: int, half: int) -> bytes:
        return b''.join(raw[i:i + bank] for i in range(start + half * bank, end, bank * 2))

    if extended:
        stored = (
            halves(0x400000, size, 1) + halves(0x400000, size, 0)
            + halves(0, 0x400000, 1) + halves(0, 0x400000, 0)
        )
    elif size == 0x300000:
        stored = halves(0, 0x200000, 1) + halves(0x200000, size, 1) + halves(0x200000, size, 0) + halves(0, 0x200000, 0)
    else:
        stored = halves(0, size, 1) + halves(0, size, 0)

    path = tmp_path / 'cartridge.gd7'
    path.write_bytes(_game_doctor_header() + stored)
    target = tmp_path / 'cartridge.sfc'
    assert snes.SNESGameDoctor.file_match(path) == FormatMatch.FULL_MATCH
    SNESRaw.convert(snes.SNESGameDoctor(path), target)
    assert target.read_bytes() == raw


def test_game_doctor_rejects_invalid_payload(tmp_path: Path) -> None:
    path = tmp_path / 'invalid.mgd'
    path.write_bytes(_game_doctor_header() + bytes(0x10000))
    assert snes.SNESGameDoctor.file_match(path) == FormatMatch.BAD_STRUCTURE


def test_bml_game_folder(tmp_path: Path, get_test_data: Callable[[str], Path]) -> None:
    folder = tmp_path / 'game.sfc'
    folder.mkdir()
    manifest = folder / 'manifest.bml'
    manifest.write_text('game\n  name: Test Game\n  board: TEST\n', encoding='utf-8')
    (folder / 'program.rom').write_bytes(get_test_data('240pSuite.sfc').read_bytes())
    (folder / 'data.rom').write_bytes(b'extra cartridge data')
    (folder / 'track-1.pcm').write_bytes(b'MSU1\x00\x00\x00\x00')
    (folder / 'save.ram').write_bytes(b'save game')
    assert (snes.SNESBML, FormatMatch.FULL_MATCH) in FORMAT_REGISTRY.detect_format(folder)
    assert snes.SNESBML.file_match(manifest) == FormatMatch.FULL_MATCH
    rom = snes.SNESBML(folder)
    # RetroArch does not list `.bml` in extension_to_file_type(), so it identifies the manifest and not the program data.
    check_ids(rom, manifest.read_bytes())
    check_ids(snes.SNESBML(manifest), manifest.read_bytes())
    assert rom.hashes['crc32'] is None
    assert rom.hashes['retroachievements_hash'] == 'Not Supported'
    # A folder load resolves to its manifest before the report formats paths.
    assert rom.info['path'] == manifest
    paths = rom.info['paths']
    assert isinstance(paths, dict)
    assert paths['primary_path'] == manifest
    assert paths['secondary_paths'] == tuple(path.relative_to(folder) for path in rom.secondary_paths)
    assert rom.primary_path == manifest
    assert set(rom) == {'manifest.bml', 'program.rom', 'data.rom', 'track-1.pcm'}
    assert {view.name: view.path for view in rom.match_views} == {name: folder / name for name in rom}
    assert not any(view.derivations for view in rom.match_views)
    assert rom['data.rom'].read() == b'extra cartridge data'
    assert rom.info['manifest'] == {'name': 'Test Game', 'board': 'TEST'}


def test_bml_game_archive(tmp_path: Path, get_test_data: Callable[[str], Path]) -> None:
    manifest = b'cartridge region=NTSC\n  rom name=program.rom\ninformation\n  title: Test Game\n'
    path = tmp_path / 'game.zip'
    with ZipFile(path, 'w') as archive:
        archive.writestr('game.sfc/manifest.bml', manifest)
        archive.writestr('game.sfc/program.rom', get_test_data('240pSuite.sfc').read_bytes())
        archive.writestr('game.sfc/dsp1.program.rom', b'firmware')
    assert (snes.SNESBML, FormatMatch.FULL_MATCH) in FORMAT_REGISTRY.detect_format(path)
    rom = snes.SNESBML(path)
    check_ids(rom, manifest)
    assert rom.primary_path == path / 'game.sfc' / 'manifest.bml'
    assert {view.path for view in rom.match_views} == {rom.primary_path, *rom.secondary_paths}
    assert rom['dsp1.program.rom'].read() == b'firmware'
    assert set(rom.hashes.components) == {'manifest.bml', 'program.rom', 'dsp1.program.rom'}


def test_bml_rejects_unrelated_or_missing_program(tmp_path: Path) -> None:
    manifest = tmp_path / 'manifest.bml'
    manifest.write_text('game\n  name: Unrelated\n', encoding='utf-8')
    assert snes.SNESBML.file_match(manifest) == FormatMatch.BAD_STRUCTURE

    (tmp_path / 'program.rom').write_bytes(bytes(0x8000))
    assert snes.SNESBML.file_match(tmp_path) == FormatMatch.BAD_STRUCTURE


def test_game_doctor_and_bml_edge_cases(tmp_path: Path, get_test_data: Callable[[str], Path]) -> None:
    # Game Doctor invalid payload size
    with pytest.raises(snes.BadHeader, match='Invalid Game Doctor SF payload size'):
        snes._gdsf_payload(BytesIO(_game_doctor_header() + b'\0' * 100))

    # Game Doctor linear HiROM (not interleaved) + info property
    hirom = bytearray(0x10000)
    offset = 0xFFB0
    hirom[offset + 16:offset + 37] = b'LINEAR HIROM TEST    '
    hirom[offset + 37] = 0x21
    hirom[offset + 39] = 6  # 64 KiB
    hirom[offset + 76:offset + 78] = b'\x00\x80'
    lin_path = tmp_path / 'linear_hirom.gd3'
    lin_path.write_bytes(_game_doctor_header() + bytes(hirom))
    lin_rom = snes.SNESGameDoctor(lin_path)
    headers = lin_rom.info['headers']
    assert isinstance(headers, dict)
    assert snes.SNESCartHeader.META.name in headers

    # Game Doctor oversized payload -> SIZE_MISMATCH
    payload = get_test_data('240pSuite.sfc').read_bytes()
    oversized = tmp_path / 'oversized.gd3'
    oversized.write_bytes(_game_doctor_header() + payload * 3)
    assert snes.SNESGameDoctor.file_match(oversized) is FormatMatch.SIZE_MISMATCH

    # BML secondary_paths
    folder = tmp_path / 'bml_ok.sfc'
    folder.mkdir()
    (folder / 'manifest.bml').write_text('game\n  name: Test\n  board: TEST\n', encoding='utf-8')
    (folder / 'program.rom').write_bytes(payload)
    bml_rom = snes.SNESBML(folder)
    assert bml_rom.secondary_paths == (folder / 'program.rom',)

    # BML wrong manifest filename
    other = tmp_path / 'other.bml'
    other.write_text('game\n  board: TEST\n', encoding='utf-8')
    with pytest.raises(snes.InvalidFormat, match='requires manifest.bml'):
        snes._snes_bml_components(other, ())

    # BML oversized manifest
    big_dir = tmp_path / 'big.sfc'
    big_dir.mkdir()
    (big_dir / 'manifest.bml').write_bytes(b'a' * (65536 + 10))
    (big_dir / 'program.rom').write_bytes(payload)
    assert snes.SNESBML.file_match(big_dir) is FormatMatch.BAD_STRUCTURE

    # BML unknown root node
    bad_root = tmp_path / 'bad_root.sfc'
    bad_root.mkdir()
    (bad_root / 'manifest.bml').write_text('unknown\n  name: x\n', encoding='utf-8')
    (bad_root / 'program.rom').write_bytes(payload)
    assert snes.SNESBML.file_match(bad_root) is FormatMatch.BAD_STRUCTURE

    # BML valid manifest but program.rom lacks SNES header
    bad_prog = tmp_path / 'bad_prog.sfc'
    bad_prog.mkdir()
    (bad_prog / 'manifest.bml').write_text('game\n  name: x\n  board: TEST\n', encoding='utf-8')
    (bad_prog / 'program.rom').write_bytes(bytes(0x8000))
    assert snes.SNESBML.file_match(bad_prog) is FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize(('format_id', 'old', 'new', 'refresh'), (
    ('super-nintendo-entertainment-system-bml', '0.2.0', '0.4.0', True),
    ('super-nintendo-entertainment-system-bml', '0.3.0', '0.3.1', True),
    ('super-nintendo-entertainment-system-bml', '0.4.0', '0.3.0', True),
    ('super-nintendo-entertainment-system-bml', '0.4.0', '0.5.0', False),
    ('super-nintendo-entertainment-system-raw', '0.3.0', '0.4.0', False),
))
def test_bml_cache_action(format_id: str, old: str, new: str, refresh: bool) -> None:
    '''Game folders MUST be hashed again for the release that gives them a libretro ID.'''
    from frit.core.formats import _SNESPlugin
    from frit.core.plugin import ROMInfoCacheAction

    expected = ROMInfoCacheAction.REFRESH_ALL if refresh else ROMInfoCacheAction.KEEP
    assert _SNESPlugin(None).rom_info_cache_action(format_id, old, new) is expected
