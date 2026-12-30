# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.sony.ps1

   Disc structure, SYSTEM.CNF, and PS-X EXE expectations follow the `CDROM File Formats` and `CDROM Disk Format`
   chapters of psx-spx (https://psx-spx.consoledev.net/). RetroAchievements hash expectations follow rc_hash_psx()
   in rcheevos (src/hash/rc_hash_disc.c). libretro ID expectations follow detect_ps1_game() and detect_system() in
   RetroArch (tasks/task_database_cue.c), and the ID formats written by tasks/task_database.c.

   The real disc images are the 240p Test Suite for PlayStation (see tests/data/roms.json). Their expected hash
   values were computed independently of frit from the raw sectors of the BIN files, following the algorithms
   above, and their expected header values were read from the raw sectors. ISO images are made from the BIN files by
   keeping the 2048 bytes of user data of each Mode 2 Form 1 sector, which follow the 12-byte sync pattern, 4-byte
   header, and 8-byte subheader (psx-spx `CDROM Disk Format`).
'''

from typing import TYPE_CHECKING, cast
lazy import hashlib
lazy import shutil
lazy import zlib

lazy from zipfile import ZipFile

import pytest

from frit.core.formats.sony import PLAYSTATION, PlayStationCHD, PlayStationCUE, PlayStationDisc, PlayStationECM, PlayStationISO
from frit.core.plugin import FormatPlugin, ROMInfoCacheAction
from tests.core.formats.sony.conftest import BLOCK, LICENSE, RAW_SECTOR, SYNC, Disc, build_track, exe
lazy from frit.core.file import open_file
lazy from frit.core.formats import FRIT_PLUGINS
lazy from frit.core.formats.sony import PlayStationCBN, PlayStationRaw
lazy from frit.core.formats.sony.ps1 import (
    PlayStationCCD,
    PlayStationISZ,
    PlayStationMDS,
    PlayStationNRG,
    PlayStationPBP,
    PlayStationTOC,
    RAPlayStationHash,
    parse_boot_path,
    parse_executable_header,
    parse_system_config,
    serial_from_executable,
)
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROM, ROMViewRole, ViewDerivation
lazy from frit.core.rom.fs.iso9660 import ISO9660Image
lazy from frit.core.rom.systems.playstation import libretro_serial
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.disc_descriptors import cbn_image, check_descriptor_formats
lazy from tests.isz_images import check_isz_libretro_id
lazy from tests.pregap_images import check_chd_pregap, check_cue_pregap
lazy from tests.upstream_ids import check_bare_image_ids, check_libretro_id, libretro_crc, retroarch_cue_crc, retroarch_serial

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    from tests.core.formats.sony.conftest import DiscWriter

REAL_DISCS: Final = ('240pTestSuitePS1', '240pTestSuitePS1-EMU')

RA_HASHES: Final = {
    '240pTestSuitePS1': 'd88a20eb9bd037ab1749cfbd925e847e',  # pragma: allowlist secret
    '240pTestSuitePS1-EMU': '3555ecd3486e551a16879eb042a3f101',  # pragma: allowlist secret
}

LIBRETRO_IDS: Final = {
    '240pTestSuitePS1': '7092C879|crc',
    '240pTestSuitePS1-EMU': 'F23D1F62|crc',
}

EXECUTABLE_HEADER: Final = {
    'initial_pc': 0x8001_0000,
    'initial_gp': 0,
    'load_address': 0x8001_0000,
    'load_size': 0x6_0000,
    'data_address': 0,
    'data_size': 0,
    'bss_address': 0,
    'bss_size': 0,
    'stack_base': 0x801f_fff0,
    'stack_offset': 0,
    'marker': 'Sony Computer Entertainment Inc. for North America area',
}

SYSTEM_CONFIG: Final = {
    'BOOT': 'cdrom:240P.EXE;1',
    'TCB': '4',
    'EVENT': '16',
    'STACK': '801FFFF0',
}


@pytest.fixture
def real_disc(get_test_data: Callable[[str], Path], tmp_path: Path) -> Callable[[str, str], Path]:
    '''Return the path of a real disc image, placing BIN/CUE images together in one directory.'''
    def get(name: str, kind: str) -> Path:
        if kind == 'chd':
            return get_test_data(f'{name}.chd')

        for suffix in ('.bin', '.cue'):
            shutil.copyfile(get_test_data(f'{name}{suffix}'), tmp_path / f'{name}{suffix}')

        return tmp_path / f'{name}.cue'

    return get


def _bootable(*, mode: int = 2, data_tracks: int = 0, audio: tuple[bytes, ...] = ()) -> Disc:
    '''A minimal disc booting from PSX.EXE.'''
    return Disc(files={'PSX.EXE': exe()}, mode=mode, data_tracks=data_tracks, audio=audio)


@pytest.mark.romtest
@pytest.mark.parametrize('kind, fmt', (('cue', PlayStationCUE), ('chd', PlayStationCHD)))
@pytest.mark.parametrize('name', REAL_DISCS)
def test_real_disc(name: str, kind: str, fmt: type[PlayStationDisc], real_disc: Callable[[str, str], Path]) -> None:
    path = real_disc(name, kind)

    assert fmt.file_match(path) is FormatMatch.FULL_MATCH
    assert PLAYSTATION.file_match(path) is FormatMatch.FULL_MATCH

    rom = PLAYSTATION(path)
    assert type(rom) is fmt
    assert rom.serial is None
    assert rom.boot_executable == '240P.EXE'
    assert rom.system_config == SYSTEM_CONFIG
    assert rom.executable_header == EXECUTABLE_HEADER
    assert rom.hashes['retroachievements_hash'] == RA_HASHES[name]
    assert rom.hashes['libretro_crc'] == LIBRETRO_IDS[name]
    assert isinstance(rom['track01'], ISO9660Image)
    assert rom['fs0'] is rom.filesystem is rom['track01']
    assert rom.disc_regions == {'whole_disc': (rom['track01'],)}

    info = rom.info
    assert info['system_config'] == SYSTEM_CONFIG
    assert info['executable_header'] == EXECUTABLE_HEADER
    assert info['boot_executable'] == '240P.EXE'
    assert info['tracks'] == 1
    assert info['serial'] is None


@pytest.mark.romtest
@pytest.mark.parametrize('name', REAL_DISCS)
def test_real_disc_parts(name: str, real_disc: Callable[[str, str], Path], get_test_data: Callable[[str], Path]) -> None:
    '''BIN/CUE images expose the CUE sheet and BIN file, and both formats expose the same track data.'''
    cue = PlayStationCUE(real_disc(name, 'cue'))
    chd = PlayStationCHD(real_disc(name, 'chd'))
    bin_data = get_test_data(f'{name}.bin').read_bytes()

    assert sorted(cue) == ['data', 'file01', 'fs0', 'raw', 'track01']
    assert sorted(chd) == ['data', 'fs0', 'raw', 'track01']
    assert cue['raw'].read() == get_test_data(f'{name}.cue').read_bytes()
    assert chd['raw'].read() == get_test_data(f'{name}.chd').read_bytes()
    assert cue['file01'].name == f'{name}.bin'
    assert cue['file01'].read() == bin_data
    assert cue['data'].read() == bin_data
    assert chd['data'].read() == bin_data
    assert cue.hashes['sha1'] == chd.hashes['sha1'] == hashlib.sha1(bin_data).hexdigest()


def _cooked(track: bytes) -> bytes:
    '''The user data of each sector of a raw Mode 2 Form 1 track, as stored in an ISO image.'''
    return b''.join(track[offset + 24:offset + 24 + BLOCK] for offset in range(0, len(track), RAW_SECTOR))


@pytest.mark.romtest
@pytest.mark.parametrize('name', REAL_DISCS)
def test_real_disc_iso(name: str, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''ISO images have the same filesystem as the raw track, but RetroArch only identifies them by serial number.'''
    data = _cooked(get_test_data(f'{name}.bin').read_bytes())
    path = tmp_path / f'{name}.iso'
    path.write_bytes(data)

    assert PlayStationISO.file_match(path) is FormatMatch.FULL_MATCH
    assert PLAYSTATION.file_match(path) is FormatMatch.FULL_MATCH

    rom = PLAYSTATION(path)
    assert type(rom) is PlayStationISO
    assert rom.boot_executable == '240P.EXE'
    assert rom.system_config == SYSTEM_CONFIG
    assert rom.executable_header == EXECUTABLE_HEADER
    assert rom.hashes['retroachievements_hash'] == RA_HASHES[name]
    assert rom.hashes['libretro_crc'] == 'Not Supported'
    assert rom.hashes['sha1'] == hashlib.sha1(data).hexdigest()
    assert isinstance(rom['track01'], ISO9660Image)
    assert rom.disc_regions == {'whole_disc': (rom['track01'],)}
    assert sorted(rom) == ['data', 'fs0', 'raw', 'track01']
    assert rom['raw'].read() == data
    assert rom.info['tracks'] == 1


def test_iso(tmp_path: Path) -> None:
    '''RetroArch finds no license string in ISO images, and reads them as PlayStation 2 discs by their system identifier.'''
    disc = Disc(files={'SYSTEM.CNF': b'BOOT = cdrom:\\SLUS_007.12;1\n', 'SLUS_007.12': exe()})
    path = tmp_path / 'disc.iso'
    data = _cooked(build_track(disc))
    path.write_bytes(data)

    rom = PlayStationISO(path)
    assert rom.serial == 'SLUS-00712'
    assert retroarch_serial(data, path.name) == 'SLUS-00712'
    assert rom.hashes['libretro_crc'] == 'SLUS-00712|serial'

    other = bytearray(data)
    other[0x8008:0x8028] = b'OTHER'.ljust(32)
    path.write_bytes(other)
    assert retroarch_serial(bytes(other), path.name) is None
    check_libretro_id(PlayStationISO(path), None)


def test_iso_not_bootable(tmp_path: Path) -> None:
    '''ISO images without a boot executable, and raw track data stored as an ISO image, are rejected.'''
    missing = tmp_path / 'missing.iso'
    missing.write_bytes(_cooked(build_track(Disc(files={'OTHER.EXE': exe()}))))
    raw = tmp_path / 'raw.iso'
    raw.write_bytes(build_track(_bootable()) * 0x80)

    for path in (missing, raw):
        assert PlayStationISO.file_match(path) is FormatMatch.BAD_STRUCTURE

    with pytest.raises(InvalidFormat, match='not a PlayStation disc image'):
        PlayStationISO(missing)


@pytest.mark.parametrize(('suffix', 'header_size', 'block_size'), (('.cbn', 0, RAW_SECTOR), ('.cbin', 32, RAW_SECTOR * 4)))
def test_cbn(tmp_path: Path, suffix: str, header_size: int, block_size: int) -> None:
    track = build_track(_bootable())
    encoded = cbn_image(track, header_size=header_size, block_size=block_size)
    path = tmp_path / f'game{suffix}'
    path.write_bytes(encoded)

    assert PlayStationCBN.file_match(path) is FormatMatch.FULL_MATCH
    assert PlayStationCBN.file_match(path, ignore_extensions=True) is FormatMatch.STRUCTURE_MATCH
    rom = PLAYSTATION(path)
    assert isinstance(rom, PlayStationCBN)
    assert rom.boot_executable == 'PSX.EXE'
    assert rom['raw'].read() == encoded
    assert rom['data'].read() == track
    check_libretro_id(rom, libretro_crc(encoded))

    for output_suffix, target in (('cue', PlayStationCUE), ('chd', PlayStationCHD), ('iso', PlayStationISO), ('pbp', PlayStationPBP)):
        output = tmp_path / f'converted.{output_suffix}'
        target.convert(rom, output)
        converted = target(output)
        assert converted.boot_executable == rom.boot_executable
        assert converted.hashes['retroachievements_hash'] == rom.hashes['retroachievements_hash']
        assert converted['data'].read() == (_cooked(track) if output_suffix == 'iso' else track)


@pytest.mark.romtest
def test_cbn_ra_hash(tmp_path: Path, get_test_data: Callable[[str], Path]) -> None:
    name = REAL_DISCS[0]
    path = tmp_path / 'test.cbn'
    path.write_bytes(cbn_image(get_test_data(f'{name}.bin').read_bytes()))
    assert PlayStationCBN(path).hashes['retroachievements_hash'] == RA_HASHES[name]


def test_cbn_cue(tmp_path: Path) -> None:
    track = build_track(_bootable())
    audio = bytes([0x37]) * RAW_SECTOR
    encoded = cbn_image(track + audio)
    cue = tmp_path / 'game.cue'
    (tmp_path / 'game.cbin').write_bytes(encoded)
    frames = len(track) // RAW_SECTOR
    cue.write_text(
        'FILE "game.cbin" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n'
        f'  TRACK 02 AUDIO\n    INDEX 01 00:{frames // 75:02d}:{frames % 75:02d}\n',
        encoding='ascii',
    )
    rom = PlayStationCUE(cue)
    # RetroArch does not decode CBN images, so it finds no serial number, and uses the CRC32 of the stored file.
    assert retroarch_serial(encoded, 'game.cbin') is None
    check_libretro_id(rom, retroarch_cue_crc(cue))
    assert rom.hashes['libretro_crc'] == libretro_crc(encoded)
    assert tuple((view.name, view.role, view.part, view.derivations, view.path) for view in rom.match_views) == (
        ('game.cue', ROMViewRole.STORED, 'raw', frozenset(), cue),
        ('game.cbin', ROMViewRole.DERIVED, 'file01', frozenset({ViewDerivation.DECOMPRESSED}), None),
    )
    assert rom['file01'].read() == track + audio
    assert rom['track02'].read() == audio
    output = tmp_path / 'expanded.cue'
    PlayStationCUE.convert(rom, output)
    converted = PlayStationCUE(output)
    assert converted['data'].read() == track + audio
    assert converted['track02'].read() == audio


@pytest.mark.parametrize('problem', ('bad-header', 'bad-offset', 'bad-deflate', 'truncated-index'))
def test_bad_cbn(tmp_path: Path, problem: str) -> None:
    data = bytearray(cbn_image(build_track(_bootable())))
    if problem == 'bad-header':
        data[16:20] = (2048).to_bytes(4, 'little')
    elif problem == 'bad-offset':
        data[32:36] = bytes(4)
    elif problem == 'bad-deflate':
        start = int.from_bytes(data[32:36], 'little') << 2
        data[start] = 0xff
    else:
        del data[36:]
    path = tmp_path / 'bad.cbn'
    path.write_bytes(data)
    assert PlayStationCBN.file_match(path) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        PlayStationCBN(path)


def _literal_ecm(data: bytes, footer: str, *, additional_records: bytes = b'') -> bytes:
    '''Wrap disc bytes in a literal ECM v1 record with a checksum from the reference encoder.'''
    count = len(data) - 1
    header = bytearray(((count & 31) << 2,))
    count >>= 5
    while count:
        header[-1] |= 128
        header.append(count & 127)
        count >>= 7
    return b'ECM\0' + header + data + additional_records + bytes.fromhex('fcffffff3f' + footer)


@pytest.mark.parametrize(('sector_size', 'footer'), ((2352, 'f51b8020'), (2336, '9e330099'), (2048, '35403c4b')))
def test_ecm(tmp_path: Path, sector_size: int, footer: str) -> None:
    track = build_track(_bootable())
    iso = _cooked(track)
    headerless = b''.join(track[i + 0x10:i + RAW_SECTOR] for i in range(0, len(track), RAW_SECTOR))
    data = {2352: track, 2336: headerless, 2048: iso}[sector_size]
    encoded = _literal_ecm(data, footer)
    path = tmp_path / 'track.bin.ecm'
    path.write_bytes(encoded)

    assert PlayStationECM.file_match(path) is FormatMatch.FULL_MATCH
    assert PLAYSTATION.file_match(path) is FormatMatch.FULL_MATCH
    rom = PLAYSTATION(path)
    assert isinstance(rom, PlayStationECM)
    assert rom.boot_executable == 'PSX.EXE'
    assert rom['raw'].read() == encoded
    assert rom['data'].read() == data
    assert rom.hashes['sha1'] == hashlib.sha1(data, usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(encoded):08X}|crc'

    for suffix, target in (('cue', PlayStationCUE), ('chd', PlayStationCHD), ('iso', PlayStationISO), ('pbp', PlayStationPBP)):
        output = tmp_path / f'converted.{suffix}'
        assert target.convert(rom, output) is None
        converted = target(output)
        assert converted.boot_executable == rom.boot_executable
        assert converted.hashes['retroachievements_hash'] == rom.hashes['retroachievements_hash']
        if suffix in ('cue', 'chd') or (suffix == 'pbp' and sector_size == 2352):
            assert converted['data'].read() == data
        if suffix == 'iso':
            assert output.read_bytes() == iso


def test_ecm_mode2_form2_conversion(tmp_path: Path) -> None:
    track = build_track(_bootable())
    headerless = b''.join(track[i + 0x10:i + RAW_SECTOR] for i in range(0, len(track), RAW_SECTOR))
    flags = b'\x05\x06\x20\x08'
    payload = bytes(range(256)) * 9 + bytes(range(20))
    encoded = _literal_ecm(headerless, '1d83c9e1', additional_records=b'\x03' + flags + payload)
    expected = headerless + flags * 2 + payload + bytes.fromhex('664e0c12')
    path = tmp_path / 'xa.ecm'
    path.write_bytes(encoded)

    rom = PlayStationECM(path)
    assert rom['data'].read() == expected
    for suffix, target in (('cue', PlayStationCUE), ('chd', PlayStationCHD), ('pbp', PlayStationPBP)):
        output = tmp_path / f'converted.{suffix}'
        target.convert(rom, output)
        data = target(output)['data'].read()
        if suffix == 'pbp':
            data = b''.join(data[i + 0x10:i + RAW_SECTOR] for i in range(0, len(data), RAW_SECTOR))
        assert data == expected

    iso = tmp_path / 'converted.iso'
    with pytest.raises(InvalidFormat, match='ISO requires Mode 2 Form 1 sectors'):
        PlayStationISO.convert(rom, iso)
    assert not iso.exists()


def test_ecm_archive_and_structure_detection(tmp_path: Path) -> None:
    data = _literal_ecm(build_track(_bootable()), 'f51b8020')
    archive_path = tmp_path / 'disc.zip'
    with ZipFile(archive_path, 'w') as archive:
        archive.writestr('disc', data)

    path = archive_path / 'disc'
    assert PlayStationECM.file_match(path, ignore_extensions=True) is FormatMatch.STRUCTURE_MATCH
    assert PlayStationECM(path).boot_executable == 'PSX.EXE'


@pytest.mark.parametrize(('disc', 'footer'), (
    (Disc(files={'PSX.EXE': exe()}, mode=1), 'dd695826'),
    (Disc(files={'OTHER.EXE': exe()}), '7f080d8f'),
    (_bootable(), '00000000'),
))
def test_ecm_not_bootable(tmp_path: Path, disc: Disc, footer: str) -> None:
    path = tmp_path / 'bad.ecm'
    path.write_bytes(_literal_ecm(build_track(disc), footer))
    assert PlayStationECM.file_match(path) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat, match='not a PlayStation disc image'):
        PlayStationECM(path)


