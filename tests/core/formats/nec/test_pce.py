# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''PC Engine, TurboGrafx-16, and SuperGrafx dumps are HuCard images with an optional copier header.

   Copier header detection by file size, and the RetroAchievements hash (rc_hash_pce):
   https://github.com/RetroAchievements/rcheevos/blob/master/src/rhash/hash_rom.c
   https://github.com/libretro/beetle-pce-libretro/blob/master/mednafen/pce/huc.cpp

   Layout of the generic Front Far East copier header, and its values for the Magic Griffin:
   https://archaic-ruins.lngn.net/features/damaged/consoles/swc3.htm

   Reset vector at physical address $001FFE in bank 0, the $E000-$FFFF window of the last mapping register, and the
   TAM instruction (opcode $53 with a bit mask of mapping registers):
   https://nakardo.github.io/emu-docs/PC%20Engine/hw.html
   https://www.cpcwiki.eu/imgs/9/97/HuC6280_-_CMOS_8-bit_Microprocessor_Hardware_Manual.pdf

   The libretro database identifies both kinds of dump by the CRC32 of the whole file.
'''

from typing import TYPE_CHECKING
lazy import hashlib

import pytest

from frit.core.formats.nec import PC_ENGINE, SUPERGRAFX, PCEngineHeadered, PCEngineRaw, SuperGrafxHeadered, SuperGrafxRaw
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.formats.nec.pce import HuCardRAHash
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from tests.helpers import canonical_files

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    from frit.core.rom.base import CompoundROMFormat
    from frit.core.rom.flat import FlatROM, HeaderROM

_HEADER_SIZE: Final = 0x200
_BANK_SIZE: Final = 0x2000

PCE_ROM: Final = '240pSuite.pce'

# Each entry is the file extension, the compound format, the headered format, and the headerless format.
_CONSOLES: Final = (
    ('.pce', PC_ENGINE, PCEngineHeadered, PCEngineRaw),
    ('.sgx', SUPERGRAFX, SuperGrafxHeadered, SuperGrafxRaw),
)


def _build_header(*, size: int = 0, file_id: bytes = b'\xaa\xbb', image_type: int = 0x02) -> bytes:
    '''Build a Front Far East copier header from the documented layout.'''
    raw = bytearray(_HEADER_SIZE)
    raw[0:0x2] = (size // 0x2000).to_bytes(2, 'little')
    raw[0x8:0xa] = file_id
    raw[0xa] = image_type

    return bytes(raw)


def _build_rom(size: int = 4 * _BANK_SIZE, *, vector: int = 0xe000, tams: int = 8) -> bytes:
    '''Build a synthetic card image with `tams` TAM instructions and the given reset vector in its first bank.'''
    data = bytearray(b'\xea') * size
    data[0:2 * tams] = b'\x53\x01' * tams
    data[0x1ffe:0x2000] = vector.to_bytes(2, 'little')

    return bytes(data)


@pytest.mark.romtest
def test_real_rom(get_test_data: Callable[[str], Path]) -> None:
    '''A real headerless dump MUST be a heuristic match that hashes as the whole file.'''
    path = get_test_data(PCE_ROM)
    assert PCEngineRaw.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert PCEngineHeadered.file_match(path) == FormatMatch.INVALID
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (PCEngineRaw,)
    rom = PC_ENGINE(path)
    assert isinstance(rom, PCEngineRaw)
    assert rom.hashes['retroachievements_hash'] == rom.hashes['md5']
    assert rom.hashes['libretro_crc'] == f'{rom.hashes["crc32"]}|crc'


@pytest.mark.romtest
def test_real_rom_with_header(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''A real dump behind a copier header MUST be detected as headered and hash without the header.'''
    payload = get_test_data(PCE_ROM).read_bytes()
    path = tmp_path / 'headered.pce'
    path.write_bytes(_build_header(size=len(payload)) + payload)
    assert PCEngineHeadered.file_match(path) == FormatMatch.FULL_MATCH
    assert PCEngineRaw.file_match(path) == FormatMatch.INVALID
    rom = PC_ENGINE(path)
    assert isinstance(rom, PCEngineHeadered)
    assert rom.copier_header['ROM Size'].value == len(payload)
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(payload, usedforsecurity=False).hexdigest()


@pytest.mark.parametrize('ext, compound, headered, raw', _CONSOLES)
@pytest.mark.parametrize('vector', (0xe000, 0xf123, 0xffff))
def test_headerless_heuristic(
    ext: str, compound: CompoundROMFormat, headered: type[HeaderROM], raw: type[FlatROM], vector: int, tmp_path: Path,
) -> None:
    '''Headerless dumps that reset into their first bank and map memory MUST be heuristic matches.'''
    path = tmp_path / f'game{ext}'
    path.write_bytes(_build_rom(vector=vector, tams=6))
    assert raw.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert headered.file_match(path) == FormatMatch.INVALID
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (raw,)
    assert isinstance(compound(path), raw)


