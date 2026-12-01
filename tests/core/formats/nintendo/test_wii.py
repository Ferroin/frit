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

import pytest

lazy from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

lazy import frit.core.formats.nintendo.wii as wii_module

lazy from frit.core.file import open_file
lazy from frit.core.formats.nintendo import NINTENDO_WII, WiiCISO, WiiGCZ, WiiISO, WiiNFS, WiiRVZ, WiiWBFS, WiiWIA
lazy from frit.core.formats.nintendo._wii_plugin import WiiPlugin, WiiPluginConfig, wii_keys
lazy from frit.core.formats.nintendo.wii import WII_MAGIC, WII_SL_SIZE, LibRetroWiiSerial, RAWiiHash, WiiDisc, WiiPartitionType, WiiRegion
lazy from frit.core.registry import ROMAutodetectionRegistry
lazy from frit.core.rom.base import ROMFSDir, ROMFSFile, ROMFSImage
lazy from frit.core.rom.optical.base import OpticalMedia
lazy from frit.core.rom.optical.gcwii import WII_SL_DISC_SIZE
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
lazy from tests.dolphin_images import build_ciso, build_gcz, build_wbfs, build_wia, nfs_block, nfs_header
lazy from tests.helpers import private_rom_plugin
lazy from tests.upstream_ids import check_libretro_id, libretro_crc, retroarch_serial

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path
    from typing import Any, Final

    from frit.core.plugin import PluginManager
    from frit.core.rom.base import ROM

# Purely synthetic dummy key for unit tests only.
DUMMY_COMMON_KEY_HEX: Final = '00112233445566778899AABBCCDDEEFF'  # pragma: allowlist secret
DUMMY_COMMON_KEY: Final = bytes.fromhex(DUMMY_COMMON_KEY_HEX)
DUMMY_TITLE_KEY: Final = bytes.fromhex('FFEEDDCCBBAA99887766554433221100')
DUMMY_TITLE_ID: Final = b'RSTE01\x00\x00'

PART_OFFSET: Final = 0x50000
PART_DATA_REL_OFF: Final = 0x10000  # relative to PART_OFFSET -> 0x60000


@pytest.fixture(autouse=True)
def wii_manager(monkeypatch: pytest.MonkeyPatch) -> Iterator[PluginManager]:
    with private_rom_plugin(monkeypatch, 'nintendo_wii') as manager:
        yield manager


def _configured_key() -> bytes | None:
    return wii_keys()[0]


def _aes_encrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    enc = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return enc.update(data) + enc.finalize()


def _build_decrypted_partition_sectors() -> tuple[bytes, bytes]:
    '''Build 2 decrypted 0x7C00-byte Wii partition sectors containing boot, apploader, DOL, FST, and a file.'''
    buf = bytearray(2 * WII_SECTOR_DATA_SIZE)
    # Boot header
    buf[0:6] = b'RSTE01'
    buf[0x18:0x1C] = WII_MAGIC
    buf[0x20:0x29] = b'Test Wii\x00'

    # Boot info at 0x400: dol_off4, fst_off4, fst_size4
    dol_off = 0x3000
    fst_off = 0x4000
    file_off = 0x8000  # in sector 1!

    file_content = b'Hello Wii Filesystem!'

    # Build FST: root(0), dir "sys"(1), file "boot.txt"(2)
    str_table = b'sys\x00boot.txt\x00'
    fst_entries = (
        struct.pack('>III', 0x01000000, 0, 3)
        + struct.pack('>III', 0x01000000 | 0, 0, 3)
        + struct.pack('>III', 0x00000000 | 4, file_off >> 2, len(file_content))
    )
    fst_bytes = fst_entries + str_table

    buf[0x400:0x430] = struct.pack('>LL24xLLLL', 0, 0, dol_off >> 2, fst_off >> 2, len(fst_bytes) >> 2, 0x100)
    # The FST size is stored divided by 4, so the FST is padded to a multiple of 4 bytes.
    while len(fst_bytes) % 4:
        fst_bytes += b'\x00'
    buf[0x400:0x430] = struct.pack('>LL24xLLLL', 0, 0, dol_off >> 2, fst_off >> 2, len(fst_bytes) >> 2, 0x100)
    buf[fst_off:fst_off + len(fst_bytes)] = fst_bytes

    # Apploader at 0x2440
    app_body = 0x40
    app_trailer = 0x20
    buf[0x2440:0x2460] = struct.pack('>10s6xLLL4x', b'2007/01/01', 0x81200000, app_body, app_trailer)
    buf[0x2460:0x2460 + app_body + app_trailer] = b'\xAA' * (app_body + app_trailer)

    # DOL at 0x3000: text0 at 0x3400 size 0x100
    offsets = [0] * 18
    sizes = [0] * 18
    offsets[0] = 0x3400
    sizes[0] = 0x100
    buf[dol_off:dol_off + 0xD8] = struct.pack('>54L', *offsets, *([0x80003100] * 18), *sizes)
    buf[0x3400:0x3500] = b'\x55' * 0x100

    # The file is in sector 1, which starts at 0x7C00.
    buf[file_off:file_off + len(file_content)] = file_content

    sec0 = bytes(buf[:WII_SECTOR_DATA_SIZE])
    sec1 = bytes(buf[WII_SECTOR_DATA_SIZE:2 * WII_SECTOR_DATA_SIZE])
    return sec0, sec1


