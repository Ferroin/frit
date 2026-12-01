# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.sega.saturn

   Disc structure expectations follow the Sega Saturn `DISC format standard specifications` of the Sega Saturn
   programmer's guide: the `DISC physical format` chapter for the Mode 1 track 1, and table 4.2 of the `Boot system`
   chapter for the system ID. RetroAchievements hash expectations follow rc_hash_sega_cd() in rcheevos
   (src/hash/rc_hash_disc.c), which rc_hash_generate() in src/hash/rc_hash.c uses for Saturn discs. libretro ID
   expectations follow detect_system() and detect_sat_game() in RetroArch (tasks/task_database_cue.c), the
   whitespace handling of libretro-common (string/stdstring.c), and the ID formats written by
   tasks/task_database.c.

   No legally redistributable homebrew Saturn disc image smaller than 8 MiB is available, so all disc images are
   synthetic (see tests/core/formats/sega/conftest.py and tests/data/saturn.md). Expected hash values are computed
   in the tests from the synthetic system ID, following the algorithms above.
'''

from typing import TYPE_CHECKING, cast
lazy import hashlib
lazy import shutil
lazy import zlib

lazy from zipfile import ZipFile

import pytest

from frit.core.formats.sega.saturn import (
    LibRetroSaturnSerial,
    RASaturnHash,
    libretro_serial,
    parse_device_information,
    parse_system_id,
    retroachievements_hash,
)
from tests.core.formats.sega.conftest import AUDIO_SECTORS, BLOCK, FILE_DATA, RAW_SECTOR, SaturnSystemID, build_track, raw_sector, saturn_boot_sector
lazy from frit.core.file import open_file
lazy from frit.core.formats.sega import MEGA_CD, SATURN, MegaCDISO, SaturnCHD, SaturnCUE, SaturnDisc, SaturnISO
lazy from frit.core.formats.sega.saturn import SaturnCCD, SaturnMDS, SaturnNRG, SaturnTOC
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROM, ROMFSFile, ROMPart
lazy from frit.core.rom.fs.iso9660 import ISO9660Image
lazy from frit.core.rom.optical.cue import CUETrack
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.disc_descriptors import check_descriptor_formats, tracks_from_cue, write_toc

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    from tests.core.formats.sega.conftest import DiscWriter

AUDIO: Final = b'\x5a' * RAW_SECTOR * AUDIO_SECTORS

SYSTEM_ID: Final = {
    'hardware_identifier': 'SEGA SEGASATURN',
    'maker_id': 'SEGA TP T-999',
    'product_number': 'T-99901G',
    'version': 'V1.000',
    'release_date': '19940912',
    'device_information': 'CD-1/1',
    'area_symbols': 'JTUE',
    'peripherals': 'JM',
    'game_name': 'TITLE1/TITLE2',
    'ip_size': 0x1000,
    'master_stack': 0,
    'slave_stack': 0,
    'first_read_address': 0x0601_0000,
    'first_read_size': 0x8000,
}


def _track(fields: SaturnSystemID = SaturnSystemID(), *, filesystem: bool = True, raw: bool = True) -> bytes:
    return build_track(sector0=saturn_boot_sector(fields), filesystem=filesystem, raw=raw)


def _ra_hash(fields: SaturnSystemID = SaturnSystemID()) -> str:
    '''rc_hash_sega_cd(): the MD5 of the first 512 bytes of sector 0 of track 1.'''
    return hashlib.md5(saturn_boot_sector(fields)[:0x200]).hexdigest()


def _scan(fields: SaturnSystemID) -> bytes:
    '''The start of a raw track 1 with the given system ID, as RetroArch reads it.'''
    return raw_sector(0, saturn_boot_sector(fields))


def _read(part: ROMPart) -> bytes:
    part.seek(0)
    return part.read()


def _check_disc(rom: SaturnDisc) -> None:
    '''Check the values all images of the default synthetic disc share.'''
    assert rom.serial == 'T-99901G'
    assert rom.version == 'V1.000'
    assert rom.area_symbols == 'JTUE'
    assert rom.disc_number == (1, 1)
    assert rom.system_id == SYSTEM_ID
    assert rom.hashes['retroachievements_hash'] == _ra_hash()
    assert rom.hashes['libretro_crc'] == 'T-99901G|serial'
    assert isinstance(rom['track01'], ISO9660Image)
    assert rom['fs0'] is rom.filesystem is rom['track01']
    assert rom.disc_regions == {'whole_disc': (rom['track01'], rom['track02'])}

    file = rom.filesystem.children['FILE.TXT']
    assert isinstance(file, ROMFSFile)
    file.seek(0)
    assert file.read() == FILE_DATA

    info = rom.info
    assert info['serial'] == 'T-99901G'
    assert info['version'] == 'V1.000'
    assert info['area_symbols'] == 'JTUE'
    assert info['disc_number'] == 1
    assert info['disc_count'] == 1
    assert info['system_id'] == SYSTEM_ID
    assert info['tracks'] == 2


@pytest.mark.romtest
def test_chd(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    path = tmp_path / 'saturn-synthetic.chd'
    shutil.copyfile(get_test_data('saturn-synthetic.chd'), path)

    assert SaturnCHD.file_match(path) is FormatMatch.FULL_MATCH
    assert SATURN.file_match(path) is FormatMatch.FULL_MATCH

    rom = SATURN(path)
    assert type(rom) is SaturnCHD
    _check_disc(rom)
    assert sorted(rom) == ['data', 'fs0', 'raw', 'track01', 'track02']
    assert _read(rom['raw']) == path.read_bytes()
    assert _read(rom['data']) == _track() + AUDIO
    assert rom.hashes['sha1'] == hashlib.sha1(_track() + AUDIO).hexdigest()


def test_cue(write_disc: DiscWriter) -> None:
    cue = write_disc((('MODE1/2352', _track()), ('AUDIO', AUDIO)))

    assert SaturnCUE.file_match(cue) is FormatMatch.FULL_MATCH
    assert SATURN.file_match(cue) is FormatMatch.FULL_MATCH

    rom = SATURN(cue)
    assert type(rom) is SaturnCUE
    _check_disc(rom)
    assert sorted(rom) == ['data', 'file01', 'fs0', 'raw', 'track01', 'track02']
    assert _read(rom['raw']) == cue.read_bytes()
    assert rom['file01'].name == 'disc.bin'
    assert _read(rom['data']) == _track() + AUDIO
    assert _read(rom['track02']) == AUDIO


def test_iso(tmp_path: Path) -> None:
    '''ISO images hold track 1 with 2048-byte sectors, which RetroArch only identifies by serial number.'''
    track = _track(raw=False)
    path = tmp_path / 'disc.iso'
    path.write_bytes(track)

    assert SaturnISO.file_match(path) is FormatMatch.FULL_MATCH
    assert SATURN.file_match(path) is FormatMatch.FULL_MATCH

    rom = SATURN(path)
    assert type(rom) is SaturnISO
    assert rom.serial == 'T-99901G'
    assert rom.system_id == SYSTEM_ID
    assert rom.hashes['retroachievements_hash'] == _ra_hash()
    assert rom.hashes['libretro_crc'] == 'Not Supported'
    assert rom.hashes['sha1'] == hashlib.sha1(track).hexdigest()
    assert isinstance(rom['track01'], ISO9660Image)
    assert rom.disc_regions == {'whole_disc': (rom['track01'],)}
    assert sorted(rom) == ['data', 'fs0', 'raw', 'track01']
    assert _read(rom['raw']) == track
    assert _read(rom['data']) == track
    assert rom.info['tracks'] == 1


def test_iso_not_bootable(tmp_path: Path) -> None:
    '''ISO images of Mega CD discs, and raw track data stored as an ISO image, are rejected, and Saturn ISO images
       are not mistaken for Mega CD discs.'''
    mega_cd = tmp_path / 'mega-cd.iso'
    mega_cd.write_bytes(build_track(raw=False))
    raw = tmp_path / 'raw.iso'
    raw.write_bytes(_track() * 0x80)
    saturn = tmp_path / 'saturn.iso'
    saturn.write_bytes(_track(raw=False))

    for path in (mega_cd, raw):
        assert SaturnISO.file_match(path) is FormatMatch.BAD_STRUCTURE

    assert MegaCDISO.file_match(saturn) is FormatMatch.BAD_STRUCTURE


def test_registry_ids() -> None:
    for alias in ('sega-saturn-cue', 'saturn-cue', 'ss-cue'):
        assert FORMAT_REGISTRY[alias] is SaturnCUE

    for alias in ('sega-saturn-chd', 'saturn-chd', 'ss-chd'):
        assert FORMAT_REGISTRY[alias] is SaturnCHD

    for alias in ('sega-saturn', 'saturn', 'ss'):
        assert FORMAT_REGISTRY[alias] is SATURN

    for alias in ('sega-saturn-iso', 'saturn-iso', 'ss-iso'):
        assert FORMAT_REGISTRY[alias] is SaturnISO

    assert SATURN.META.file_extensions == frozenset({'.cue', '.ccd', '.mds', '.nrg', '.chd', '.iso', '.toc'})


def test_separate_files(write_disc: DiscWriter) -> None:
    '''Each track may be stored in its own file, and RetroArch derives the disc suffix from the file of track 1.'''
    fields = SaturnSystemID(device_information=b'CD-2/3', area_symbols=b'J')
    tracks = (('MODE1/2352', _track(fields)), ('AUDIO', AUDIO), ('AUDIO', b'\x01' * RAW_SECTOR))
    rom = SaturnCUE(write_disc(tracks, name='Game (Disc 2)', separate=True))

    assert sorted(rom) == ['data', 'file01', 'file02', 'file03', 'fs0', 'raw', 'track01', 'track02', 'track03']
    assert rom['file03'].name == 'Game (Disc 2) (Track 3).bin'
    assert _read(rom['track03']) == b'\x01' * RAW_SECTOR
    assert rom.disc_number == (2, 3)
    assert rom.info['tracks'] == 3
    assert rom.hashes['libretro_crc'] == 'T-99901G-1|serial'


def test_cooked_track(write_disc: DiscWriter) -> None:
    '''Mode 1 tracks with 2048-byte sectors boot, but RetroArch only finds the hardware identifier in raw sectors.'''
    track = _track(raw=False)
    rom = SaturnCUE(write_disc((('MODE1/2048', track),)))

    assert rom.serial == 'T-99901G'
    assert rom.hashes['retroachievements_hash'] == _ra_hash()
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(track):08X}|crc'
    assert rom.disc_regions == {'whole_disc': (rom['track01'],)}


def test_largest_data_track_crc(write_disc: DiscWriter) -> None:
    '''Without a serial number, RetroArch computes the CRC32 of the largest data track.'''
    larger = bytes(BLOCK) * 32
    rom = SaturnCUE(write_disc((('MODE1/2048', _track(raw=False)), ('MODE1/2048', larger), ('AUDIO', AUDIO)), separate=True))

    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(larger):08X}|crc'


def test_without_filesystem(write_disc: DiscWriter) -> None:
    '''The filesystem is not needed to boot, so track 1 is exposed as raw track data when it has none.'''
    track = _track(filesystem=False)
    rom = SaturnCUE(write_disc((('MODE1/2352', track),)))

    assert rom.filesystem is None
    assert 'fs0' not in rom
    assert isinstance(rom['track01'], CUETrack)
    assert _read(rom['track01']) == track


def test_empty_fields(write_disc: DiscWriter) -> None:
    '''Discs with empty or nonstandard identification fields still boot.'''
    fields = SaturnSystemID(product_number=b'', version=b'', device_information=b'CD')
    rom = SaturnCUE(write_disc((('MODE1/2352', _track(fields)),)))

    assert rom.serial is None
    assert rom.version is None
    assert rom.disc_number is None
    assert rom.info['disc_number'] is None
    assert rom.info['disc_count'] is None
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(_track(fields)):08X}|crc'


@pytest.mark.parametrize('tracks', (
    pytest.param((('MODE2/2352', _track()),), id='mode2'),
    pytest.param((('AUDIO', AUDIO), ('MODE1/2352', _track())), id='audio-first'),
    pytest.param((('MODE1/2352', _track(SaturnSystemID(hardware_identifier=b'SEGA SEGAKATANA'))),), id='other-hardware'),
    pytest.param((('MODE1/2352', build_track()),), id='mega-cd'),
    pytest.param((('MODE1/2048', bytes(0x100)),), id='short-track'),
))
def test_not_bootable(tracks: tuple[tuple[str, bytes], ...], write_disc: DiscWriter) -> None:
    cue = write_disc(tracks)

    assert SaturnCUE.file_match(cue) is FormatMatch.BAD_STRUCTURE

    with pytest.raises(InvalidFormat, match='not a Saturn disc image'):
        SaturnCUE(cue)


def test_not_mega_cd(write_disc: DiscWriter) -> None:
    assert MEGA_CD.file_match(write_disc((('MODE1/2352', _track()),))) is FormatMatch.BAD_STRUCTURE


def test_not_cue_sheets(write_disc: DiscWriter, tmp_path: Path) -> None:
    cue = write_disc((('MODE1/2352', _track()),))
    missing = tmp_path / 'missing.cue'
    missing.write_text(cue.read_text().replace('disc.bin', 'missing.bin'))
    garbage = tmp_path / 'garbage.cue'
    garbage.write_bytes(b'\xff\xfe not a cue sheet')

    for path in (missing, garbage, tmp_path / 'disc.bin'):
        assert SaturnCUE.file_match(path) is FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('name', ('cd', 'dvd-zlib'))
def test_not_saturn_chd(name: str, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''CHD files holding a CD without a Saturn system ID or a DVD are rejected.'''
    path = tmp_path / f'{name}.chd'
    shutil.copyfile(get_test_data(f'chd-{name}.chd'), path)

    assert SaturnCHD.file_match(path) is FormatMatch.BAD_STRUCTURE