@pytest.mark.parametrize('ext, compound, headered, raw', _CONSOLES)
@pytest.mark.parametrize('vector, tams', (
    (0xdfff, 8),  # reset vector below the first bank
    (0xe000, 5),  # too few mapping instructions
    (0xe000, 0),  # no mapping instructions
))
def test_headerless_heuristic_rejected(
    ext: str, compound: CompoundROMFormat, headered: type[HeaderROM], raw: type[FlatROM], vector: int, tams: int, tmp_path: Path,
) -> None:
    '''Headerless dumps failing any heuristic check MUST only match by extension.'''
    path = tmp_path / f'game{ext}'
    path.write_bytes(_build_rom(vector=vector, tams=tams))
    assert raw.file_match(path) == FormatMatch.EXTENSION_MATCH
    assert isinstance(compound(path), raw)


def test_mapping_instructions_outside_first_bank(tmp_path: Path) -> None:
    '''Mapping instructions outside the first 8 KiB MUST NOT count towards a heuristic match.'''
    data = bytearray(_build_rom(tams=0))
    data[_BANK_SIZE:_BANK_SIZE + 0x10] = b'\x53\x01' * 8
    path = tmp_path / 'game.pce'
    path.write_bytes(data)
    assert PCEngineRaw.file_match(path) == FormatMatch.EXTENSION_MATCH


@pytest.mark.parametrize('ext, compound, headered, raw', _CONSOLES)
@pytest.mark.parametrize('header, expected', (
    (_build_header(size=4 * _BANK_SIZE), FormatMatch.FULL_MATCH),
    (bytes(_HEADER_SIZE), FormatMatch.HEURISTIC_MATCH),
    (b'\xa5' * _HEADER_SIZE, FormatMatch.HEURISTIC_MATCH),
))
def test_headered_detection(
    ext: str, compound: CompoundROMFormat, headered: type[HeaderROM], raw: type[FlatROM], header: bytes, expected: FormatMatch,
    tmp_path: Path,
) -> None:
    '''A file 512 bytes over a whole number of kibibytes MUST be headered, whatever the header holds.

       Only a Front Far East header confirms the structure; otherwise the data after the header is checked heuristically.'''
    payload = _build_rom()
    path = tmp_path / f'game{ext}'
    path.write_bytes(header + payload)
    assert headered.file_match(path) == expected
    assert raw.file_match(path) == FormatMatch.INVALID
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (headered,)
    rom = compound(path)
    assert isinstance(rom, headered)
    assert rom['data'].size == len(payload)
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(payload, usedforsecurity=False).hexdigest()


@pytest.mark.parametrize('ext, compound, headered, raw', _CONSOLES)
def test_headered_unrecognized_contents(
    ext: str, compound: CompoundROMFormat, headered: type[HeaderROM], raw: type[FlatROM], tmp_path: Path,
) -> None:
    '''Data after a header without the Front Far East identifier that fails the heuristic MUST match by extension only.'''
    path = tmp_path / f'game{ext}'
    path.write_bytes(bytes(_HEADER_SIZE + 4 * _BANK_SIZE))
    assert headered.file_match(path) == FormatMatch.EXTENSION_MATCH
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (headered,)


@pytest.mark.parametrize('header, expected', (
    (bytes(_HEADER_SIZE), FormatMatch.NO_MATCH),
    (_build_header(size=4 * _BANK_SIZE), FormatMatch.STRUCTURE_MATCH),
))
def test_headered_other_extension(header: bytes, expected: FormatMatch, tmp_path: Path) -> None:
    '''Only a Front Far East header MUST let a file with another extension match as headered.

       Any file 512 bytes over a whole number of kibibytes would otherwise match both consoles equally well.'''
    path = tmp_path / 'game.a26'
    path.write_bytes(header + _build_rom())
    assert PCEngineHeadered.file_match(path) == expected
    assert SuperGrafxHeadered.file_match(path) == expected


@pytest.mark.parametrize('ext, compound, headered, raw', _CONSOLES)
@pytest.mark.parametrize('size', (_BANK_SIZE + 0x100, _BANK_SIZE + 0x300, _BANK_SIZE - 0x400, 0x200 + _BANK_SIZE - 0x400))
def test_invalid_sizes(
    ext: str, compound: CompoundROMFormat, headered: type[HeaderROM], raw: type[FlatROM], size: int, tmp_path: Path,
) -> None:
    '''Files that are too small, or neither a whole number of kibibytes nor 512 bytes more, MUST be invalid.'''
    path = tmp_path / f'game{ext}'
    path.write_bytes(bytes(size))
    assert headered.file_match(path) == FormatMatch.INVALID
    assert raw.file_match(path) == FormatMatch.INVALID