def _expected_wii_ra_hash(sec0: bytes, sec1: bytes) -> str:
    part = sec0 + sec1
    hdr = part[:0x2440 + 0x20 + 0x40 + 0x20]
    seg = part[0x3400:0x3500]
    return hashlib.md5(hdr + seg).hexdigest()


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
    assert rom_no_key.hashes['retroachievements_hash'] == 'Requires Encryption Key'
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
    assert rom_with_key.hashes['retroachievements_hash'] == _expected_wii_ra_hash(sec0, sec1)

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
    assert rom.hashes['retroachievements_hash'] == _expected_wii_ra_hash(sec0, sec1)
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

    # Non-DATA partition -> _data_partition is None and bad FST is skipped cleanly
    upd_iso = bytearray(iso_bytes)
    upd_iso[0x40024:0x40028] = struct.pack('>I', int(WiiPartitionType.UPDATE))
    upd_path = tmp_path / 'update.iso'
    upd_path.write_bytes(bytes(upd_iso))
    upd_rom = WiiISO(upd_path)
    assert upd_rom._data_partition is None
    assert upd_rom.hashes['retroachievements_hash'] == 'Requires Encryption Key'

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
    assert rom.hashes['retroachievements_hash'] == _expected_wii_ra_hash(sec0, sec1)


