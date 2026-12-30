# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.sony.ps2.

   Disc structure, SYSTEM.CNF, and ELF executable expectations follow PlayStation 2 boot requirements. BDV2 block
   dumps follow the layout written by PCSX2's pcsx2/CDVD/OutputIsoFile.cpp and the block sizes chosen for them in
   pcsx2/CDVD/CDVDcommon.cpp. All ROM bytes are synthetic.
'''

from typing import TYPE_CHECKING
lazy import hashlib
lazy import struct
lazy import zlib

lazy from concurrent.futures import ThreadPoolExecutor
lazy from zipfile import ZipFile

import pytest

from frit.core.formats.sony.ps2 import PlayStation2Raw2336, PlayStation2Raw2352, PlayStation2Raw2448
from tests.core.formats.sony.conftest import BLOCK, RAW_SECTOR, Disc, build_track, exe
from tests.upstream_ids import check_bare_image_ids, check_libretro_id, libretro_crc, retroarch_chd_crc, retroarch_cue_crc, retroarch_serial
lazy from frit.core.file import open_file
lazy from frit.core.formats.sony import PLAYSTATION_2, PlayStation2CHD, PlayStation2CHDCD, PlayStation2CUE, PlayStation2Disc, PlayStation2ISO, ps2
lazy from frit.core.formats.sony.ps2 import (
    _MAX_SYSTEM_CNF_SIZE,
    PlayStation2BDV2,
    PlayStation2CCD,
    PlayStation2CSO,
    PlayStation2ISZ,
    PlayStation2MDS,
    PlayStation2NRG,
    PlayStation2TOC,
    PlayStation2ZSO,
    _PlayStation2Raw,
)
lazy from frit.core.formats.sony.psp import PSPCSO, PSPZSO
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROMFile, ROMViewRole
lazy from frit.core.rom.fs.iso9660 import ISO9660Image
lazy from frit.core.rom.optical.base import OPTICAL_MEDIA_TYPES, OpticalMedia
lazy from frit.core.rom.optical.chd._native import NativeHunks
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.core.rom.optical.chd.builder import V5Hunk, build_v5, build_v5_uncompressed, cht2, deflate
lazy from tests.disc_descriptors import DescriptorTrack, check_descriptor_formats, write_mds
lazy from tests.helpers import canonical_files, require_file_name, wait_for_new_timestamp
lazy from tests.isz_images import build_isz

from .ciso_builder import ciso

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path
    from typing import Final

    from tests.core.formats.sony.conftest import DiscWriter

ELF_EXECUTABLE: Final = b'\x7fELF' + bytes(BLOCK - 4)
DEFAULT_CNF: Final = b'BOOT2 = cdrom0:\\SLUS_200.01;1\r\nVER = 1.00\r\nVMODE = NTSC\r\n'
DEFAULT_FILES: Final = {
    'SYSTEM.CNF': DEFAULT_CNF,
    'SLUS_200.01': ELF_EXECUTABLE,
}


@pytest.fixture(params=('python', 'libchdr'))
def backend(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    if request.param == 'python':
        monkeypatch.setattr(NativeHunks, 'open', classmethod(lambda *_args, **_kwargs: None))
    return str(request.param)


def _cooked_iso(files: Mapping[str, bytes] = DEFAULT_FILES, *, mode: int = 1) -> bytes:
    raw = build_track(Disc(files=files, mode=mode, license=False))
    offset_in_sector = 0x10 if mode == 1 else 0x18
    return b''.join(raw[offset + offset_in_sector:offset + offset_in_sector + BLOCK] for offset in range(0, len(raw), RAW_SECTOR))


def _chd_dvd(data: bytes, *, compressed: bool = False, parent: bool = False) -> bytes:
    metadata = [(b'DVD ', b'\0')]
    hunk = 1 << max(11, (len(data) - 1).bit_length())

    if compressed:
        padded = data.ljust(hunk, b'\0')
        return build_v5(
            hunk_bytes=hunk,
            unit_bytes=BLOCK,
            codecs=(b'zlib',),
            symbols=(0,),
            hunks=(V5Hunk(code=0, data=deflate(padded), plain=padded),),
            logical_bytes=len(data),
            metadata=metadata,
        )

    result = bytearray(build_v5_uncompressed(
        hunk_bytes=hunk,
        blocks=(1,),
        data=data.ljust(hunk, b'\0'),
        metadata=metadata,
        parent_sha1=bytes([1]) * 20 if parent else bytes(20),
    ))
    struct.pack_into('>Q', result, 0x20, len(data))
    struct.pack_into('>I', result, 0x3c, BLOCK)
    return bytes(result)


def _chd_cd(
    raw_track: bytes,
    *,
    track_type: str = 'MODE2_RAW',
    audio_frames: int = 0,
    compressed: bool = False,
    parent: bool = False,
) -> bytes:
    frames = len(raw_track) // RAW_SECTOR
    contents = b''.join(raw_track[offset:offset + RAW_SECTOR] + bytes(96) for offset in range(0, len(raw_track), RAW_SECTOR))
    contents += bytes(-frames % 4 * 2448)
    metadata = [cht2(1, track_type, frames)]

    if audio_frames:
        metadata.append(cht2(2, 'AUDIO', audio_frames))
        contents += bytes(audio_frames * 2448)

    hunk = len(contents)

    if compressed:
        return build_v5(
            hunk_bytes=hunk,
            unit_bytes=2448,
            codecs=(b'zlib',),
            symbols=(0,),
            hunks=(V5Hunk(code=0, data=deflate(contents), plain=contents),),
            logical_bytes=len(contents),
            metadata=metadata,
        )

    result = bytearray(build_v5_uncompressed(
        hunk_bytes=hunk,
        blocks=(1,),
        data=contents,
        metadata=metadata,
        parent_sha1=bytes([1]) * 20 if parent else bytes(20),
    ))
    struct.pack_into('>Q', result, 0x20, len(contents))
    struct.pack_into('>I', result, 0x3c, 2448)
    return bytes(result)


def _bdv2_records(image: bytes, block_size: int) -> list[tuple[int, bytes]]:
    return [(offset // block_size, image[offset:offset + block_size]) for offset in range(0, len(image), block_size)]


def _bdv2(records: Iterable[tuple[int, bytes]], *, block_size: int, blocks: int, magic: bytes = b'BDV2') -> bytes:
    '''A BDV2 block dump: the magic, then the block size, block count, and block offset as little-endian 32-bit values,
       then one record per block holding its 32-bit logical sector number and its data.'''
    header = magic + struct.pack('<IIi', block_size, blocks, 0)
    return header + b''.join(struct.pack('<I', lsn) + data for lsn, data in records)


def test_registry() -> None:
    assert FORMAT_REGISTRY.get('sony-playstation-2') is PLAYSTATION_2
    assert FORMAT_REGISTRY.get('ps2') is PLAYSTATION_2
    assert FORMAT_REGISTRY.get('sony-ps2') is PLAYSTATION_2
    assert FORMAT_REGISTRY.get('sony-playstation-2-cue') is PlayStation2CUE
    assert FORMAT_REGISTRY.get('sony-ps2-cue') is PlayStation2CUE
    assert FORMAT_REGISTRY.get('ps2-cue') is PlayStation2CUE
    assert FORMAT_REGISTRY.get('sony-playstation-2-chd') is PlayStation2CHD
    assert FORMAT_REGISTRY.get('sony-ps2-chd') is PlayStation2CHD
    assert FORMAT_REGISTRY.get('ps2-chd') is PlayStation2CHD
    assert FORMAT_REGISTRY.get('sony-playstation-2-chd-cd') is PlayStation2CHDCD
    assert FORMAT_REGISTRY.get('sony-ps2-chd-cd') is PlayStation2CHDCD
    assert FORMAT_REGISTRY.get('ps2-chd-cd') is PlayStation2CHDCD
    assert FORMAT_REGISTRY.get('sony-playstation-2-iso') is PlayStation2ISO
    assert FORMAT_REGISTRY.get('sony-ps2-iso') is PlayStation2ISO
    assert FORMAT_REGISTRY.get('ps2-iso') is PlayStation2ISO
    for kind, fmt in (('bdv2', PlayStation2BDV2), ('cso', PlayStation2CSO), ('zso', PlayStation2ZSO)):
        for prefix in ('sony-playstation-2', 'sony-ps2', 'ps2'):
            assert FORMAT_REGISTRY.get(f'{prefix}-{kind}') is fmt


@pytest.mark.parametrize('mode', (1, 2))
def test_cue(write_disc: DiscWriter, mode: int) -> None:
    audio = bytes(RAW_SECTOR * 2)
    cue = write_disc(Disc(files=DEFAULT_FILES, mode=mode, audio=(audio,)), name='Synthetic (Disc 2)', separate=True)

    assert PlayStation2CUE.file_match(cue) is FormatMatch.FULL_MATCH
    assert PLAYSTATION_2.file_match(cue) is FormatMatch.FULL_MATCH

    with open_file(cue) as opened:
        assert PlayStation2CUE.file_match(opened) is FormatMatch.FULL_MATCH

    rom = PlayStation2CUE(cue)
    assert isinstance(rom, PlayStation2Disc)
    assert rom.media is OpticalMedia.CD
    assert rom.serial == 'SLUS-20001'
    assert rom.boot_executable == 'SLUS_200.01'
    assert rom.system_config == {'BOOT2': 'cdrom0:\\SLUS_200.01;1', 'VER': '1.00', 'VMODE': 'NTSC'}
    assert isinstance(rom.filesystem, ISO9660Image)
    assert rom['fs0'] is rom.filesystem is rom['track01']
    assert rom.disc_regions['whole_disc'] == (rom['track01'], rom['track02'])
    assert set(rom) == {'raw', 'file01', 'file02', 'data', 'track01', 'track02', 'fs0'}
    assert rom.info['boot_executable'] == 'SLUS_200.01'
    assert rom.info['system_config'] == rom.system_config
    assert rom.info['tracks'] == 2
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(b'SLUS_200.01' + ELF_EXECUTABLE, usedforsecurity=False).hexdigest()
    # RetroArch only finds the PlayStation 2 system ID where mode 2 sectors have it.
    check_libretro_id(rom, retroarch_cue_crc(cue) if mode == 1 else 'SLUS-20001-1|serial')

    rom['data'].seek(0)
    expected_data = build_track(Disc(files=DEFAULT_FILES, mode=mode, audio=(audio,))) + audio
    assert rom['data'].read() == expected_data
    assert rom.hashes['md5'] == hashlib.md5(expected_data, usedforsecurity=False).hexdigest()

    renamed = cue.with_suffix('.unknown')
    cue.rename(renamed)
    assert PlayStation2CUE.file_match(renamed) is FormatMatch.STRUCTURE_MATCH


def test_cue_in_zip(write_disc: DiscWriter, tmp_path: Path) -> None:
    cue = write_disc(Disc(files=DEFAULT_FILES), name='game')
    bin_path = cue.with_suffix('.bin')
    archive = tmp_path / 'game.zip'

    with ZipFile(archive, 'w') as zf:
        zf.write(cue, cue.name)
        zf.write(bin_path, bin_path.name)

    assert PlayStation2CUE.file_match(archive) is FormatMatch.FULL_MATCH
    rom = PlayStation2CUE(archive)
    assert rom.serial == 'SLUS-20001'


@pytest.mark.parametrize('compressed', (False, True))
def test_chd_dvd(tmp_path: Path, backend: str, compressed: bool) -> None:
    iso_data = _cooked_iso()
    chd_path = tmp_path / 'Synthetic (Disc 2).chd'
    chd_path.write_bytes(_chd_dvd(iso_data, compressed=compressed))

    assert PlayStation2CHD.file_match(chd_path) is FormatMatch.FULL_MATCH
    assert PlayStation2CHDCD.file_match(chd_path) is FormatMatch.BAD_STRUCTURE
    assert PLAYSTATION_2.file_match(chd_path) is FormatMatch.FULL_MATCH

    rom = PlayStation2CHD(chd_path)
    assert rom.media is OpticalMedia.DVD_5
    assert rom.serial == 'SLUS-20001'
    assert rom.boot_executable == 'SLUS_200.01'
    assert set(rom) == {'raw', 'data', 'track01', 'fs0'}
    assert rom['fs0'] is rom.filesystem is rom['track01']
    assert rom.disc_regions['whole_disc'] == (rom.filesystem,)
    assert rom.hashes['md5'] == hashlib.md5(iso_data, usedforsecurity=False).hexdigest()
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(b'SLUS_200.01' + ELF_EXECUTABLE, usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == 'SLUS-20001-1|serial'

    views = rom.match_views
    assert tuple((view.name, view.role, view.part) for view in views) == (
        ('Synthetic (Disc 2).chd', ROMViewRole.STORED, 'raw'),
        ('Synthetic (Disc 2).chd', ROMViewRole.DERIVED, None),
    )
    views[1].data.seek(0)
    assert views[1].data.read() == iso_data
    assert canonical_files(rom) == {'.iso': iso_data}
    assert rom.match_unreproducible == frozenset({'.cue', '.gdi'})

    renamed = chd_path.with_suffix('.unknown')
    chd_path.rename(renamed)
    assert PlayStation2CHD.file_match(renamed) is FormatMatch.STRUCTURE_MATCH


@pytest.mark.parametrize('compressed', (False, True))
@pytest.mark.parametrize('mode,track_type', ((2, 'MODE2_RAW'), (1, 'MODE1_RAW')))
def test_chd_cd(tmp_path: Path, backend: str, compressed: bool, mode: int, track_type: str) -> None:
    raw_track = build_track(Disc(files=DEFAULT_FILES, mode=mode))
    chd_path = tmp_path / 'Synthetic.chd'
    chd_path.write_bytes(_chd_cd(raw_track, track_type=track_type, audio_frames=4, compressed=compressed))

    assert PlayStation2CHDCD.file_match(chd_path) is FormatMatch.FULL_MATCH
    assert PlayStation2CHD.file_match(chd_path) is FormatMatch.BAD_STRUCTURE
    assert PLAYSTATION_2.file_match(chd_path) is FormatMatch.FULL_MATCH

    rom = PlayStation2CHDCD(chd_path)
    assert rom.media is OpticalMedia.CD
    assert rom.serial == 'SLUS-20001'
    assert set(rom) == {'raw', 'data', 'track01', 'track02', 'fs0'}
    assert rom.disc_regions['whole_disc'] == (rom['track01'], rom['track02'])
    # RetroArch only finds the PlayStation 2 system ID where mode 2 sectors have it.
    check_libretro_id(rom, libretro_crc(raw_track) if mode == 1 else 'SLUS-20001|serial')
    # rcheevos hashes the name of the boot ELF and its contents.
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(b'SLUS_200.01' + ELF_EXECUTABLE, usedforsecurity=False).hexdigest()


def test_iso(tmp_path: Path) -> None:
    files = {
        'SYSTEM.CNF': b'BOOT2 = cdrom:\\dir\\homebrew.elf;1\n',
        'DIR\\HOMEBREW.ELF': ELF_EXECUTABLE,
    }
    iso_data = _cooked_iso(files)
    iso_path = tmp_path / 'homebrew.iso'
    iso_path.write_bytes(iso_data)

    assert PlayStation2ISO.file_match(iso_path) is FormatMatch.FULL_MATCH
    assert PLAYSTATION_2.file_match(iso_path) is FormatMatch.FULL_MATCH

    rom = PlayStation2ISO(iso_path)
    assert rom.media is OpticalMedia.DVD_5
    assert rom.serial is None
    assert rom.boot_executable == 'dir\\homebrew.elf'
    assert set(rom) == {'raw', 'data', 'track01', 'fs0'}
    assert rom.hashes['md5'] == hashlib.md5(iso_data, usedforsecurity=False).hexdigest()
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(b'homebrew.elf' + ELF_EXECUTABLE, usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == 'Not Supported'
    assert tuple((view.name, view.role, view.part) for view in rom.match_views) == (('homebrew.iso', ROMViewRole.STORED, 'raw'),)
    assert rom.match_unreproducible == frozenset()

    renamed = iso_path.with_suffix('.unknown')
    iso_path.rename(renamed)
    assert PlayStation2ISO.file_match(renamed) is FormatMatch.STRUCTURE_MATCH


@pytest.mark.parametrize('lz4', (False, True))
def test_cso_zso(tmp_path: Path, lz4: bool) -> None:
    iso_data = _cooked_iso()
    fmt, other, psp_fmt = (PlayStation2ZSO, PlayStation2CSO, PSPZSO) if lz4 else (PlayStation2CSO, PlayStation2ZSO, PSPCSO)
    path = tmp_path / f'game.{"zso" if lz4 else "cso"}'
    path.write_bytes(ciso(iso_data, lz4=lz4))

    assert fmt.file_match(path) is FormatMatch.FULL_MATCH
    assert PLAYSTATION_2.file_match(path) is FormatMatch.FULL_MATCH
    assert other.file_match(path) is FormatMatch.BAD_STRUCTURE
    assert psp_fmt.file_match(path) is FormatMatch.BAD_STRUCTURE

    rom = fmt(path)
    assert rom.media is OpticalMedia.DVD_5
    assert rom.serial == 'SLUS-20001'
    assert rom.boot_executable == 'SLUS_200.01'
    assert set(rom) == {'raw', 'data', 'track01', 'fs0'}
    rom['data'].seek(0)
    assert rom['data'].read() == iso_data
    assert canonical_files(rom) == {'.iso': iso_data}
    assert rom.hashes['md5'] == hashlib.md5(iso_data, usedforsecurity=False).hexdigest()
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(b'SLUS_200.01' + ELF_EXECUTABLE, usedforsecurity=False).hexdigest()
    # RetroArch does not decode CSO or ZSO images, and identifies them by the CRC32 of the whole file.
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(path.read_bytes()):08X}|crc'

    renamed = path.with_suffix('.unknown')
    path.rename(renamed)
    assert fmt.file_match(renamed) is FormatMatch.STRUCTURE_MATCH


@pytest.mark.parametrize('lz4', (False, True))
def test_cso_zso_conversion(tmp_path: Path, lz4: bool) -> None:
    '''CSO and ZSO images MUST convert losslessly to every PlayStation 2 conversion target.'''
    iso_data = _cooked_iso()
    fmt = PlayStation2ZSO if lz4 else PlayStation2CSO
    path = tmp_path / 'game.bin'
    path.write_bytes(ciso(iso_data, lz4=lz4))
    rom = fmt(path)

    for target_fmt in (PlayStation2CUE, PlayStation2CHD, PlayStation2CHDCD, PlayStation2ISO):
        assert target_fmt.META.converter is not None
        assert {'sony-playstation-2-cso', 'sony-playstation-2-zso'} <= target_fmt.META.converter.formats

    iso = tmp_path / 'export.iso'
    PlayStation2ISO.convert(rom, iso)
    assert iso.read_bytes() == iso_data

    for target_fmt, suffix in ((PlayStation2CUE, 'cue'), (PlayStation2CHD, 'chd'), (PlayStation2CHDCD, 'chd')):
        target = tmp_path / f'export-{target_fmt.META.id}.{suffix}'
        target_fmt.convert(rom, target)
        converted = target_fmt(target)
        assert converted.serial == rom.serial
        converted.filesystem.seek(0)
        assert converted.filesystem.read() == iso_data


@pytest.mark.parametrize('chunk_size', (None, 1))
def test_bdv2_dvd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chunk_size: int | None) -> None:
    '''DVD-ROM block dumps hold 2048-byte blocks in the order they were read, and the first record of a sector is used.'''
    if chunk_size is not None:
        monkeypatch.setattr(ps2, '_BDV2_CHUNK_SIZE', chunk_size)

    iso_data = _cooked_iso()
    blocks = len(iso_data) // BLOCK
    records = _bdv2_records(iso_data, BLOCK)[::-1]
    # Records of sectors past the end of the disc and repeated records of a sector are never read.
    records += [(blocks, bytes([0xff]) * BLOCK), (16, bytes([0xff]) * BLOCK)]
    path = tmp_path / 'Synthetic (2026-01-01 00-00-00).dump'
    path.write_bytes(_bdv2(records, block_size=BLOCK, blocks=blocks))

    assert PlayStation2BDV2.file_match(path) is FormatMatch.FULL_MATCH
    assert PLAYSTATION_2.file_match(path) is FormatMatch.FULL_MATCH
    assert PlayStation2ISO.file_match(path) is FormatMatch.BAD_STRUCTURE

    rom = PlayStation2BDV2(path)
    assert rom.media is OpticalMedia.DVD_5
    assert rom.serial == 'SLUS-20001'
    assert rom.boot_executable == 'SLUS_200.01'
    assert set(rom) == {'raw', 'data', 'track01', 'fs0'}
    assert rom['fs0'] is rom.filesystem is rom['track01']
    assert rom.disc_regions['whole_disc'] == (rom.filesystem,)
    rom.filesystem.seek(0)
    assert rom.filesystem.read() == iso_data

    # The dump does not hold the whole disc, so it is hashed as stored.
    dump = path.read_bytes()
    rom['data'].seek(0)
    assert rom['data'].read() == dump
    assert rom.size == len(dump)
    assert rom.hashes['md5'] == hashlib.md5(dump, usedforsecurity=False).hexdigest()
    assert rom.hashes.components == {}
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(b'SLUS_200.01' + ELF_EXECUTABLE, usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(dump):08X}|crc'
    assert tuple((view.name, view.role, view.part) for view in rom.match_views) == ((path.name, ROMViewRole.STORED, 'raw'),)
    assert rom.match_unreproducible == frozenset()
    assert rom._conversion_source is None

    renamed = path.with_suffix('.unknown')
    path.rename(renamed)
    assert PlayStation2BDV2.file_match(renamed) is FormatMatch.STRUCTURE_MATCH


def test_bdv2_cd(tmp_path: Path) -> None:
    '''CD-ROM block dumps hold raw 2352-byte Mode 2 sectors.'''
    raw_track = build_track(Disc(files=DEFAULT_FILES, mode=2, license=False))
    path = tmp_path / 'game.dump'
    path.write_bytes(_bdv2(_bdv2_records(raw_track, RAW_SECTOR), block_size=RAW_SECTOR, blocks=len(raw_track) // RAW_SECTOR))

    assert PlayStation2BDV2.file_match(path) is FormatMatch.FULL_MATCH
    rom = PlayStation2BDV2(path)
    assert rom.media is OpticalMedia.CD
    assert rom.serial == 'SLUS-20001'
    rom['track01'].seek(0)
    assert rom['track01'].read() == _cooked_iso(mode=2)

    # PCSX2 only finds the filesystem of raw dumps at the Mode 2 user data offset.
    mode1 = build_track(Disc(files=DEFAULT_FILES, mode=1))
    # The cached match is only checked again once the modification time of the file changes.
    wait_for_new_timestamp(path)
    path.write_bytes(_bdv2(_bdv2_records(mode1, RAW_SECTOR), block_size=RAW_SECTOR, blocks=len(mode1) // RAW_SECTOR))
    assert PlayStation2BDV2.file_match(path) is FormatMatch.BAD_STRUCTURE


def test_bdv2_sparse(tmp_path: Path) -> None:
    '''Sectors that were not read while the dump was made are not available.'''
    executable = b'\x7fELF' + bytes([0xaa]) * (BLOCK - 4) + bytes([0xbb]) * BLOCK + bytes([0xcc]) * BLOCK
    iso_data = _cooked_iso({'SYSTEM.CNF': DEFAULT_CNF, 'SLUS_200.01': executable})
    records = _bdv2_records(iso_data, BLOCK)
    missing = next(lsn for lsn, data in records if data == bytes([0xcc]) * BLOCK)
    path = tmp_path / 'game.dump'
    path.write_bytes(_bdv2(
        [record for record in records if record[0] != missing], block_size=BLOCK, blocks=len(iso_data) // BLOCK,
    ))

    rom = PlayStation2BDV2(path)
    assert rom.serial == 'SLUS-20001'
    assert rom.hashes['retroachievements_hash'] == ''
    rom.filesystem.seek((missing - 1) * BLOCK)
    assert rom.filesystem.read(BLOCK) == bytes([0xbb]) * BLOCK
    with pytest.raises(OSError, match=f'Sector {missing} is not recorded'):
        rom.filesystem.read(BLOCK)

    # Without the primary volume descriptor, the disc cannot be identified.
    path.write_bytes(_bdv2([record for record in records if record[0] != 16], block_size=BLOCK, blocks=len(iso_data) // BLOCK))
    assert PlayStation2BDV2.file_match(path) is FormatMatch.BAD_STRUCTURE


def test_bdv2_concurrent_reads(tmp_path: Path) -> None:
    '''Reads of the dump through different views MUST NOT interfere with each other.'''
    executable = b'\x7fELF' + bytes(range(256)) * (4 * BLOCK // 256)
    iso_data = _cooked_iso({'SYSTEM.CNF': DEFAULT_CNF, 'SLUS_200.01': executable})
    path = tmp_path / 'game.dump'
    path.write_bytes(_bdv2(_bdv2_records(iso_data, BLOCK), block_size=BLOCK, blocks=len(iso_data) // BLOCK))
    rom = PlayStation2BDV2(path)
    expected_hash = hashlib.md5(b'SLUS_200.01' + executable, usedforsecurity=False).hexdigest()
    dump = path.read_bytes()

    def read_dump() -> bytes:
        stream = ROMFile(file=rom['data'], name='dump')
        stream.seek(0)
        return stream.read()

    with ThreadPoolExecutor(max_workers=4) as pool:
        hashes = [pool.submit(rom._retroachievements_hash) for _ in range(16)]
        dumps = [pool.submit(read_dump) for _ in range(16)]
        assert all(future.result() == expected_hash for future in hashes)
        assert all(future.result() == dump for future in dumps)


def test_bdv2_not_converted() -> None:
    '''Block dumps do not hold whole discs, so they cannot be converted to other formats.'''
    for fmt in (PlayStation2CUE, PlayStation2CHD, PlayStation2CHDCD, PlayStation2ISO):
        assert fmt.META.converter is not None
        assert 'sony-playstation-2-bdv2' not in fmt.META.converter.formats
    assert PlayStation2BDV2.META.converter is None


@pytest.mark.parametrize('magic,block_size,blocks,records', (
    # Wrong magic.
    (b'BDV3', BLOCK, 1, bytes(4 + BLOCK)),
    # Block sizes that PCSX2 does not write.
    (b'BDV2', 2336, 1, bytes(4 + 2336)),
    # No blocks on the disc.
    (b'BDV2', BLOCK, 0, b''),
    # Truncated record.
    (b'BDV2', BLOCK, 1, bytes(4 + BLOCK - 1)),
    # DVD larger than a dual-layer disc.
    (b'BDV2', BLOCK, 0xffff_ffff, b''),
    # Truncated header.
    (b'BDV2', None, None, b''),
))
def test_bdv2_invalid(tmp_path: Path, magic: bytes, block_size: int | None, blocks: int | None, records: bytes) -> None:
    path = tmp_path / 'invalid.dump'
    header = magic + bytes(4) if block_size is None or blocks is None else magic + struct.pack('<IIi', block_size, blocks, 0)
    path.write_bytes(header + records)
    assert PlayStation2BDV2.file_match(path) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        PlayStation2BDV2(path)


def test_libretro_crc_fallback(write_disc: DiscWriter) -> None:
    files = {
        'SYSTEM.CNF': b'BOOT2 = cdrom0:\\HOMEBREW.ELF;1\n',
        'HOMEBREW.ELF': ELF_EXECUTABLE,
    }
    cue = write_disc(Disc(files=files, mode=2))
    raw_track = build_track(Disc(files=files, mode=2))
    rom = PlayStation2CUE(cue)
    assert rom.serial is None
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(raw_track):08X}|crc'


@pytest.mark.parametrize('kind', ('iso', 'cue', 'chd', 'chd-cd'))
@pytest.mark.parametrize(('executable', 'serial', 'libretro_serial'), (
    pytest.param('SLUS_200.01', 'SLUS-20001', 'SLUS-20001', id='usual'),
    pytest.param('SLPS_02.261', None, 'SLPS-02261', id='early-period'),
    pytest.param('ABCD_123.45', 'ABCD-12345', None, id='unknown-prefix'),
    pytest.param('SLUSP200.01', 'SLUS-20001', None, id='no-underscore'),
))
def test_libretro_serial(
    write_disc: DiscWriter, tmp_path: Path, kind: str, executable: str, serial: str | None, libretro_serial: str | None,
) -> None:
    '''The libretro ID has the serial number that RetroArch scans the image for, rather than the one of the boot executable.'''
    files = {'SYSTEM.CNF': f'BOOT2 = cdrom0:\\{executable};1\r\n'.encode(), executable: ELF_EXECUTABLE}
    raw = kind in {'cue', 'chd-cd'}
    disc = Disc(files=files, mode=2, license=False)
    data = build_track(disc) if raw else _cooked_iso(files)
    path = tmp_path / f'disc.{kind.partition("-")[0]}'
    rom: PlayStation2Disc
    crc: str | None

    match kind:
        case 'iso':
            path.write_bytes(data)
            rom = PlayStation2ISO(path)
            crc = None
        case 'cue':
            path = write_disc(disc)
            rom = PlayStation2CUE(path)
            crc = retroarch_cue_crc(path)
        case 'chd':
            path.write_bytes(_chd_dvd(data))
            rom = PlayStation2CHD(path)
            crc = retroarch_chd_crc([('DVD', data)])
        case _:
            path.write_bytes(_chd_cd(data))
            rom = PlayStation2CHDCD(path)
            crc = retroarch_chd_crc([('MODE2_RAW', data)])

    assert rom.serial == serial
    assert retroarch_serial(data, path.name) == libretro_serial
    check_libretro_id(rom, crc if libretro_serial is None else f'{libretro_serial}|serial')


@pytest.mark.parametrize('encoding', ('utf-8', 'latin-1'))
def test_libretro_serial_file_name_encoding(write_disc: DiscWriter, tmp_path: Path, encoding: str) -> None:
    '''The serial number is found in files with names that are not ASCII, however the CUE sheet encodes them.'''
    require_file_name(tmp_path, 'café.bin')
    cue = write_disc(Disc(files=DEFAULT_FILES), name='café')
    cue.write_bytes(cue.read_text(encoding='utf-8').encode(encoding))

    check_libretro_id(PlayStation2CUE(cue), 'SLUS-20001|serial')


def test_bare_image_libretro_id(tmp_path: Path) -> None:
    '''RetroArch identifies ISO images only by serial number, and images with other extensions by the CRC32 of the file.'''
    check_bare_image_ids(PlayStation2ISO, tmp_path, _cooked_iso())


def test_isz_libretro_id(tmp_path: Path) -> None:
    '''RetroArch does not decode ISZ images, and identifies them by the CRC32 of the file. The derived ID is that of the disc.'''
    primary, _ = build_isz(_cooked_iso())
    path = tmp_path / 'disc.isz'
    path.write_bytes(primary)

    rom = PlayStation2ISZ(path)
    assert rom.serial == 'SLUS-20001'
    check_libretro_id(rom, libretro_crc(primary))
    assert rom.hashes['libretro_derived_id'] == f'{retroarch_serial(_cooked_iso(), path.name)}|serial' == 'SLUS-20001|serial'
    assert rom.libretro_derived_id_first


def test_libretro_crc_stored_pregap(tmp_path: Path) -> None:
    '''RetroArch includes a pregap stored in the file of the data track in the CRC32.'''
    raw_track = build_track(Disc(files=DEFAULT_FILES, mode=1, license=False))
    (tmp_path / 'disc.bin').write_bytes(bytes(2 * RAW_SECTOR) + raw_track)
    cue = tmp_path / 'disc.cue'
    cue.write_text('FILE "disc.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 00 00:00:00\n    INDEX 01 00:00:02\n')

    assert retroarch_cue_crc(cue) != libretro_crc(raw_track)
    check_libretro_id(PlayStation2CUE(cue), retroarch_cue_crc(cue))


def test_libretro_crc_cooked_track(tmp_path: Path) -> None:
    '''RetroArch finds the end of a track as if its sectors held 2352 bytes, even if they hold fewer.'''
    # The magic number is found, but no known serial number.
    data = _cooked_iso().replace(b'SLUS_', b'ABCD_')
    sectors = len(data) // BLOCK
    (tmp_path / 'disc.bin').write_bytes(data + bytes(range(1, 8)) * (RAW_SECTOR * 100 // 7))
    cue = tmp_path / 'disc.cue'
    cue.write_text(
        'FILE "disc.bin" BINARY\n  TRACK 01 MODE1/2048\n    INDEX 01 00:00:00\n'
        f'  TRACK 02 AUDIO\n    INDEX 01 00:00:{sectors:02}\n',
    )

    assert retroarch_cue_crc(cue) != libretro_crc(data)
    check_libretro_id(PlayStation2CUE(cue), retroarch_cue_crc(cue))


@pytest.mark.parametrize(('kind', 'extra_sectors'), (
    # The first track starts with the sync pattern of a raw sector, which RetroArch takes for a CD-i disc.
    pytest.param('MODE1_RAW', 4, id='raw-first'),
    # The second track holds more bytes in fewer sectors.
    pytest.param('MODE1', -1, id='most-sectors'),
))
def test_libretro_crc_chd_track_selection(tmp_path: Path, kind: str, extra_sectors: int) -> None:
    '''RetroArch does not select the data track of a CHD image by the number of bytes it holds.'''
    files = {'SYSTEM.CNF': b'BOOT2 = cdrom0:\\HOMEBREW.ELF;1\n', 'HOMEBREW.ELF': ELF_EXECUTABLE}
    first = _cooked_iso(files) if kind == 'MODE1' else build_track(Disc(files=files, mode=1, license=False))
    size = BLOCK if kind == 'MODE1' else RAW_SECTOR
    frames = len(first) // size
    second = b'\1' * (RAW_SECTOR * (frames + extra_sectors))
    contents = b''

    for data, sector in ((first, size), (second, RAW_SECTOR)):
        contents += b''.join(data[offset:offset + sector].ljust(2448, b'\0') for offset in range(0, len(data), sector))
        contents += bytes(-(len(data) // sector) % 4 * 2448)

    image = bytearray(build_v5_uncompressed(
        hunk_bytes=len(contents),
        blocks=(1,),
        data=contents,
        metadata=[cht2(1, kind, frames), cht2(2, 'MODE1_RAW', frames + extra_sectors)],
    ))
    struct.pack_into('>Q', image, 0x20, len(contents))
    struct.pack_into('>I', image, 0x3c, 2448)
    path = tmp_path / 'disc.chd'
    path.write_bytes(image)

    assert len(second) > len(first)
    expected = retroarch_chd_crc([(kind, first), ('MODE1_RAW', second)])
    assert expected == libretro_crc(first)
    check_libretro_id(PlayStation2CHDCD(path), expected)


def test_dvd_layer_estimation_and_capacity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    iso_data = _cooked_iso()
    iso_path = tmp_path / 'disc.iso'
    iso_path.write_bytes(iso_data)
    chd_path = tmp_path / 'disc.chd'
    chd_path.write_bytes(_chd_dvd(iso_data))
    cso_path = tmp_path / 'disc.cso'
    cso_path.write_bytes(ciso(iso_data))
    zso_path = tmp_path / 'disc.zso'
    zso_path.write_bytes(ciso(iso_data, lz4=True))

    small_dvd5 = type(OPTICAL_MEDIA_TYPES[OpticalMedia.DVD_5])(max_size=len(iso_data) - 1, sector_size=BLOCK)
    small_dvd9 = type(OPTICAL_MEDIA_TYPES[OpticalMedia.DVD_9])(max_size=len(iso_data) + 1024, sector_size=BLOCK)
    monkeypatch.setattr(ps2, 'OPTICAL_MEDIA_TYPES', OPTICAL_MEDIA_TYPES | {
        OpticalMedia.DVD_5: small_dvd5,
        OpticalMedia.DVD_9: small_dvd9,
    })

    assert PlayStation2ISO(iso_path).media is OpticalMedia.DVD_9
    assert PlayStation2CHD(chd_path).media is OpticalMedia.DVD_9
    assert PlayStation2CSO(cso_path).media is OpticalMedia.DVD_9
    assert PlayStation2ZSO(zso_path).media is OpticalMedia.DVD_9

    too_small_dvd9 = type(OPTICAL_MEDIA_TYPES[OpticalMedia.DVD_9])(max_size=len(iso_data) - 1, sector_size=BLOCK)
    monkeypatch.setattr(ps2, 'OPTICAL_MEDIA_TYPES', OPTICAL_MEDIA_TYPES | {
        OpticalMedia.DVD_9: too_small_dvd9,
    })

    with pytest.raises(InvalidFormat):
        PlayStation2ISO(iso_path)
    with pytest.raises(InvalidFormat):
        PlayStation2CHD(chd_path)
    with pytest.raises(InvalidFormat):
        PlayStation2CSO(cso_path)
    with pytest.raises(InvalidFormat):
        PlayStation2ZSO(zso_path)


@pytest.mark.parametrize('files', (
    # PS1 disc (BOOT instead of BOOT2).
    {'SYSTEM.CNF': b'BOOT = cdrom:\\SLUS_000.01;1\n', 'SLUS_000.01': exe()},
    # Missing SYSTEM.CNF.
    {'SLUS_200.01': ELF_EXECUTABLE},
    # SYSTEM.CNF is a directory.
    {'SYSTEM.CNF\\CHILD': b'x'},
    # SYSTEM.CNF without BOOT2.
    {'SYSTEM.CNF': b'VER = 1.00\n'},
    # Invalid BOOT2 path.
    {'SYSTEM.CNF': b'BOOT2 = cdrom0:\\\n'},
    # Missing ELF executable.
    {'SYSTEM.CNF': DEFAULT_CNF},
    # Executable is a directory.
    {'SYSTEM.CNF': DEFAULT_CNF, 'SLUS_200.01\\CHILD': b'x'},
    # Executable does not start with ELF magic.
    {'SYSTEM.CNF': DEFAULT_CNF, 'SLUS_200.01': exe()},
))
def test_invalid_discs(tmp_path: Path, write_disc: DiscWriter, files: Mapping[str, bytes]) -> None:
    cue = write_disc(Disc(files=files))
    assert PlayStation2CUE.file_match(cue) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        PlayStation2CUE(cue)

    iso_path = tmp_path / 'invalid.iso'
    iso_path.write_bytes(_cooked_iso(files))
    assert PlayStation2ISO.file_match(iso_path) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        PlayStation2ISO(iso_path)


def test_invalid_edge_cases(tmp_path: Path, write_disc: DiscWriter) -> None:
    # SYSTEM.CNF larger than _MAX_SYSTEM_CNF_SIZE.
    oversized_cnf = b'BOOT2 = cdrom0:\\SLUS_200.01;1\n' + b' ' * _MAX_SYSTEM_CNF_SIZE
    iso_path = tmp_path / 'big_cnf.iso'
    iso_path.write_bytes(_cooked_iso({'SYSTEM.CNF': oversized_cnf, 'SLUS_200.01': ELF_EXECUTABLE}))
    assert PlayStation2ISO.file_match(iso_path) is FormatMatch.BAD_STRUCTURE

    # Audio-only track 1 in CUE.
    audio_cue = tmp_path / 'audio.cue'
    (tmp_path / 'audio.bin').write_bytes(bytes(RAW_SECTOR * 2))
    audio_cue.write_text('FILE "audio.bin" BINARY\n  TRACK 01 AUDIO\n    INDEX 01 00:00:00\n')
    assert PlayStation2CUE.file_match(audio_cue) is FormatMatch.BAD_STRUCTURE

    # Parent CHD is unsupported.
    parent_chd = tmp_path / 'parent.chd'
    parent_chd.write_bytes(_chd_dvd(_cooked_iso(), parent=True))
    assert PlayStation2CHD.file_match(parent_chd) is FormatMatch.BAD_STRUCTURE

    # Empty ISO is rejected, and _match_format on an archive returns UNDETECTABLE.
    empty_iso = tmp_path / 'empty.iso'
    empty_iso.write_bytes(b'')
    assert PlayStation2ISO.file_match(empty_iso) is FormatMatch.BAD_STRUCTURE
    archive = tmp_path / 'empty.zip'
    with ZipFile(archive, 'w'):
        pass
    assert PlayStation2ISO._match_format(archive) is FormatMatch.UNDETECTABLE

    # Unimplemented _load on base class.
    with pytest.raises(NotImplementedError):
        PlayStation2Disc._load(open_file(empty_iso))


def test_ccd_mds(write_disc: DiscWriter) -> None:
    '''CloneCD and MDS/MDF images of a disc describe the same disc as its BIN/CUE image.'''
    cue = write_disc(Disc(files=DEFAULT_FILES), name='game')
    check_descriptor_formats(
        cue, PlayStation2CUE, PlayStation2CCD, PlayStation2MDS, ra_hash=True, nrg_format=PlayStation2NRG,
        toc_format=PlayStation2TOC,
    )


def test_mds_dvd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''MDS files recording a DVD hold a single track of 2048-byte sectors, and the layer count follows its size.'''
    iso_data = _cooked_iso()
    mds = write_mds(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=iso_data, lba=0, sector_size=BLOCK),), dvd=True)

    assert PlayStation2MDS.file_match(mds) is FormatMatch.FULL_MATCH
    rom = PlayStation2MDS(mds)
    assert rom.media is OpticalMedia.DVD_5
    assert rom.serial == PlayStation2ISO(_write_iso(tmp_path, iso_data)).serial

    media = type(OPTICAL_MEDIA_TYPES[OpticalMedia.DVD_5])
    monkeypatch.setattr(ps2, 'OPTICAL_MEDIA_TYPES', OPTICAL_MEDIA_TYPES | {
        OpticalMedia.DVD_5: media(max_size=len(iso_data) - 1, sector_size=BLOCK),
        OpticalMedia.DVD_9: media(max_size=len(iso_data) + 1024, sector_size=BLOCK),
    })
    assert PlayStation2MDS(mds).media is OpticalMedia.DVD_9

    monkeypatch.setattr(ps2, 'OPTICAL_MEDIA_TYPES', OPTICAL_MEDIA_TYPES | {
        OpticalMedia.DVD_9: media(max_size=len(iso_data) - 1, sector_size=BLOCK),
    })
    with pytest.raises(InvalidFormat):
        PlayStation2MDS(mds)