@pytest.mark.parametrize(('format_id', 'previous', 'current', 'action'), (
    ('sony-playstation-1-cbin', '0.1.0', '0.1.1', ROMInfoCacheAction.REFRESH_ALL),
    ('sony-playstation-1-cue', '0.0.9', '1.0.0', ROMInfoCacheAction.REFRESH_ALL),
    ('sony-playstation-1-cbin', 'unknown', '0.1.1', ROMInfoCacheAction.REFRESH_ALL),
    ('sony-playstation-1-cbin', '0.1.1', '0.1.2', ROMInfoCacheAction.KEEP),
    ('sony-playstation-1-cue', '0.1.1', '0.1.1', ROMInfoCacheAction.KEEP),
    ('sony-playstation-1-raw', '0.1.0', '0.1.1', ROMInfoCacheAction.KEEP),
))
def test_ps1_cache_action(format_id: str, previous: str, current: str, action: ROMInfoCacheAction) -> None:
    plugin_type = FRIT_PLUGINS['sony_ps1']
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    assert plugin_type(None).rom_info_cache_action(format_id, previous, current) is action


def test_registry_ids() -> None:
    for alias in ('sony-playstation-1-cbin', 'sony-psx-cbin', 'sony-ps1-cbin'):
        assert FORMAT_REGISTRY[alias] is PlayStationCBN

    for alias in ('sony-playstation-1-cue', 'sony-psx-cue', 'sony-ps1-cue'):
        assert FORMAT_REGISTRY[alias] is PlayStationCUE

    for alias in ('sony-playstation-1-chd', 'sony-psx-chd', 'sony-ps1-chd'):
        assert FORMAT_REGISTRY[alias] is PlayStationCHD

    for alias in ('sony-playstation-1', 'psx', 'ps1', 'sony-psx', 'sony-ps1'):
        assert FORMAT_REGISTRY[alias] is PLAYSTATION

    for alias in ('sony-playstation-1-iso', 'sony-psx-iso', 'sony-ps1-iso'):
        assert FORMAT_REGISTRY[alias] is PlayStationISO

    for alias in ('sony-playstation-1-ecm', 'sony-psx-ecm', 'sony-ps1-ecm'):
        assert FORMAT_REGISTRY[alias] is PlayStationECM

    assert PLAYSTATION.META.file_extensions == frozenset({
        '.bin', '.cbin', '.cbn', '.ccd', '.chd', '.cue', '.ecm', '.img', '.iso', '.isz', '.mds', '.nrg', '.pbp', '.toc',
    })