def test_cue_in_archive(write_disc: DiscWriter, tmp_path: Path) -> None:
    '''BIN files are found next to the CUE sheet within an archive, and archives with several CUE sheets are ambiguous.'''
    cue = write_disc((('MODE1/2352', _track()),))
    archive = tmp_path / 'disc.zip'

    with ZipFile(archive, 'w') as zf:
        zf.write(cue, 'disc.cue')
        zf.write(tmp_path / 'disc.bin', 'disc.bin')

    assert SaturnCUE.file_match(archive) is FormatMatch.FULL_MATCH
    assert SaturnCUE(archive).serial == 'T-99901G'

    ambiguous = tmp_path / 'ambiguous.zip'

    with ZipFile(ambiguous, 'w') as zf:
        zf.write(cue, 'a.cue')
        zf.write(cue, 'b.cue')

    assert SaturnCUE.file_match(ambiguous) is FormatMatch.UNDETECTABLE


def test_structure_match_without_extension(write_disc: DiscWriter, tmp_path: Path) -> None:
    cue = write_disc((('MODE1/2352', _track()),)).rename(tmp_path / 'disc.txt')

    assert SaturnCUE.file_match(cue) is FormatMatch.STRUCTURE_MATCH


def test_match_opened_file(write_disc: DiscWriter) -> None:
    with open_file(write_disc((('MODE1/2352', _track()),))) as opened:
        assert SaturnCUE.file_match(opened) is FormatMatch.FULL_MATCH


