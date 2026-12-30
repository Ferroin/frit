# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Synthetic TGC and NKit v1 discs following Dolphin and the NKit format specification.'''

from typing import TYPE_CHECKING
lazy import struct
lazy import sys

import pytest

from frit.core.formats.nintendo import (
    GameCubeGCZ,
    GameCubeISO,
    GameCubeNKitGCZ,
    GameCubeNKitISO,
    GameCubeTGC,
    WiiGCZ,
    WiiISO,
    WiiNKitGCZ,
    WiiNKitISO,
)
from tests.dolphin_images import DUMMY_COMMON_KEY, DUMMY_TITLE_ID, DUMMY_TITLE_KEY
lazy from frit.core.formats.nintendo import GameCubeRVZ, WiiRVZ
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROMFSDir, ROMFSFile, ROMFSImage
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.dolphin_images import aes_cbc_encrypt, build_decrypted_wii_partition_sectors, build_gamecube_image, build_gcz, build_minimal_wii_disc
lazy from tests.upstream_ids import check_libretro_id, libretro_crc, retroarch_serial

if TYPE_CHECKING:
    from pathlib import Path

    from frit.core.rom.base import ROM


def _gcz(data: bytes, *, wii: bool = False) -> bytes:
    block_size = 0x8000
    blocks = [data[start:start + block_size].ljust(block_size, b'\0') for start in range(0, len(data), block_size)]
    return build_gcz(blocks, len(data), block_size, sub_type=int(wii))


def _assert_file(rom: ROM, folder: str, name: str, expected: bytes) -> None:
    fs = rom['fs0']
    assert isinstance(fs, ROMFSImage)
    directory = fs.children[folder]
    assert isinstance(directory, ROMFSDir)
    file = directory.children[name]
    assert isinstance(file, ROMFSFile)
    assert file.read() == expected