def test_psx_exe_without_system_cnf(write_disc: DiscWriter) -> None:
    '''Without SYSTEM.CNF, the BIOS boots PSX.EXE, and rcheevos hashes it under that name.'''
    body = bytes(range(256)) * 16
    executable = exe(body, marker=b'Sony Computer Entertainment Inc. for Japan area')
    rom = PlayStationCUE(write_disc(Disc(files={'PSX.EXE': executable})))

    assert rom.system_config is None
    assert rom.boot_executable == 'PSX.EXE'
    assert rom.serial is None
    assert rom.executable_header['load_size'] == len(body)
    assert rom.executable_header['marker'] == 'Sony Computer Entertainment Inc. for Japan area'
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(b'PSX.EXE' + executable).hexdigest()


def test_serial_boot_in_subdirectory(write_disc: DiscWriter) -> None:
    '''Boot paths may name subdirectories, and names are matched without regard to case.

       The Wild Arms example in psx-spx boots `EXE\\SCUS_946.06`. RetroArch finds the serial number in the
       directory record within the first 60000 bytes of the track, and appends a suffix for the disc number.'''
    executable = exe(b'\x02' * 3 * BLOCK)
    disc = Disc(files={
        'SYSTEM.CNF': b'BOOT = cdrom:\\exe\\scus_946.06;1 argument\r\nTCB = 4\r\nEVENT = 10\r\nSTACK = 801FFF00\r\n',
        'EXE\\SCUS_946.06': executable,
    })
    rom = PlayStationCUE(write_disc(disc, name='Game (Disc 2)'))

    assert rom.boot_executable == 'exe\\scus_946.06'
    assert rom.serial == 'SCUS-94606'
    assert rom.system_config == {'BOOT': 'cdrom:\\exe\\scus_946.06;1 argument', 'TCB': '4', 'EVENT': '10', 'STACK': '801FFF00'}
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(b'exe\\scus_946.06' + executable).hexdigest()
    assert rom.hashes['libretro_crc'] == 'SCUS-94606-1|serial'


