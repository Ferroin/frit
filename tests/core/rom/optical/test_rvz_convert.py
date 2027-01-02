# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for GameCube and Wii disc image conversions to RVZ and RVZ plugin configuration.'''

from typing import TYPE_CHECKING
lazy import struct

import pytest

from frit.core.formats import REGISTRY
from frit.core.formats._plugin.rvz import RVZPluginConfig
from frit.core.formats._plugin.wii import WiiPluginConfig
from frit.core.formats.nintendo.gamecube import GameCubeCISO, GameCubeGCZ, GameCubeISO, GameCubeRVZ, GameCubeWIA
from frit.core.formats.nintendo.wii import WiiCISO, WiiGCZ, WiiISO, WiiNFS, WiiRVZ, WiiWBFS, WiiWIA
from frit.core.rom.optical.rvz import RVZ_DEFAULT_CHUNK_SIZE, RVZ_DEFAULT_COMPRESSION, RVZCompression, RVZDiscType, RVZFile
from tests.dolphin_images import (
    DUMMY_COMMON_KEY,
    DUMMY_COMMON_KEY_HEX,
    DUMMY_TITLE_ID,
    DUMMY_TITLE_KEY,
    PART_DATA_REL_OFF,
    PART_OFFSET,
    WBFS_SECTOR,
    build_ciso,
    build_gcz,
    build_wbfs,
    build_wia,
    nfs_block,
    nfs_header,
)
from tests.helpers import private_rom_plugin
lazy from tests.dolphin_images import (
    aes_cbc_encrypt as _aes_encrypt,
    build_decrypted_wii_partition_sectors as _build_decrypted_partition_sectors,
    build_gamecube_image as build_gc_image,
)
lazy from tests.helpers import canonical_files

if TYPE_CHECKING:
    from pathlib import Path


def test_rvz_converter_registration_and_defaults() -> None:
    '''All other GameCube and Wii disc formats MUST be registered as RVZ conversion sources.'''
    gc_conv = GameCubeRVZ.META.converter
    assert gc_conv is not None
    assert gc_conv.formats == frozenset({
        'nintendo-gamecube-ciso',
        'nintendo-gamecube-gcz',
        'nintendo-gamecube-iso',
        'nintendo-gamecube-isz',
        'nintendo-gamecube-nkit-gcz',
        'nintendo-gamecube-nkit-iso',
        'nintendo-gamecube-tgc',
        'nintendo-gamecube-wia',
    })

    wii_conv = WiiRVZ.META.converter
    assert wii_conv is not None
    assert wii_conv.formats == frozenset({
        'nintendo-wii-ciso',
        'nintendo-wii-gcz',
        'nintendo-wii-iso',
        'nintendo-wii-isz',
        'nintendo-wii-nkit-gcz',
        'nintendo-wii-nkit-iso',
        'nintendo-wii-nfs',
        'nintendo-wii-wbfs',
        'nintendo-wii-wia',
    })

    assert REGISTRY['nintendo-gamecube-rvz'] is GameCubeRVZ
    assert REGISTRY['nintendo-wii-rvz'] is WiiRVZ

    # Dolphin defaults: zstd compression and 128 KiB (131072 byte) block size.
    assert RVZ_DEFAULT_COMPRESSION is RVZCompression.ZSTD
    assert RVZ_DEFAULT_CHUNK_SIZE == 131_072
    cfg = RVZPluginConfig()
    assert cfg.rvz_compression is RVZCompression.ZSTD
    assert cfg.rvz_block_size == 131_072


def test_convert_gamecube_formats_to_rvz(tmp_path: Path) -> None:
    '''GameCube ISO, GCZ, CISO, and WIA images MUST convert losslessly to GameCubeRVZ.'''
    iso_data = build_gc_image(size=0x2_0000)

    iso_path = tmp_path / 'gc.iso'
    iso_path.write_bytes(iso_data)

    gcz_path = tmp_path / 'gc.gcz'
    gcz_path.write_bytes(build_gcz([iso_data[:0x1_0000], iso_data[0x1_0000:]], len(iso_data), 0x1_0000))

    ciso_path = tmp_path / 'gc.ciso'
    ciso_path.write_bytes(build_ciso({0: iso_data[:0x1_0000], 1: iso_data[0x1_0000:]}, 0x1_0000))

    wia_path = tmp_path / 'gc.wia'
    wia_path.write_bytes(build_wia(disc_type=RVZDiscType.GAMECUBE, raw=iso_data, iso_file_size=len(iso_data)))

    for idx, src in enumerate((
        GameCubeISO(iso_path),
        GameCubeGCZ(gcz_path),
        GameCubeCISO(ciso_path),
        GameCubeWIA(wia_path),
    )):
        out = tmp_path / f'out_{idx}.rvz'
        GameCubeRVZ.convert(src, out)
        rvz_rom = GameCubeRVZ(out)
        assert rvz_rom['data'].read(len(iso_data)) == iso_data
        if idx != 2:
            assert rvz_rom['data'].size == len(iso_data)


