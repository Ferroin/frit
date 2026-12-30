# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.nintendo.wii.

   All disc images and encryption keys used in these tests are purely synthetic.
'''

from typing import TYPE_CHECKING, cast
lazy import compression.zstd
lazy import hashlib
lazy import struct

lazy from io import BytesIO
lazy from zipfile import ZipFile

import pytest

from tests.dolphin_images import DUMMY_COMMON_KEY, DUMMY_COMMON_KEY_HEX, DUMMY_TITLE_ID, DUMMY_TITLE_KEY, PART_DATA_REL_OFF, PART_OFFSET, WBFS_SECTOR
lazy import frit.core.formats.nintendo.wii as wii_module

lazy from frit.core.file import open_file
lazy from frit.core.file.container.zip import Zip
lazy from frit.core.formats._plugin.wii import WiiPlugin, WiiPluginConfig, wii_keys
lazy from frit.core.formats.nintendo import NINTENDO_WII, WiiCISO, WiiGCZ, WiiISO, WiiISZ, WiiNFS, WiiRVZ, WiiWBFS, WiiWIA
lazy from frit.core.formats.nintendo.wii import WII_MAGIC, WII_SL_SIZE, LibRetroWiiSerial, RAWiiHash, WiiDisc, WiiPartitionType, WiiRegion
lazy from frit.core.registry import ROMAutodetectionRegistry
lazy from frit.core.rom.base import ROMFSDir, ROMFSFile, ROMFSImage, ROMViewRole
lazy from frit.core.rom.optical.base import OpticalMedia
lazy from frit.core.rom.optical.gcwii import WII_SL_DISC_SIZE, DiscImageError
lazy from frit.core.rom.optical.rvz import (
    RVZ_MAGIC,
    RVZ_MIN_CHUNK_SIZE,
    RVZ_VERSION,
    WII_SECTOR_DATA_SIZE,
    WII_SECTOR_HEADER_SIZE,
    WII_SECTOR_SIZE,
    RVZCompression,
    RVZDiscType,
    RVZFile,
    open_image as rvz_open_image,
)
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.dolphin_images import (
    aes_cbc_encrypt as _aes_encrypt,
    build_ciso,
    build_decrypted_wii_partition_sectors as _build_decrypted_partition_sectors,
    build_gcz,
    build_wbfs,
    build_wia,
    sha1,
    write_nfs,
)
lazy from tests.helpers import canonical_files, private_rom_plugin
lazy from tests.isz_images import build_isz, check_isz_libretro_id
lazy from tests.upstream_ids import check_libretro_id, libretro_crc, retroarch_serial

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path
    from typing import Any, Final

    from frit.core.plugin import PluginManager
    from frit.core.rom.base import ROM

@pytest.fixture(autouse=True)
def wii_manager(monkeypatch: pytest.MonkeyPatch) -> Iterator[PluginManager]:
    with private_rom_plugin(monkeypatch, 'nintendo_wii') as manager:
        yield manager


def _configured_key() -> bytes | None:
    return wii_keys()[0]


def _expected_wii_ra_hash(disc: bytes) -> str:
    '''The RetroAchievements hash of an encrypted disc, or of one with no data where rcheevos looks for unencrypted partitions.

       As in rc_hash_wii_disc() in rcheevos (src/hash/rc_hash_disc.c), this covers the disc header, the region code, and
       the title metadata and sectors, without their hash headers, of the only partition. The offset of the sectors is
       not relative to the partition.'''
    tmd_size, tmd_offset = struct.unpack_from('>II', disc, PART_OFFSET + 0x2A4)
    data_offset, data_size = (value << 2 for value in struct.unpack_from('>II', disc, PART_OFFSET + 0x2B8))
    parts = [disc[:0x80], disc[0x4E000:0x4E004], disc[PART_OFFSET + (tmd_offset << 2):][:tmd_size]]

    if disc[0x61]:
        assert not any(disc[data_offset:data_offset + 0x2460])
        parts.append(bytes(0x2460))
    else:
        parts.extend(disc[data_offset + i + 0x400:data_offset + i + 0x8000] for i in range(0, data_size, 0x8000))

    return hashlib.md5(b''.join(parts), usedforsecurity=False).hexdigest()


def _build_wii_iso(region_code: int = 1) -> tuple[bytes, bytes, bytes]:
    sec0, sec1 = _build_decrypted_partition_sectors()
    total_size = PART_OFFSET + PART_DATA_REL_OFF + 2 * WII_SECTOR_SIZE
    iso = bytearray(total_size)

    # Unencrypted disc header
    iso[0:6] = b'RSTE01'
    iso[6:10] = bytes((0, 1, 0, 0))
    iso[0x18:0x1C] = WII_MAGIC
    iso[0x20:0x29] = b'Test Wii\x00'

    # Partition table at 0x40000: 1 partition in group 0, table at 0x40020
    iso[0x40000:0x40008] = struct.pack('>II', 1, 0x40020 >> 2)
    iso[0x40020:0x40028] = struct.pack('>II', PART_OFFSET >> 2, int(WiiPartitionType.DATA))

    # Region at 0x4E000
    iso[0x4E000:0x4E004] = struct.pack('>I', region_code)

    # Ticket at PART_OFFSET
    enc_title_key = _aes_encrypt(DUMMY_COMMON_KEY, DUMMY_TITLE_ID + bytes(8), DUMMY_TITLE_KEY)
    iso[PART_OFFSET + 0x1BF:PART_OFFSET + 0x1CF] = enc_title_key
    iso[PART_OFFSET + 0x1DC:PART_OFFSET + 0x1E4] = DUMMY_TITLE_ID
    iso[PART_OFFSET + 0x2B8:PART_OFFSET + 0x2BC] = struct.pack('>I', PART_DATA_REL_OFF >> 2)
    iso[PART_OFFSET + 0x2BC:PART_OFFSET + 0x2C0] = struct.pack('>I', (2 * WII_SECTOR_SIZE) >> 2)

    # Encrypt sectors
    for idx, sec_plain in enumerate((sec0, sec1)):
        sec_off = PART_OFFSET + PART_DATA_REL_OFF + idx * WII_SECTOR_SIZE
        iv = bytes([idx + 1] * 16)
        sec_hdr = bytearray(WII_SECTOR_HEADER_SIZE)
        sec_hdr[0x3D0:0x3E0] = iv
        iso[sec_off:sec_off + WII_SECTOR_HEADER_SIZE] = sec_hdr
        iso[sec_off + WII_SECTOR_HEADER_SIZE:sec_off + WII_SECTOR_SIZE] = _aes_encrypt(DUMMY_TITLE_KEY, iv, sec_plain)

    return bytes(iso), sec0, sec1


def _build_wii_rvz(iso_bytes: bytes, sec0: bytes, sec1: bytes, *, apparent_size: int | None = None) -> bytes:
    chunk_size = RVZ_MIN_CHUNK_SIZE
    dhead = iso_bytes[:0x80]
    # Raw region covering 0x40000..0x60000: the partition table, the region data, and the unencrypted partition header
    raw_start = 0x40000
    raw_len = PART_OFFSET + PART_DATA_REL_OFF - raw_start
    raw_bytes = iso_bytes[raw_start:raw_start + raw_len]

    blob = bytearray(0x48 + 0xDC)
    groups: list[tuple[int, int, int]] = []

    def _align4() -> None:
        while len(blob) % 4:
            blob.append(0)

    n_raw_grp = raw_len // chunk_size
    for g in range(n_raw_grp):
        comp = compression.zstd.compress(raw_bytes[g * chunk_size:(g + 1) * chunk_size])
        _align4()
        off = len(blob)
        blob.extend(comp)
        groups.append((off >> 2, len(comp) | 0x80000000, 0))

    # pd[0]: both sectors of partition data, stored decrypted, one per group; pd[1] is empty
    pd0_start_grp = len(groups)
    for sec in (sec0, sec1):
        # No padding follows the exception list, as the group is compressed.
        comp_pd0 = compression.zstd.compress(struct.pack('>H', 0) + sec)
        _align4()
        off = len(blob)
        blob.extend(comp_pd0)
        groups.append((off >> 2, len(comp_pd0) | 0x80000000, 0))

    part_entry = (
        DUMMY_TITLE_KEY
        + struct.pack('>IIII', (PART_OFFSET + PART_DATA_REL_OFF) // WII_SECTOR_SIZE, 2, pd0_start_grp, 2)
        + struct.pack('>IIII', (PART_OFFSET + PART_DATA_REL_OFF) // WII_SECTOR_SIZE + 2, 0, len(groups), 0)
    )
    _align4()
    part_off = len(blob)
    blob.extend(part_entry)
    part_hash = hashlib.sha1(part_entry, usedforsecurity=False).digest()

    raw_table = struct.pack('>QQII', raw_start, raw_len, 0, n_raw_grp)
    raw_comp = compression.zstd.compress(raw_table)
    _align4()
    raw_data_off = len(blob)
    blob.extend(raw_comp)

    grp_table = b''.join(struct.pack('>III', *g) for g in groups)
    grp_comp = compression.zstd.compress(grp_table)
    _align4()
    group_off = len(blob)
    blob.extend(grp_comp)

    disc_hdr = struct.pack(
        '>IIiI128sIIQ20sIQIIQIB7s',
        int(RVZDiscType.WII),
        int(RVZCompression.ZSTD),
        0,
        chunk_size,
        dhead,
        1,
        48,
        part_off,
        part_hash,
        1,
        raw_data_off,
        len(raw_comp),
        len(groups),
        group_off,
        len(grp_comp),
        0,
        bytes(7),
    )
    blob[0x48:0x48 + 0xDC] = disc_hdr
    disc_hash = hashlib.sha1(disc_hdr, usedforsecurity=False).digest()
    iso_sz = apparent_size if apparent_size is not None else len(iso_bytes)
    head_prefix = struct.pack('>4sIII20sQQ', RVZ_MAGIC, RVZ_VERSION, RVZ_VERSION, 0xDC, disc_hash, iso_sz, len(blob))
    head_hash = hashlib.sha1(head_prefix, usedforsecurity=False).digest()
    blob[0:0x48] = head_prefix + head_hash
    return bytes(blob)


def test_wii_iso_without_and_with_key(tmp_path: Path, wii_manager: PluginManager) -> None:
    iso_bytes, sec0, sec1 = _build_wii_iso()
    iso_path = tmp_path / 'game (USA).iso'
    iso_path.write_bytes(iso_bytes)

    assert WiiISO.file_match(iso_path) is FormatMatch.FULL_MATCH
    assert NINTENDO_WII.file_match(iso_path) is FormatMatch.FULL_MATCH

    rom_no_key = WiiISO(iso_path)
    assert rom_no_key.game_id == 'RSTE01'
    assert rom_no_key.region is WiiRegion.NTSC_U
    assert rom_no_key.media is OpticalMedia.WOD_SL
    assert 'fs0' not in rom_no_key
    assert rom_no_key.hashes['retroachievements_hash'] == _expected_wii_ra_hash(iso_bytes)
    assert retroarch_serial(iso_bytes, iso_path.name) == 'RSTE01'
    check_libretro_id(rom_no_key, 'RSTE01|serial')

    wii_manager.reload_plugin('frit.core.formats', 'nintendo_wii', {'wii_common_key': DUMMY_COMMON_KEY_HEX})
    rom_with_key = WiiISO(iso_path)
    assert 'fs0' in rom_with_key
    fs0 = rom_with_key['fs0']
    assert isinstance(fs0, ROMFSImage)
    sys_dir = fs0.children['sys']
    assert isinstance(sys_dir, ROMFSDir)
    boot_txt = sys_dir.children['boot.txt']
    assert isinstance(boot_txt, ROMFSFile)
    assert boot_txt.read() == b'Hello Wii Filesystem!'
    assert rom_with_key.hashes['retroachievements_hash'] == _expected_wii_ra_hash(iso_bytes)

    # Gaining a key does not retrofit a ROM opened without one.
    assert 'fs0' not in rom_no_key
    wii_manager.reload_plugin('frit.core.formats', 'nintendo_wii', {'wii_common_key': 'ff' * 16})
    boot_txt.seek(0)
    assert boot_txt.read() == b'Hello Wii Filesystem!'
    wii_manager.reload_plugin('frit.core.formats', 'nintendo_wii', {})
    assert 'fs0' not in WiiISO(iso_path)
    boot_txt.seek(0)
    assert boot_txt.read() == b'Hello Wii Filesystem!'
    wii_manager.unload_plugin('frit.core.formats', 'nintendo_wii')
    boot_txt.seek(0)
    assert boot_txt.read() == b'Hello Wii Filesystem!'


def test_wii_rvz_and_dual_layer_media(tmp_path: Path) -> None:
    iso_bytes, sec0, sec1 = _build_wii_iso(region_code=2)
    rvz_path = tmp_path / 'game (Europe).rvz'
    rvz_path.write_bytes(_build_wii_rvz(iso_bytes, sec0, sec1))

    assert WiiRVZ.file_match(rvz_path) is FormatMatch.FULL_MATCH
    rom = WiiRVZ(rvz_path)
    assert rom.game_id == 'RSTE01'
    assert rom.region is WiiRegion.PAL
    assert rom.media is OpticalMedia.WOD_SL
    assert 'fs0' in rom
    rvz_fs0 = rom['fs0']
    assert isinstance(rvz_fs0, ROMFSImage)
    rvz_sys = rvz_fs0.children['sys']
    assert isinstance(rvz_sys, ROMFSDir)
    rvz_boot = rvz_sys.children['boot.txt']
    assert isinstance(rvz_boot, ROMFSFile)
    assert rvz_boot.read() == b'Hello Wii Filesystem!'
    assert rom.hashes['retroachievements_hash'] == _expected_wii_ra_hash(iso_bytes)
    assert retroarch_serial(rvz_path.read_bytes(), rvz_path.name) == 'RSTE01'
    check_libretro_id(rom, 'RSTE01|serial')

    dl_path = tmp_path / 'dual.rvz'
    dl_path.write_bytes(_build_wii_rvz(iso_bytes, sec0, sec1, apparent_size=WII_SL_SIZE + 0x8000))
    dl_rom = WiiRVZ(dl_path)
    assert dl_rom.media is OpticalMedia.WOD_DL


def test_wii_registry_and_errors(tmp_path: Path) -> None:
    registry = cast(ROMAutodetectionRegistry, WiiPlugin.REGISTRY())
    for alias in ('nintendo-wii-iso', 'wii-iso'):
        assert registry[alias] is WiiISO
    for alias in ('nintendo-wii-rvz', 'wii-rvz'):
        assert registry[alias] is WiiRVZ
    for alias in ('nintendo-wii', 'wii'):
        assert registry[alias] is NINTENDO_WII

    bad_path = tmp_path / 'bad.iso'
    bad_path.write_bytes(b'\x00' * 0x100)
    assert WiiISO.file_match(bad_path) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        WiiISO(bad_path)

    for cls in (RAWiiHash, LibRetroWiiSerial):
        with pytest.raises(TypeError):
            cls().update(cast('ROM', object()))

    with open_file(bad_path) as opened, pytest.raises(NotImplementedError):
        WiiDisc._load(opened)


@pytest.mark.parametrize('game_code, serial', ((b'RSTE', 'RSTE'), (b'RS!E', None), (b'RS\xffE', None)))
def test_wii_serial(tmp_path: Path, game_code: bytes, serial: str | None) -> None:
    '''Only ASCII alphanumeric game codes are serials.'''
    iso_bytes, _, _ = _build_wii_iso()
    path = tmp_path / 'game.iso'
    path.write_bytes(game_code + iso_bytes[4:])
    rom = WiiISO(path)
    assert rom.serial == serial
    assert rom.game_id == game_code.decode('ascii', errors='replace') + '01'


def test_wii_extra_coverage(tmp_path: Path, wii_manager: PluginManager) -> None:
    import io

    from zipfile import ZipFile

    from frit.core.formats.nintendo.wii import _analyze, _parse_header, _parse_partition_table, _read_at, _WiiPartitionFS, _WiiPartitionStream

    iso_bytes, sec0, sec1 = _build_wii_iso(region_code=99)
    iso_path = tmp_path / 'game.iso'
    iso_path.write_bytes(iso_bytes)

    wii_manager.reload_plugin('frit.core.formats', 'nintendo_wii', {'wii_common_key': DUMMY_COMMON_KEY_HEX})
    rom = WiiISO(iso_path)
    assert rom.serial == 'RSTE'
    assert rom.region is WiiRegion.UNKNOWN
    assert rom.disc_regions == {'whole_disc': (rom['track01'],)}
    assert rom.info['game_id'] == 'RSTE01'

    fs0 = rom['fs0']
    assert isinstance(fs0, _WiiPartitionFS)
    assert fs0.fs_image is fs0

    with open_file(iso_path) as opened:
        assert WiiISO.file_match(opened) is FormatMatch.FULL_MATCH

    ambig = tmp_path / 'ambig.zip'
    with ZipFile(ambig, 'w') as zf:
        zf.write(iso_path, 'a.iso')
        zf.write(iso_path, 'b.iso')
    assert WiiISO.file_match(ambig) is FormatMatch.UNDETECTABLE

    # _WiiPartitionStream seek/read edge cases
    stream = _WiiPartitionStream(io.BytesIO(iso_bytes), PART_OFFSET, DUMMY_COMMON_KEY)
    assert stream.size == 2 * WII_SECTOR_DATA_SIZE
    assert stream.tell() == 0
    assert stream.read(0) == b''
    assert stream.seek(10, io.SEEK_CUR) == 10
    assert stream.seek(0, io.SEEK_END) == 2 * WII_SECTOR_DATA_SIZE
    assert stream.read(4) == b''
    stream.seek(0)
    assert len(stream.read(-1)) == 2 * WII_SECTOR_DATA_SIZE
    with pytest.raises(ValueError, match='Invalid whence'):
        stream.seek(0, 99)
    with pytest.raises(ValueError, match='Negative seek'):
        stream.seek(-1)

    # Validation helper error cases
    with pytest.raises(ValueError, match='Truncated Wii disc data'):
        _read_at(io.BytesIO(b'abc'), 0, 10)
    with pytest.raises(ValueError, match='Truncated Wii disc header'):
        _parse_header(b'short')
    with pytest.raises(ValueError, match='too small for partition table'):
        _parse_partition_table(io.BytesIO(b'\x00' * 100), 100)

    # GameCube RVZ rejected by WiiRVZ
    gc_rvz_bytes = _build_wii_rvz(iso_bytes, sec0, sec1)
    # Replace disc_type=2 with disc_type=1 and re-sign
    buf = bytearray(gc_rvz_bytes)
    buf[0x48:0x4C] = struct.pack('>I', int(RVZDiscType.GAMECUBE))
    buf[0x10:0x24] = hashlib.sha1(buf[0x48:0x48 + 0xDC], usedforsecurity=False).digest()
    buf[0x34:0x48] = hashlib.sha1(buf[:0x34], usedforsecurity=False).digest()
    gc_rvz_path = tmp_path / 'gc.rvz'
    gc_rvz_path.write_bytes(bytes(buf))
    assert WiiRVZ.file_match(gc_rvz_path) is FormatMatch.BAD_STRUCTURE

    # Partition table & region size validation errors
    bad_tbl = bytearray(iso_bytes[:0x4E004])
    bad_tbl[0x40000:0x40008] = struct.pack('>II', 999, 0x40020 >> 2)
    with pytest.raises(ValueError, match='Invalid Wii partition group table'):
        _parse_partition_table(io.BytesIO(bytes(bad_tbl)), len(bad_tbl))

    bad_poff = bytearray(iso_bytes[:0x4E004])
    bad_poff[0x40020:0x40028] = struct.pack('>II', 0xFFFFFFF0 >> 2, 0)
    with pytest.raises(ValueError, match='partition offset outside disc image'):
        _parse_partition_table(io.BytesIO(bytes(bad_poff)), len(bad_poff))

    small_disc = tmp_path / 'small.iso'
    small_disc.write_bytes(iso_bytes[:0x41000])
    assert WiiISO.file_match(small_disc) is FormatMatch.BAD_STRUCTURE

    no_reg = bytearray(iso_bytes[:0x4E000])
    no_reg[0x40000:0x40008] = bytes(8)
    with pytest.raises(ValueError, match='too small for region'):
        _analyze(io.BytesIO(bytes(no_reg)))

    # Bad FST in RVZ partition is skipped cleanly during WiiDisc.__init__
    bad_fst_sec0 = bytearray(sec0)
    bad_fst_sec0[0x428:0x42C] = struct.pack('>I', 1)
    bad_fst_rvz = tmp_path / 'bad_fst.rvz'
    bad_fst_rvz.write_bytes(_build_wii_rvz(iso_bytes, bytes(bad_fst_sec0), sec1))
    bad_fst_rom = WiiRVZ(bad_fst_rvz)
    assert 'fs0' not in bad_fst_rom

    # The partition is opened whatever its type, but RetroAchievements does not hash update partitions.
    upd_iso = bytearray(iso_bytes)
    upd_iso[0x40024:0x40028] = struct.pack('>I', int(WiiPartitionType.UPDATE))
    upd_path = tmp_path / 'update.iso'
    upd_path.write_bytes(bytes(upd_iso))
    upd_rom = WiiISO(upd_path)
    assert 'fs0' in upd_rom
    assert upd_rom.hashes['retroachievements_hash'] == hashlib.md5(
        upd_iso[:0x80] + upd_iso[0x4E000:0x4E004], usedforsecurity=False,
    ).hexdigest()

    # WiiDisc._open_decrypted_partitions NotImplementedError
    with open_file(iso_path) as opened, pytest.raises(NotImplementedError):
        WiiDisc._open_decrypted_partitions(rom, opened)

    # _WiiPartitionFS error branches
    bad_fst = bytearray(sec0)
    bad_fst[0x428:0x42C] = struct.pack('>I', 1)  # fst_size = 4 (< 12)
    with pytest.raises(ValueError, match='Truncated Wii FST'):
        _WiiPartitionFS(io.BytesIO(bytes(bad_fst)))

    bad_fst2 = bytearray(sec0)
    bad_fst2[0x4000 + 8:0x4000 + 12] = struct.pack('>I', 999)  # total_entries too large
    with pytest.raises(ValueError, match='Invalid Wii FST entry count'):
        _WiiPartitionFS(io.BytesIO(bytes(bad_fst2)))

    # Cache eviction (>4 batches of 16 sectors) on _WiiPartitionStream
    big_iso = bytearray(PART_OFFSET + PART_DATA_REL_OFF + 80 * WII_SECTOR_SIZE)
    big_iso[:len(iso_bytes)] = iso_bytes
    big_iso[PART_OFFSET + 0x2BC:PART_OFFSET + 0x2C0] = struct.pack('>I', (80 * WII_SECTOR_SIZE) >> 2)
    big_stream = _WiiPartitionStream(io.BytesIO(bytes(big_iso)), PART_OFFSET, DUMMY_COMMON_KEY)
    for i in range(0, 80, 16):
        big_stream.seek(i * WII_SECTOR_DATA_SIZE)
        assert len(big_stream.read(4)) == 4


@pytest.mark.parametrize('raw', (None, DUMMY_COMMON_KEY_HEX, DUMMY_COMMON_KEY_HEX.lower(), f'  {DUMMY_COMMON_KEY_HEX}\n'))
def test_plugin_key_config(raw: str | None) -> None:
    config = WiiPluginConfig(wii_common_key=raw)
    assert config.wii_common_key == (None if raw is None else DUMMY_COMMON_KEY_HEX.lower())
    assert DUMMY_COMMON_KEY_HEX.lower() not in repr(config)


@pytest.mark.parametrize('raw', ('', '001122', '00' * 17, 'z' * 32, 123, False, [], {}))
def test_plugin_invalid_key(raw: object, caplog: pytest.LogCaptureFixture, wii_manager: PluginManager) -> None:
    wii_manager.reload_plugin('frit.core.formats', 'nintendo_wii', {'wii_common_key': DUMMY_COMMON_KEY_HEX})
    assert _configured_key() == DUMMY_COMMON_KEY
    caplog.clear()
    caplog.set_level('WARNING')
    wii_manager.reload_plugin('frit.core.formats', 'nintendo_wii', {'wii_common_key': raw})
    assert _configured_key() is None
    assert [(record.levelname, record.message) for record in caplog.records] == [(
        'WARNING', 'Invalid Wii Common Key: expected a 32-character hexadecimal string; proceeding without a key.',
    )]
    assert {info.state.name for info in wii_manager.plugins()} == {'LOADED'}


def test_plugin_key_lifecycle(wii_manager: PluginManager) -> None:
    assert _configured_key() is None
    wii_manager.reload_plugin('frit.core.formats', 'nintendo_wii', {
        'wii_common_key': DUMMY_COMMON_KEY_HEX, 'priorities': {'nintendo-wii-iso': 7},
    })
    assert _configured_key() == DUMMY_COMMON_KEY
    registry = WiiPlugin.REGISTRY()
    assert isinstance(registry, ROMAutodetectionRegistry)
    assert registry.priority(WiiISO) == 7
    wii_manager.unload_plugin('frit.core.formats', 'nintendo_wii')
    assert _configured_key() is None
    assert 'nintendo-wii-iso' not in registry


def test_plugin_failed_load_clears_key(wii_manager: PluginManager) -> None:
    from frit.core.plugin import PluginException

    wii_manager.reload_plugin('frit.core.formats', 'nintendo_wii', {'wii_common_key': DUMMY_COMMON_KEY_HEX})
    with pytest.raises(PluginException, match='failed'):
        wii_manager.reload_plugin('frit.core.formats', 'nintendo_wii', {
            'wii_common_key': DUMMY_COMMON_KEY_HEX, 'priorities': {'unknown': 1},
        })
    assert _configured_key() is None
    assert 'nintendo-wii-iso' not in cast(ROMAutodetectionRegistry, WiiPlugin.REGISTRY())


def test_wad_key_lifecycle(wii_manager: PluginManager) -> None:
    wii_manager.reload_plugin('frit.core.formats', 'nintendo_wii', {
        'vwii_common_key': DUMMY_COMMON_KEY_HEX, 'wii_korean_common_key': DUMMY_TITLE_KEY.hex(),
    })
    assert wii_keys() == (None, DUMMY_TITLE_KEY, DUMMY_COMMON_KEY)
    wii_manager.unload_plugin('frit.core.formats', 'nintendo_wii')
    assert wii_keys() == (None, None, None)


def _plain_wii_iso(*, hashed: bool = True) -> tuple[bytes, bytes, bytes]:
    '''Build a Wii disc whose header disables encryption, or hashes and encryption if `hashed` is false.

       Without encryption, the data of each sector follows its hash header as is, and without hashes, the partition data
       is stored contiguously, as Dolphin reads such discs (Source/Core/DiscIO/VolumeWii.cpp).'''
    iso_bytes, sec0, sec1 = _build_wii_iso()
    iso = bytearray(iso_bytes)
    iso[0x60:0x62] = b'\x00\x01' if hashed else b'\x01\x01'
    start = PART_OFFSET + PART_DATA_REL_OFF

    if hashed:
        iso[start + WII_SECTOR_HEADER_SIZE:start + WII_SECTOR_SIZE] = sec0
        iso[start + WII_SECTOR_SIZE + WII_SECTOR_HEADER_SIZE:start + 2 * WII_SECTOR_SIZE] = sec1
    else:
        iso[start:start + 2 * WII_SECTOR_SIZE] = (sec0 + sec1).ljust(2 * WII_SECTOR_SIZE, b'\0')
        iso[PART_OFFSET + 0x2BC:PART_OFFSET + 0x2C0] = struct.pack('>I', (2 * WII_SECTOR_DATA_SIZE) >> 2)

    return bytes(iso), sec0, sec1


def _check_boot_file(rom: WiiDisc) -> None:
    fs0 = rom['fs0']
    assert isinstance(fs0, ROMFSImage)
    sys_dir = fs0.children['sys']
    assert isinstance(sys_dir, ROMFSDir)
    boot_txt = sys_dir.children['boot.txt']
    assert isinstance(boot_txt, ROMFSFile)
    assert boot_txt.read() == b'Hello Wii Filesystem!'


@pytest.mark.parametrize('hashed', (True, False))
def test_wii_iso_without_encryption(hashed: bool, tmp_path: Path) -> None:
    '''Partitions of discs that disable encryption MUST be read without the common key.'''
    iso_bytes, sec0, sec1 = _plain_wii_iso(hashed=hashed)
    path = tmp_path / 'game.iso'
    path.write_bytes(iso_bytes)
    rom = WiiISO(path)
    _check_boot_file(rom)
    assert rom.hashes['retroachievements_hash'] == _expected_wii_ra_hash(iso_bytes)


@pytest.mark.parametrize(('name', 'serial'), (
    ('game (USA).iso', 'RSTE01'),
    ('game (USA).ISO', 'RSTE01'),
    ('game (USA) (Disc 2).iso', 'RSTE01-1'),
    ('game (USA).gcm', None),
    ('game (USA).GCM', None),
    ('game (USA) (Disc 2).gcm', None),
    ('game (USA).img', None),
    ('game (USA).bin', None),
    ('game (USA)', None),
))
def test_libretro_id_depends_on_extension(name: str, serial: str | None, tmp_path: Path) -> None:
    '''Only images with the .iso extension MUST be identified by serial number, as by extension_to_file_type() in RetroArch.'''
    data = _build_wii_iso()[0]
    path = tmp_path / name
    path.write_bytes(data)
    if serial is not None:
        assert retroarch_serial(data, name) == serial
    rom = WiiISO(path)
    check_libretro_id(rom, libretro_crc(data) if serial is None else f'{serial}|serial')
    # The derived ID is the one RetroArch records for the same image with the .iso extension.
    assert rom.hashes['libretro_derived_id'] == f'{retroarch_serial(data, name)}|serial'
    assert rom.libretro_derived_id_first is (serial is None)


def _wii_gcz(iso: bytes) -> bytes:
    return build_gcz([iso[i:i + 0x8000] for i in range(0, len(iso), 0x8000)], len(iso), 0x8000)


def _wii_ciso(iso: bytes) -> bytes:
    return build_ciso({i // 0x8000: iso[i:i + 0x8000] for i in range(0, len(iso), 0x8000) if any(iso[i:i + 0x8000])}, 0x8000)


def _wii_wbfs(iso: bytes) -> bytes:
    return build_wbfs({0: iso})


@pytest.mark.parametrize(('suffix', 'build', 'full_disc'), [
    ('.gcz', _wii_gcz, False),
    ('.ciso', _wii_ciso, True),
    ('.wbfs', _wii_wbfs, True),
])
def test_wii_encrypted_container_formats(
    suffix: str, build: Callable[[bytes], bytes], full_disc: bool, tmp_path: Path, wii_manager: PluginManager,
) -> None:
    '''GCZ, CISO, and WBFS images MUST be read as the disc they hold, with partitions decrypted with the common key.

       CISO and WBFS images MUST be read as a full single-layer disc.'''
    iso_bytes, sec0, sec1 = _build_wii_iso()
    path = tmp_path / f'game (USA){suffix}'
    path.write_bytes(build(iso_bytes))
    registry = cast(ROMAutodetectionRegistry, WiiPlugin.REGISTRY())
    fmt = suffix.lstrip('.')
    cls = cast('type[WiiDisc]', registry[f'nintendo-wii-{fmt}'])
    assert cls is {'.gcz': WiiGCZ, '.ciso': WiiCISO, '.wbfs': WiiWBFS}[suffix]
    assert registry[f'wii-{fmt}'] is cls
    size = WII_SL_DISC_SIZE if full_disc else len(iso_bytes)

    assert cls.file_match(path) is FormatMatch.FULL_MATCH
    assert NINTENDO_WII.file_match(path) is FormatMatch.FULL_MATCH

    rom = cls(path)
    assert rom.game_id == 'RSTE01'
    assert rom.media is OpticalMedia.WOD_SL
    assert 'fs0' not in rom
    assert rom.hashes['retroachievements_hash'] == _expected_wii_ra_hash(iso_bytes)
    data = rom['data']
    assert data.seek(0, 2) == size
    data.seek(0)
    assert data.read(len(iso_bytes)) == iso_bytes
    assert canonical_files(rom) == ({'.iso': iso_bytes} if cls is WiiGCZ else None)
    # RetroArch identifies GCZ images by their CRC32, reads WBFS images as stored, and decodes the start of CISO images.
    stored = path.read_bytes()
    if suffix == '.gcz':
        check_libretro_id(rom, libretro_crc(stored))
    else:
        serial = retroarch_serial(iso_bytes[:0x440] if suffix == '.ciso' else stored, path.name)
        assert serial == 'RSTE01'
        check_libretro_id(rom, f'{serial}|serial')
    assert rom.hashes['libretro_derived_id'] == f'{retroarch_serial(iso_bytes, path.name)}|serial'
    assert rom.libretro_derived_id_first is (suffix == '.gcz')

    wii_manager.reload_plugin('frit.core.formats', 'nintendo_wii', {'wii_common_key': DUMMY_COMMON_KEY_HEX})
    rom = cls(path)
    _check_boot_file(rom)
    assert rom.hashes['retroachievements_hash'] == _expected_wii_ra_hash(iso_bytes)


def _encrypt_wii_sectors(key: bytes, sectors: list[bytes]) -> bytes:
    '''Encrypt the sectors of a short hash group with the hash headers they have on a disc (https://wiibrew.org/wiki/Wii_disc).'''
    group = sectors + [bytes(WII_SECTOR_DATA_SIZE)] * (64 - len(sectors))
    h0 = [b''.join(sha1(sector[i:i + 0x400]) for i in range(0, WII_SECTOR_DATA_SIZE, 0x400)) for sector in group]
    h1 = [b''.join(map(sha1, h0[i:i + 8])) for i in range(0, 64, 8)]
    h2 = b''.join(map(sha1, h1))
    out = bytearray()

    for index, sector in enumerate(sectors):
        header = h0[index].ljust(0x280, b'\0') + h1[index // 8].ljust(0xC0, b'\0') + h2.ljust(0xC0, b'\0')
        encrypted = _aes_encrypt(key, bytes(16), header)
        out.extend(encrypted + _aes_encrypt(key, encrypted[0x3D0:0x3E0], sector))

    return bytes(out)


def _set_partition(iso: bytearray, offset: int, tmd: bytes, tmd_size: int, data: tuple[int, int]) -> None:
    '''Write the title metadata of a partition, and the fields of its header that locate the metadata and the data.'''
    struct.pack_into('>II', iso, offset + 0x2A4, tmd_size, 0x400 >> 2)
    struct.pack_into('>II', iso, offset + 0x2B8, data[0] >> 2, data[1] >> 2)
    iso[offset + 0x400:offset + 0x400 + len(tmd)] = tmd


def _ra_iso(*, size: int = 0, sectors: int = 12) -> tuple[bytearray, bytes, bytes]:
    '''Build an encrypted disc of at least `size` bytes with data in every place where rcheevos reads a Wii disc.

       It has an update partition, which is not hashed, the data partition, and a channel partition in another group of
       the partition table, whose title metadata is longer than what is hashed of it. rcheevos does not add the offset of
       a partition to that of its data, so the header of the data partition makes it read `sectors` sectors from 0x10000,
       which include the encrypted sectors at 0x60000, and that of the channel partition makes it read the last of these.'''
    iso_bytes, sec0, sec1 = _build_wii_iso()
    iso = bytearray(iso_bytes.ljust(size, b'\0'))
    struct.pack_into('>8I', iso, 0x40000, 2, 0x40020 >> 2, 0, 0, 1, 0x40100 >> 2, 0, 0)
    struct.pack_into('>4I', iso, 0x40020, 0x48000 >> 2, WiiPartitionType.UPDATE, PART_OFFSET >> 2, WiiPartitionType.DATA)
    struct.pack_into('>2I', iso, 0x40100, 0x58000 >> 2, WiiPartitionType.CHANNEL)
    _set_partition(iso, 0x48000, b'\x11' * 0x208, 0x208, (0x40000, WII_SECTOR_SIZE))
    _set_partition(iso, PART_OFFSET, b'\x22' * 0x208, 0x208, (PART_DATA_REL_OFF, sectors * WII_SECTOR_SIZE))
    _set_partition(iso, 0x58000, b'\x33' * 0x7C00, 0x9000, (0x68000, WII_SECTOR_SIZE))
    iso[0x60000:0x70000] = _encrypt_wii_sectors(DUMMY_TITLE_KEY, [sec0, sec1])
    return iso, sec0, sec1


def _ra_plain_iso(*, body_size: int = 0x40, segment_size: int = 0x100) -> bytes:
    '''Build a disc that disables encryption, with partition data at 0x10000, where rcheevos reads it.

       The offsets and sizes of the DOL segments are given divided by 4, which is how rcheevos reads them.'''
    segment = 0x4000 + body_size
    end = 0x10000 + segment + segment_size
    iso = _ra_iso(size=end)[0]
    # Only the data partition is left.
    struct.pack_into('>8I', iso, 0x40000, 1, 0x40028 >> 2, *bytes(6))
    iso[0x61] = 1
    iso[0x10000:0x13000] = b'\x55' * 0x3000
    struct.pack_into('>I', iso, 0x10420, 0x3000 >> 2)
    struct.pack_into('>II', iso, 0x12454, body_size, 0x20)
    offsets = [segment >> 2, 0x3800 >> 2, *bytes(5), 0x3C00 >> 2, *bytes(10)]
    # The second segment is empty, and the eighth is the first data segment.
    sizes = [segment_size >> 2, *bytes(6), 0x120 >> 2, *bytes(10)]
    struct.pack_into('>54I', iso, 0x13000, *offsets, *bytes(18), *sizes)
    iso[0x13800:0x13D20] = b'\x66' * 0x520
    iso[end - segment_size:end] = b'\x77' * segment_size
    return bytes(iso)


def _ra_image(suffix: str, iso: bytes, sec0: bytes, sec1: bytes) -> bytes:
    '''Build an image of the disc built by _ra_iso() in the format with the given extension.'''
    if suffix == '.rvz':
        return _build_wii_rvz(iso, sec0, sec1)
    if suffix == '.wia':
        first_sector = (PART_OFFSET + PART_DATA_REL_OFF) // WII_SECTOR_SIZE
        return build_wia(
            disc_type=RVZDiscType.WII, codec=RVZCompression.PURGE, raw=iso[:first_sector * WII_SECTOR_SIZE],
            partition=(DUMMY_TITLE_KEY, first_sector, [sec0, sec1], []), iso_file_size=len(iso),
        )
    if suffix == '.isz':
        return build_isz(iso)[0]
    return iso if suffix == '.iso' else {'.ciso': _wii_ciso, '.gcz': _wii_gcz, '.wbfs': _wii_wbfs}[suffix](iso)


# RetroAchievements hashes of the synthetic discs built above, which are MD5 digests and not secrets. They are the output of
# rcheevos (https://github.com/RetroAchievements/rcheevos), and not of frit: each disc was written to an ISO image, which
# was passed to rc_hash_generate_from_file() with console ID 19 (RC_CONSOLE_WII), built from both the develop branch at
# b40040b43effce01d8f5f17cf42d7ee869b711f4 and version 12.5.0 (1433173220a7eaede6a9ed7a18e94117be1821e0). Both gave the
# same values, which have to be computed again in the same way if the discs change.

# The disc built by _ra_iso().
_RA_ENCRYPTED: Final = '20ff6722b0d8a8859677c4c7859a7bd0'  # pragma: allowlist secret
# The disc built by _ra_plain_iso(). NFS images of it have the same hash, as Dolphin sets byte 0x61 of the disc header to 1
# in the data it provides to rcheevos for them (Source/Core/DiscIO/NFSBlob.cpp).
_RA_PLAIN: Final = 'f95c21f337322579a844aa1dcd10ddf9'  # pragma: allowlist secret
# The disc built by _ra_iso() for 1025 sectors, with the last two filled with 0x88.
_RA_SECTOR_LIMIT: Final = '73d1de17571ca7228067d2f4f7a3ded0'  # pragma: allowlist secret
# The disc built by _ra_plain_iso() with 0x180000 bytes each of apploader and first DOL segment.
_RA_HEADER_LIMIT: Final = 'a72182d728bd6b2bfea3ced38a94874e'  # pragma: allowlist secret


@pytest.mark.parametrize('suffix', ('.ciso', '.gcz', '.iso', '.isz', '.rvz', '.wbfs', '.wia'))
def test_ra_hash_encrypted(suffix: str, tmp_path: Path) -> None:
    '''Encrypted partitions MUST be hashed as they are stored on the disc, without the common key, in every format.'''
    iso, sec0, sec1 = _ra_iso()
    path = tmp_path / f'game{suffix}'
    path.write_bytes(_ra_image(suffix, bytes(iso), sec0, sec1))
    rom = cast('type[WiiDisc]', cast(ROMAutodetectionRegistry, WiiPlugin.REGISTRY())[f'nintendo-wii-{suffix[1:]}'])(path)
    rom['data'].seek(5)
    assert rom.hashes['retroachievements_hash'] == _RA_ENCRYPTED
    assert rom['data'].tell() == 5


@pytest.mark.parametrize('nfs', (False, True))
def test_ra_hash_unencrypted(nfs: bool, tmp_path: Path) -> None:
    '''Discs without encryption MUST be hashed by their headers and executable, whether or not an NFS image says so itself.'''
    iso = _ra_plain_iso()
    if nfs:
        rom: WiiDisc = WiiNFS(write_nfs(tmp_path / 'title', iso[:0x61] + b'\0' + iso[0x62:]))
    else:
        path = tmp_path / 'game.iso'
        path.write_bytes(iso)
        rom = WiiISO(path)
    assert rom.hashes['retroachievements_hash'] == _RA_PLAIN


def test_ra_hash_limits(tmp_path: Path) -> None:
    '''At most 1024 sectors of a partition, and 1 MiB of its headers, MUST be hashed, but all of each DOL segment.'''
    iso, _, _ = _ra_iso(size=0x10000 + 1025 * WII_SECTOR_SIZE, sectors=1025)
    iso[-2 * WII_SECTOR_SIZE:] = b'\x88' * (2 * WII_SECTOR_SIZE)
    path = tmp_path / 'sectors.iso'
    path.write_bytes(iso)
    assert WiiISO(path).hashes['retroachievements_hash'] == _RA_SECTOR_LIMIT

    path = tmp_path / 'headers.iso'
    path.write_bytes(_ra_plain_iso(body_size=0x180000, segment_size=0x180000))
    assert WiiISO(path).hashes['retroachievements_hash'] == _RA_HEADER_LIMIT


@pytest.mark.parametrize('case', ('no partitions', 'too many partitions', 'truncated', 'truncated segment'))
def test_ra_hash_unavailable(case: str, tmp_path: Path) -> None:
    '''Discs that rcheevos rejects, and images that lack hashed data, MUST NOT get a hash, even if there was one before.'''
    good = tmp_path / 'good.iso'
    good.write_bytes(_ra_iso()[0])
    iso = _ra_iso()[0]
    if case == 'no partitions':
        iso[0x40000:0x40020] = bytes(0x20)
    elif case == 'too many partitions':
        struct.pack_into('>II', iso, 0x40000, 17, 0x40200 >> 2)
        iso[0x40200:0x40288] = struct.pack('>II', PART_OFFSET >> 2, WiiPartitionType.DATA) * 17
    elif case == 'truncated':
        del iso[-1]
    else:
        iso = bytearray(_ra_plain_iso(body_size=0x180000, segment_size=0x180000)[:-1])
    path = tmp_path / 'game.iso'
    path.write_bytes(iso)

    hasher = RAWiiHash()
    assert hasher.value == 'Not Supported'
    hasher.update(WiiISO(good))
    assert hasher.value == _RA_ENCRYPTED
    hasher.update(WiiISO(path))
    assert hasher.value == 'Not Supported'


# The disc is stored from the second WBFS sector of the image, and these split points put the disc header, partition
# table, and ticket in the first file, the partition data in the second file, and the rest of the image in the third.
_WBFS_SPLITS: Final = (WBFS_SECTOR + PART_OFFSET + PART_DATA_REL_OFF + 0x100, WBFS_SECTOR + PART_OFFSET + PART_DATA_REL_OFF + 0x9000)


def _write_split_wbfs(directory: Path, stem: str = 'game', extension: str = '.wbfs') -> tuple[list[Path], bytes, bytes, bytes]:
    '''Write a split WBFS image holding the test disc, named as Dolphin names the files of split images.'''
    iso_bytes, sec0, sec1 = _build_wii_iso()
    data = build_wbfs({0: iso_bytes})
    bounds = (0, *_WBFS_SPLITS, len(data))
    paths = [directory / f'{stem}{extension if index == 0 else extension[:-1] + str(index)}' for index in range(3)]

    for path, start, end in zip(paths, bounds, bounds[1:], strict=False):
        path.write_bytes(data[start:end])

    return paths, iso_bytes, sec0, sec1


def test_wii_wbfs_split(tmp_path: Path, wii_manager: PluginManager, caplog: pytest.LogCaptureFixture) -> None:
    '''Split WBFS images MUST be read from all of their files, which MUST be exposed as parts and hashed.'''
    wii_manager.reload_plugin('frit.core.formats', 'nintendo_wii', {'wii_common_key': DUMMY_COMMON_KEY_HEX})
    paths, iso_bytes, sec0, sec1 = _write_split_wbfs(tmp_path)
    assert WiiWBFS.META.multi_file

    assert WiiWBFS.file_match(paths[0]) is FormatMatch.FULL_MATCH
    rom = WiiWBFS(paths[0])
    assert not caplog.records

    assert rom.game_id == 'RSTE01'
    data = rom['data']
    assert data.read(len(iso_bytes)) == iso_bytes
    _check_boot_file(rom)
    assert rom.hashes['retroachievements_hash'] == _expected_wii_ra_hash(iso_bytes)
    assert rom['file01'].name == 'game.wbf1'
    assert rom['file02'].name == 'game.wbf2'
    assert 'file03' not in rom
    assert [view.name for view in rom.match_views if view.role is ROMViewRole.STORED] == ['game.wbfs', 'game.wbf1', 'game.wbf2']
    assert rom._storage_hash_paths == tuple(paths)
    assert rom.primary_path == paths[0]
    assert rom.secondary_paths == (paths[1], paths[2])
    assert rom.renamable_files == {paths[0]: '.wbfs', paths[1]: '.wbf1', paths[2]: '.wbf2'}
    serial = retroarch_serial(paths[0].read_bytes(), paths[0].name)
    assert serial == 'RSTE01'
    check_libretro_id(rom, f'{serial}|serial')


def test_wii_wbfs_split_ten_files(tmp_path: Path) -> None:
    '''Split WBFS images MUST be read from up to ten files, the `.wbfs` file and `.wbf1` through `.wbf9`.'''
    iso_bytes, _, _ = _build_wii_iso()
    data = build_wbfs({0: iso_bytes})
    step = -(-len(data) // 10)
    paths = [tmp_path / ('game.wbfs' if index == 0 else f'game.wbf{index}') for index in range(10)]

    for index, path in enumerate(paths):
        path.write_bytes(data[index * step:(index + 1) * step])

    rom = WiiWBFS(paths[0])
    assert rom['data'].read(len(iso_bytes)) == iso_bytes
    assert rom['file09'].name == 'game.wbf9'
    assert 'file10' not in rom


def test_wii_wbfs_split_upper_case(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    '''The files of a split WBFS image MUST be found with the case of the name of the opened file.'''
    paths, iso_bytes, _, _ = _write_split_wbfs(tmp_path, 'GAME', '.WBFS')
    assert [path.name for path in paths] == ['GAME.WBFS', 'GAME.WBF1', 'GAME.WBF2']
    rom = WiiWBFS(paths[0])
    assert rom['data'].read(len(iso_bytes)) == iso_bytes

    assert WiiWBFS(paths[2])['data'].read(len(iso_bytes)) == iso_bytes
    assert 'reading the image from GAME.WBFS' in caplog.text


def test_wii_wbfs_split_opened_from_later_file(tmp_path: Path, wii_manager: PluginManager, caplog: pytest.LogCaptureFixture) -> None:
    '''Opening a later file of a split WBFS image MUST warn and read the image from its first file.'''
    wii_manager.reload_plugin('frit.core.formats', 'nintendo_wii', {'wii_common_key': DUMMY_COMMON_KEY_HEX})
    paths, iso_bytes, _, _ = _write_split_wbfs(tmp_path)

    assert WiiWBFS.file_match(paths[1]) is FormatMatch.FULL_MATCH
    assert NINTENDO_WII.file_match(paths[1]) is FormatMatch.FULL_MATCH
    assert not caplog.records

    rom = WiiWBFS(paths[1])
    assert 'game.wbf1 is not the first file of a split WBFS image, reading the image from game.wbfs' in caplog.messages

    assert rom['data'].read(len(iso_bytes)) == iso_bytes
    _check_boot_file(rom)
    assert rom['raw'].name == 'game.wbf1'
    assert rom['file01'].name == 'game.wbfs'
    assert rom['file02'].name == 'game.wbf2'
    assert set(rom._storage_hash_paths) == set(paths)
    # The ROM is the one read from the .wbfs file, so the file it was loaded from is one of its secondary paths.
    assert rom.primary_path == paths[0]
    assert rom.secondary_paths == (paths[1], paths[2])
    assert rom.renamable_files == {paths[0]: '.wbfs', paths[1]: '.wbf1', paths[2]: '.wbf2'}

    paths[0].unlink()
    assert WiiWBFS.file_match(paths[1]) is FormatMatch.BAD_STRUCTURE

    caplog.clear()

    with pytest.raises(InvalidFormat, match='Missing WBFS image file: game.wbfs'):
        WiiWBFS(paths[1])

    assert 'not the first file' in caplog.text


def test_wii_wbfs_split_missing_files(tmp_path: Path, wii_manager: PluginManager, caplog: pytest.LogCaptureFixture) -> None:
    '''Split WBFS images with missing files MUST be detected and read with a warning, with the missing data unavailable.

       WBFS sectors are read whole, so a sector that is not held entirely by the files is unavailable.'''
    wii_manager.reload_plugin('frit.core.formats', 'nintendo_wii', {'wii_common_key': DUMMY_COMMON_KEY_HEX})
    iso_bytes, _, _ = _build_wii_iso()
    data = build_wbfs({0: iso_bytes, 1: b'\x01' * 4, 2: b'\x02' * 4})
    # The first file holds the header sector and disc sector 0, the missing second file holds disc sector 1 and half
    # of disc sector 2, and the third file holds the rest of disc sector 2.
    paths = (tmp_path / 'game.wbfs', tmp_path / 'game.wbf2')
    paths[0].write_bytes(data[:2 * WBFS_SECTOR])
    paths[1].write_bytes(data[3 * WBFS_SECTOR + WBFS_SECTOR // 2:])

    assert WiiWBFS.file_match(paths[0]) is FormatMatch.FULL_MATCH
    assert NINTENDO_WII.file_match(paths[0]) is FormatMatch.FULL_MATCH
    assert not caplog.records

    rom = WiiWBFS(paths[0])
    message = f'WBFS image game.wbfs is missing {len(data) - 2 * WBFS_SECTOR} bytes of data, which are unavailable: game.wbf1 is missing'
    assert message in caplog.text
    assert 'Ignoring files that are not used by the WBFS image game.wbfs: game.wbf2' in caplog.messages

    # The later file is not used, as the files are found in order until one is missing.
    assert 'file01' not in rom
    assert rom.secondary_paths == ()
    assert rom.game_id == 'RSTE01'
    assert rom.region is WiiRegion.NTSC_U
    _check_boot_file(rom)
    stream = rom['data']
    assert stream.read(len(iso_bytes)) == iso_bytes

    for sector in (1, 2):
        stream.seek(sector * WBFS_SECTOR)

        with pytest.raises(DiscImageError, match=f'WBFS sector {sector} is stored in a missing file'):
            stream.read(4)

    assert rom._whole_hash_data is None


def test_wii_wbfs_split_extra_files(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    '''Files that a split WBFS image does not need MUST be ignored with a warning, and MUST NOT be read as the image themselves.'''
    paths, iso_bytes, _, _ = _write_split_wbfs(tmp_path)
    extra = tmp_path / 'game.wbf3'

    for path in (extra, tmp_path / 'game.wbf5'):
        path.write_bytes(b'left over')

    assert WiiWBFS.file_match(paths[0]) is FormatMatch.FULL_MATCH
    assert not caplog.records

    rom = WiiWBFS(paths[0])
    assert caplog.messages == ['Ignoring files that are not used by the WBFS image game.wbfs: game.wbf3, game.wbf5']
    assert rom['data'].read(len(iso_bytes)) == iso_bytes
    assert 'file03' not in rom
    assert rom.secondary_paths == (paths[1], paths[2])
    assert set(rom.renamable_files) == set(paths)

    assert WiiWBFS.file_match(extra) is FormatMatch.BAD_STRUCTURE

    with pytest.raises(InvalidFormat, match='game.wbf3 is not used by the WBFS image game.wbfs'):
        WiiWBFS(extra)


def test_wii_wbfs_in_archive(tmp_path: Path) -> None:
    '''A split WBFS image in an archive MUST be found from its `.wbfs` file.'''
    paths, iso_bytes, _, _ = _write_split_wbfs(tmp_path)
    archive = tmp_path / 'game.zip'

    with ZipFile(archive, 'w') as zf:
        for path in paths:
            zf.write(path, path.name)

    assert WiiWBFS.file_match(archive) is FormatMatch.FULL_MATCH
    rom = WiiWBFS(archive)
    assert rom['data'].read(len(iso_bytes)) == iso_bytes
    assert rom['file02'].name == 'game.wbf2'

    ambiguous = tmp_path / 'ambiguous.zip'

    with ZipFile(ambiguous, 'w') as zf:
        zf.write(paths[0], 'a.wbfs')
        zf.write(paths[0], 'b.wbfs')

    assert WiiWBFS.file_match(ambiguous) is FormatMatch.UNDETECTABLE


def test_wii_wbfs_other_name(tmp_path: Path) -> None:
    '''WBFS images that are not named as WBFS files MUST be read from the opened file alone.'''
    paths, iso_bytes, _, _ = _write_split_wbfs(tmp_path)
    path = tmp_path / 'game.img'
    path.write_bytes(b''.join(path.read_bytes() for path in paths))
    assert WiiWBFS.file_match(path) is FormatMatch.STRUCTURE_MATCH
    rom = WiiWBFS(path)
    assert rom['data'].read(len(iso_bytes)) == iso_bytes
    assert 'file01' not in rom
    assert rom.primary_path == path
    assert rom.secondary_paths == ()
    assert rom.renamable_files == {path: '.img'}


def test_wii_isz_split(tmp_path: Path, wii_manager: PluginManager) -> None:
    '''The files of a split ISZ image MUST be renamable together.'''
    wii_manager.reload_plugin('frit.core.formats', 'nintendo_wii', {'wii_common_key': DUMMY_COMMON_KEY_HEX})
    iso_bytes, _, _ = _build_wii_iso()
    paths = (tmp_path / 'game.isz', tmp_path / 'game.i01')
    for path, data in zip(paths, build_isz(iso_bytes, split=True), strict=True):
        path.write_bytes(data)
    rom = WiiISZ(paths[0])

    assert (rom.primary_path, *rom.secondary_paths) == paths
    assert rom.renamable_files == {paths[0]: '.isz', paths[1]: '.i01'}


def test_wii_disc_base_load_files(tmp_path: Path) -> None:
    '''The default WiiDisc._load_files() MUST return the data from _load() and no other files.'''
    iso_bytes, _, _ = _build_wii_iso()
    path = tmp_path / 'game.iso'
    path.write_bytes(iso_bytes)

    with open_file(path) as opened:
        data, files = WiiISO._load_files(opened, report=True)
        assert files == ()
        assert data.read(6) == b'RSTE01'

    # ROMs in formats that are not multi-file have no secondary paths.
    rom = WiiISO(path)
    assert rom.primary_path == path
    assert rom.secondary_paths == ()


def test_wii_wia(tmp_path: Path) -> None:
    '''WIA images MUST be read with their partitions decrypted without the common key.'''
    iso_bytes, sec0, sec1 = _build_wii_iso()
    first_sector = (PART_OFFSET + PART_DATA_REL_OFF) // WII_SECTOR_SIZE
    path = tmp_path / 'game.wia'
    path.write_bytes(build_wia(
        disc_type=RVZDiscType.WII, codec=RVZCompression.PURGE, raw=iso_bytes[:first_sector * WII_SECTOR_SIZE],
        partition=(DUMMY_TITLE_KEY, first_sector, [sec0, sec1], []), iso_file_size=len(iso_bytes),
    ))
    registry = cast(ROMAutodetectionRegistry, WiiPlugin.REGISTRY())
    assert registry['nintendo-wii-wia'] is WiiWIA
    assert registry['wii-wia'] is WiiWIA
    assert WiiWIA.file_match(path) is FormatMatch.FULL_MATCH
    assert WiiRVZ.file_match(path, ignore_extensions=True) is FormatMatch.BAD_STRUCTURE

    rom = WiiWIA(path)
    assert rom.game_id == 'RSTE01'
    _check_boot_file(rom)
    assert rom.hashes['retroachievements_hash'] == _expected_wii_ra_hash(iso_bytes)
    assert retroarch_serial(path.read_bytes(), path.name) == 'RSTE01'
    check_libretro_id(rom, 'RSTE01|serial')

    rvz = tmp_path / 'game.rvz'
    rvz.write_bytes(_build_wii_rvz(iso_bytes, sec0, sec1))
    assert WiiWIA.file_match(rvz, ignore_extensions=True) is FormatMatch.BAD_STRUCTURE

    gc = tmp_path / 'gc.wia'
    gc.write_bytes(build_wia(raw=iso_bytes[:0x60000], iso_file_size=len(iso_bytes)))
    assert WiiWIA.file_match(gc) is FormatMatch.BAD_STRUCTURE



@pytest.mark.parametrize('wia', (False, True))
def test_wii_rvz_and_wia_open_image_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wia: bool) -> None:
    '''Loading a Wii RVZ or WIA image MUST parse the image once, and read its partitions through the same parsed image.'''
    iso_bytes, sec0, sec1 = _build_wii_iso()

    if wia:
        first_sector = (PART_OFFSET + PART_DATA_REL_OFF) // WII_SECTOR_SIZE
        path = tmp_path / 'game.wia'
        path.write_bytes(build_wia(
            disc_type=RVZDiscType.WII, codec=RVZCompression.PURGE, raw=iso_bytes[:first_sector * WII_SECTOR_SIZE],
            partition=(DUMMY_TITLE_KEY, first_sector, [sec0, sec1], []), iso_file_size=len(iso_bytes),
        ))
        fmt: type[WiiDisc] = WiiWIA
    else:
        path = tmp_path / 'game.rvz'
        path.write_bytes(_build_wii_rvz(iso_bytes, sec0, sec1))
        fmt = WiiRVZ

    opened = []
    original = rvz_open_image

    def counting_open_image(*args: Any, **kwargs: Any) -> RVZFile:
        opened.append(original(*args, **kwargs))
        return opened[-1]

    monkeypatch.setattr(wii_module, 'open_image', counting_open_image)
    rom = fmt(path)
    assert len(opened) == 1
    _check_boot_file(rom)
    assert len(opened) == 1


def test_wii_nfs(tmp_path: Path) -> None:
    '''NFS images MUST be read with the key of the title, and their partitions without the common key.'''
    iso_bytes, sec0, sec1 = _plain_wii_iso()
    path = write_nfs(tmp_path / 'title', iso_bytes)
    registry = cast(ROMAutodetectionRegistry, WiiPlugin.REGISTRY())
    assert registry['nintendo-wii-nfs'] is WiiNFS
    assert registry['wii-nfs'] is WiiNFS
    assert WiiNFS.META.multi_file
    assert WiiNFS.file_match(path) is FormatMatch.FULL_MATCH
    assert NINTENDO_WII.file_match(path) is FormatMatch.FULL_MATCH

    rom = WiiNFS(path)
    # The names of the files of the image are fixed, so none of them can be renamed.
    assert rom.renamable_files == {}
    assert rom.game_id == 'RSTE01'
    assert rom.media is OpticalMedia.WOD_SL
    _check_boot_file(rom)
    assert rom.hashes['retroachievements_hash'] == _expected_wii_ra_hash(iso_bytes)
    data = rom['data']
    assert data.seek(0, 2) == WII_SL_DISC_SIZE
    data.seek(0)
    assert data.read(len(iso_bytes)) == iso_bytes
    # RetroArch does not read NFS images as discs, and identifies each file by its CRC32.
    check_libretro_id(rom, libretro_crc(path.read_bytes()))
    assert rom.hashes['libretro_derived_id'] == f'{retroarch_serial(iso_bytes, "game.iso")}|serial' == 'RSTE01|serial'
    assert rom.libretro_derived_id_first


def test_nfs_conversion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    iso, _, _ = _plain_wii_iso()
    path = write_nfs(tmp_path / 'title', iso)
    # Exercise every populated block without writing the zero padding of a full Wii disc.
    monkeypatch.setattr('frit.core.formats.nintendo.wii.standard_disc_size', lambda *_args, **_kwargs: len(iso))
    target = tmp_path / 'decrypted.iso'
    WiiISO.convert(WiiNFS(path), target)
    assert target.read_bytes() == iso[:0x61] + bytes([1]) + iso[0x62:]
    _check_boot_file(WiiISO(target))


def test_wii_nfs_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The other files of an NFS image and the key of its title MUST be exposed as parts and secondary paths.'''
    # Split the image into files much smaller than the 250 MB files of real images.
    monkeypatch.setattr('frit.core.rom.optical.gcwii.NFS_MAX_FILE_SIZE', 0x10000)
    iso_bytes, _, _ = _plain_wii_iso()
    path = write_nfs(tmp_path / 'title', iso_bytes, file_size=0x10000)
    later = sorted(path.parent.glob('hif_*.nfs'))[1:]
    assert len(later) > 1
    key = tmp_path / 'title' / 'code' / 'htk.bin'

    rom = WiiNFS(path)
    _check_boot_file(rom)
    names = [rom[f'file{index:02}'].name for index in range(1, len(later) + 2)]
    assert names == [*(file.name for file in later), '../code/htk.bin']
    assert f'file{len(later) + 2:02}' not in rom
    assert rom.primary_path == path
    # The key is found at its own path, without the `..` of its name.
    assert rom.secondary_paths == (*later, key)
    assert rom._storage_hash_paths == (path, *later, key)

    # A missing later file prevents the image from being read.
    later[-1].unlink()
    assert WiiNFS.file_match(path) is FormatMatch.BAD_STRUCTURE


def test_wii_nfs_in_archive(tmp_path: Path) -> None:
    '''An NFS image in an archive MUST be found from its only content/hif_000000.nfs file.'''
    iso_bytes, _, _ = _plain_wii_iso()
    title = tmp_path / 'title'
    path = write_nfs(title, iso_bytes)
    archive = tmp_path / 'title.zip'

    with ZipFile(archive, 'w') as zf:
        zf.write(path, 'title/content/hif_000000.nfs')
        zf.write(title / 'code' / 'htk.bin', 'title/code/htk.bin')
        zf.writestr('title/meta/meta.xml', '<menu/>')

    assert WiiNFS.file_match(archive) is FormatMatch.FULL_MATCH
    rom = WiiNFS(archive)
    _check_boot_file(rom)
    assert rom.secondary_paths == (archive / 'title' / 'code' / 'htk.bin',)

    ambiguous = tmp_path / 'ambiguous.zip'

    with ZipFile(ambiguous, 'w') as zf:
        zf.write(path, 'a/content/hif_000000.nfs')
        zf.write(path, 'b/content/hif_000000.nfs')

    assert WiiNFS.file_match(ambiguous) is FormatMatch.UNDETECTABLE


def test_wii_nfs_archive_named_content(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''An NFS image in the root of an archive named `content` MUST NOT be read with a key from outside of the archive.'''
    monkeypatch.setattr(Zip, '_match_format', classmethod(
        lambda cls, file, **kwargs: FormatMatch.FULL_MATCH if file.name == 'content' else FormatMatch.NO_MATCH,
    ))
    iso_bytes, _, _ = _plain_wii_iso()
    title = tmp_path / 'title'
    path = write_nfs(title, iso_bytes)
    key = title / 'code' / 'htk.bin'

    for name, with_key in (('without', False), ('with', True)):
        archive = tmp_path / name / 'content'
        (archive.parent / 'code').mkdir(parents=True)
        (archive.parent / 'code' / 'htk.bin').write_bytes(key.read_bytes())

        with ZipFile(archive, 'w') as zf:
            zf.write(path, 'hif_000000.nfs')
            if with_key:
                zf.write(key, 'code/htk.bin')

        if with_key:
            rom = WiiNFS(archive / 'hif_000000.nfs')
            _check_boot_file(rom)
            assert rom.secondary_paths == (archive / 'code' / 'htk.bin',)
        else:
            with pytest.raises(InvalidFormat, match='Missing NFS image file'):
                WiiNFS(archive / 'hif_000000.nfs')


@pytest.mark.parametrize(('options', 'message'), [
    ({'name': 'hif_000001.nfs'}, 'must start with'),
    ({'directory': 'other'}, 'must start with'),
    ({'key': False}, 'Missing NFS image file'),
])
def test_wii_nfs_requires_layout(options: dict[str, Any], message: str, tmp_path: Path) -> None:
    '''NFS images MUST start with content/hif_000000.nfs and have the key of the title next to that directory.'''
    iso_bytes, _, _ = _plain_wii_iso()
    path = write_nfs(tmp_path, iso_bytes, **options)
    assert WiiNFS.file_match(path) is FormatMatch.BAD_STRUCTURE

    with pytest.raises(InvalidFormat, match=message):
        WiiNFS(path)


@pytest.mark.parametrize('separate_decoder', (False, True))
def test_wii_constructor_closes_input_on_failure(
    separate_decoder: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / 'bad.iso'
    path.write_bytes(b'bad image')
    opened = open_file(path)
    monkeypatch.setattr(wii_module, 'open_file', lambda *args, **kwargs: opened)
    decoder = BytesIO(b'bad data') if separate_decoder else opened.file
    monkeypatch.setattr(WiiISO, '_load', classmethod(lambda cls, file: decoder))
    with pytest.raises(InvalidFormat):
        WiiISO(path)
    assert decoder.closed and opened.file.closed and opened.unpatched_file.closed


def test_isz_libretro_id(tmp_path: Path) -> None:
    '''RetroArch does not decode ISZ images, and identifies them by the CRC32 of the file. The derived ID is that of the disc.'''
    data = _build_wii_iso()[0]
    for name, serial in (('Game', 'RSTE01'), ('Game (Disc 2)', 'RSTE01-1')):
        assert retroarch_serial(data, name) == serial
        check_isz_libretro_id(WiiISZ, tmp_path, data, serial=serial, name=name)