def test_libretro_suffix_uses_bin_name(write_disc: DiscWriter, tmp_path: Path) -> None:
    '''RetroArch derives the disc suffix from the BIN file holding track 1, not from the CUE sheet.'''
    disc = Disc(files={'SYSTEM.CNF': b'BOOT=cdrom:\\SLUS_007.12;1\n', 'SLUS_007.12': exe()})
    cue = write_disc(disc, name='Game (Disc 3)')
    renamed = cue.rename(tmp_path / 'Game.cue')

    assert PlayStationCUE(renamed).hashes['libretro_crc'] == 'SLUS-00712-2|serial'


def test_libretro_crc_fallback(write_disc: DiscWriter, tmp_path: Path) -> None:
    '''Without a license string, RetroArch detects PlayStation 2 discs by the system identifier, and otherwise uses the CRC32 of track 1.'''
    disc = Disc(files={'SYSTEM.CNF': b'BOOT=cdrom:\\SLUS_007.12;1\n', 'SLUS_007.12': exe()}, license=False, audio=(bytes(RAW_SECTOR),))
    rom = PlayStationCUE(write_disc(disc))

    assert rom.serial == 'SLUS-00712'
    track = bytearray(build_track(disc))
    assert retroarch_serial(bytes(track), 'disc.bin') == 'SLUS-00712'
    assert rom.hashes['libretro_crc'] == 'SLUS-00712|serial'

    # The volume descriptor is in sector 16, and the system identifier 8 bytes into its user data.
    track[0x9320:0x9340] = b'OTHER'.ljust(32)
    path = tmp_path / 'other.bin'
    path.write_bytes(track + bytes(RAW_SECTOR))
    cue = tmp_path / 'other.cue'
    cue.write_text('FILE "other.bin" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n')
    assert retroarch_serial(bytes(track), 'other.bin') is None
    check_libretro_id(PlayStationCUE(cue), retroarch_cue_crc(cue))


