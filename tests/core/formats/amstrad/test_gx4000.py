# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Amstrad GX4000 / CPC Plus cartridge images in CPR format.

   The layout follows the CPR cartridge loaders of MAME (`amstrad_state::amstrad_plus_cartridge` in
   https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/mame/amstrad/amstrad_m.cpp) and
   libretro-cap32 (`cpr_load` in https://github.com/libretro/libretro-cap32/blob/master/cap32/cart.c): a RIFF file with
   the form type `AMS!`, whose chunks `cb00` through `cb31` (decimal bank numbers) hold 16 KiB cartridge banks loaded at
   0x4000 times the bank number; other chunks, such as `fmt `, are skipped; data beyond 16 KiB in a chunk is ignored,
   shorter chunks leave the rest of the bank zero, and odd-sized chunks are followed by a pad byte.

   The libretro database identifies CPR images by the CRC32 of the whole file, and RetroAchievements does not support
   the platform.'''

from typing import TYPE_CHECKING
lazy import zlib

lazy from io import BytesIO
lazy from threading import Thread

import pytest

from frit.core.formats.amstrad.gx4000 import BANK_SIZE
from frit.core.types.format import FormatMatch
lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.core.formats import REGISTRY
lazy from frit.core.formats.amstrad import GX4000CPR, CPRCartridgeImage, read_cpr
lazy from frit.core.rom.base import ROMMedia, ROMViewRole
lazy from frit.core.rom.riff import NotRIFF

if TYPE_CHECKING:
    from pathlib import Path


def chunk(chunk_id: bytes, data: bytes) -> bytes:
    '''Build a RIFF chunk, with a pad byte after odd-sized data.'''
    return chunk_id + len(data).to_bytes(4, 'little') + data + b'\0' * (len(data) & 1)


def cpr(*chunks: bytes, size_adjust: int = 0) -> bytes:
    '''Build a CPR image holding the chunks given.'''
    body = b'AMS!' + b''.join(chunks)
    return b'RIFF' + (len(body) + size_adjust).to_bytes(4, 'little') + body


def bank(number: int, fill: int | None = None, size: int = BANK_SIZE) -> bytes:
    '''Build a bank chunk filled with a value, the bank number by default.'''
    return chunk(f'cb{number:02d}'.encode('ascii'), bytes((number if fill is None else fill,)) * size)


def _write(tmp_path: Path, data: bytes, name: str = 'game.cpr') -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def test_full_image(tmp_path: Path) -> None:
    '''A full 512 KiB image MUST be detected, and its banks MUST make up the cartridge ROM in order.'''
    data = cpr(*(bank(n) for n in range(32)))
    path = _write(tmp_path, data)

    assert len(data) == 524556
    assert GX4000CPR.file_match(path) == FormatMatch.FULL_MATCH
    assert [c.META.id for c, _ in REGISTRY.detect_format(path)] == ['amstrad-gx4000-cpr']

    rom = GX4000CPR(path)
    assert rom.media == ROMMedia.CARTRIDGE
    assert isinstance(rom['data'], CPRCartridgeImage)
    assert rom['data'].size == 32 * BANK_SIZE
    assert rom['data'].read() == b''.join(bytes((n,)) * BANK_SIZE for n in range(32))
    assert rom.info['rom_size'] == 32 * BANK_SIZE
    assert rom.info['file_size'] == len(data)
    assert rom.info['cartridge_banks'] == tuple(range(32))
    assert rom.layout.problems == ()
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(data):08x}|crc'
    assert rom.hashes['retroachievements_hash'] == 'Not Supported'
    assert tuple((view.part, view.role) for view in rom.match_views) == (('raw', ROMViewRole.STORED), ('data', ROMViewRole.DERIVED))


def test_bank_placement(tmp_path: Path) -> None:
    '''Banks MUST be placed by the number in their chunk ID, and other chunks MUST be skipped.

       Missing banks and the rest of short banks MUST read as zeros, data beyond 16 KiB in a chunk MUST be ignored,
       and the pad byte after an odd-sized chunk MUST be skipped.'''
    data = cpr(
        chunk(b'fmt ', b'\0\0\0\0'),
        bank(2, 0x22, 3),
        bank(0, 0x11, BANK_SIZE + 0x10),
        chunk(b'note', b'abc'),
    )
    rom = GX4000CPR(_write(tmp_path, data))
    image = rom['data']

    assert rom.layout.problems == ()
    assert rom.info['cartridge_banks'] == (0, 2)
    assert image.size == 3 * BANK_SIZE
    assert image.read() == b'\x11' * BANK_SIZE + bytes(BANK_SIZE) + b'\x22' * 3 + bytes(BANK_SIZE - 3)


def test_image_seek_and_partial_reads(tmp_path: Path) -> None:
    '''Reads MUST cross bank boundaries and stop at the end, and seeking MUST behave as for other parts.'''
    image = GX4000CPR(_write(tmp_path, cpr(bank(0, 0xaa), bank(1, 0xbb))))['data']

    assert image.seek(BANK_SIZE - 2) == BANK_SIZE - 2
    assert image.read(4) == b'\xaa\xaa\xbb\xbb'
    assert image.tell() == BANK_SIZE + 2
    assert image.seek(-1, 2) == 2 * BANK_SIZE - 1
    assert image.read(10) == b'\xbb'
    assert image.read(10) == b''
    assert image.seek(5, 1) == 2 * BANK_SIZE + 5
    assert image.read() == b''
    assert image.tell() == 2 * BANK_SIZE + 5
    assert image.name == 'ROM data'

    with pytest.raises(ValueError, match='Negative'):
        image.seek(-1)

    with pytest.raises(ValueError, match='origin'):
        image.seek(0, 3)


def test_size_mismatch(tmp_path: Path) -> None:
    '''A RIFF size that does not match the file MUST be reported as a size mismatch.'''
    path = _write(tmp_path, cpr(bank(0)) + b'\0\0')

    assert GX4000CPR.file_match(path) == FormatMatch.SIZE_MISMATCH
    assert GX4000CPR(path).info['rom_size'] == BANK_SIZE


def test_truncated(tmp_path: Path) -> None:
    '''A truncated image MUST be a partial match, and the missing part of its last bank MUST read as zeros.'''
    path = _write(tmp_path, cpr(bank(0), bank(1))[:-0x100])
    rom = GX4000CPR(path)

    assert GX4000CPR.file_match(path) == FormatMatch.PARTIAL_STRUCTURE_MATCH
    assert rom.layout.banks[1].stored == BANK_SIZE - 0x100
    rom['data'].seek(2 * BANK_SIZE - 0x101)
    assert rom['data'].read() == b'\1' + bytes(0x100)


@pytest.mark.parametrize('chunks, problem', (
    ((bank(0), chunk(b'cb32', b'\0')), "Chunk 'cb32' at offset 0x4014 does not name a cartridge bank"),
    ((bank(0), chunk(b'cbx1', b'\0')), "Chunk 'cbx1' at offset 0x4014 does not name a cartridge bank"),
    ((bank(0), bank(0, 0xff)), "Chunk 'cb00' at offset 0x4014 repeats cartridge bank 0"),
    ((chunk(b'fmt ', b''),), 'No cartridge bank chunks'),
))
def test_invalid_structure(chunks: tuple[bytes, ...], problem: str, tmp_path: Path) -> None:
    '''Invalid bank chunks MUST make the image a partial match, and the first chunk for a bank MUST be used.'''
    path = _write(tmp_path, cpr(*chunks))
    rom = GX4000CPR(path)

    assert GX4000CPR.file_match(path) == FormatMatch.PARTIAL_STRUCTURE_MATCH
    assert rom.layout.problems == (problem,)
    assert rom.headers['CPR RIFF Header']['Cartridge Banks'].valid is False

    if rom.layout.banks:
        assert rom['data'].read() == bytes(BANK_SIZE)
    else:
        assert rom['data'].size == 0
        assert rom.info['rom_size'] == 0
        assert tuple(view.part for view in rom.match_views) == ('raw',)


@pytest.mark.parametrize('data', (
    b'RIFF\x08\0\0\0WAVEfmt \0\0\0\0',
    b'RIFX\0\0\0\x08AMS!cb00\0\0\0\0',
))
def test_other_riff_files(data: bytes, tmp_path: Path) -> None:
    '''RIFF files of other form types, and RIFX files, MUST NOT match.'''
    path = _write(tmp_path, data)

    assert GX4000CPR.file_match(path) == FormatMatch.BAD_STRUCTURE

    problems = read_cpr(BytesIO(data)).problems
    assert "RIFF form type is not b'AMS!'" in problems


def test_read_cpr_not_riff() -> None:
    '''Reading the structure of a file that is not a RIFF file MUST fail.'''
    with pytest.raises(NotRIFF):
        read_cpr(BytesIO(b'AMS!' * 4))


def test_patched(tmp_path: Path) -> None:
    '''The cartridge ROM MUST be assembled from the patched image, and the original ROM size MUST be reported.'''
    original = cpr(bank(0))
    patched = cpr(bank(0), bank(1))
    path = _write(tmp_path, original)
    patch = tmp_path / 'game.ips'
    patch.write_bytes(IPSPatch.generate(BytesIO(original), BytesIO(patched)))
    rom = GX4000CPR(path, patches=(patch,))

    assert rom.info['rom_size'] == 2 * BANK_SIZE
    assert rom.info['original_rom_size'] == BANK_SIZE
    assert rom['data'].read() == bytes(BANK_SIZE) + b'\1' * BANK_SIZE


def test_concurrent_reads(tmp_path: Path) -> None:
    '''Separate views of one image MUST read the right data when used from several threads at once.'''
    rom = GX4000CPR(_write(tmp_path, cpr(*(bank(n) for n in range(8)))))
    expected = rom['data'].read()
    results = []

    def run() -> None:
        image = CPRCartridgeImage(rom['patched'], rom.layout, name='view')
        results.append(b''.join(iter(lambda: image.read(0x1001), b'')))

    threads = [Thread(target=run) for _ in range(8)]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join()

    assert results == [expected] * 8


def test_source_shorter_than_layout() -> None:
    '''Reading a bank that the source no longer holds MUST fail instead of returning short data.'''
    data = cpr(bank(0))
    image = CPRCartridgeImage(BytesIO(data[:-0x10]), read_cpr(BytesIO(data)), name='ROM data')

    with pytest.raises(ValueError, match='Truncated'):
        image.read()
