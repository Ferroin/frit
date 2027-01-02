# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.sega.dreamcast

   Disc structure expectations follow the description of IP0000.BIN in Marcus Comstedt's Dreamcast programming notes
   (https://mc.pp.se/dc/ip0000.bin.html): the system ID layout, and its presence at the start of the first track of
   the high-density area, which starts at logical block address 45000. RetroAchievements hash expectations follow
   rc_hash_dreamcast(), rc_cd_find_file_sector(), and rc_hash_cd_file() in rcheevos (src/hash/rc_hash_disc.c), with
   the default CD reader in src/hash/rc_cdreader.c. libretro ID expectations follow detect_system() and
   detect_dc_game() in RetroArch (tasks/task_database_cue.c), the whitespace handling of libretro-common
   (string/stdstring.c), and the ID formats written by tasks/task_database.c.

   Dreamcast homebrew is distributed as MIL-CD images rather than as GD-ROM images, so all disc images are
   synthetic (see tests/core/formats/sega/conftest.py and tests/data/dreamcast.md). Expected hash values are
   computed in the tests from the synthetic system ID and boot file, following the algorithms above.
'''

from typing import TYPE_CHECKING, cast
lazy import hashlib
lazy import shutil
lazy import zlib

lazy from dataclasses import replace
lazy from io import BytesIO
lazy from zipfile import ZipFile

import pytest

from frit.core.formats.sega.dreamcast import (
    LibRetroDreamcastSerial,
    RADreamcastHash,
    parse_device_information,
    parse_system_id,
    retroachievements_hash,
)
from tests.core.formats.sega.conftest import (
    AUDIO_SECTORS,
    BLOCK,
    BOOT_DATA,
    HIGH_DENSITY_LBA,
    RAW_SECTOR,
    WARNING_DATA,
    DreamcastSystemID,
    GDTrack,
    SaturnSystemID,
    build_track,
    directory_records,
    dreamcast_boot_sector,
    dreamcast_checksum,
    dreamcast_tracks,
    raw_sector,
    saturn_boot_sector,
    volume_sectors,
)
lazy from frit.core.file import open_file
lazy from frit.core.formats.sega import (
    DREAMCAST,
    MIL_CD,
    MILCDCHD,
    MILCDCUE,
    MILCDISO,
    SATURN,
    DreamcastCDI,
    DreamcastCHD,
    DreamcastCUE,
    DreamcastDisc,
    DreamcastGDI,
    MILCDDisc,
)
lazy from frit.core.formats.sega.dreamcast import MILCDCCD, MILCDCDI, MILCDISZ, MILCDMDS, MILCDNRG, MILCDTOC, DreamcastTOC
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROM, ROMFSFile, ROMPart
lazy from frit.core.rom.fs.iso9660 import ISO9660Image
lazy from frit.core.rom.optical.base import CDUserData, OpticalMedia
lazy from frit.core.rom.optical.cue import CUETrack, CUETrackType
lazy from frit.core.rom.systems.dreamcast import libretro_serial
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.core.rom.optical.chd.builder import V5Hunk, build_v5, cht2, deflate
lazy from tests.disc_descriptors import DescriptorTrack, check_descriptor_formats, write_cdi
lazy from tests.isz_images import check_isz_libretro_id
lazy from tests.upstream_ids import check_libretro_id, libretro_crc, retroarch_chd_crc, retroarch_cue_crc

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path
    from typing import Any, Final

    from tests.core.formats.sega.conftest import DiscWriter, GDWriter

AUDIO: Final = b'\x5a' * RAW_SECTOR * AUDIO_SECTORS
NO_BOOT_FILE: Final = 'Hashing failed: Boot executable not specified on IP.BIN'
NOT_FOUND: Final = 'Hashing failed: Could not locate boot executable'
UNREADABLE: Final = 'Hashing failed: Could not read boot executable'

SYSTEM_ID: Final = {
    'hardware_identifier': 'SEGA SEGAKATANA',
    'maker_id': 'SEGA ENTERPRISES',
    'device_information': f'{dreamcast_checksum(b"T12345N   V1.000"):04X} GD-ROM1/1',
    'area_symbols': 'JUE',
    'peripherals': 'E000F10',
    'product_number': 'T12345N',
    'version': 'V1.000',
    'release_date': '19990909',
    'boot_file': '1ST_READ.BIN',
    'producer': 'SYNTHETIC',
    'title': 'SYNTHETIC DISC',
}


def _ra_hash(fields: DreamcastSystemID = DreamcastSystemID(), data: bytes = BOOT_DATA) -> str:
    '''rc_hash_dreamcast(): the MD5 of the 256-byte system ID followed by the contents of the boot file.'''
    return hashlib.md5(dreamcast_boot_sector(fields)[:0x100] + data).hexdigest()


def _scan(fields: DreamcastSystemID) -> bytes:
    '''The start of a raw track 1 with the given system ID, as RetroArch reads it.'''
    return raw_sector(0, dreamcast_boot_sector(fields))


def _read(part: ROMPart) -> bytes:
    part.seek(0)
    return part.read()


def _joined(tracks: Sequence[GDTrack]) -> bytes:
    return b''.join(track.data for track in tracks)


def _located(lba: int, sectors: Sequence[bytes]) -> tuple[int, CDUserData]:
    '''A data track with 2048-byte sectors at the given LBA, as retroachievements_hash() takes it.'''
    data = b''.join(sectors)
    return lba, CDUserData(CUETrack(BytesIO(data), start=0, size=len(data), number=3, track_type=CUETrackType.MODE1_2048))


def _check_disc(rom: DreamcastDisc) -> None:
    '''Check the values all images of the default synthetic disc share.'''
    assert rom.media is OpticalMedia.GD_ROM
    assert rom.serial == 'T12345N'
    assert rom.version == 'V1.000'
    assert rom.area_symbols == 'JUE'
    assert rom.boot_file == '1ST_READ.BIN'
    assert rom.disc_number == (1, 1)
    assert rom.system_id == SYSTEM_ID
    assert rom.hashes['retroachievements_hash'] == _ra_hash()
    assert rom.hashes['libretro_crc'] == 'T-12345N|serial'
    assert isinstance(rom['track01'], ISO9660Image)
    assert isinstance(rom['track03'], ISO9660Image)
    assert rom['fs0'] is rom['track01']
    assert rom['fs1'] is rom.filesystem is rom['track03']
    assert 'fs2' not in rom
    assert rom.disc_regions == {
        'single_density': (rom['track01'], rom['track02']),
        'high_density': (rom['track03'], rom['track04'], rom['track05']),
    }
    assert _read(rom['track04']) == AUDIO

    for filesystem, name, data in ((rom['track01'], 'WARNING.TXT', WARNING_DATA), (rom.filesystem, '1ST_READ.BIN', BOOT_DATA)):
        file = filesystem.children[name]
        assert isinstance(file, ROMFSFile)
        file.seek(0)
        assert file.read() == data

    info = rom.info
    assert info['serial'] == 'T12345N'
    assert info['version'] == 'V1.000'
    assert info['area_symbols'] == 'JUE'
    assert info['disc_number'] == 1
    assert info['disc_count'] == 1
    assert info['boot_file'] == '1ST_READ.BIN'
    assert info['system_id'] == SYSTEM_ID
    assert info['tracks'] == 5


@pytest.mark.romtest
def test_chd(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    path = tmp_path / 'dreamcast-synthetic.chd'
    shutil.copyfile(get_test_data('dreamcast-synthetic.chd'), path)

    assert DreamcastCHD.file_match(path) is FormatMatch.FULL_MATCH
    assert DREAMCAST.file_match(path) is FormatMatch.FULL_MATCH

    rom = DREAMCAST(path)
    assert type(rom) is DreamcastCHD
    _check_disc(rom)
    assert sorted(rom) == ['data', 'fs0', 'fs1', 'raw', 'track01', 'track02', 'track03', 'track04', 'track05']
    assert _read(rom['raw']) == path.read_bytes()
    assert _read(rom['data']) == _joined(dreamcast_tracks())
    assert rom.hashes['sha1'] is None
    assert 'sha1' not in rom.hashes.info
    assert set(rom.hashes.components) == {f'track{number:02}' for number in range(1, 6)}


def test_gdi(write_gdi: GDWriter) -> None:
    gdi = write_gdi(dreamcast_tracks())

    assert DreamcastGDI.file_match(gdi) is FormatMatch.FULL_MATCH
    assert DREAMCAST.file_match(gdi) is FormatMatch.FULL_MATCH

    rom = DREAMCAST(gdi)
    assert type(rom) is DreamcastGDI
    sheet = gdi.with_suffix('.cue')
    DreamcastCUE.convert(rom, sheet)
    assert 'REM HIGH-DENSITY AREA' in sheet.read_text()
    _check_disc(DreamcastCUE(sheet))
    _check_disc(rom)
    assert sorted(rom) == ['data', *(f'file{n:02}' for n in range(1, 6)), 'fs0', 'fs1', 'raw', *(f'track{n:02}' for n in range(1, 6))]
    assert _read(rom['raw']) == gdi.read_bytes()
    assert rom['file02'].name == 'disc02.raw'
    assert _read(rom['data']) == _joined(dreamcast_tracks())


def test_cue(write_gd_cue: GDWriter) -> None:
    cue = write_gd_cue(dreamcast_tracks())

    assert DreamcastCUE.file_match(cue) is FormatMatch.FULL_MATCH
    assert DREAMCAST.file_match(cue) is FormatMatch.FULL_MATCH

    rom = DREAMCAST(cue)
    assert type(rom) is DreamcastCUE
    _check_disc(rom)
    assert sorted(rom) == ['data', *(f'file{n:02}' for n in range(1, 6)), 'fs0', 'fs1', 'raw', *(f'track{n:02}' for n in range(1, 6))]
    assert _read(rom['raw']) == cue.read_bytes()
    assert rom['file03'].name == 'disc (Track 3).bin'
    assert _read(rom['data']) == _joined(dreamcast_tracks())


def test_toc(write_gd_toc: GDWriter, write_gd_cue: GDWriter) -> None:
    '''TOC images have the RetroAchievements hash of the BIN/CUE image, and RetroArch, which does not read them as disc
       images, identifies them by the CRC32 of the TOC file.'''
    toc = write_gd_toc(dreamcast_tracks())

    assert DreamcastTOC.file_match(toc) is FormatMatch.FULL_MATCH
    rom = DreamcastTOC(toc)
    assert rom.serial == 'T12345N'
    assert DreamcastCUE(write_gd_cue(dreamcast_tracks())).hashes['retroachievements_hash'] == _ra_hash()
    assert rom.hashes['retroachievements_hash'] == _ra_hash()
    check_libretro_id(rom, libretro_crc(toc.read_bytes()))


def test_cdi_ra_hash(tmp_path: Path) -> None:
    '''DiscJuggler images have the RetroAchievements hash of the disc they hold.

       Their libretro ID is the CRC32 of the file, as RetroArch does not read them as disc images.'''
    tracks = tuple(
        DescriptorTrack(
            number=number, mode='AUDIO' if track.mode == 'AUDIO' else 'MODE1', data=track.data, lba=track.lba, pregap=track.pregap,
            session=2 if track.lba >= HIGH_DENSITY_LBA else 1,
        )
        for number, track in enumerate(dreamcast_tracks(), 1)
    )
    path = write_cdi(tmp_path, tracks)
    rom = DreamcastCDI(path)
    assert rom.serial == 'T12345N'
    assert rom.hashes['retroachievements_hash'] == _ra_hash()
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(path.read_bytes()):08X}|crc'


def test_registry_ids() -> None:
    for kind, rom_format in (('gdi', DreamcastGDI), ('cue', DreamcastCUE), ('chd', DreamcastCHD), ('cdi', DreamcastCDI)):
        for alias in (f'sega-dreamcast-{kind}', f'dreamcast-{kind}', f'dc-{kind}'):
            assert FORMAT_REGISTRY[alias] is rom_format

    for alias in ('sega-dreamcast', 'dreamcast', 'dc'):
        assert FORMAT_REGISTRY[alias] is DREAMCAST

    assert DREAMCAST.META.file_extensions == frozenset({'.gdi', '.cue', '.chd', '.toc', '.cdi'})


def test_pregaps(write_gdi: GDWriter, write_gd_cue: GDWriter) -> None:
    '''Extents are located by the addresses of the tracks, which include the pregaps of the high-density area.'''
    tracks = dreamcast_tracks(pregap=3)
    assert tracks[4].lba == HIGH_DENSITY_LBA + 30

    for rom in (DreamcastGDI(write_gdi(tracks)), DreamcastCUE(write_gd_cue(tracks))):
        _check_disc(rom)


def test_single_track_high_density_area(write_gdi: GDWriter, write_gd_cue: GDWriter) -> None:
    '''The boot file is read from track 3 when it is stored there, and RetroArch derives the disc suffix from track 1.'''
    fields = DreamcastSystemID(discs=b'GD-ROM2/3')
    tracks = dreamcast_tracks(fields, split=False)

    for rom in (DreamcastGDI(write_gdi(tracks, name='Game (Disc 2)')), DreamcastCUE(write_gd_cue(tracks, name='Game (Disc 2)'))):
        assert rom.disc_number == (2, 3)
        assert rom.info['tracks'] == 3
        assert rom.disc_regions['high_density'] == (rom['track03'],)
        assert rom.hashes['retroachievements_hash'] == _ra_hash(fields)
        assert rom.hashes['libretro_crc'] == 'T-12345N-1|serial'


def test_cooked_tracks(write_gdi: GDWriter) -> None:
    '''Tracks with 2048-byte sectors boot, but RetroArch only finds the hardware identifier in raw sectors.'''
    tracks = dreamcast_tracks(raw=False)
    gdi = write_gdi(tracks)
    rom = DreamcastGDI(gdi)

    assert rom.serial == 'T12345N'
    # The track files are the secondary paths of the image.
    assert rom.primary_path == gdi
    names = (f'disc{number:02}.{"raw" if track.mode == "AUDIO" else "bin"}' for number, track in enumerate(tracks, 1))
    assert rom.secondary_paths == tuple(map(gdi.with_name, names))
    assert rom.hashes['retroachievements_hash'] == _ra_hash()
    # Tracks 1 and 3 are the largest data tracks, and the earliest of them is used.
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(tracks[0].data):08X}|crc'


def test_without_filesystems(write_gdi: GDWriter) -> None:
    '''The filesystems are not needed to load the bootstrap, so tracks without one are exposed as raw track data.'''
    tracks = list(dreamcast_tracks(filesystem=False))
    tracks[0] = replace(tracks[0], data=tracks[0].data[:16 * RAW_SECTOR] + bytes(4 * RAW_SECTOR))
    rom = DreamcastGDI(write_gdi(tracks))

    assert rom.filesystem is None
    assert 'fs0' not in rom
    assert isinstance(rom['track01'], CUETrack)
    assert isinstance(rom['track03'], CUETrack)
    assert _read(rom['track03']) == tracks[2].data
    assert rom.hashes['retroachievements_hash'] == NOT_FOUND


def test_audio_single_density_area(write_gdi: GDWriter) -> None:
    '''Without a data track in the single-density area, RetroArch reads the serial number from track 3.'''
    tracks = list(dreamcast_tracks())
    tracks[0] = GDTrack(mode='AUDIO', lba=0, data=AUDIO)
    rom = DreamcastGDI(write_gdi(tracks, name='Game (Disc 3)'))

    assert isinstance(rom['track01'], CUETrack)
    assert rom.hashes['libretro_crc'] == 'T-12345N-2|serial'


def test_last_track_audio(write_gdi: GDWriter) -> None:
    '''rcheevos reads a boot file that is not in track 3 from the last track, which cannot be read as data here.'''
    tracks = dreamcast_tracks()
    rom = DreamcastGDI(write_gdi((*tracks, GDTrack(mode='AUDIO', lba=tracks[4].lba + 2, data=AUDIO))))

    assert rom.hashes['retroachievements_hash'] == UNREADABLE


def test_empty_fields(write_gdi: GDWriter) -> None:
    '''Discs with empty or nonstandard identification fields are still recognized.'''
    fields = DreamcastSystemID(product_number=b'', version=b'', discs=b'GD-ROM', boot_file=b'', area_symbols=b'  E')
    tracks = dreamcast_tracks(fields)
    rom = DreamcastGDI(write_gdi(tracks))

    assert rom.serial is None
    assert rom.version is None
    assert rom.boot_file is None
    assert rom.area_symbols == 'E'
    assert rom.disc_number is None
    assert rom.info['disc_number'] is None
    assert rom.info['disc_count'] is None
    assert rom.hashes['retroachievements_hash'] == NO_BOOT_FILE
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(tracks[0].data):08X}|crc'


def _other_hardware() -> tuple[GDTrack, ...]:
    tracks = dreamcast_tracks(DreamcastSystemID(hardware_identifier=b'SEGA SEGASATURN '))
    return tracks


def _moved(lba: int) -> tuple[GDTrack, ...]:
    tracks = dreamcast_tracks(split=False)
    return (*tracks[:2], replace(tracks[2], lba=lba))


@pytest.mark.parametrize('tracks', (
    pytest.param(_other_hardware(), id='other-hardware'),
    pytest.param(dreamcast_tracks()[:2], id='two-tracks'),
    pytest.param(_moved(HIGH_DENSITY_LBA - 1), id='before-high-density-area'),
    pytest.param(_moved(HIGH_DENSITY_LBA + 1), id='after-high-density-area-start'),
    pytest.param((*dreamcast_tracks()[:2], GDTrack(mode='AUDIO', lba=HIGH_DENSITY_LBA, data=AUDIO)), id='audio-track-3'),
))
def test_not_bootable(tracks: tuple[GDTrack, ...], write_gdi: GDWriter) -> None:
    gdi = write_gdi(tracks)

    assert DreamcastGDI.file_match(gdi) is FormatMatch.BAD_STRUCTURE

    with pytest.raises(InvalidFormat, match='not a Dreamcast disc image'):
        DreamcastGDI(gdi)


def test_cue_without_high_density_area(write_disc: DiscWriter, write_gd_cue: GDWriter) -> None:
    '''CUE sheets that do not mark the high-density area describe CDs, including those of other Sega consoles.'''
    tracks = dreamcast_tracks(split=False)
    plain = write_disc(tuple((track.mode, track.data) for track in tracks), name='plain', separate=True)
    saturn = write_disc((('MODE1/2352', build_track(sector0=saturn_boot_sector(SaturnSystemID()))),), name='saturn')

    assert DreamcastCUE.file_match(plain) is FormatMatch.BAD_STRUCTURE
    assert DreamcastCUE.file_match(saturn) is FormatMatch.BAD_STRUCTURE
    assert SATURN.file_match(write_gd_cue(tracks)) is FormatMatch.BAD_STRUCTURE


def test_not_sheets(write_gdi: GDWriter, tmp_path: Path) -> None:
    gdi = write_gdi(dreamcast_tracks())
    missing = tmp_path / 'missing.gdi'
    missing.write_text(gdi.read_text().replace('disc03.bin', 'missing.bin'))
    garbage = tmp_path / 'garbage.gdi'
    garbage.write_bytes(b'\xff\xfe not a GDI sheet')

    for path in (missing, garbage, tmp_path / 'disc03.bin'):
        assert DreamcastGDI.file_match(path) is FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('name', ('chd-cd', 'chd-dvd-zlib', 'saturn-synthetic'))
def test_not_dreamcast_chd(name: str, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''CHD files holding a CD or a DVD rather than a GD-ROM are rejected.'''
    path = tmp_path / f'{name}.chd'
    shutil.copyfile(get_test_data(f'{name}.chd'), path)

    assert DreamcastCHD.file_match(path) is FormatMatch.BAD_STRUCTURE


@pytest.mark.romtest
def test_not_saturn_chd(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''CHD files holding a GD-ROM are not loaded as CDs.'''
    path = tmp_path / 'dreamcast-synthetic.chd'
    shutil.copyfile(get_test_data('dreamcast-synthetic.chd'), path)

    assert SATURN.file_match(path) is FormatMatch.BAD_STRUCTURE


def test_gdi_in_archive(write_gdi: GDWriter, tmp_path: Path) -> None:
    '''Track files are found next to the GDI sheet within an archive, and archives with several GDI sheets are ambiguous.

       The GDI sheet is only found in archives whose other members all have the extension `.bin`.'''
    gdi = write_gdi(dreamcast_tracks(split=False))
    archive = tmp_path / 'disc.zip'

    with ZipFile(archive, 'w') as zf:
        zf.writestr('disc.gdi', gdi.read_text().replace('disc02.raw', 'disc02.bin'))

        for name in ('disc01.bin', 'disc02.raw', 'disc03.bin'):
            zf.write(tmp_path / name, name.replace('.raw', '.bin'))

    assert DreamcastGDI.file_match(archive) is FormatMatch.FULL_MATCH
    assert DreamcastGDI(archive).serial == 'T12345N'

    ambiguous = tmp_path / 'ambiguous.zip'

    with ZipFile(ambiguous, 'w') as zf:
        zf.write(gdi, 'a.gdi')
        zf.write(gdi, 'b.gdi')

    assert DreamcastGDI.file_match(ambiguous) is FormatMatch.UNDETECTABLE


def test_structure_match_without_extension(write_gdi: GDWriter, tmp_path: Path) -> None:
    gdi = write_gdi(dreamcast_tracks()).rename(tmp_path / 'disc.txt')

    assert DreamcastGDI.file_match(gdi) is FormatMatch.STRUCTURE_MATCH


def test_match_opened_file(write_gdi: GDWriter) -> None:
    with open_file(write_gdi(dreamcast_tracks())) as opened:
        assert DreamcastGDI.file_match(opened) is FormatMatch.FULL_MATCH


def test_base_load_not_implemented(write_gdi: GDWriter) -> None:
    with open_file(write_gdi(dreamcast_tracks())) as opened, pytest.raises(NotImplementedError):
        DreamcastDisc._load(opened)


@pytest.mark.parametrize('hash_type', (RADreamcastHash, LibRetroDreamcastSerial))
def test_hashes_require_dreamcast_disc(hash_type: type[RADreamcastHash | LibRetroDreamcastSerial]) -> None:
    with pytest.raises(TypeError, match='Dreamcast'):
        hash_type().update(cast(ROM, object()))


def _boot_track(volume: Sequence[bytes], *following: bytes, fields: DreamcastSystemID = DreamcastSystemID()) -> tuple[int, CDUserData]:
    '''Track 3 holding the system ID, the given sectors 16 to 18, and the sectors following them.'''
    return _located(HIGH_DENSITY_LBA, [dreamcast_boot_sector(fields), *([bytes(BLOCK)] * 15), *volume, *following])


@pytest.mark.parametrize('boot_file, recorded', (
    (b'1ST_READ.BIN', b'1ST_READ.BIN;1'),
    (b'1ST_READ.BIN', b'1ST_READ.BIN'),
    (b'1st_read.bin', b'1ST_READ.BIN;1'),
    (b'\\1ST_READ.BIN', b'1ST_READ.BIN;1'),
    (b'BOOT.BIN\tX', b'BOOT.BIN;1'),
    (b'BOOT.BIN\0X', b'BOOT.BIN;1'),
))
def test_retroachievements_hash_names(boot_file: bytes, recorded: bytes) -> None:
    '''The boot file name ends at the first whitespace or NUL byte, and is matched without regard to case or version.'''
    fields = DreamcastSystemID(boot_file=boot_file)
    header = dreamcast_boot_sector(fields)[:0x100]
    files = ((b'1ST_READ.BINX', HIGH_DENSITY_LBA + 18, 1), (recorded, HIGH_DENSITY_LBA + 19, BLOCK + 1))
    track = _boot_track(volume_sectors(HIGH_DENSITY_LBA + 18, files), b'\x01' * BLOCK, b'\x02' * BLOCK, fields=fields)

    assert retroachievements_hash(header, track, None) == hashlib.md5(header + b'\x01' * BLOCK + b'\x02').hexdigest()


def test_retroachievements_hash_last_track() -> None:
    '''A boot file outside of track 3 is read from the last track, up to the end of that track.'''
    header = dreamcast_boot_sector()[:0x100]
    track = _boot_track(volume_sectors(HIGH_DENSITY_LBA + 18, ((b'1ST_READ.BIN;1', HIGH_DENSITY_LBA + 101, 3 * BLOCK),)))
    last = _located(HIGH_DENSITY_LBA + 100, (b'\x01' * BLOCK, b'\x02' * BLOCK, b'\x03' * BLOCK))

    assert retroachievements_hash(header, track, last) == hashlib.md5(header + b'\x02' * BLOCK + b'\x03' * BLOCK).hexdigest()
    assert retroachievements_hash(header, track, None) == UNREADABLE
    assert retroachievements_hash(header, track, _located(HIGH_DENSITY_LBA + 102, (bytes(BLOCK),))) == UNREADABLE
    assert retroachievements_hash(header, track, _located(HIGH_DENSITY_LBA + 101, (bytes(BLOCK - 1),))) == UNREADABLE


def test_retroachievements_hash_directories() -> None:
    '''Directories are followed, and directories larger than a sector are read as long as the root directory is.'''
    fields = DreamcastSystemID(boot_file=b'DIR\\BOOT.BIN')
    header = dreamcast_boot_sector(fields)[:0x100]
    root = HIGH_DENSITY_LBA + 18
    # These records end within 34 bytes of the end of the sector, where rcheevos stops reading records.
    filler = tuple((f'FILE{index:03}.DAT;1'.encode(), root, 1) for index in range(44))
    volume = volume_sectors(root, (), ((b'DIR', root + 1, BLOCK),), root_size=2 * BLOCK)
    first = directory_records(filler).ljust(BLOCK, b'\0')
    second = directory_records(((b'BOOT.BIN;1', root + 3, 5),))
    track = _boot_track(volume, first, second.ljust(BLOCK, b'\0'), b'\x07' * BLOCK, fields=fields)

    assert BLOCK - 34 <= len(directory_records(filler)) <= BLOCK
    assert retroachievements_hash(header, track, None) == hashlib.md5(header + b'\x07' * 5).hexdigest()

    for name in (b'DIR\\MISSING.BIN', b'NONE\\BOOT.BIN'):
        other = dreamcast_boot_sector(DreamcastSystemID(boot_file=name))[:0x100]
        assert retroachievements_hash(other, track, None) == NOT_FOUND

    single = _boot_track(volume_sectors(root, (), ((b'DIR', root + 1, BLOCK),)), first, second.ljust(BLOCK, b'\0'), fields=fields)
    assert retroachievements_hash(header, single, None) == NOT_FOUND


def test_retroachievements_hash_failures() -> None:
    header = dreamcast_boot_sector()[:0x100]
    root = HIGH_DENSITY_LBA + 18
    # A record whose length extends past the end of the sector is ignored, as is a file recorded at sector 0.
    crossing = volume_sectors(root, ())
    records = directory_records(tuple((f'FILE{index:03}.DAT;1'.encode(), root, 1) for index in range(43)))
    crossing[2] = (records + bytes((100,)) + bytes(33) + b'1ST_READ.BIN;1').ljust(BLOCK, b'\0')
    assert BLOCK - 100 < len(records) < BLOCK - 34

    for volume in (
        volume_sectors(root, ((b'OTHER.BIN;1', root + 1, 1),)),
        volume_sectors(root, ((b'1ST_READ.BIN;1', 0, 1),)),
        [bytes(BLOCK)] * 3,
        crossing,
    ):
        assert retroachievements_hash(header, _boot_track(volume, bytes(BLOCK)), None) == NOT_FOUND

    assert retroachievements_hash(header, _located(HIGH_DENSITY_LBA, [bytes(BLOCK)] * 16), None) == NOT_FOUND
    assert retroachievements_hash(header, _boot_track(volume_sectors(HIGH_DENSITY_LBA + 30, ())), None) == NOT_FOUND
    assert retroachievements_hash(dreamcast_boot_sector(DreamcastSystemID(boot_file=b' X'))[:0x100], _boot_track(crossing), None) == NO_BOOT_FILE

    empty = _boot_track(volume_sectors(root, ((b'1ST_READ.BIN;1', root + 1, 0),)), bytes(BLOCK))
    assert retroachievements_hash(header, empty, None) == hashlib.md5(header).hexdigest()

    before = _boot_track(volume_sectors(root, ((b'1ST_READ.BIN;1', 5, 1),)))
    assert retroachievements_hash(header, before, _located(10, (bytes(BLOCK),))) == UNREADABLE


@pytest.mark.parametrize('product_number, areas, name, expected', (
    (b'T12345N', b'U', 'Game', 'T-12345N'),
    (b'T12345N', b'J', 'Game (Disc 2)', 'T-12345N-1'),
    (b'T1234567', b'U', 'Game', 'T-123456'),
    (b'T12345678', b'U', 'Game', 'T-12345-678'),
    (b'T1234M-50', b'E', 'Game', 'T-1234M-50'),
    (b'T40301N 00', b'U', 'Game', 'T-40301N-00'),
    (b'T-1234N', b'U', 'Game (Disc 3)', 'T-1234N-2'),
    (b'T-12345N', b'U', 'Game', 'T-12345-5N'),
    (b'T-1234-50', b'E', 'Game', 'T-1234-50'),
    (b'HDR-0001', b'J', 'Game (Disc 2)', 'HDR-0001-1'),
    (b'HDR-00-123', b'J', 'Game', 'HDR-0--123'),
    (b'MK-51000', b'U', 'Game (Disc 2)', '51000-1'),
    (b'MK-51000', b'JUE', 'Game', 'MK-51000-50'),
    (b'MK-5100', b'JUE', 'Game', 'MK-5100'),
    (b'MK-51053', b'JUE', 'Game', 'MK-51053'),
    (b'MK-5100050', b'JUE', 'Game', 'MK-51000-50'),
    (b'610-7029', b'J', 'Game (Disc 2)', '610-7029'),
    (b'A  B \t C', b'J', 'Game', 'A-B-C'),
))
def test_libretro_serial(product_number: bytes, areas: bytes, name: str, expected: str) -> None:
    '''detect_dc_game() reads the 10 bytes of the product number from offset 0x50 and the third area symbol from 0x42.'''
    data = _scan(DreamcastSystemID(product_number=product_number, area_symbols=areas))

    assert libretro_serial(data, name) == expected


def test_libretro_serial_raw_bytes() -> None:
    '''The product number is read as a C string, discs whose product number starts with a space or NUL byte are not
       identified by serial number, and only space, tab, and line breaks count as trailing whitespace.'''
    data = bytearray(_scan(DreamcastSystemID()))
    data[0x50:0x5a] = b'610-\0XXXXX'
    assert libretro_serial(bytes(data), 'Game') == '610-'
    data[0x50:0x5a] = b'\f610-7\v\t\r '
    assert libretro_serial(bytes(data), 'Game') == '610-7\v'

    for start in (b' ', b'\0'):
        data[0x50:0x5a] = start + b'610-70290'
        assert libretro_serial(bytes(data), 'Game') is None


def test_libretro_serial_requires_magic() -> None:
    data = _scan(DreamcastSystemID())

    assert libretro_serial(dreamcast_boot_sector(), 'Game') is None
    assert libretro_serial(data[:0x59], 'Game') is None
    assert libretro_serial(b'', 'Game') is None


@pytest.mark.parametrize('value, expected', (
    ('D018 GD-ROM1/1', (1, 1)),
    ('8B40 GD-ROM2/3', (2, 3)),
    ('GD-ROM10/12', (10, 12)),
    ('8B40 GD-ROM2/', None),
    ('8B40 CD-ROM1/1', None),
    ('', None),
))
def test_parse_device_information(value: str, expected: tuple[int, int] | None) -> None:
    assert parse_device_information(value) == expected


def test_parse_system_id() -> None:
    assert parse_system_id(dreamcast_boot_sector()) == SYSTEM_ID
    assert parse_system_id(dreamcast_boot_sector(DreamcastSystemID(area_symbols=b'J E')))['area_symbols'] == 'JE'

    for data in (dreamcast_boot_sector()[:0xff], dreamcast_boot_sector(DreamcastSystemID(hardware_identifier=b'SEGA SEGASATURN '))):
        with pytest.raises(ValueError, match='SEGA SEGAKATANA'):
            parse_system_id(data)


@pytest.mark.parametrize('missing_track', (0, 2))
def test_filesystem_numbering(write_gdi: GDWriter, missing_track: int) -> None:
    '''A missing filesystem MUST NOT consume an fsX index.'''
    tracks = list(dreamcast_tracks(filesystem=missing_track != 2))
    if missing_track == 0:
        tracks[0] = replace(tracks[0], data=tracks[0].data[:16 * RAW_SECTOR] + bytes(4 * RAW_SECTOR))
    rom = DreamcastGDI(write_gdi(tracks))
    assert rom['fs0'] is rom['track03' if missing_track == 0 else 'track01']
    assert 'fs1' not in rom


def test_mil_cd_metadata() -> None:
    for fmt in (MILCDCUE, MILCDCHD, MILCDISO):
        assert fmt.META.priority == 690
        assert fmt.META.fallback is False
        assert fmt.META.platform == 'Sega Dreamcast'
        assert fmt in MIL_CD.formats


def _mil_cd_chd(audio: bytes, boot_raw: bytes) -> bytes:
    audio_frames = len(audio) // RAW_SECTOR
    data_frames = len(boot_raw) // RAW_SECTOR
    contents = bytearray()
    for frame in range(audio_frames):
        contents += audio[frame * RAW_SECTOR:(frame + 1) * RAW_SECTOR] + bytes(96)
    contents += bytes(-audio_frames % 4 * 2448)
    for frame in range(data_frames):
        contents += boot_raw[frame * RAW_SECTOR:(frame + 1) * RAW_SECTOR] + bytes(96)
    contents += bytes(-data_frames % 4 * 2448)
    hunk = max(2448, len(contents))
    padded = bytes(contents).ljust(hunk, b'\0')
    return build_v5(
        hunk_bytes=hunk,
        unit_bytes=2448,
        codecs=(b'zlib',),
        symbols=(0,),
        hunks=(V5Hunk(code=0, data=deflate(padded), plain=padded),),
        logical_bytes=len(contents),
        metadata=[cht2(1, 'AUDIO', audio_frames), cht2(2, 'MODE1_RAW', data_frames)],
    )


def test_mil_cd_cue_chd_iso(tmp_path: Path, write_disc: DiscWriter) -> None:
    tracks = dreamcast_tracks(filesystem=False)
    audio = bytes(4 * RAW_SECTOR)
    boot_data = tracks[2].data
    cooked = b''.join(boot_data[off + 0x10:off + 0x10 + 2048] for off in range(0, len(boot_data), RAW_SECTOR))

    cue_path = write_disc([('AUDIO', audio), ('MODE1/2352', boot_data)], name='milcd', separate=True)
    chd_path = tmp_path / 'milcd.chd'
    chd_path.write_bytes(_mil_cd_chd(audio, boot_data))
    iso_path = tmp_path / 'milcd.iso'
    iso_path.write_bytes(cooked)

    for path, fmt in ((cue_path, MILCDCUE), (chd_path, MILCDCHD), (iso_path, MILCDISO)):
        assert fmt.file_match(path) is FormatMatch.FULL_MATCH
        with open_file(path) as opened:
            assert fmt.file_match(opened) is FormatMatch.FULL_MATCH

        rom = fmt(path)
        assert rom.media is OpticalMedia.CD
        assert rom.serial == SYSTEM_ID['product_number']
        assert rom.area_symbols == SYSTEM_ID['area_symbols']
        assert rom.info['system_id'] == SYSTEM_ID
        assert rom.hashes['sha1']
        assert rom.filesystem is None
        assert rom.disc_regions['whole_disc'] == tuple(rom[f'track{n:02}'] for n in range(1, 2 if fmt is MILCDISO else 3))
        # MIL-CD priority (690) takes precedence over Enhanced CD (700).
        assert FORMAT_REGISTRY.detect_format(path) == [(fmt, FormatMatch.FULL_MATCH)]


def test_mil_cd_libretro_id_without_serial(tmp_path: Path, write_disc: DiscWriter) -> None:
    '''MIL-CD images with a blank product number MUST be identified as RetroArch does.

       detect_dc_game() finds no serial number for them, so BIN/CUE and CHD images are identified by the CRC32 of the data
       track, and ISO images have no ID.'''
    audio = bytes(4 * RAW_SECTOR)
    sectors = (dreamcast_boot_sector(DreamcastSystemID(product_number=b'')), *(bytes((index,)) * BLOCK for index in range(1, 16)))
    data = b''.join(raw_sector(4 + index, sector) for index, sector in enumerate(sectors))
    assert libretro_serial(data, 'milcd') is None

    cue = write_disc([('AUDIO', audio), ('MODE1/2352', data)], name='milcd', separate=True)
    rom = MILCDCUE(cue)
    assert rom.serial is None
    assert retroarch_cue_crc(cue) == libretro_crc(data)
    check_libretro_id(rom, libretro_crc(data))

    chd = tmp_path / 'milcd.chd'
    chd.write_bytes(_mil_cd_chd(audio, data))
    check_libretro_id(MILCDCHD(chd), retroarch_chd_crc([('AUDIO', audio), ('MODE1_RAW', data)]))

    iso = tmp_path / 'milcd.iso'
    iso.write_bytes(b''.join(sectors))
    check_libretro_id(MILCDISO(iso), None)


@pytest.mark.parametrize('product_number, expected', (
    (b'T12345N', 'T-12345N-1|serial'),
    (b'610-7390', '610-7390|serial'),
))
def test_mil_cd_libretro_serial(product_number: bytes, expected: str, tmp_path: Path, write_disc: DiscWriter) -> None:
    '''MIL-CD images with a product number MUST be identified as RetroArch does.

       detect_dc_game() inserts a hyphen after the `T`, and adds no disc suffix to product numbers with an unknown prefix.
       detect_system() only finds the system ID in raw sectors, so ISO images have no ID, and RetroArch does not read files
       with other extensions as ISO images, and identifies them by the CRC32 of the file.'''
    audio = bytes(4 * RAW_SECTOR)
    sectors = (dreamcast_boot_sector(DreamcastSystemID(product_number=product_number)), *([bytes(BLOCK)] * 15))
    data = b''.join(raw_sector(4 + index, sector) for index, sector in enumerate(sectors))
    cue = write_disc([('AUDIO', audio), ('MODE1/2352', data)], name='milcd (Disc 2)', separate=True)
    chd = tmp_path / 'milcd (Disc 2).chd'
    chd.write_bytes(_mil_cd_chd(audio, data))
    for rom in (MILCDCUE(cue), MILCDCHD(chd)):
        assert rom.serial == product_number.decode()
        check_libretro_id(rom, expected)

    cooked = b''.join(sectors)
    for name, libretro_id in (('milcd.iso', None), ('milcd.img', libretro_crc(cooked))):
        path = tmp_path / name
        path.write_bytes(cooked)
        check_libretro_id(MILCDISO(path), libretro_id)


def test_mil_cd_isz_libretro_id(tmp_path: Path) -> None:
    '''RetroArch does not decode ISZ images, and identifies them by the CRC32 of the file. The derived ID is that of the disc.'''
    boot_data = dreamcast_tracks(filesystem=False)[2].data
    cooked = b''.join(boot_data[off + 0x10:off + 0x10 + 2048] for off in range(0, len(boot_data), RAW_SECTOR))
    check_isz_libretro_id(MILCDISZ, tmp_path, cooked, serial='T-12345N')


def test_mil_cd_filesystem_and_invalid(tmp_path: Path, write_disc: DiscWriter) -> None:
    tracks = dreamcast_tracks(filesystem=True)
    audio = bytes(4 * RAW_SECTOR)
    cue_path = write_disc([('AUDIO', audio), ('MODE1/2352', tracks[0].data)], name='milcd-fs', separate=False)
    rom = MILCDCUE(cue_path)
    assert rom.filesystem is not None
    assert rom['fs0'] is rom['track02']

    # Non-data last track rejected
    bad_cue = write_disc([('AUDIO', audio), ('AUDIO', audio)], name='bad')
    assert MILCDCUE.file_match(bad_cue) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        MILCDCUE(bad_cue)

    # Non-audio track before last track rejected
    bad_order = write_disc([('MODE1/2352', tracks[2].data), ('MODE1/2352', tracks[2].data)], name='bad-order')
    assert MILCDCUE.file_match(bad_order) is FormatMatch.BAD_STRUCTURE

    # Undetectable archive and base-class _load
    archive = tmp_path / 'empty.zip'
    with ZipFile(archive, 'w') as zf:
        zf.writestr('readme.txt', b'not a disc')
    assert MILCDCUE.file_match(archive) is FormatMatch.UNDETECTABLE
    assert MILCDISO.file_match(archive) is FormatMatch.UNDETECTABLE
    with pytest.raises(NotImplementedError), open_file(cue_path) as opened:
        MILCDDisc._load(opened)


def test_mil_cd_ccd_mds(write_disc: DiscWriter, tmp_path: Path) -> None:
    '''CloneCD, MDS/MDF, NRG, TOC, and DiscJuggler images of a disc describe the same disc as its BIN/CUE image.

       The data track follows 4 sectors of audio, and holds the system ID, bootstrap data, and a filesystem holding the
       boot file, so that the disc has a RetroAchievements hash. The libretro ID of the DiscJuggler image is not
       checked, as frit reports the serial number of the disc, while RetroArch, which does not read DiscJuggler images
       as disc images, identifies them by the CRC32 of the file.'''
    lba = 4
    sectors = [
        dreamcast_boot_sector(), *(bytes((index,)) * BLOCK for index in range(1, 16)),
        *volume_sectors(lba + 18, ((b'1ST_READ.BIN;1', lba + 19, len(BOOT_DATA)),)),
        *(BOOT_DATA[offset:offset + BLOCK].ljust(BLOCK, b'\0') for offset in range(0, len(BOOT_DATA), BLOCK)),
    ]
    data = b''.join(raw_sector(lba + index, sector) for index, sector in enumerate(sectors))
    cue = write_disc([('AUDIO', bytes(lba * RAW_SECTOR)), ('MODE1/2352', data)], name='milcd')
    assert MILCDCUE(cue).hashes['retroachievements_hash'] == _ra_hash()
    check_descriptor_formats(
        cue, MILCDCUE, MILCDCCD, MILCDMDS, ra_hash=True, nrg_format=MILCDNRG, toc_format=MILCDTOC, cdi_format=MILCDCDI,
    )


@pytest.mark.parametrize('source', ('chd', 'cue'))
def test_convert_to_gdi(source: str, write_gd_cue: GDWriter, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    tracks = dreamcast_tracks(raw=source == 'chd', pregap=3 if source == 'cue' else 0)
    rom = DreamcastCHD(get_test_data('dreamcast-synthetic.chd')) if source == 'chd' else DreamcastCUE(write_gd_cue(tracks))
    sheet = tmp_path / 'exported disc.gdi'
    DreamcastGDI.convert(rom, sheet)
    lines = sheet.read_text().splitlines()
    assert lines[0] == str(len(tracks))
    for number, (track, line) in enumerate(zip(tracks, lines[1:], strict=True), 1):
        audio = track.mode == 'AUDIO'
        size = BLOCK if track.mode == 'MODE1/2048' else RAW_SECTOR
        name = f'exported disc (Track {number:02}).{"raw" if audio else "bin"}'
        offset = track.pregap * size
        assert line == f'{number} {track.lba} {0 if audio else 4} {size} "{name}" {offset}'
        assert (tmp_path / name).read_bytes() == bytes(offset) + track.data
    result = DreamcastGDI(sheet)
    assert result.system_id == rom.system_id
    assert result.hashes['retroachievements_hash'] == _ra_hash()


@pytest.mark.parametrize('pregap', (0, 3))
@pytest.mark.parametrize('raw', (True, False))
@pytest.mark.parametrize(('layout', 'files'), (
    ('area', {1: 'Low-Density', 2: 'Low-Density', 3: 'High-Density', 4: 'High-Density', 5: 'High-Density'}), ('rom', {}),
))
def test_gdi_layout(write_gd_cue: GDWriter, tmp_path: Path, layout: str, files: dict[int, str], raw: bool, pregap: int) -> None:
    '''Tracks that share a file MUST be stored in order without the pregaps between them, and MUST be found by the offsets in the sheet.'''
    tracks = dreamcast_tracks(raw=raw, pregap=pregap)
    rom = DreamcastCUE(write_gd_cue(tracks))
    sheet = tmp_path / 'disc.gdi'
    DreamcastGDI.convert(rom, sheet, {'bin-layout': layout, 'line-ending': 'crlf'})
    contents: dict[str, bytes] = {}
    lines = [str(len(tracks))]
    for number, track in enumerate(tracks, 1):
        name = f'disc ({files[number]}).bin' if files else 'disc.bin'
        size = BLOCK if track.mode == 'MODE1/2048' else RAW_SECTOR
        lines.append(f'{number} {track.lba} {0 if track.mode == "AUDIO" else 4} {size} "{name}" {len(contents.get(name, b""))}')
        contents[name] = contents.get(name, b'') + track.data
    assert sheet.read_bytes() == ''.join(f'{line}\r\n' for line in lines).encode()
    for name, data in contents.items():
        assert (tmp_path / name).read_bytes() == data
    result = DreamcastGDI(sheet)
    source = result._conversion_source
    assert source is not None
    assert source.lbas == tuple(track.lba for track in tracks)
    for part, track in zip(source.tracks, tracks, strict=True):
        part.seek(0)
        assert (part.size, part.read()) == (len(track.data), track.data)
    assert result.hashes['retroachievements_hash'] == rom.hashes['retroachievements_hash']


@pytest.mark.parametrize(('layout', 'files'), (('session', ('disc (Session 01).bin', 'disc (Session 02).bin')), ('rom', ('disc.bin',))))
def test_cue_layout_areas(get_test_data: Callable[[str], Path], tmp_path: Path, layout: str, files: tuple[str, ...]) -> None:
    '''The areas of a GD-ROM MUST count as sessions, and tracks MUST keep their positions if the areas share a file.'''
    rom = DreamcastCHD(get_test_data('dreamcast-synthetic.chd'))
    sheet = tmp_path / 'disc.cue'
    DreamcastCUE.convert(rom, sheet, {'bin-layout': layout})
    assert {path.name for path in tmp_path.iterdir()} == {sheet.name, *files}
    source, result = rom._conversion_source, DreamcastCUE(sheet)._conversion_source
    assert source is not None and result is not None
    assert result.lbas == source.lbas
    assert [track.read() for track in result.tracks] == [track.read() for track in source.tracks]


def test_gdi_conversion_failure(write_gd_cue: GDWriter, tmp_path: Path) -> None:
    cue = write_gd_cue(dreamcast_tracks())
    rom = DreamcastCUE(cue)
    collision = tmp_path / 'export (Track 02).raw'
    collision.write_bytes(b'existing')
    before = set(tmp_path.iterdir())
    with pytest.raises(FileExistsError):
        DreamcastGDI.convert(rom, tmp_path / 'export.gdi')
    assert collision.read_bytes() == b'existing'
    with pytest.raises(InvalidFormat, match='filename'):
        DreamcastGDI.convert(rom, tmp_path / 'bad"name.gdi')
    original = cue.read_text()
    for old, new, message in (('TRACK 05', 'TRACK 06', 'layout'), ('TRACK 04 AUDIO', 'TRACK 04 MODE2/2352', 'MODE2/2352')):
        cue.write_text(original.replace(old, new))
        with pytest.raises(InvalidFormat, match=message):
            DreamcastGDI.convert(DreamcastCUE(cue), tmp_path / 'bad.gdi')
    assert set(tmp_path.iterdir()) == before


@pytest.mark.parametrize('split', (False, True))
def test_mil_cd_hash(write_disc: DiscWriter, split: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Hash the first data track and read an out-of-track executable from the last track.'''
    boot_lba = 7001 if split else 19
    header = dreamcast_boot_sector()
    volume = volume_sectors(18, ((b'1ST_READ.BIN;1', boot_lba, len(BOOT_DATA)),))
    first = (header, *(bytes(BLOCK) for _ in range(15)), *volume)
    program = BOOT_DATA.ljust((-len(BOOT_DATA)) % BLOCK + len(BOOT_DATA), b'\0')
    sectors = tuple(program[offset:offset + BLOCK] for offset in range(0, len(program), BLOCK))
    if split:
        # The latter track holds another valid system ID, preceding the executable.
        from dataclasses import replace

        first_track = b''.join(raw_sector(index, block) for index, block in enumerate(first))
        last_track = b''.join(raw_sector(boot_lba - 1 + index, block) for index, block in enumerate((header, *sectors)))
        cue = write_disc([('MODE1/2352', first_track), ('MODE1/2352', last_track)], separate=True)
        load = MILCDCUE._load
        monkeypatch.setattr(MILCDCUE, '_load', classmethod(lambda _cls, file: replace(load(file), lbas=(0, boot_lba - 1))))
    else:
        first_track = b''.join(raw_sector(index, block) for index, block in enumerate((*first, *sectors)))
        cue = write_disc([('MODE1/2352', first_track)])

    assert MILCDCUE(cue).hashes['retroachievements_hash'] == _ra_hash()


def test_gdi_sheet_published_last(write_gd_cue: GDWriter, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The GDI sheet MUST only appear after its track files, and a failed track write MUST leave no files.'''
    from frit.core.rom.optical import convert as convert_module

    rom = DreamcastCUE(write_gd_cue(dreamcast_tracks()))
    out = tmp_path / 'out'
    out.mkdir()
    sheet = out / 'export.gdi'
    real = convert_module.copy_file_data
    seen: list[bool] = []

    def copy(*args: Any, **kwargs: Any) -> Any:
        seen.append(sheet.exists())
        if fail and len(seen) == 2:
            raise OSError('write failed')
        return real(*args, **kwargs)

    monkeypatch.setattr(convert_module, 'copy_file_data', copy)
    fail = True
    with pytest.raises(OSError, match='write failed'):
        DreamcastGDI.convert(rom, sheet)
    assert not list(out.iterdir())

    fail = False
    seen.clear()
    DreamcastGDI.convert(rom, sheet)
    assert seen and not any(seen)
    assert sheet.exists()


@pytest.mark.parametrize('raw', (True, False))
def test_stored_pregap_crc(write_gd_cue: GDWriter, raw: bool) -> None:
    '''RetroArch includes a pregap stored in the file of the data track in the CRC32.'''
    tracks = list(dreamcast_tracks(DreamcastSystemID(product_number=b''), raw=raw, pregap=3))
    # Make the last track, which has a pregap, the largest.
    tracks[4] = replace(tracks[4], data=tracks[4].data * 40)
    cue = write_gd_cue(tracks)
    expected = libretro_crc(bytes(3 * (RAW_SECTOR if raw else 2048)) + tracks[4].data)

    assert retroarch_cue_crc(cue) == expected
    check_libretro_id(DreamcastCUE(cue), expected)


def test_chd_stored_pregap_crc(write_gd_cue: GDWriter, tmp_path: Path) -> None:
    '''RetroArch includes a pregap stored for the data track in the CRC32.'''
    # RetroArch always selects a first track with raw sectors, so use cooked ones.
    tracks = list(dreamcast_tracks(DreamcastSystemID(product_number=b''), raw=False, pregap=3))
    tracks[4] = replace(tracks[4], data=tracks[4].data * 40)
    path = tmp_path / 'disc.chd'
    DreamcastCHD.convert(DreamcastCUE(write_gd_cue(tracks)), path)
    rom = DreamcastCHD(path)
    track = rom['track05']

    assert isinstance(track, CUETrack)
    assert track.stored_pregap == 3
    check_libretro_id(rom, libretro_crc(bytes(3 * 2048) + tracks[4].data))


def test_pregap_serial(write_gd_cue: GDWriter, write_gdi: GDWriter, tmp_path: Path) -> None:
    '''RetroArch detects no serial number behind a pregap, so discs that have one are identified by CRC32.'''
    tracks = dreamcast_tracks()
    pregap = b'\xa5' * RAW_SECTOR * 3
    # Track 3 is the largest data track unless the pregap makes track 1 larger.
    expected = libretro_crc(max((pregap + tracks[0].data, tracks[2].data, tracks[4].data), key=len))
    cue = write_gd_cue(tracks)
    check_libretro_id(DreamcastCUE(cue), 'T-12345N|serial')
    file = tmp_path / 'disc (Track 1).bin'
    file.write_bytes(pregap + file.read_bytes())
    cue.write_text(cue.read_text().replace('    INDEX 01 00:00:00\n', '    INDEX 00 00:00:00\n    INDEX 01 00:00:03\n', 1))
    assert retroarch_cue_crc(cue) == expected
    check_libretro_id(DreamcastCUE(cue), expected)

    chd = tmp_path / 'disc.chd'
    DreamcastCHD.convert(DreamcastCUE(cue), chd)
    rom = DreamcastCHD(chd)
    assert rom._disc_source is not None
    assert rom._disc_source.tracks[0].stored_pregap == 3
    check_libretro_id(rom, expected)

    # RetroArch ignores the offset of the track in the file, the last field of its line in the GDI sheet.
    gdi = write_gdi(tracks)
    check_libretro_id(DreamcastGDI(gdi), 'T-12345N|serial')
    file = tmp_path / 'disc01.bin'
    file.write_bytes(pregap + file.read_bytes())
    gdi.write_text(gdi.read_text().replace('"disc01.bin" 0', f'"disc01.bin" {len(pregap)}'))
    check_libretro_id(DreamcastGDI(gdi), expected)