def _build_wii_disc_bytes() -> bytes:
    from frit.core.rom.optical.rvz import _reconstruct_wii_sectors_python

    sec0, sec1 = _build_decrypted_partition_sectors()
    enc_title_key = _aes_encrypt(DUMMY_COMMON_KEY, DUMMY_TITLE_ID + bytes(8), DUMMY_TITLE_KEY)
    enc_sectors = _reconstruct_wii_sectors_python(DUMMY_TITLE_KEY, sec0 + sec1, [], 2)

    disc = bytearray(PART_OFFSET + PART_DATA_REL_OFF + 2 * 0x8000)
    disc[0:6] = b'RSTE01'
    disc[0x18:0x1C] = b'\x5d\x1c\x9e\xa3'
    disc[0x4E000:0x4E004] = (1).to_bytes(4, 'big')
    disc[0x40000:0x40008] = struct.pack('>II', 1, 0x40020 >> 2)
    disc[0x40020:0x40028] = struct.pack('>II', PART_OFFSET >> 2, 0)
    disc[PART_OFFSET + 0x1BF:PART_OFFSET + 0x1CF] = enc_title_key
    disc[PART_OFFSET + 0x1DC:PART_OFFSET + 0x1E4] = DUMMY_TITLE_ID
    disc[PART_OFFSET + 0x2B8:PART_OFFSET + 0x2C0] = struct.pack('>II', PART_DATA_REL_OFF >> 2, (2 * 0x8000) >> 2)
    disc[PART_OFFSET + PART_DATA_REL_OFF:] = enc_sectors
    return bytes(disc)