def test_multiple_files_and_audio_tracks(write_disc: DiscWriter) -> None:
    disc = _bootable(audio=(b'\x03' * RAW_SECTOR, b'\x04' * 2 * RAW_SECTOR))
    rom = PlayStationCUE(write_disc(disc, separate=True))
    track = build_track(disc)

    assert sorted(rom) == ['data', 'file01', 'file02', 'file03', 'fs0', 'raw', 'track01', 'track02', 'track03']
    assert rom['file02'].name == 'disc (Track 2).bin'
    assert rom['track03'].read() == b'\x04' * 2 * RAW_SECTOR
    assert rom['data'].read() == track + b'\x03' * RAW_SECTOR + b'\x04' * 2 * RAW_SECTOR
    assert rom.disc_regions == {'whole_disc': (rom['track01'], rom['track02'], rom['track03'])}
    assert rom.info['tracks'] == 3
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(track):08X}|crc'


def _raw_sector(mode: int) -> bytes:
    '''The raw empty sector the disc builder uses for additional data tracks.'''
    return SYNC + bytes((0, 2, 0, mode)) + bytes((0, 0, 8, 0)) * 2 + bytes(BLOCK + 280)


def test_additional_data_tracks(write_disc: DiscWriter) -> None:
    '''Only track 1 is used to boot, so other tracks may be data tracks.

       RetroArch computes the CRC32 of the largest data track when it detects no serial number.'''
    disc = Disc(files={'PSX.EXE': exe()}, license=False, data_tracks=2, data_track_sectors=64, audio=(bytes(RAW_SECTOR),))
    rom = PlayStationCUE(write_disc(disc))
    track = build_track(disc)

    assert len(track) < 64 * RAW_SECTOR
    assert rom.info['tracks'] == 4
    assert rom.boot_executable == 'PSX.EXE'
    expected = f'{zlib.crc32(_raw_sector(2) * 64):08X}|crc'
    assert rom.hashes['libretro_crc'] == expected

    small = Disc(files={'PSX.EXE': exe()}, license=False, data_tracks=1)
    assert PlayStationCUE(write_disc(small, name='small')).hashes['libretro_crc'] == f'{zlib.crc32(build_track(small)):08X}|crc'


def test_cue_in_archive(write_disc: DiscWriter, tmp_path: Path) -> None:
    '''BIN files are found next to the CUE sheet within an archive.'''
    cue = write_disc(_bootable())
    archive = tmp_path / 'disc.zip'

    with ZipFile(archive, 'w') as zf:
        zf.write(cue, 'disc.cue')
        zf.write(tmp_path / 'disc.bin', 'disc.bin')

    assert PlayStationCUE.file_match(archive) is FormatMatch.FULL_MATCH
    assert PlayStationCUE(archive).boot_executable == 'PSX.EXE'

    ambiguous = tmp_path / 'ambiguous.zip'

    with ZipFile(ambiguous, 'w') as zf:
        zf.write(cue, 'a.cue')
        zf.write(cue, 'b.cue')

    assert PlayStationCUE.file_match(ambiguous) is FormatMatch.UNDETECTABLE


def test_latin1_cue_sheet(write_disc: DiscWriter, tmp_path: Path) -> None:
    write_disc(_bootable())
    (tmp_path / 'disc.bin').rename(tmp_path / 'd\xe9j\xe0.bin')
    cue = tmp_path / 'latin1.cue'
    cue.write_bytes('FILE "d\xe9j\xe0.bin" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n'.encode('latin-1'))

    assert PlayStationCUE(cue)['file01'].name == 'd\xe9j\xe0.bin'


def test_structure_match_without_extension(write_disc: DiscWriter, tmp_path: Path) -> None:
    cue = write_disc(_bootable()).rename(tmp_path / 'disc.txt')

    assert PlayStationCUE.file_match(cue) is FormatMatch.STRUCTURE_MATCH