def _write_iso(tmp_path: Path, data: bytes) -> Path:
    path = tmp_path / 'disc.iso'
    path.write_bytes(data)
    return path


def test_boot_hash_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The ELF size cap applies to the file contents after hashing the filename.'''
    path = tmp_path / 'game.iso'
    path.write_bytes(_cooked_iso())
    monkeypatch.setattr(ps2, '_RA_MAX_SIZE', 16)
    expected = hashlib.md5(b'SLUS_200.01' + ELF_EXECUTABLE[:16], usedforsecurity=False).hexdigest()
    assert PlayStation2ISO(path).hashes['retroachievements_hash'] == expected


def _raw_track_image(raw: bytes, sector_size: int) -> bytes:
    '''Encode standalone raw sectors with the layout recognized by PCSX2.'''
    if sector_size == RAW_SECTOR:
        return raw

    sectors = (raw[start:start + RAW_SECTOR] for start in range(0, len(raw), RAW_SECTOR))
    if sector_size == 2336:
        return b''.join(sector[0x10:] for sector in sectors)
    return b''.join(sector + bytes(range(96)) for sector in sectors)


@pytest.mark.parametrize('suffix', ('.bin', '.img', '.iso', '.mdf'))
@pytest.mark.parametrize('reader, mode', (
    (PlayStation2Raw2336, 2),
    (PlayStation2Raw2352, 1),
    (PlayStation2Raw2352, 2),
    (PlayStation2Raw2448, 1),
    (PlayStation2Raw2448, 2),
))
def test_bare_raw_disc(tmp_path: Path, suffix: str, reader: type[_PlayStation2Raw], mode: int) -> None:
    '''The three on-disk layouts expose the same filesystem and boot ELF hash.'''
    raw = build_track(Disc(files=DEFAULT_FILES, mode=mode, license=False))
    data = _raw_track_image(raw, reader.sector_size)
    path = tmp_path / f'disc{suffix}'
    path.write_bytes(data)

    [(detected, match)] = FORMAT_REGISTRY.detect_format(path)
    assert detected is reader
    assert match >= FormatMatch.STRUCTURE_MATCH
    rom = PLAYSTATION_2(path)
    assert type(rom) is reader
    assert rom.media is OpticalMedia.CD
    assert rom['raw'].read() == data
    assert rom['data'].read() == data
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(b'SLUS_200.01' + ELF_EXECUTABLE, usedforsecurity=False).hexdigest()
    # RetroArch only looks for a serial number in ISO images, records no ID for those it finds none in, and identifies
    # files with other extensions by their CRC32. It finds the PlayStation 2 system ID only where mode 2 sectors of
    # 2352 bytes have it.
    if suffix == '.iso':
        serial = retroarch_serial(data, path.name)
        assert serial == ('SLUS-20001' if reader is PlayStation2Raw2352 and mode == 2 else None)
        check_libretro_id(rom, None if serial is None else f'{serial}|serial')
    else:
        check_libretro_id(rom, libretro_crc(data))
    assert rom._disc_source is not None
    track = rom._disc_source.tracks[0]
    if reader.sector_size == 2448:
        track.seek(0)
        assert track.read() == raw
        assert track.packed_data is not None
        assert track.packed_data.read() == data


@pytest.mark.parametrize('reader', (PlayStation2Raw2352, PlayStation2Raw2448))
@pytest.mark.parametrize('padding', (False, True))
def test_bare_raw_pregap(tmp_path: Path, reader: type[_PlayStation2Raw], padding: bool) -> None:
    '''Leading bytes or complete pregap sectors are outside the filesystem's address space.'''
    raw = build_track(Disc(files=DEFAULT_FILES, mode=2, license=False))
    data = _raw_track_image(raw, reader.sector_size)
    prefix = bytes(150 * BLOCK) if padding else data[:reader.sector_size] * 150
    path = tmp_path / 'pregap.iso'
    path.write_bytes(prefix + data)

    assert reader.file_match(path) is FormatMatch.FULL_MATCH
    rom = reader(path)
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(b'SLUS_200.01' + ELF_EXECUTABLE, usedforsecurity=False).hexdigest()
    assert rom['raw'].read() == prefix + data
    # The pregap moves the system ID away from where RetroArch looks for it.
    assert retroarch_serial(prefix + data, path.name) is None
    check_libretro_id(rom, None)


@pytest.mark.parametrize('reader', (PlayStation2Raw2336, PlayStation2Raw2352, PlayStation2Raw2448))
def test_bare_raw_without_boot_elf(tmp_path: Path, reader: type[_PlayStation2Raw]) -> None:
    '''An ISO filesystem without a PS2 boot ELF does not identify the platform.'''
    raw = build_track(Disc(files={'README.TXT': b'not a PlayStation disc'}, mode=2, license=False))
    path = tmp_path / 'disc.bin'
    path.write_bytes(_raw_track_image(raw, reader.sector_size))
    assert reader.file_match(path) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        reader(path)