def test_convert_wii_formats_to_rvz(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Wii ISO, GCZ, CISO, WBFS, WIA, and NFS images MUST convert to WiiRVZ.'''
    disc = _build_wii_disc_bytes()

    iso_path = tmp_path / 'wii.iso'
    iso_path.write_bytes(disc)

    gcz_path = tmp_path / 'wii.gcz'
    gcz_path.write_bytes(build_gcz([disc[:len(disc)]], len(disc), len(disc), sub_type=1))

    ciso_path = tmp_path / 'wii.ciso'
    ciso_path.write_bytes(build_ciso({0: disc[:0x40000], 1: disc[0x40000:].ljust(0x40000, b'\0')}, 0x40000))

    wbfs_path = tmp_path / 'wii.wbfs'
    wbfs_path.write_bytes(build_wbfs({0: disc[:WBFS_SECTOR]}))

    sec0, sec1 = _build_decrypted_partition_sectors()
    wia_path = tmp_path / 'wii.wia'
    wia_path.write_bytes(build_wia(
        disc_type=RVZDiscType.WII,
        raw=disc[:PART_OFFSET + PART_DATA_REL_OFF],
        partition=(DUMMY_TITLE_KEY, (PART_OFFSET + PART_DATA_REL_OFF) // 0x8000, [sec0, sec1], []),
        iso_file_size=len(disc),
    ))

    # NFS: content/hif_000000.nfs + code/htk.bin
    nfs_dir = tmp_path / 'nfs_title'
    (nfs_dir / 'content').mkdir(parents=True)
    (nfs_dir / 'code').mkdir()
    nfs_key = bytes(range(16))
    (nfs_dir / 'code' / 'htk.bin').write_bytes(nfs_key)
    n_blocks = len(disc) // 0x8000
    nfs_data = nfs_header([(0, n_blocks)]) + b''.join(
        nfs_block(nfs_key, i, disc[i * 0x8000:(i + 1) * 0x8000]) for i in range(n_blocks)
    )
    nfs_path = nfs_dir / 'content' / 'hif_000000.nfs'
    nfs_path.write_bytes(nfs_data)

    with private_rom_plugin(monkeypatch, 'nintendo_wii', {'wii_common_key': DUMMY_COMMON_KEY_HEX}):
        for name, src in (
            ('iso', WiiISO(iso_path)),
            ('gcz', WiiGCZ(gcz_path)),
            ('ciso', WiiCISO(ciso_path)),
            ('wbfs', WiiWBFS(wbfs_path)),
            ('wia', WiiWIA(wia_path)),
        ):
            assert canonical_files(src) == ({'.iso': disc} if name in ('gcz', 'wia') else None)
            out = tmp_path / f'{name}.rvz'
            WiiRVZ.convert(src, out)
            rvz_rom = WiiRVZ(out)
            assert rvz_rom['data'].read(len(disc)) == disc
            assert 'fs0' in rvz_rom
            if name in ('iso', 'gcz', 'wia'):
                # The others are read, and so converted, as a full disc.
                assert canonical_files(rvz_rom) == {'.iso': disc}

        nfs_out = tmp_path / 'nfs.rvz'
        WiiRVZ.convert(WiiNFS(nfs_path), nfs_out)
        nfs_rvz = WiiRVZ(nfs_out)
        nfs_disc = nfs_rvz['data'].read(len(disc))
        assert nfs_disc[0x61] == 1
        assert nfs_disc[0x62:] == disc[0x62:]


def test_rvz_plugin_config_validation_and_reload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''nintendo_gamecube and nintendo_wii plugin configs MUST validate and apply RVZ options.'''
    with pytest.raises(ValueError, match='Unknown'):
        RVZPluginConfig(rvz_compression='invalid')
    with pytest.raises(ValueError, match='PURGE'):
        RVZPluginConfig(rvz_compression=RVZCompression.PURGE)
    with pytest.raises(ValueError, match='power of two'):
        RVZPluginConfig(rvz_block_size=0x18000)

    wii_cfg = WiiPluginConfig(rvz_compression='lzma2', rvz_block_size=0x8000, wii_common_key=DUMMY_COMMON_KEY_HEX)
    assert wii_cfg.rvz_compression is RVZCompression.LZMA2
    assert wii_cfg.rvz_block_size == 0x8000
    assert wii_cfg.wii_common_key == DUMMY_COMMON_KEY_HEX.lower()

    iso_data = build_gc_image(size=0x1_0000)
    iso_path = tmp_path / 'cfg.iso'
    iso_path.write_bytes(iso_data)

    with private_rom_plugin(monkeypatch, 'nintendo_gamecube', {'rvz_compression': 'bzip2', 'rvz_block_size': 0x8000}):
        out = tmp_path / 'cfg.rvz'
        GameCubeRVZ.convert(GameCubeISO(iso_path), out)
        with out.open('rb') as f:
            rvz = RVZFile(f)
            assert rvz.compression is RVZCompression.BZIP2
            assert rvz.chunk_size == 0x8000


@pytest.mark.parametrize(('compression', 'level'), (
    (None, None), ('none', None), ('bzip2', None), ('bzip2', 1), ('lzma', 0), ('lzma2', 9), ('zstd', None), ('zstd', 19),
))
def test_rvz_options(tmp_path: Path, compression: str | None, level: int | None) -> None:
    '''The compression, its level, and the block size MUST be configurable without changing the data.'''
    data = build_gc_image(size=0x2_0000)
    source = tmp_path / 'gc.iso'
    source.write_bytes(data)
    target = tmp_path / 'gc.rvz'
    GameCubeRVZ.convert(GameCubeISO(source), target, {'compression': compression, 'compression-level': level, 'block-size': 0x1_0000})

    with target.open('rb') as stream:
        rvz = RVZFile(stream)
        assert rvz.compression is RVZCompression[(compression or 'zstd').upper()]
        assert rvz.chunk_size == 0x1_0000
        defaults = {None: 5, 'none': 0, 'bzip2': 9, 'zstd': 5}
        assert rvz.disc_header.compr_level == (defaults[compression] if level is None else level)
    assert GameCubeRVZ(target)['data'].read(len(data)) == data


@pytest.mark.parametrize(('options', 'error'), (
    ({'compression': 'purge'}, "Invalid value 'purge'"),
    ({'compression': 'none', 'compression-level': 1}, 'does not accept a compression level'),
    ({'compression': 'bzip2', 'compression-level': 0}, 'from 1 to 9'),
    ({'compression': 'lzma', 'compression-level': 10}, 'from 0 to 9'),
    ({'compression-level': 23}, 'from 1 to 22'),
    ({'block-size': 0x18000}, 'RVZ block size below 2 MiB must be a power of two'),
))
def test_rvz_invalid_options(options: dict[str, str | int], error: str) -> None:
    '''Options that are not valid together MUST be rejected without needing a source.'''
    assert WiiRVZ.META.converter is not None
    with pytest.raises(ValueError, match=error):
        WiiRVZ.META.converter.check_options(options)