def _gamecube_nkit() -> tuple[bytes, bytes]:
    disc = bytearray(build_gamecube_image())
    fst_end = 0xc040
    file_start = 0xe000
    struct.pack_into('>I', disc, 0xc01c, file_start)
    disc[fst_end:file_start] = bytes(file_start - fst_end)
    disc[file_start:file_start + 4] = b'abc\0'
    disc[file_start + 4:] = b'\x55' * (len(disc) - file_start - 4)
    compact = disc[:fst_end]
    compact[0x200:0x208] = b'NKIT v01'
    struct.pack_into('>I', compact, 0x210, len(disc))
    struct.pack_into('>I', compact, 0xc01c, fst_end + 4)
    compact.extend(struct.pack('>I', (file_start - fst_end) | 1))
    compact.extend(b'abc\0')
    tail = len(disc) - file_start - 4
    compact.extend(struct.pack('>II', tail | 2, 0x8000_0000 | (((tail + 255) // 256) << 8) | 0x55))
    return bytes(compact), bytes(disc)


def _tgc() -> tuple[bytes, bytes]:
    disc = build_gamecube_image()
    base = 0x80
    data = bytearray(disc)
    struct.pack_into('>4I', data, 0x420, 0, 0, 0, 0)
    struct.pack_into('>I', data, 0xc01c, 0x20_0001)
    header = struct.pack(
        '>14I', 0xae0f_38a2, 0, base, 0, base + 0xc000, 0x40, 0x80, base + 0x8000, 0xd8,
        base + 0xe000, 0, 0, 0, 0x20_0000,
    )
    return header.ljust(base, b'\0') + data, disc


def test_tgc(tmp_path: Path) -> None:
    tgc, disc = _tgc()
    path = tmp_path / 'embedded.tgc'
    path.write_bytes(tgc)
    assert GameCubeTGC.file_match(path) is FormatMatch.FULL_MATCH
    rom = GameCubeTGC(path)
    _assert_file(rom, 'data', 'file.bin', b'\x01\x02\x03')
    # RetroArch does not read TGC images as disc images, so it identifies them by the CRC32 of the file.
    check_libretro_id(rom, libretro_crc(path.read_bytes()))
    assert rom.hashes['libretro_derived_id'] == 'DL-DOL-GTSE-USA|serial'
    assert rom.libretro_derived_id_first
    for target_format in (GameCubeISO, GameCubeRVZ):
        target = tmp_path / f'tgc.{target_format.META.id}'
        target_format.convert(rom, target)
        assert target_format(target)['data'].read() == disc


@pytest.mark.parametrize(('source_format', 'ordinary', 'extension'), (
    (GameCubeNKitISO, GameCubeISO, '.nkit.iso'),
    (GameCubeNKitGCZ, GameCubeGCZ, '.nkit.gcz'),
))
def test_gamecube_nkit(
    tmp_path: Path, source_format: type[GameCubeNKitISO | GameCubeNKitGCZ],
    ordinary: type[GameCubeISO | GameCubeGCZ], extension: str,
) -> None:
    compressed = source_format is GameCubeNKitGCZ
    compact, disc = _gamecube_nkit()
    path = tmp_path / f'test{extension}'
    path.write_bytes(_gcz(compact) if compressed else compact)
    assert source_format.file_match(path) is FormatMatch.FULL_MATCH
    assert ordinary.file_match(path) is FormatMatch.BAD_STRUCTURE
    renamed = path.with_name('renamed.bin')
    renamed.write_bytes(path.read_bytes())
    assert source_format.file_match(renamed) is FormatMatch.STRUCTURE_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(source_format, FormatMatch.FULL_MATCH)]
    rom = source_format(path)
    _assert_file(rom, 'data', 'file.bin', b'abc')
    assert rom['data'].read() == disc
    check_libretro_id(rom, libretro_crc(path.read_bytes()) if compressed else 'DL-DOL-GTSE-USA|serial')
    assert rom.hashes['libretro_derived_id'] == 'DL-DOL-GTSE-USA|serial'
    assert rom.libretro_derived_id_first is compressed
    for target_format in (GameCubeISO, GameCubeRVZ):
        target = tmp_path / f'gamecube.{target_format.META.id}'
        target_format.convert(rom, target)
        assert target_format(target)['data'].read() == disc


def _zero_gap(length: int, *, literal: bool) -> bytes:
    if literal:
        return struct.pack('>2I', length | 2, 0x4000_0000 | ((length + 255) // 256)) + bytes(length)
    return struct.pack('>I', length | 1)


def _wii_nkit(*, preserve_hashes: bool = False) -> tuple[bytes, bytes]:
    partition_offset = 0x5_0000
    partition_header_size = 0x2_0000
    original_partition_size = 0x1_0000
    source = bytearray(build_minimal_wii_disc())
    source[0x60:0x62] = b'\x01\x01'
    source[0x200:0x208] = b'NKIT v01'
    struct.pack_into('>I', source, 0x210, (partition_offset + partition_header_size + original_partition_size) // 4)
    struct.pack_into('>4I', source, 0x4_0000, 1, 0x4_0020 // 4, 0, 0)
    struct.pack_into('>2I', source, 0x4_0020, partition_offset // 4, 0)

    plain = b''.join(build_decrypted_wii_partition_sectors())
    file_offset = 0x8000
    file_end = file_offset + 24
    fst_end = 0x4034
    compact = bytearray(plain[:fst_end])
    compact[0x200:0x208] = b'NKIT v01'
    struct.pack_into('>I', compact, 0x210, original_partition_size // 4)
    compact.extend(struct.pack('>I', 0x8000_0000 if preserve_hashes else 0))
    compact.extend(_zero_gap(file_offset - fst_end, literal=preserve_hashes))
    struct.pack_into('>I', compact, 0x401c, len(compact) // 4)
    compact.extend(plain[file_offset:file_end])
    compact.extend(_zero_gap(len(plain) - file_end, literal=preserve_hashes))
    if preserve_hashes:
        compact.extend(b'\x19' * 0x400 + b'\x27' * 0x400)
    part = bytearray(partition_header_size)
    part[0x1bf:0x1cf] = aes_cbc_encrypt(DUMMY_COMMON_KEY, DUMMY_TITLE_ID + bytes(8), DUMMY_TITLE_KEY)
    part[0x1dc:0x1e4] = DUMMY_TITLE_ID
    struct.pack_into('>2I', part, 0x2b8, partition_header_size // 4, len(compact) // 4)
    return bytes(source + part + compact), plain


@pytest.mark.parametrize(('source_format', 'ordinary', 'extension'), (
    (WiiNKitISO, WiiISO, '.nkit.iso'),
    (WiiNKitGCZ, WiiGCZ, '.nkit.gcz'),
))
def test_wii_nkit(
    tmp_path: Path, source_format: type[WiiNKitISO | WiiNKitGCZ], ordinary: type[WiiISO | WiiGCZ], extension: str,
) -> None:
    compact, plain = _wii_nkit()
    path = tmp_path / f'test{extension}'
    path.write_bytes(_gcz(compact, wii=True) if source_format is WiiNKitGCZ else compact)
    assert source_format.file_match(path) is FormatMatch.FULL_MATCH
    assert ordinary.file_match(path) is FormatMatch.BAD_STRUCTURE
    renamed = path.with_name('renamed.bin')
    renamed.write_bytes(path.read_bytes())
    assert source_format.file_match(renamed) is FormatMatch.STRUCTURE_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(source_format, FormatMatch.FULL_MATCH)]
    rom = source_format(path)
    _assert_file(rom, 'sys', 'boot.txt', b'Hello Wii Filesystem!')
    serial = retroarch_serial(compact, path.name)
    check_libretro_id(rom, libretro_crc(path.read_bytes()) if source_format is WiiNKitGCZ else f'{serial}|serial')
    assert rom.hashes['libretro_derived_id'] == f'{serial}|serial'
    assert rom.libretro_derived_id_first is (source_format is WiiNKitGCZ)
    data = rom['data'].read()
    assert data[0x7_0000:0x7_0000 + len(plain)] == plain
    for target_format in (WiiISO, WiiRVZ):
        target = tmp_path / f'wii.{target_format.META.id}'
        target_format.convert(rom, target)
        assert target_format(target)['data'].read() == data


def test_truncated_nkit_gap(tmp_path: Path) -> None:
    data, _ = _gamecube_nkit()
    path = tmp_path / 'broken.nkit.iso'
    path.write_bytes(data[:-2])
    assert GameCubeNKitISO.file_match(path) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat, match='Truncated NKit data'):
        GameCubeNKitISO(path)


@pytest.mark.parametrize('native', (True, False))
@pytest.mark.parametrize('preserve_hashes', (True, False))
def test_wii_encrypted_partitions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, preserve_hashes: bool, native: bool,
) -> None:
    from frit.core.formats.nintendo import wii

    if not native:
        monkeypatch.setitem(sys.modules, 'frit.native.dolphin', None)
    monkeypatch.setattr(wii, 'wii_keys', lambda: (DUMMY_COMMON_KEY, None, None))
    compact, plain = _wii_nkit(preserve_hashes=preserve_hashes)
    path = tmp_path / 'synthetic.nkit.iso'
    path.write_bytes(compact)
    rom = WiiNKitISO(path)
    _assert_file(rom, 'sys', 'boot.txt', b'Hello Wii Filesystem!')

    data = rom['data'].read()
    assert data[0x60:0x62] == b'\0\0'
    if preserve_hashes:
        # Flagged hash headers are preserved verbatim before AES encryption.
        expected = bytearray()
        for index, fill in enumerate((0x19, 0x27)):
            hashes = aes_cbc_encrypt(DUMMY_TITLE_KEY, bytes(16), bytes((fill,)) * 0x400)
            expected.extend(hashes)
            payload = plain[index * 0x7c00:(index + 1) * 0x7c00]
            expected.extend(aes_cbc_encrypt(DUMMY_TITLE_KEY, hashes[0x3d0:0x3e0], payload))
        assert data[0x7_0000:] == expected


def test_wii_missing_update_partition(tmp_path: Path) -> None:
    compact, _ = _wii_nkit()
    header = bytearray(compact[:0x5_0000])
    struct.pack_into('>I', header, 0x210, 0xa_0000 // 4)
    struct.pack_into('>I', header, 0x218, 0x1234_5678)
    struct.pack_into('>I', header, 0x4_0020, 0x5_8000 // 4)
    update_stub = bytearray(0x8000)
    struct.pack_into('>2I', update_stub, 0, 2, 0x4_0020 // 4)
    struct.pack_into('>4I', update_stub, 0x20, 0x5_0000 // 4, 1, 0x7_0000 // 4, 0)

    path = tmp_path / 'missing-update.nkit.iso'
    path.write_bytes(header + update_stub + compact[0x5_0000:])
    rom = WiiNKitISO(path)
    _assert_file(rom, 'sys', 'boot.txt', b'Hello Wii Filesystem!')
    data = rom['data'].read()
    assert struct.unpack_from('>2I', data, 0x4_0020) == (0x7_0000 // 4, 0)
    assert data[0x5_0000:0x7_0000] == bytes(0x2_0000)


@pytest.mark.parametrize(('offset', 'value', 'message'), (
    (0, 0, 'signature'),
    (8, 0, 'disc extents'),
    (0xc080, 0, 'filesystem table'),
    (0xc09c, 0x30_0000, 'filesystem entry'),
))
def test_invalid_tgc(tmp_path: Path, offset: int, value: int, message: str) -> None:
    tgc, _ = _tgc()
    broken = bytearray(tgc)
    struct.pack_into('>I', broken, offset, value)
    path = tmp_path / 'broken.tgc'
    path.write_bytes(broken)
    assert GameCubeTGC.file_match(path) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat, match=message):
        GameCubeTGC(path)


def test_nkit_junk_file(tmp_path: Path) -> None:
    compact = bytearray(build_gamecube_image()[:0xc040])
    compact[0x200:0x208] = b'NKIT v01'
    struct.pack_into('>I', compact, 0x210, 0xc060)
    struct.pack_into('>2I', compact, 0xc01c, 0xc040, 0)
    compact.extend(struct.pack('>2I', 3, 32))
    path = tmp_path / 'junk.nkit.iso'
    path.write_bytes(compact)
    rom = GameCubeNKitISO(path)
    # Independently evaluated NKit v1 JunkStream seed for GTSE, disc 1, at byte 0xc040.
    expected = bytes.fromhex('67ee5be0517a725283dde961cbcc2419cbfb4408ac1081fa82b53161deac3ce2')
    _assert_file(rom, 'data', 'file.bin', expected)


def test_nkit_junk_file_and_mixed_gap(tmp_path: Path) -> None:
    compact = bytearray(build_gamecube_image()[:0xc040])
    compact[0x200:0x208] = b'NKIT v01'
    struct.pack_into('>I', compact, 0x210, 0xc268)
    struct.pack_into('>2I', compact, 0xc01c, 0xc040, 0)
    # A short junk file with a null prefix, followed by a fill run, a repeat
    # of that run, and a final partial block of ordinary generated junk.
    compact.extend(struct.pack('>6I', (8 << 2) | 3, 8, 0x220 | 2, 0x8000_0155, 0xc000_0001, 1))
    path = tmp_path / 'mixed-gap.nkit.iso'
    path.write_bytes(compact)
    rom = GameCubeNKitISO(path)
    _assert_file(rom, 'data', 'file.bin', bytes(8))
    data = rom['data'].read()
    assert data[0xc040:0xc248] == bytes(8) + b'\x55' * 512
    assert any(data[0xc248:])


def test_nkit_disc_gap_without_filesystem(tmp_path: Path) -> None:
    compact = bytearray(build_gamecube_image()[:0xc040])
    compact[0x200:0x208] = b'NKIT v01'
    struct.pack_into('>I', compact, 0x210, 0xc060)
    struct.pack_into('>I', compact, 0xc000, 0)
    compact.extend(struct.pack('>I', 0x20))
    path = tmp_path / 'invalid-fst.nkit.iso'
    path.write_bytes(compact)
    rom = GameCubeNKitISO(path)
    assert 'fs0' not in rom
    assert rom['data'].read()[0xc040:] == bytes(28) + bytes.fromhex('deac3ce2')


def test_nkit_relocated_boot_dol(tmp_path: Path) -> None:
    full = build_gamecube_image()
    compact = bytearray(full[:0xc040])
    compact[0x200:0x208] = b'NKIT v01'
    dol = full[0x8000:0xc000]
    struct.pack_into('>I', compact, 0x210, 0xe000 + len(dol))
    struct.pack_into('>I', compact, 0x420, 0xc044)
    struct.pack_into('>2I', compact, 0xc01c, 0xc044, len(dol))
    compact.extend(struct.pack('>I', (0xe000 - 0xc040) | 1) + dol)
    path = tmp_path / 'relocated-dol.nkit.iso'
    path.write_bytes(compact)
    rom = GameCubeNKitISO(path)
    assert rom.header['dol_offset'] == 0xe000
    assert rom['data'].read()[0xe000:] == dol


def test_nkit_wii_wiped_update_partition(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from frit.core.formats.nintendo import wii

    monkeypatch.setattr(wii, 'wii_keys', lambda: (DUMMY_COMMON_KEY, None, None))
    raw, _ = _wii_nkit()
    header = bytearray(raw[:0x5_0000])
    struct.pack_into('>I', header, 0x210, 0x9_0000 // 4)
    struct.pack_into('>2I', header, 0x4_0020, 0x5_8000 // 4, 1)
    # The wiped partition stores a null-ID boot header, the original hashed
    # partition size and a gap encoding. Sector two is completely scrubbed.
    partition = bytearray(raw[0x5_0000:0x7_0000])
    payload = bytes(0x440) + struct.pack('>2I', 0x1_0000 // 4, (0xf800 - 0x440) | 1)
    struct.pack_into('>I', partition, 0x2bc, len(payload) // 4)
    leading_gap = struct.pack('>I', 0x8001).ljust(0x8000, b'\0')
    trailing_gap = struct.pack('>I', 0x8000)
    path = tmp_path / 'wiped-update.nkit.iso'
    path.write_bytes(header + leading_gap + partition + payload + trailing_gap)
    data = WiiNKitISO(path)['data'].read()
    assert len(data) == 0x9_0000
    assert data[0x5_0000:0x5_8000] == bytes(0x8000)
    assert data[0x8_0000:] == bytes(0x1_0000)


@pytest.mark.parametrize(('offset', 'value', 'message'), (
    (0x200, 0, 'disc signature'),
    (0x210, 0, 'GameCube disc size'),
    (0x424, 0, 'filesystem extent'),
    (0xc040, 3, 'Unexpected NKit junk file'),
    (0xc040, 0xffff_fffd, 'exceeds the restored image size'),
    (0xc04c, 0x8000_0055, 'Invalid NKit mixed gap run'),
    (0xc04c, 0xc000_0001, 'Invalid NKit mixed gap run'),
))
def test_invalid_nkit_gamecube(tmp_path: Path, offset: int, value: int, message: str) -> None:
    compact = bytearray(_gamecube_nkit()[0])
    struct.pack_into('>I', compact, offset, value)
    path = tmp_path / 'invalid.nkit.iso'
    path.write_bytes(compact)
    with pytest.raises(InvalidFormat, match=message):
        GameCubeNKitISO(path)


@pytest.mark.parametrize(('offset', 'value', 'message'), (
    (0x210, 0, 'original NKit Wii disc size'),
    (0x218, 1, 'update partition backup|partition offset'),
    (0x4_0000, 257, 'partition table'),
    (0x4_0020, 1, 'partition offset'),
    (0x5_02b8, 0, 'partition data offset'),
    (0x5_02bc, 0, 'compacted NKit Wii partition size'),
    (0x7_0200, 0, 'partition signature'),
    (0x7_0210, 1, 'original NKit Wii partition size'),
    (0x7_4034, 0x8000_0000, 'hashes extend beyond the partition'),
))
def test_invalid_nkit_wii(tmp_path: Path, offset: int, value: int, message: str) -> None:
    compact = bytearray(_wii_nkit()[0])
    struct.pack_into('>I', compact, offset, value)
    path = tmp_path / 'invalid.nkit.iso'
    path.write_bytes(compact)
    with pytest.raises(InvalidFormat, match=message):
        WiiNKitISO(path)


@pytest.mark.parametrize('platform', ('gamecube', 'wii'))
@pytest.mark.parametrize(('previous', 'current', 'refresh'), (
    ('0.1.0', '0.2.0', True),
    ('0.2.0', '0.1.0', True),
    ('0.2.0', '0.3.0', False),
    ('0.1.0', '0.1.0', False),
    ('unversioned', '0.2.0', True),
))
def test_nkit_cache_transition(platform: str, previous: str, current: str, refresh: bool) -> None:
    from frit.core.formats._plugin.rvz import GameCubePlugin, RVZPluginConfig
    from frit.core.formats._plugin.wii import WiiPlugin, WiiPluginConfig
    from frit.core.plugin import ROMInfoCacheAction

    plugin = GameCubePlugin(RVZPluginConfig()) if platform == 'gamecube' else WiiPlugin(WiiPluginConfig())
    prefix = f'nintendo-{platform}'
    expected = ROMInfoCacheAction.REFRESH_ALL if refresh else ROMInfoCacheAction.KEEP
    for format_id in (prefix, f'{prefix}-gcz', f'{prefix}-iso'):
        assert plugin.rom_info_cache_action(format_id, previous, current) is expected
    assert plugin.rom_info_cache_action(f'{prefix}-nkit-iso', previous, current) is ROMInfoCacheAction.KEEP