def test_base_load_not_implemented(write_disc: DiscWriter) -> None:
    with open_file(write_disc((('MODE1/2352', _track()),))) as opened, pytest.raises(NotImplementedError):
        SaturnDisc._load(opened)


def test_retroachievements_hash() -> None:
    sector = saturn_boot_sector()

    assert retroachievements_hash(sector) == hashlib.md5(sector[:0x200]).hexdigest()


@pytest.mark.parametrize('hash_type', (RASaturnHash, LibRetroSaturnSerial))
def test_hashes_require_saturn_disc(hash_type: type[RASaturnHash | LibRetroSaturnSerial]) -> None:
    with pytest.raises(TypeError, match='Saturn'):
        hash_type().update(cast(ROM, object()))


@pytest.mark.parametrize('product_number, areas, name, expected', (
    (b'T-99901G', b'U', 'Game', 'T-99901G'),
    (b'T-99901G', b'J', 'Game (Disc 2)', 'T-99901G-1'),
    (b'T-99901G', b'X', 'Game (Disc 2)', 'T-99901G'),
    (b'MK-81019', b'UT', 'Game (Disc 2)', '81019-1'),
    (b'MK-081019', b'B', 'Game', '81019'),
    (b'MK-000', b'K', 'Game', '0'),
    (b'MK-', b'A', 'Game', ''),
    (b'MK-81019', b'J', 'Game', 'MK-81019'),
    (b'GS-9099', b'T', 'Game', 'GS-9099'),
    (b'MK-81019', b'E', 'Game (Disc 3)', 'MK-81019-50-2'),
    (b'MK-810150', b'E', 'Game', 'MK-8101-50'),
    (b'T-12345-5', b'EU', 'Game', 'T-12345-50'),
    (b'A50', b'E', 'Game', 'A50-50'),
    (b'50', b'E', 'Game', '50-50'),
    (b'A', b'E', 'Game (Disc 2)', 'A'),
))
def test_libretro_serial(product_number: bytes, areas: bytes, name: str, expected: str) -> None:
    '''detect_sat_game() reads 9 bytes of the product number from offset 0x30 and the first area symbol from 0x50.'''
    data = _scan(SaturnSystemID(product_number=product_number, area_symbols=areas))

    assert libretro_serial(data, name) == expected