def test_wrong_extension(tmp_path: Path) -> None:
    '''The two consoles MUST only be told apart by file extension.'''
    path = tmp_path / 'game.sgx'
    path.write_bytes(_build_rom())
    assert PCEngineRaw.file_match(path) < FormatMatch.EXTENSION_MATCH
    assert SuperGrafxRaw.file_match(path) == FormatMatch.HEURISTIC_MATCH


@pytest.mark.parametrize('image_type, expected', (
    (0x02, 'Magic Griffin image'),
    (0x03, 'Magic Griffin save RAM'),
    (0x04, 'Unknown (0x04)'),
))
def test_ffe_header_fields(image_type: int, expected: str, tmp_path: Path) -> None:
    '''A Front Far East header MUST report its image type and its size in units of 8 KiB.'''
    path = tmp_path / 'game.pce'
    path.write_bytes(_build_header(size=0x6_0000, image_type=image_type) + _build_rom())
    header = PCEngineHeadered(path).copier_header
    assert header['Front Far East Header'].value is True
    assert header['Image Type'].value == expected
    assert header['ROM Size'].value == 0x6_0000


@pytest.mark.parametrize('file_id', (b'\0\0', b'\xaa\0', b'\xbb\xaa'))
def test_other_header_fields(file_id: bytes, tmp_path: Path) -> None:
    '''A header without the Front Far East file identifier MUST NOT report image type or size.'''
    path = tmp_path / 'game.pce'
    path.write_bytes(_build_header(size=0x6_0000, file_id=file_id) + _build_rom())
    header = PCEngineHeadered(path).copier_header
    assert header['Front Far East Header'].value is False
    assert header['Image Type'].value is None
    assert header['ROM Size'].value is None


@pytest.mark.parametrize('ext, compound, headered, raw', _CONSOLES)
def test_raw_conversion(ext: str, compound: CompoundROMFormat, headered: type[HeaderROM], raw: type[FlatROM], tmp_path: Path) -> None:
    '''Converting a headered dump to a headerless one MUST strip the 512 byte header.'''
    payload = _build_rom()
    source = tmp_path / f'source{ext}'
    source.write_bytes(_build_header() + payload)
    target = tmp_path / f'target{ext}'
    raw.convert(headered(source), target)
    assert target.read_bytes() == payload


@pytest.mark.parametrize('chunk', (1, 0x1ff, 0x200, 0x201, 0x1000))
@pytest.mark.parametrize('header', (b'', b'H' * _HEADER_SIZE))
def test_ra_hash_chunking(chunk: int, header: bytes) -> None:
    '''The RetroAchievements hash MUST skip exactly the header however the data is split up.'''
    payload = bytes(map(lambda x: (x * 7 + 3) & 0xff, range(0x800)))
    data = header + payload
    state = HuCardRAHash()

    for offset in range(0, len(data), chunk):
        state.update(data[offset:offset + chunk])

    assert state.value == hashlib.md5(payload, usedforsecurity=False).hexdigest()


@pytest.mark.parametrize('ext, compound, headered, raw', _CONSOLES)
@pytest.mark.parametrize('with_header', (False, True))
def test_ids(
    ext: str, compound: CompoundROMFormat, headered: type[HeaderROM], raw: type[FlatROM], with_header: bool, tmp_path: Path,
) -> None:
    '''rc_hash_pce() ignores the 512 bytes past a multiple of 8 KiB for both consoles, which RetroAchievements groups
       together, and RetroArch identifies the cards by the CRC32 of the whole file.'''
    payload = _build_rom()
    data = _build_header(size=len(payload)) + payload if with_header else payload
    path = tmp_path / f'game{ext}'
    path.write_bytes(data)
    rom = compound(path)
    assert type(rom) is (headered if with_header else raw)
    check_ids(rom, data, ra_data=payload)


@pytest.mark.parametrize(('extension', 'compound', 'headered', 'headerless'), _CONSOLES)
def test_canonical_data(
    extension: str, compound: object, headered: type[FlatROM], headerless: type[FlatROM], tmp_path: Path,
) -> None:
    '''The canonical data MUST be the card without the copier header, and MUST NOT be given for a card without one.'''
    data = _build_rom()
    path = tmp_path / f'game{extension}'
    path.write_bytes(_build_header(size=len(data)) + data)
    assert canonical_files(headered(path)) == {extension: data}
    path.write_bytes(data)
    assert canonical_files(headerless(path)) is None