@pytest.mark.parametrize('disc', (
    pytest.param(_bootable(mode=1), id='mode1'),
    pytest.param(Disc(files={'OTHER.EXE': exe()}), id='no-boot-file'),
    pytest.param(Disc(files={'SYSTEM.CNF': b'TCB = 4\n', 'PSX.EXE': exe()}), id='no-boot-entry'),
    pytest.param(Disc(files={'SYSTEM.CNF': b'BOOT = cdrom:\\MAIN.EXE;1\n', 'PSX.EXE': exe()}), id='missing-executable'),
    pytest.param(Disc(files={'SYSTEM.CNF': b'BOOT = cdrom:\\PSX.EXE\\X;1\n', 'PSX.EXE': exe()}), id='file-as-directory'),
    pytest.param(Disc(files={'SYSTEM.CNF': b'BOOT = cdrom:\\DIR;1\n', 'DIR\\A.EXE': exe()}), id='directory-executable'),
    pytest.param(Disc(files={'PSX.EXE': b'MZ' + bytes(BLOCK)}), id='not-ps-x-exe'),
    pytest.param(Disc(files={'PSX.EXE': exe()[:0x100]}), id='short-executable'),
))
def test_not_bootable(disc: Disc, write_disc: DiscWriter) -> None:
    cue = write_disc(disc)

    assert PlayStationCUE.file_match(cue) is FormatMatch.BAD_STRUCTURE

    with pytest.raises(InvalidFormat, match='not a PlayStation disc image'):
        PlayStationCUE(cue)


def test_not_cue_sheets(write_disc: DiscWriter, tmp_path: Path) -> None:
    cue = write_disc(_bootable())
    missing = tmp_path / 'missing.cue'
    missing.write_text(cue.read_text().replace('disc.bin', 'missing.bin'))
    garbage = tmp_path / 'garbage.cue'
    garbage.write_bytes(b'\xff\xfe not a cue sheet')
    large = tmp_path / 'large.cue'
    large.write_bytes(cue.read_bytes().ljust(0x10_0001, b'\n'))

    for path in (missing, garbage, large, tmp_path / 'disc.bin'):
        assert PlayStationCUE.file_match(path) is FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('name', ('cd', 'dvd-zlib'))