def test_libretro_serial_raw_bytes() -> None:
    '''The product number is read as a C string, discs whose product number starts with a space or NUL byte are not
       identified by serial number, and only space, tab, and line breaks count as trailing whitespace.'''
    data = bytearray(_scan(SaturnSystemID()))
    data[0x30:0x39] = b'T-12\0XXXX'
    assert libretro_serial(bytes(data), 'Game') == 'T-12'
    data[0x30:0x39] = b'\fT-12\v\t\r '
    assert libretro_serial(bytes(data), 'Game') == 'T-12\v'

    for start in (b' ', b'\0'):
        data[0x30:0x39] = start + b'T-123456'
        assert libretro_serial(bytes(data), 'Game') is None


def test_libretro_serial_requires_magic() -> None:
    data = _scan(SaturnSystemID())

    assert libretro_serial(saturn_boot_sector(), 'Game') is None
    assert libretro_serial(data[:0x50], 'Game') is None
    assert libretro_serial(b'', 'Game') is None


@pytest.mark.parametrize('value, expected', (
    ('CD-1/1', (1, 1)),
    ('CD-2/3', (2, 3)),
    ('CD-1/', None),
    ('', None),
))
def test_parse_device_information(value: str, expected: tuple[int, int] | None) -> None:
    assert parse_device_information(value) == expected


def test_parse_system_id() -> None:
    assert parse_system_id(saturn_boot_sector()) == SYSTEM_ID

    for data in (saturn_boot_sector()[:0xff], saturn_boot_sector(SaturnSystemID(hardware_identifier=b'SEGA SEGAKATANA'))):
        with pytest.raises(ValueError, match='SEGA SEGASATURN'):
            parse_system_id(data)


def test_ccd_mds_nrg(write_disc: DiscWriter) -> None:
    '''CloneCD, MDS/MDF, and NRG images describe the same disc as the BIN/CUE image, with the same RetroAchievements hash.'''
    cue = write_disc((('MODE1/2352', _track()), ('AUDIO', AUDIO)))
    check_descriptor_formats(cue, SaturnCUE, SaturnCCD, SaturnMDS, ra_hash=True, nrg_format=SaturnNRG)
    # The libretro ID of TOC images is not checked, as frit's differs from the CRC32 of the TOC file that RetroArch
    # identifies them by.
    toc = SaturnTOC(write_toc(cue.parent, tracks_from_cue(cue), name='disc-toc'))
    assert toc.hashes['retroachievements_hash'] == SaturnCUE(cue).hashes['retroachievements_hash']
