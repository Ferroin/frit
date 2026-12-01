# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Intellicart and Cuttle Cart 3 images are segments of a ROM with their addresses, followed by tables mapping the cartridge.

   The only documentation of the format is the source of jzIntv, which writes images in icartrom_genrom() and
   reads them in icartrom_decode(), including the auto-baud bytes of the Intellicart (0xA8) and the standard (0x41)
   and advanced (0x61) modes of the Cuttle Cart 3, the layout of the segments and of the attribute and fine address
   tables, and the CRC-16 (CCITT polynomial, initial value 0xFFFF, not reflected) used for both:
   https://github.com/lutris/jzintv/blob/master/icart/icartrom.c
   https://github.com/lutris/jzintv/blob/master/icart/icartrom.h
   https://github.com/lutris/jzintv/blob/master/misc/crc16.c

   RetroAchievements identifies Intellivision cartridges by the MD5 of the whole file:
   https://docs.retroachievements.org/developer-docs/game-identification.html
'''

from typing import TYPE_CHECKING
lazy from io import BytesIO

import pytest

from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.formats.mattel import CuttleCart3, CuttleCart3Header, Intellicart, IntellicartHeader, Intellivision
lazy from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


def _crc16(data: bytes) -> int:
    '''Bitwise CRC-16 with the CCITT polynomial and an initial value of 0xFFFF, as in crc16.c of jzIntv.'''
    crc = 0xffff

    for byte in data:
        crc ^= byte << 8

        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021 if crc & 0x8000 else crc << 1) & 0xffff

    return crc


def _segment(first: int, last: int, *, crc: int | None = None) -> bytes:
    '''Build a segment covering the 256 word pages from `first` to `last`, with a correct CRC-16 unless given.'''
    words = 0x100 * (last - first + 1)
    data = bytes((first, last)) + bytes(index * 7 % 251 & 0x03 if index % 2 == 0 else index % 251 for index in range(2 * words))

    return data + (_crc16(data) if crc is None else crc).to_bytes(2, 'big')


def _tables(blocks: dict[int, tuple[int, int, int]], *, crc: int | None = None) -> bytes:
    '''Build the attribute and fine address tables from attributes and page ranges of 2048 word blocks, as in icartrom_genrom().'''
    attrs = [0] * 32
    fine = [0] * 32

    for block, (attr, lo, hi) in blocks.items():
        attrs[block] = attr
        fine[block] = (lo << 4) | (hi - 1)

    data = bytes(attrs[i * 2] | (attrs[i * 2 + 1] << 4) for i in range(16))
    data += bytes(fine[i * 2 + j] for j in range(2) for i in range(16))

    return data + (_crc16(data) if crc is None else crc).to_bytes(2, 'big')


_SEGMENTS: Final = (_segment(0x50, 0x5f), _segment(0xd0, 0xd0))
_BLOCKS: Final = {0x0a: (0x1, 0, 8), 0x0b: (0x1, 0, 8), 0x1a: (0xb, 0, 1)}


def _build_image(
    *,
    baud: int = 0xa8,
    count: int | None = None,
    complement: int | None = None,
    segments: tuple[bytes, ...] = _SEGMENTS,
    tables: bytes | None = None,
    extra: bytes = b'',
) -> bytes:
    '''Build a synthetic image, computing the segment count and its complement unless given.'''
    count = len(segments) if count is None else count
    complement = count ^ 0xff if complement is None else complement

    return bytes((baud, count, complement)) + b''.join(segments) + (_tables(_BLOCKS) if tables is None else tables) + extra


def test_header_fields() -> None:
    '''The segments and the memory map MUST be read from the data following the header.'''
    header = IntellicartHeader(BytesIO(_build_image()))
    assert len(header.raw) == 3
    assert header['Segment Count'].value == 2
    assert header['Segments'].value == ['$5000-$5FFF', '$D000-$D0FF']
    assert header['Memory Map'].value == ['$5000-$57FF R', '$5800-$5FFF R', '$D000-$D0FF RWB']
    assert all(map(lambda x: header[x].valid, header))


def test_memory_map_attributes() -> None:
    '''Every attribute flag and fine address range MUST be decoded from the nibble and byte of its block.'''
    blocks = {0x00: (0xf, 2, 5), 0x01: (0x4, 7, 8), 0x1f: (0x2, 0, 1), 0x1e: (0x0, 0, 8)}
    header = IntellicartHeader(BytesIO(_build_image(segments=(), tables=_tables(blocks))))
    assert header['Memory Map'].value == ['$0200-$04FF RWNB', '$0F00-$0FFF N', '$F800-$F8FF W']
    assert header['Memory Map'].valid is True


@pytest.mark.parametrize('ext, expected', (('.rom', FormatMatch.FULL_MATCH), ('.bin', FormatMatch.STRUCTURE_MATCH)))
@pytest.mark.parametrize('segments, extra', (
    (_SEGMENTS, b''),
    (_SEGMENTS, b'\x01\x05\x00\x00tag data'),
    ((), b''),
))
def test_intellicart_detection(ext: str, expected: FormatMatch, segments: tuple[bytes, ...], extra: bytes, tmp_path: Path) -> None:
    '''Intellicart images MUST be detected by their header, ignoring data after the tables.'''
    path = tmp_path / f'game{ext}'
    path.write_bytes(_build_image(segments=segments, extra=extra))
    assert Intellicart.file_match(path) == expected
    assert CuttleCart3.file_match(path) == FormatMatch.BAD_STRUCTURE
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (Intellicart,)
    rom = Intellicart(path)
    assert rom.hashes['retroachievements_hash'] == rom.hashes['md5']
    assert rom.hashes['libretro_crc'] == f'{str(rom.hashes["crc32"]).upper()}|crc'


@pytest.mark.parametrize('baud, mode', ((0x41, 'Standard'), (0x61, 'Advanced')))
def test_cuttle_cart_3_detection(baud: int, mode: str, tmp_path: Path) -> None:
    '''Cuttle Cart 3 images MUST be detected by their header, and report the mode given by the auto-baud byte.'''
    path = tmp_path / 'game.rom'
    data = _build_image(baud=baud)
    path.write_bytes(data)
    assert CuttleCart3.file_match(path) == FormatMatch.FULL_MATCH
    assert Intellicart.file_match(path) == FormatMatch.BAD_STRUCTURE
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (CuttleCart3,)
    rom = CuttleCart3(path)
    # rcheevos hashes Intellivision images as a whole file, and RetroArch identifies them by the CRC32 of the file.
    check_ids(rom, data, ra_data=data)
    header = rom.headers[CuttleCart3Header.META.name]
    assert header['Mode'].value == mode
    assert header['Segments'].value == ['$5000-$5FFF', '$D000-$D0FF']


def test_not_raw_dump(tmp_path: Path) -> None:
    '''Images MUST NOT be matched as raw cartridge dumps beyond their extension.'''
    path = tmp_path / 'game.bin'
    path.write_bytes(_build_image())
    assert Intellivision.file_match(path) < FormatMatch.HEURISTIC_MATCH


@pytest.mark.parametrize('baud, count, complement', (
    (0x00, None, None),
    (0x21, None, None),
    (0xa8, 2, 0xfc),
    (0xa8, 2, 0x02),
))
def test_bad_header(baud: int, count: int | None, complement: int | None, tmp_path: Path) -> None:
    '''Files without a known auto-baud byte, or whose segment count does not match its complement, MUST NOT match.'''
    path = tmp_path / 'game.rom'
    path.write_bytes(_build_image(baud=baud, count=count, complement=complement))
    assert Intellicart.file_match(path) == FormatMatch.BAD_STRUCTURE
    assert CuttleCart3.file_match(path) == FormatMatch.BAD_STRUCTURE


def test_too_small() -> None:
    '''Files too small to hold the header and the tables MUST NOT match.'''
    assert 52 not in Intellicart.META.file_size
    assert 53 in Intellicart.META.file_size
    assert 52 not in CuttleCart3.META.file_size


@pytest.mark.parametrize('image, entry, value', (
    (_build_image(segments=(_segment(0x50, 0x5f, crc=0), _SEGMENTS[1])), 'Segments', ['$5000-$5FFF', '$D000-$D0FF']),
    (_build_image(segments=(_SEGMENTS[0], _segment(0xd0, 0xd0, crc=0))), 'Segments', ['$5000-$5FFF', '$D000-$D0FF']),
    (_build_image(segments=(_SEGMENTS[0], b'\xd1\xd0')), 'Segments', ['$5000-$5FFF']),
    (_build_image(segments=(_SEGMENTS[0], b'\xd0')), 'Segments', ['$5000-$5FFF']),
    (_build_image(segments=(_SEGMENTS[0], _SEGMENTS[1][:-1])), 'Segments', ['$5000-$5FFF', '$D000-$D0FF']),
    (_build_image(count=3, complement=0xfc), 'Segments', ['$5000-$5FFF', '$D000-$D0FF']),
    (_build_image(tables=_tables(_BLOCKS, crc=0)), 'Memory Map', ['$5000-$57FF R', '$5800-$5FFF R', '$D000-$D0FF RWB']),
    (_build_image(tables=_tables(_BLOCKS)[:-1]), 'Memory Map', []),
    (_build_image(tables=_tables({0x05: (0x1, 6, 3)})), 'Memory Map', []),
))
def test_partial_match(image: bytes, entry: str, value: list[str], tmp_path: Path) -> None:
    '''Invalid segments or tables, or wrong CRC-16 values for either, MUST only be partial matches.'''
    path = tmp_path / 'game.rom'
    path.write_bytes(image)
    assert Intellicart.file_match(path) == FormatMatch.PARTIAL_STRUCTURE_MATCH
    data = Intellicart(path).headers[IntellicartHeader.META.name][entry]
    assert data.value == value
    assert data.valid is False


def test_segment_crc_does_not_hide_tables(tmp_path: Path) -> None:
    '''The tables MUST still be read and validated when a segment has a wrong CRC-16.'''
    path = tmp_path / 'game.rom'
    path.write_bytes(_build_image(segments=(_segment(0x50, 0x5f, crc=0),)))
    header = Intellicart(path).headers[IntellicartHeader.META.name]
    assert header['Segments'].valid is False
    assert header['Memory Map'].valid is True


def test_truncated_segments_hide_tables(tmp_path: Path) -> None:
    '''The tables MUST NOT be validated when the segments before them cannot be read.'''
    path = tmp_path / 'game.rom'
    path.write_bytes(_build_image(segments=(b'\x50',), tables=b''))
    header = Intellicart(path).headers[IntellicartHeader.META.name]
    assert header['Memory Map'].value == []
    assert header['Memory Map'].valid is None