def test_not_playstation_chd(name: str, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''CHD files holding a Mode 1 CD or a DVD are rejected, as are files that are not CHD files.'''
    path = tmp_path / f'{name}.chd'
    shutil.copyfile(get_test_data(f'chd-{name}.chd'), path)
    other = tmp_path / 'other.chd'
    other.write_bytes(b'not a CHD file')

    assert PlayStationCHD.file_match(path) is FormatMatch.BAD_STRUCTURE
    assert PlayStationCHD.file_match(other) is FormatMatch.BAD_STRUCTURE


def test_ra_hash_follows_rcheevos_boot_parsing(write_disc: DiscWriter) -> None:
    '''rcheevos only recognizes BOOT at the start of a line, unlike the BIOS, and falls back to PSX.EXE.

       Without a PS-X EXE ID, the size recorded in the directory is hashed.'''
    fallback = b'\x05' * 100
    disc = Disc(files={'SYSTEM.CNF': b'REM\n  BOOT = cdrom:\\MAIN.EXE;1\n', 'MAIN.EXE': exe(), 'PSX.EXE': fallback})
    rom = PlayStationCUE(write_disc(disc))

    assert rom.boot_executable == 'MAIN.EXE'
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(b'PSX.EXE' + fallback).hexdigest()


def test_ra_hash_continues_after_boot_without_assignment(write_disc: DiscWriter) -> None:
    executable = exe()
    disc = Disc(files={'SYSTEM.CNF': b'BOOTX = 1\nBOOT\t=  cdrom:\\\\MAIN.EXE', 'MAIN.EXE': executable})
    rom = PlayStationCUE(write_disc(disc))

    assert rom.hashes['retroachievements_hash'] == hashlib.md5(b'MAIN.EXE' + executable).hexdigest()


def test_ra_hash_executable_size(write_disc: DiscWriter) -> None:
    '''The size in the PS-X EXE header is used, even when it differs from the size recorded in the directory.'''
    executable = exe(b'\x06' * BLOCK, size=2 * BLOCK)
    rom = PlayStationCUE(write_disc(Disc(files={'PSX.EXE': executable, 'Z.DAT': b'\x07' * BLOCK})))

    assert rom.hashes['retroachievements_hash'] == hashlib.md5(b'PSX.EXE' + executable + b'\x07' * BLOCK).hexdigest()


# A leading space hides the BOOT entry from rcheevos, but not from the BIOS, so these discs boot MAIN.EXE.
_HIDDEN_BOOT: Final = {'SYSTEM.CNF': b' BOOT = cdrom:\\MAIN.EXE;1\n', 'MAIN.EXE': exe()}


_NOT_FOUND: Final = 'Hashing failed: could not locate primary executable'
_UNREADABLE: Final = 'Hashing failed: could not read primary executable'


@pytest.mark.parametrize('disc, expected', (
    pytest.param(Disc(files=_HIDDEN_BOOT), _NOT_FOUND, id='no-fallback'),
    pytest.param(Disc(files=_HIDDEN_BOOT, extents={'PSX.EXE': 0x1000}), _UNREADABLE, id='fallback-outside-track'),
    pytest.param(Disc(files=_HIDDEN_BOOT | {'PSX.EXE\\X': b''}), _NOT_FOUND, id='fallback-directory'),
    pytest.param(Disc(files={'SYSTEM.CNF': b' BOOT = cdrom:\\MAIN.EXE;1\nBOOT = MAIN.EXE\\X;1\n', 'MAIN.EXE': exe()}), _NOT_FOUND,
                 id='boot-through-file'),
    pytest.param(Disc(files={'SYSTEM.CNF': b' BOOT = cdrom:\\MAIN.EXE;1\nTCB = 4', 'MAIN.EXE': exe()}), _NOT_FOUND,
                 id='no-final-newline'),
))
def test_ra_hash_unavailable(disc: Disc, expected: str, write_disc: DiscWriter) -> None:
    '''When rcheevos cannot locate or read the primary executable, the failure is reported instead of a hash.

       The messages match the errors reported by rc_hash_psx() and rc_hash_cd_file() in rcheevos.'''
    rom = PlayStationCUE(write_disc(disc))

    assert rom.boot_executable == 'MAIN.EXE'
    assert rom.hashes['retroachievements_hash'] == expected


def test_hashes_require_playstation_disc() -> None:
    with pytest.raises(TypeError, match='PlayStation'):
        RAPlayStationHash().update(cast(ROM, object()))


@pytest.mark.parametrize('data, expected', (
    (b'BOOT = cdrom:\\SLUS_007.12;1\r\nTCB = 4\r\n', {'BOOT': 'cdrom:\\SLUS_007.12;1', 'TCB': '4'}),
    (b'BOOT=A\nBOOT=B\n\nno separator\n = empty\nKEY=a=b\0STACK = 1', {'BOOT': 'A', 'KEY': 'a=b'}),
    (b'', {}),
))
def test_parse_system_config(data: bytes, expected: dict[str, str]) -> None:
    assert parse_system_config(data) == expected


@pytest.mark.parametrize('value, expected', (
    ('cdrom:\\SLUS_007.12;1', ('SLUS_007.12',)),
    ('CDROM0:\\EXE\\SCUS_946.06;1 arg', ('EXE', 'SCUS_946.06')),
    ('cdrom:240P.EXE;1', ('240P.EXE',)),
    ('\\\\MAIN.EXE', ('MAIN.EXE',)),
))
def test_parse_boot_path(value: str, expected: tuple[str, ...]) -> None:
    assert parse_boot_path(value) == expected


@pytest.mark.parametrize('value', ('', 'cdrom:', 'cdrom:\\;1', 'cdrom:\\DIR\\\\A.EXE'))
def test_parse_boot_path_invalid(value: str) -> None:
    with pytest.raises(ValueError, match='Invalid boot executable path'):
        parse_boot_path(value)


def test_parse_executable_header() -> None:
    header = parse_executable_header(exe(marker=b'Sony Computer Entertainment Inc. for Europe area'))

    assert header['initial_pc'] == 0x8001_0000
    assert header['load_size'] == BLOCK
    assert header['stack_base'] == 0x801f_fff0
    assert header['marker'] == 'Sony Computer Entertainment Inc. for Europe area'
    assert parse_executable_header(exe())['marker'] == ''

    for data in (exe()[:BLOCK - 1], b'PS-X EXR' + exe()[8:]):
        with pytest.raises(ValueError, match='not a PS-X EXE'):
            parse_executable_header(data)


@pytest.mark.parametrize('name, expected', (
    ('SLUS_007.12', 'SLUS-00712'),
    ('scus_946.06', 'SCUS-94606'),
    ('PSX.EXE', None),
    ('SLUS_007.123', None),
    ('SLUSP012.06', 'SLUS-01206'),
    ('SLUS-012.06', 'SLUS-01206'),
    ('SLUS012.06', None),
))
def test_serial_from_executable(name: str, expected: str | None) -> None:
    assert serial_from_executable(name) == expected


def _scan_data(content: bytes, *, license: bool = True) -> bytes:
    data = bytearray(0x3000)

    if license:
        data[0x24c0 + 0x18:0x24c0 + 0x18 + len(LICENSE)] = LICENSE

    data[0x100:0x100 + len(content)] = content
    return bytes(data)


@pytest.mark.parametrize('content, expected', (
    (b'SLUS_007.12;1', 'SLUS-00712'),
    (b'SCES_028.73;1', 'SCES-02873'),
    (b'ESPM_123.45;1', 'ESPM-12345'),
    (b'SCUS_94.123;1', 'SCUS-94123'),
    (b'SLPS_1 2.34;1', 'SLPS-1234'),
    (b'LSP-123456789', 'LSP-123456'),
    (b'SLUS_00712;1', 'SLUS-00712'),
    (b'SXXX_007.12 SLED_007.12', 'SLED-00712'),
    (b'TEST_007.12', None),
    (b'BOOT = cdrom:\\PSX.EXE;1', None),
    (b'BOOT = CDROM:PSX.EXE', None),
    (b'PSX.EXE;1', None),
    (b'PSX.EXE;1 SYSTEM.CNF;1 SLUS_007.12;1', 'SLUS-00712'),
))
def test_libretro_serial(content: bytes, expected: str | None) -> None:
    assert libretro_serial(_scan_data(content)) == expected


def test_libretro_serial_requires_license() -> None:
    assert libretro_serial(_scan_data(b'SLUS_007.12;1', license=False)) is None
    assert libretro_serial(b'') is None


def test_libretro_serial_scan_limit() -> None:
    '''Only the first 60000 bytes are scanned, and the last of them is treated as a terminator.'''
    data = bytearray(_scan_data(b'').ljust(70_000, b'\0'))
    data[59_990:60_001] = b'SLUS_007.12'
    assert libretro_serial(bytes(data)) == 'SLUS-007'
    data[59_990:60_001] = bytes(11)
    data[60_000:60_011] = b'SLUS_007.12'
    assert libretro_serial(bytes(data)) is None


def test_match_opened_file(write_disc: DiscWriter) -> None:
    with open_file(write_disc(_bootable())) as opened:
        assert PlayStationCUE.file_match(opened) is FormatMatch.FULL_MATCH


def test_base_load_not_implemented(write_disc: DiscWriter) -> None:
    with open_file(write_disc(_bootable())) as opened, pytest.raises(NotImplementedError):
        PlayStationDisc._load(opened)


def test_ccd_mds(write_disc: DiscWriter) -> None:
    '''CloneCD and MDS/MDF images of a disc describe the same disc as its BIN/CUE image.

       DuckStation, which is approved for hardcore mode, reads both formats, so they have the same RetroAchievements
       hash.'''
    cue = write_disc(_bootable(audio=(b'\x01' * RAW_SECTOR * 2,)))
    check_descriptor_formats(
        cue, PlayStationCUE, PlayStationCCD, PlayStationMDS, ra_hash=True, nrg_format=PlayStationNRG, toc_format=PlayStationTOC,
    )


@pytest.mark.romtest
@pytest.mark.parametrize('name', REAL_DISCS)
def test_real_disc_ccd_mds(name: str, real_disc: Callable[[str, str], Path]) -> None:
    '''Real discs converted to CloneCD and MDS/MDF images have the RetroAchievements hash of the BIN/CUE image.'''
    check_descriptor_formats(real_disc(name, 'cue'), PlayStationCUE, PlayStationCCD, PlayStationMDS, ra_hash=True)


@pytest.mark.parametrize('suffix', ('.bin', '.img', '.iso'))
@pytest.mark.parametrize('mode', (1, 2))
def test_bare_raw_disc(tmp_path: Path, suffix: str, mode: int) -> None:
    '''DuckStation accepts 2352-byte tracks in either mode with no descriptor.'''
    executable = exe(b'example program')
    files = {'SYSTEM.CNF': b'BOOT = cdrom:\\SLUS_007.12;1\n', 'SLUS_007.12': executable}
    data = build_track(Disc(files=files, mode=mode))
    path = tmp_path / f'disc{suffix}'
    path.write_bytes(data)

    [(reader, match)] = FORMAT_REGISTRY.detect_format(path)
    assert reader is PlayStationRaw
    assert match >= FormatMatch.STRUCTURE_MATCH
    rom = PLAYSTATION(path)
    assert type(rom) is PlayStationRaw
    assert rom['raw'].read() == data
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(b'SLUS_007.12' + executable, usedforsecurity=False).hexdigest()
    # RetroArch only looks for a serial number in ISO images, records no ID for those it finds none in, and identifies
    # files with other extensions by their CRC32. Its license string offset is that of mode 2 sectors.
    if suffix == '.iso':
        serial = retroarch_serial(data, path.name)
        assert serial == ('SLUS-00712' if mode == 2 else None)
        check_libretro_id(rom, None if serial is None else f'{serial}|serial')
    else:
        check_libretro_id(rom, libretro_crc(data))


def _edc(data: bytes) -> bytes:
    '''Compute the ECMA-130 EDC that ECM v1 stores after the last record, least significant byte first.'''
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xD801_8001 if crc & 1 else 0)
    return crc.to_bytes(4, 'little')


def test_ecm_edc_helper() -> None:
    assert _edc(build_track(_bootable())).hex() == 'f51b8020'


def test_ecm_mode2_without_volume_descriptor(tmp_path: Path) -> None:
    '''A Mode 2 track without an ISO 9660 volume descriptor at sector 16 MUST NOT match.'''
    sector = b'\x00' + b'\xff' * 10 + b'\x00' + b'\x00\x02\x16\x02'
    data = bytes(16 * RAW_SECTOR) + sector.ljust(RAW_SECTOR, b'\0')
    path = tmp_path / 'track.ecm'
    path.write_bytes(_literal_ecm(data, _edc(data).hex()))
    assert PlayStationECM.file_match(path) is FormatMatch.BAD_STRUCTURE


def test_match_archive_undetectable(tmp_path: Path) -> None:
    '''Archives hold no single disc image to check.'''
    path = tmp_path / 'disc.zip'
    with ZipFile(path, 'w') as archive:
        archive.writestr('disc.iso', _cooked(build_track(_bootable())))
    assert PlayStationISO._match_format(path) is FormatMatch.UNDETECTABLE


def test_pregap_crc(tmp_path: Path) -> None:
    '''RetroArch includes the pregap of the data track in the CRC32 if the image stores it, and zero bytes for others in CHD images.'''
    check_cue_pregap(PlayStationCUE, tmp_path, 'MODE2/2352', build_track(Disc(files={'PSX.EXE': exe()}, license=False)))
    check_chd_pregap(PlayStationCHD, tmp_path, 'MODE2_RAW', build_track(Disc(files={'PSX.EXE': exe()}, license=False)))


def test_pregap_serial(tmp_path: Path) -> None:
    '''RetroArch detects no serial number behind a pregap, so discs that have one are identified by CRC32.'''
    track = build_track(Disc(files={'SYSTEM.CNF': b'BOOT=cdrom:\\SLUS_007.12;1\n', 'SLUS_007.12': exe()}))
    assert retroarch_serial(track, 'data.bin') == 'SLUS-00712'
    check_cue_pregap(PlayStationCUE, tmp_path, 'MODE2/2352', track)
    check_chd_pregap(PlayStationCHD, tmp_path, 'MODE2_RAW', track)


def test_isz_libretro_id(tmp_path: Path) -> None:
    '''RetroArch does not decode ISZ images, and identifies them by the CRC32 of the file. The derived ID is that of the disc.'''
    # RetroArch reads no serial number from discs that boot from PSX.EXE.
    check_isz_libretro_id(PlayStationISZ, tmp_path, _cooked(build_track(_bootable())), serial=None)

    # The license string that identifies the system is only at the position RetroArch reads it from in full sectors.
    track = build_track(Disc(files={'SYSTEM.CNF': b'BOOT = cdrom:\\SLUS_007.12;1', 'SLUS_007.12': exe()}))
    assert retroarch_serial(track, 'game.bin') == 'SLUS-00712'
    check_isz_libretro_id(PlayStationISZ, tmp_path, _cooked(track), serial='SLUS-00712')


def test_bare_image_libretro_id(tmp_path: Path) -> None:
    '''RetroArch identifies ISO images only by serial number, and images with other extensions by the CRC32 of the file.'''
    check_bare_image_ids(PlayStationISO, tmp_path, _cooked(build_track(_bootable())))