@pytest.mark.parametrize('partition_size', (0x2441, 0x3001, 0x3401))
def test_ra_hash_truncated_partition(
    partition_size: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A truncated partition MUST clear any earlier digest and report an unavailable hash.'''
    image, sec0, sec1 = _plain_wii_iso(hashed=False)
    path = tmp_path / 'game.iso'
    path.write_bytes(image)
    rom = WiiISO(path)
    hasher = RAWiiHash()
    hasher.update(rom)
    assert hasher.value == _expected_wii_ra_hash(sec0, sec1)

    part = BytesIO((sec0 + sec1)[:partition_size])
    monkeypatch.setattr(WiiDisc, '_data_partition', property(lambda self: part))
    hasher.update(rom)
    assert hasher.value == 'Not Supported'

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
    assert rom.hashes['retroachievements_hash'] == 'Requires Encryption Key'
    data = rom['data']
    assert data.seek(0, 2) == size
    data.seek(0)
    assert data.read(len(iso_bytes)) == iso_bytes
    # RetroArch identifies GCZ images by their CRC32, reads WBFS images as stored, and decodes the start of CISO images.
    stored = path.read_bytes()
    if suffix == '.gcz':
        check_libretro_id(rom, libretro_crc(stored))
    else:
        serial = retroarch_serial(iso_bytes[:0x440] if suffix == '.ciso' else stored, path.name)
        assert serial == 'RSTE01'
        check_libretro_id(rom, f'{serial}|serial')

    wii_manager.reload_plugin('frit.core.formats', 'nintendo_wii', {'wii_common_key': DUMMY_COMMON_KEY_HEX})
    rom = cls(path)
    _check_boot_file(rom)
    assert rom.hashes['retroachievements_hash'] == _expected_wii_ra_hash(sec0, sec1)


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
    assert rom.hashes['retroachievements_hash'] == _expected_wii_ra_hash(sec0, sec1)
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

NFS_TEST_KEY: Final = bytes(range(0x40, 0x50))


def _write_nfs(root: Path, disc: bytes, *, key: bool = True, name: str = 'hif_000000.nfs', directory: str = 'content') -> Path:
    '''Write the disc as an NFS image holding the blocks it does not leave empty, and the key of the title.'''
    blocks = [disc[i:i + 0x8000].ljust(0x8000, b'\0') for i in range(0, len(disc), 0x8000)]
    used = [index for index, block in enumerate(blocks) if any(block)]
    ranges: list[tuple[int, int]] = []

    for index in used:
        if ranges and ranges[-1][0] + ranges[-1][1] == index:
            ranges[-1] = (ranges[-1][0], ranges[-1][1] + 1)
        else:
            ranges.append((index, 1))

    path = root / directory / name
    path.parent.mkdir(parents=True)
    path.write_bytes(nfs_header(ranges) + b''.join(nfs_block(NFS_TEST_KEY, index, blocks[index]) for index in used))

    if key:
        (root / 'code').mkdir()
        (root / 'code' / 'htk.bin').write_bytes(NFS_TEST_KEY)

    return path


def test_wii_nfs(tmp_path: Path) -> None:
    '''NFS images MUST be read with the key of the title, and their partitions without the common key.'''
    iso_bytes, sec0, sec1 = _plain_wii_iso()
    path = _write_nfs(tmp_path / 'title', iso_bytes)
    registry = cast(ROMAutodetectionRegistry, WiiPlugin.REGISTRY())
    assert registry['nintendo-wii-nfs'] is WiiNFS
    assert registry['wii-nfs'] is WiiNFS
    assert WiiNFS.file_match(path) is FormatMatch.FULL_MATCH
    assert NINTENDO_WII.file_match(path) is FormatMatch.FULL_MATCH

    rom = WiiNFS(path)
    assert rom.game_id == 'RSTE01'
    assert rom.media is OpticalMedia.WOD_SL
    _check_boot_file(rom)
    assert rom.hashes['retroachievements_hash'] == _expected_wii_ra_hash(sec0, sec1)
    data = rom['data']
    assert data.seek(0, 2) == WII_SL_DISC_SIZE
    data.seek(0)
    assert data.read(len(iso_bytes)) == iso_bytes
    # RetroArch does not read NFS images as discs, and identifies each file by its CRC32.
    check_libretro_id(rom, libretro_crc(path.read_bytes()))


def test_nfs_conversion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    iso, _, _ = _plain_wii_iso()
    path = _write_nfs(tmp_path / 'title', iso)
    # Exercise every populated block without writing the zero padding of a full Wii disc.
    monkeypatch.setattr('frit.core.formats.nintendo.wii.standard_disc_size', lambda *_args, **_kwargs: len(iso))
    target = tmp_path / 'decrypted.iso'
    WiiISO.convert(WiiNFS(path), target)
    assert target.read_bytes() == iso[:0x61] + bytes([1]) + iso[0x62:]
    _check_boot_file(WiiISO(target))


@pytest.mark.parametrize(('options', 'message'), [
    ({'name': 'hif_000001.nfs'}, 'must start with'),
    ({'directory': 'other'}, 'must start with'),
    ({'key': False}, 'Missing NFS image file'),
])
def test_wii_nfs_requires_layout(options: dict[str, Any], message: str, tmp_path: Path) -> None:
    '''NFS images MUST start with content/hif_000000.nfs and have the key of the title next to that directory.'''
    iso_bytes, _, _ = _plain_wii_iso()
    path = _write_nfs(tmp_path, iso_bytes, **options)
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
