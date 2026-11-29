# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.nintendo.gamecube

   Disc structure expectations follow the disc header, BI2, apploader, and DOL descriptions in Yet Another GameCube
   Documentation (https://www.gc-forever.com/yagcd/chap13.html), with BI2 region codes as used by Dolphin
   (Source/Core/DiscIO/Enums.h). RetroAchievements hash expectations follow rc_hash_gamecube() and
   rc_hash_nintendo_disc_partition() in rcheevos (src/hash/rc_hash_disc.c), and libretro ID expectations follow
   detect_gc_game() and cue_append_multi_disc_suffix() in RetroArch (tasks/task_database_cue.c).

   No legally redistributable homebrew GameCube disc image smaller than 8 MiB is available, so all disc images are
   synthetic. Expected hash values are computed in the tests from the synthetic disc contents, following the
   algorithms above.
'''

from typing import TYPE_CHECKING, cast
lazy import hashlib
lazy import struct

lazy from zipfile import ZipFile

import pytest

lazy from frit.core.file import open_file
lazy from frit.core.formats.nintendo import NINTENDO_GAMECUBE, GameCubeCISO, GameCubeGCZ, GameCubeISO, GameCubeRVZ, GameCubeWIA
lazy from frit.core.formats.nintendo.gamecube import (
    GameCubeDisc,
    GameCubeRegion,
    LibRetroGameCubeSerial,
    RAGameCubeHash,
    libretro_serial,
    parse_dol_header,
    parse_header,
)
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROMFSDir, ROMFSFile, ROMFSImage
lazy from frit.core.rom.optical.base import OpticalMedia
lazy from frit.core.rom.optical.gcwii import GAMECUBE_DISC_SIZE
lazy from frit.core.rom.optical.rvz import RVZCompression, RVZDiscType
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.dolphin_images import build_ciso, build_gcz, build_wia

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    from frit.core.rom.base import ROM

IMAGE_SIZE: Final = 0x1_0000
DOL_OFFSET: Final = 0x8000
APPLOADER_BODY: Final = 0x100
APPLOADER_TRAILER: Final = 0x40
# Text segment 0 and data segment 0, as offsets from the start of the disc, where rcheevos reads them.
SEGMENTS: Final = ((0x9000, 0x300), (0xa000, 0x120))


def build_image(
    *,
    game_code: bytes = b'GTSE',
    region_code: int = 1,
    name: bytes = b'Test Game',
    apploader_body: int = APPLOADER_BODY,
    segments: tuple[tuple[int, int], ...] = SEGMENTS,
    size: int = IMAGE_SIZE,
) -> bytes:
    '''Build a synthetic GameCube disc image whose bytes outside the structures are a counting pattern.'''
    data = bytearray(bytes(range(256)) * (size // 256))
    # Disc header: game code, maker code, disc number, version, audio streaming, stream buffer size.
    data[0:0xa] = game_code + b'01' + bytes((1, 2, 1, 0xa))
    data[0xa:0x1c] = bytes(0x12)
    data[0x1c:0x20] = b'\xc2\x33\x9f\x3d'
    data[0x20:0x400] = name.ljust(0x3e0, b'\0')
    # Debug monitor offset and load address, reserved, DOL offset, FST offset, FST size, maximum FST size.
    data[0x400:0x430] = struct.pack('>LL24xLLLL', 0x1234, 0x8040_0000, DOL_OFFSET, 0xc000, 0x40, 0x80)
    data[0x458:0x45c] = region_code.to_bytes(4, 'big')
    # Apploader header: date, padding, entry point, size, trailer size, padding.
    data[0x2440:0x2460] = struct.pack('>10s6xLLL4x', b'2003/01/01', 0x8120_0000, apploader_body, APPLOADER_TRAILER)
    offsets = [0] * 18
    sizes = [0] * 18
    offsets[0], sizes[0] = segments[0]
    offsets[7], sizes[7] = segments[1]
    # DOL header: file offsets, load addresses, and sizes of the 7 text and 11 data segments.
    data[DOL_OFFSET:DOL_OFFSET + 0xd8] = struct.pack('>54L', *offsets, *([0x8000_3100] * 18), *sizes)
    # Root and nested directory entries end at the exclusive subtree index.
    fst = struct.pack('>9I', 0x01000000, 0, 3, 0x01000000, 0, 3, 5, 0xe001, 3) + b'data\0file.bin\0'
    data[0xc000:0xc040] = fst.ljust(0x40, b'\0')
    return bytes(data)


def expected_ra_hash(data: bytes) -> str:
    '''The RetroAchievements hash of a synthetic image, from the header, apploader, and DOL segments as built.'''
    header = data[:0x2440 + 0x20 + APPLOADER_BODY + APPLOADER_TRAILER]
    segments = b''.join(data[offset:offset + length] for offset, length in SEGMENTS)
    return hashlib.md5(header + segments).hexdigest()


@pytest.fixture
def image(tmp_path: Path) -> Path:
    path = tmp_path / 'Test Game (USA).iso'
    path.write_bytes(build_image())
    return path


def _check_filesystem(rom: ROM) -> None:
    fs = rom['fs0']
    assert isinstance(fs, ROMFSImage)
    assert list(fs.children) == ['data']
    directory = fs.children['data']
    assert isinstance(directory, ROMFSDir)
    entry = directory.children['file.bin']
    assert isinstance(entry, ROMFSFile)
    assert entry.read() == b'\x01\x02\x03'


def test_parse(image: Path) -> None:
    data = image.read_bytes()

    assert GameCubeISO.file_match(image) is FormatMatch.FULL_MATCH

    rom = GameCubeISO(image)
    _check_filesystem(rom)
    assert rom.serial == 'GTSE'
    assert rom.game_id == 'GTSE01'
    assert rom.region is GameCubeRegion.NTSC_U
    assert rom.media is OpticalMedia.GCGD
    assert rom.header == {
        'game_code': 'GTSE',
        'maker_code': '01',
        'disc_number': 1,
        'version': 2,
        'audio_streaming': True,
        'stream_buffer_size': 0xa,
        'game_name': 'Test Game',
        'debug_monitor_offset': 0x1234,
        'debug_load_address': 0x8040_0000,
        'dol_offset': DOL_OFFSET,
        'fst_offset': 0xc000,
        'fst_size': 0x40,
        'max_fst_size': 0x80,
        'region_code': 1,
        'apploader_date': '2003/01/01',
    }
    assert sorted(rom) == ['data', 'fs0', 'raw', 'track01']
    assert rom['data'].read() == rom['raw'].read() == rom['track01'].read() == data
    assert rom.disc_regions == {'whole_disc': (rom['track01'],)}
    assert rom.info['tracks'] == 1
    assert rom.info['game_id'] == 'GTSE01'
    assert rom.hashes['sha1'] == hashlib.sha1(data).hexdigest()
    assert rom.hashes['retroachievements_hash'] == expected_ra_hash(data)
    assert rom.hashes['libretro_crc'] == 'DL-DOL-GTSE-USA|serial'


@pytest.mark.parametrize(('offset', 'value'), [
    (0x424, IMAGE_SIZE),  # FST extends past the image
    (0xc000, 0),  # root entry is a file
    (0xc014, 1),  # directory ends before its first child
    (0xc018, 0xffffff),  # file name lies past the string table
    (0xc01c, IMAGE_SIZE),  # file data lies past the image
])
def test_bad_filesystem(image: Path, offset: int, value: int) -> None:
    data = bytearray(image.read_bytes())
    struct.pack_into('>I', data, offset, value)
    image.write_bytes(data)

    assert GameCubeISO.file_match(image) is FormatMatch.FULL_MATCH
    assert 'fs0' not in GameCubeISO(image)


def test_ra_hash_limits_header(tmp_path: Path) -> None:
    '''rcheevos hashes at most 1 MiB of header and apploader.'''
    path = tmp_path / 'big.iso'
    data = build_image(apploader_body=0x20_0000, size=0x30_0000)
    path.write_bytes(data)
    segments = b''.join(data[offset:offset + length] for offset, length in SEGMENTS)

    assert GameCubeISO(path).hashes['retroachievements_hash'] == hashlib.md5(data[:0x10_0000] + segments).hexdigest()


def test_japanese_name(tmp_path: Path) -> None:
    path = tmp_path / 'jp.iso'
    path.write_bytes(build_image(game_code=b'GTSJ', region_code=0, name='テスト'.encode('shift_jis')))

    rom = GameCubeISO(path)
    assert rom.region is GameCubeRegion.NTSC_J
    assert rom.header['game_name'] == 'テスト'
    assert rom.hashes['libretro_crc'] == 'DL-DOL-GTSJ-JPN|serial'


def test_unknown_region_and_serial(tmp_path: Path) -> None:
    path = tmp_path / 'odd.iso'
    path.write_bytes(build_image(game_code=b'G\0SZ', region_code=3))

    rom = GameCubeISO(path)
    assert rom.region is GameCubeRegion.UNKNOWN
    assert rom.serial is None
    assert rom.hashes['libretro_crc'] == 'Not Supported'


@pytest.mark.parametrize(('code', 'source', 'expected'), [
    ('GALE', 'Game (USA).iso', 'DL-DOL-GALE-USA'),
    ('GALP', 'Game (Europe) (Disc 2).iso', 'DL-DOL-GALP-1-EUR'),
    ('GALX', 'x.iso', 'DL-DOL-GALX-EUR'),
    ('GALY', 'x.iso', 'DL-DOL-GALY-FAH'),
    ('GALD', 'x.iso', 'DL-DOL-GALD-NOE'),
    ('GALS', 'x.iso', 'DL-DOL-GALS-ESP'),
    ('GALF', 'x.iso', 'DL-DOL-GALF-FRA'),
    ('GALI', 'x.iso', 'DL-DOL-GALI-ITA'),
    ('GALH', 'x.iso', 'DL-DOL-GALH-HOL'),
    ('GALK', 'x.iso', None),
    (' ALE', 'x.iso', None),
    ('\0ALE', 'x.iso', None),
    ('GA\0E', 'x.iso', None),
])
def test_libretro_serial(code: str, source: str, expected: str | None) -> None:
    assert libretro_serial(code, source) == expected


def test_bad_structure(tmp_path: Path) -> None:
    cases = {
        'short.iso': build_image()[:0x2000],
        'magic.iso': build_image()[:0x1c] + bytes(4) + build_image()[0x20:],
        'apploader.iso': build_image(apploader_body=IMAGE_SIZE),
        # rcheevos would wrap this apploader size to 0x100 bytes, but it extends far beyond the image.
        'wrapped.iso': build_image(apploader_body=0xffff_ffff - 0x2440 - 0x20 - APPLOADER_TRAILER + 0x101),
        'segment.iso': build_image(segments=((0xff00, 0x200), (0, 0))),
        'nodol.iso': build_image()[:DOL_OFFSET + 0x10],
    }

    for name, data in cases.items():
        path = tmp_path / name
        path.write_bytes(data)
        assert GameCubeISO.file_match(path) is FormatMatch.BAD_STRUCTURE, name

        with pytest.raises(InvalidFormat, match='not a GameCube disc image'):
            GameCubeISO(path)


def test_structure_match_without_extension(tmp_path: Path) -> None:
    path = tmp_path / 'disc.img'
    path.write_bytes(build_image())
    assert GameCubeISO.file_match(path) is FormatMatch.STRUCTURE_MATCH


def test_parse_helpers() -> None:
    data = build_image()

    with pytest.raises(ValueError, match='GameCube disc header'):
        parse_header(data[:0x100])

    segments = parse_dol_header(data[DOL_OFFSET:DOL_OFFSET + 0xd8])
    assert segments[0] == SEGMENTS[0]
    assert segments[7] == SEGMENTS[1]
    assert all(segment == (0, 0) for index, segment in enumerate(segments) if index not in (0, 7))


def test_hash_type_checks(tmp_path: Path) -> None:
    for cls in (RAGameCubeHash, LibRetroGameCubeSerial):
        with pytest.raises(TypeError):
            cls().update(cast('ROM', object()))


def test_registry_ids() -> None:
    for alias in ('nintendo-gamecube-iso', 'gamecube-iso', 'gc-iso'):
        assert FORMAT_REGISTRY[alias] is GameCubeISO


def test_match_opened_file(image: Path) -> None:
    with open_file(image) as opened:
        assert GameCubeISO.file_match(opened) is FormatMatch.FULL_MATCH


def test_match_ambiguous_archive(image: Path, tmp_path: Path) -> None:
    ambiguous = tmp_path / 'ambiguous.zip'

    with ZipFile(ambiguous, 'w') as zf:
        zf.write(image, 'a.iso')
        zf.write(image, 'b.iso')

    assert GameCubeISO.file_match(ambiguous) is FormatMatch.UNDETECTABLE


def test_base_load_not_implemented(image: Path) -> None:
    with open_file(image) as opened, pytest.raises(NotImplementedError):
        GameCubeDisc._load(opened)


def _wrap_gc_in_rvz(disc_data: bytes, disc_type: int = 1) -> bytes:
    import compression.zstd

    from frit.core.rom.optical.rvz import RVZ_MAGIC, RVZ_MIN_CHUNK_SIZE, RVZ_VERSION, RVZCompression

    chunk_size = RVZ_MIN_CHUNK_SIZE
    dhead = disc_data[:0x80]
    # The raw data entry covers the disc from 0x80, but its stored data starts at 0, as RVZ rounds the offset down to 0x8000.
    rem = disc_data
    blob = bytearray(0x48 + 0xDC)
    groups: list[tuple[int, int, int]] = []
    n_grp = (len(rem) + chunk_size - 1) // chunk_size

    for g in range(n_grp):
        chunk = rem[g * chunk_size:(g + 1) * chunk_size]
        comp = compression.zstd.compress(chunk)
        while len(blob) % 4:
            blob.append(0)
        off = len(blob)
        blob.extend(comp)
        groups.append((off >> 2, len(comp) | 0x80000000, 0))

    raw_table = struct.pack('>QQII', 0x80, len(rem) - 0x80, 0, n_grp)
    raw_comp = compression.zstd.compress(raw_table)
    while len(blob) % 4:
        blob.append(0)
    raw_data_off = len(blob)
    blob.extend(raw_comp)

    grp_table = b''.join(struct.pack('>III', *g) for g in groups)
    grp_comp = compression.zstd.compress(grp_table)
    while len(blob) % 4:
        blob.append(0)
    group_off = len(blob)
    blob.extend(grp_comp)

    disc_hdr = struct.pack(
        '>IIiI128sIIQ20sIQIIQIB7s',
        disc_type,
        int(RVZCompression.ZSTD),
        0,
        chunk_size,
        dhead,
        0,
        0,
        0,
        bytes(20),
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
    head_prefix = struct.pack('>4sIII20sQQ', RVZ_MAGIC, RVZ_VERSION, RVZ_VERSION, 0xDC, disc_hash, len(disc_data), len(blob))
    head_hash = hashlib.sha1(head_prefix, usedforsecurity=False).digest()
    blob[0:0x48] = head_prefix + head_hash
    return bytes(blob)


def test_gamecube_rvz_and_compound(tmp_path: Path) -> None:
    iso_data = build_image()
    rvz_path = tmp_path / 'game.rvz'
    rvz_path.write_bytes(_wrap_gc_in_rvz(iso_data))

    assert GameCubeRVZ.file_match(rvz_path) is FormatMatch.FULL_MATCH
    assert NINTENDO_GAMECUBE.file_match(rvz_path) is FormatMatch.FULL_MATCH

    rom = GameCubeRVZ(rvz_path)
    _check_filesystem(rom)
    assert rom.game_id == 'GTSE01'
    assert rom.region is GameCubeRegion.NTSC_U
    assert rom.media is OpticalMedia.GCGD
    assert rom.hashes['retroachievements_hash'] == expected_ra_hash(iso_data)
    assert rom.hashes['libretro_crc'] == 'DL-DOL-GTSE-USA|serial'

    target = tmp_path / 'decoded.iso'
    GameCubeISO.convert(rom, target)
    assert target.read_bytes() == iso_data

    for alias in ('nintendo-gamecube-rvz', 'gamecube-rvz', 'gc-rvz'):
        assert FORMAT_REGISTRY[alias] is GameCubeRVZ

    for alias in ('nintendo-gamecube', 'gamecube', 'gc'):
        assert FORMAT_REGISTRY[alias] is NINTENDO_GAMECUBE

    wii_rvz = tmp_path / 'wii.rvz'
    wii_rvz.write_bytes(_wrap_gc_in_rvz(iso_data, disc_type=2))
    assert GameCubeRVZ.file_match(wii_rvz) is FormatMatch.BAD_STRUCTURE


def _gcz_image(data: bytes) -> bytes:
    return build_gcz([data[i:i + 0x4000] for i in range(0, len(data), 0x4000)], len(data), 0x4000, stored=frozenset({1}))


def _ciso_image(data: bytes) -> bytes:
    return build_ciso({i // 0x8000: data[i:i + 0x8000] for i in range(0, len(data), 0x8000)}, 0x8000)


def _wia_image(data: bytes) -> bytes:
    return build_wia(codec=RVZCompression.LZMA2, compr_data=bytes([18]), raw=data, iso_file_size=len(data))


@pytest.mark.parametrize(('fmt', 'suffix', 'build', 'size'), [
    ('gcz', '.gcz', _gcz_image, IMAGE_SIZE),
    ('wia', '.wia', _wia_image, IMAGE_SIZE),
    ('ciso', '.ciso', _ciso_image, None),
])
def test_gamecube_container_formats(fmt: str, suffix: str, build: Callable[[bytes], bytes], size: int | None, tmp_path: Path) -> None:
    '''GCZ, WIA, and CISO images MUST be read as the disc they hold, with CISO images read as a full disc.'''
    size = GAMECUBE_DISC_SIZE if size is None else size
    iso_data = build_image()
    path = tmp_path / f'Test Game (USA){suffix}'
    path.write_bytes(build(iso_data))
    cls = FORMAT_REGISTRY[f'nintendo-gamecube-{fmt}']

    assert cls.file_match(path) is FormatMatch.FULL_MATCH
    assert NINTENDO_GAMECUBE.file_match(path) is FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY[f'gamecube-{fmt}'] is cls
    assert FORMAT_REGISTRY[f'gc-{fmt}'] is cls

    rom = cast(GameCubeDisc, cls(path))
    _check_filesystem(rom)
    assert rom.game_id == 'GTSE01'
    assert rom.media is OpticalMedia.GCGD
    assert rom.hashes['retroachievements_hash'] == expected_ra_hash(iso_data)
    assert rom.hashes['libretro_crc'] == 'DL-DOL-GTSE-USA|serial'

    data = rom['data']
    assert data.seek(0, 2) == size
    data.seek(0)
    assert data.read(IMAGE_SIZE) == iso_data
    assert data.read(0x10) == (bytes(0x10) if size > IMAGE_SIZE else b'')


def test_gamecube_container_formats_reject_other_images(tmp_path: Path) -> None:
    '''WIA and RVZ images MUST only be detected as their own format, and only for GameCube discs.'''
    iso_data = build_image()
    wia = tmp_path / 'game.wia'
    wia.write_bytes(_wia_image(iso_data))
    rvz = tmp_path / 'game.rvz'
    rvz.write_bytes(_wrap_gc_in_rvz(iso_data))
    wii_wia = tmp_path / 'wii.wia'
    wii_wia.write_bytes(build_wia(disc_type=RVZDiscType.WII, raw=iso_data, iso_file_size=len(iso_data)))

    assert GameCubeWIA.file_match(rvz, ignore_extensions=True) is FormatMatch.BAD_STRUCTURE
    assert GameCubeRVZ.file_match(wia, ignore_extensions=True) is FormatMatch.BAD_STRUCTURE
    assert GameCubeWIA.file_match(wii_wia) is FormatMatch.BAD_STRUCTURE
    assert GameCubeGCZ.file_match(wia, ignore_extensions=True) is FormatMatch.BAD_STRUCTURE
    assert GameCubeCISO.file_match(wia, ignore_extensions=True) is FormatMatch.BAD_STRUCTURE

    big = tmp_path / 'big.ciso'
    big.write_bytes(build_ciso({-(-GAMECUBE_DISC_SIZE // 0x10000): bytes(0x10000)}, 0x10000))
    assert GameCubeCISO.file_match(big) is FormatMatch.BAD_STRUCTURE
