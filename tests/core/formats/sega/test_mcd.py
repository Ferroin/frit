# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.sega.mcd

   Disc structure expectations follow the Sega `Mega-CD Disc Format Specifications` (version 2.00, February 1992),
   sections 3-1 to 3-3 and appendices 2 and 3. RetroAchievements hash expectations follow rc_hash_sega_cd() in
   rcheevos (src/hash/rc_hash_disc.c). libretro ID expectations follow detect_system() and detect_scd_game() in
   RetroArch (tasks/task_database_cue.c), the whitespace handling of libretro-common (string/stdstring.c), and the
   ID formats written by tasks/task_database.c.

   No legally redistributable homebrew Mega CD disc image smaller than 8 MiB is available, so all disc images are
   synthetic (see tests/core/formats/sega/conftest.py and tests/data/mcd.md). Expected hash values are computed in
   the tests from the synthetic boot sector, following the algorithms above.
'''

from typing import TYPE_CHECKING, cast
lazy import hashlib
lazy import shutil
lazy import zlib

lazy from zipfile import ZipFile

import pytest

from frit.core.formats.sega.mcd import (
    LibRetroMegaCDSerial,
    RAMegaCDHash,
    parse_disc_id,
    parse_regions,
    parse_system_id,
    retroachievements_hash,
    split_product_code,
)
from frit.core.formats.sega.md import MDRegion
from tests.core.formats.sega.conftest import AUDIO_SECTORS, BLOCK, FILE_DATA, RAW_SECTOR, BootSector, boot_sector, build_track, raw_sector
lazy from frit.core.file import open_file
lazy from frit.core.formats.sega import MEGA_CD, MegaCDCHD, MegaCDCUE, MegaCDDisc, MegaCDISO, MegaCDRaw
lazy from frit.core.formats.sega.mcd import MegaCDCCD, MegaCDISZ, MegaCDMDS, MegaCDNRG, MegaCDTOC
lazy from frit.core.formats.sony import PlayStationCUE, PlayStationISO
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROM, ROMFSFile, ROMPart
lazy from frit.core.rom.fs.iso9660 import ISO9660Image
lazy from frit.core.rom.optical.cue import CUETrack
lazy from frit.core.rom.systems.megacd import libretro_serial
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.disc_descriptors import check_descriptor_formats
lazy from tests.isz_images import check_isz_libretro_id
lazy from tests.pregap_images import check_chd_pregap, check_cue_pregap
lazy from tests.upstream_ids import check_bare_image_ids, check_libretro_id, libretro_crc

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    from tests.core.formats.sega.conftest import DiscWriter

ALL_REGIONS: Final = MDRegion.JAPAN | MDRegion.AMERICAS | MDRegion.EUROPE
AUDIO: Final = b'\x5a' * RAW_SECTOR * AUDIO_SECTORS
RA_NOT_SEGA_CD: Final = 'Hashing failed: Not a Sega CD'

SYSTEM_ID: Final = {
    'disc_identifier': 'SEGADISCSYSTEM',
    'volume_name': 'SYNTHETIC',
    'volume_version': 0x0100,
    'volume_type': 1,
    'system_name': 'SYNTHSYS',
    'system_version': 0x0100,
    'ip_address': 0x200,
    'ip_size': 0x600,
    'ip_entry': 0,
    'ip_work_ram_size': 0,
    'sp_address': 0x1000,
    'sp_size': 0x7800,
    'sp_entry': 0,
    'sp_work_ram_size': 0,
}

DISC_ID: Final = {
    'hardware': 'SEGA MEGA DRIVE',
    'copyright': '(C)SEGA 1992.FEB',
    'domestic_title': 'SYNTHETIC DISC',
    'overseas_title': 'SYNTHETIC DISC',
    'product_code': 'GM T-12345 -00',
    'io_support': 'J',
    'modem_support': '',
    'regions': 'JUE',
}


def _ra_hash(fields: BootSector = BootSector()) -> str:
    '''rc_hash_sega_cd(): the MD5 of the first 512 bytes of sector 0 of track 1.'''
    return hashlib.md5(boot_sector(fields)[:0x200]).hexdigest()


def _scan(fields: BootSector) -> bytes:
    '''The start of a raw track 1 with the given boot sector, as RetroArch reads it.'''
    return raw_sector(0, boot_sector(fields))


def _read(part: ROMPart) -> bytes:
    part.seek(0)
    return part.read()


def _check_disc(rom: MegaCDDisc) -> None:
    '''Check the values all images of the default synthetic disc share.'''
    assert rom.serial == 'T-12345'
    assert rom.version == 0
    assert rom.regions == ALL_REGIONS
    assert rom.system_id == SYSTEM_ID
    assert rom.disc_id == DISC_ID
    assert rom.hashes['retroachievements_hash'] == _ra_hash()
    assert rom.hashes['libretro_crc'] == 'T-12345|serial'
    assert isinstance(rom['track01'], ISO9660Image)
    assert rom['fs0'] is rom.filesystem is rom['track01']
    assert rom.disc_regions == {'whole_disc': (rom['track01'], rom['track02'])}

    file = rom.filesystem.children['FILE.TXT']
    assert isinstance(file, ROMFSFile)
    file.seek(0)
    assert file.read() == FILE_DATA

    info = rom.info
    assert info['serial'] == 'T-12345'
    assert info['version'] == 0
    assert info['regions'] == 'Japan, Americas, Europe'
    assert info['system_id'] == SYSTEM_ID
    assert info['disc_id'] == DISC_ID
    assert info['tracks'] == 2


@pytest.mark.romtest
def test_chd(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    path = tmp_path / 'mcd-synthetic.chd'
    shutil.copyfile(get_test_data('mcd-synthetic.chd'), path)

    assert MegaCDCHD.file_match(path) is FormatMatch.FULL_MATCH
    assert MEGA_CD.file_match(path) is FormatMatch.FULL_MATCH

    rom = MEGA_CD(path)
    assert type(rom) is MegaCDCHD
    _check_disc(rom)
    assert sorted(rom) == ['data', 'fs0', 'raw', 'track01', 'track02']
    assert _read(rom['raw']) == path.read_bytes()
    assert _read(rom['data']) == build_track() + AUDIO
    assert rom.hashes['sha1'] == hashlib.sha1(build_track() + AUDIO).hexdigest()


def test_cue(write_disc: DiscWriter) -> None:
    cue = write_disc((('MODE1/2352', build_track()), ('AUDIO', AUDIO)))

    assert MegaCDCUE.file_match(cue) is FormatMatch.FULL_MATCH
    assert MEGA_CD.file_match(cue) is FormatMatch.FULL_MATCH

    rom = MEGA_CD(cue)
    assert type(rom) is MegaCDCUE
    _check_disc(rom)
    assert sorted(rom) == ['data', 'file01', 'fs0', 'raw', 'track01', 'track02']
    assert _read(rom['raw']) == cue.read_bytes()
    assert rom['file01'].name == 'disc.bin'
    assert _read(rom['data']) == build_track() + AUDIO
    assert _read(rom['track02']) == AUDIO


@pytest.mark.parametrize('ext', ('.bin', '.iso'))
@pytest.mark.parametrize('raw', (False, True))
def test_single_track(tmp_path: Path, ext: str, raw: bool) -> None:
    '''Both stored sector layouts are recognized and produce the same RetroAchievements hash.'''
    track = build_track(raw=raw)
    path = tmp_path / f'disc{ext}'
    reader = MegaCDRaw if raw else MegaCDISO
    match = FormatMatch.STRUCTURE_MATCH if ext == '.bin' else FormatMatch.FULL_MATCH
    path.write_bytes(track)

    assert reader.file_match(path) is match
    assert FORMAT_REGISTRY.detect_format(path) == [(reader, match)]
    assert MEGA_CD.file_match(path) is match

    rom = MEGA_CD(path)
    assert type(rom) is reader
    assert rom.serial == 'T-12345'
    assert rom.system_id == SYSTEM_ID
    assert rom.disc_id == DISC_ID
    assert rom.hashes['retroachievements_hash'] == _ra_hash()
    if path.suffix == '.bin':
        check_libretro_id(rom, libretro_crc(track))
    elif not raw:
        check_libretro_id(rom, None)
    assert rom.hashes['sha1'] == hashlib.sha1(track).hexdigest()
    assert isinstance(rom['track01'], ISO9660Image)
    assert rom.disc_regions == {'whole_disc': (rom['track01'],)}
    assert sorted(rom) == ['data', 'fs0', 'raw', 'track01']
    assert _read(rom['raw']) == track
    assert _read(rom['data']) == track
    assert rom.info['tracks'] == 1


def test_iso_not_bootable(tmp_path: Path) -> None:
    '''ISO images of other discs, and raw track data stored as an ISO image, are rejected.'''
    data_disc = tmp_path / 'data.iso'
    data_disc.write_bytes(build_track(BootSector(identifier=b'SEGADATADISC'), raw=False))
    raw = tmp_path / 'raw.iso'
    raw.write_bytes(build_track() * 0x80)

    for path in (data_disc, raw):
        assert MegaCDISO.file_match(path) is FormatMatch.BAD_STRUCTURE


def test_iso_not_playstation_disc(tmp_path: Path) -> None:
    '''Mega CD ISO images have an ISO 9660 filesystem, but no PlayStation boot executable.'''
    path = tmp_path / 'disc.iso'
    path.write_bytes(build_track(raw=False))

    assert PlayStationISO.file_match(path) is FormatMatch.BAD_STRUCTURE


def test_registry_ids() -> None:
    for alias in ('sega-mega-cd-cue', 'sega-cd-cue', 'mcd-cue', 'scd-cue'):
        assert FORMAT_REGISTRY[alias] is MegaCDCUE

    for alias in ('sega-mega-cd-chd', 'sega-cd-chd', 'mcd-chd', 'scd-chd'):
        assert FORMAT_REGISTRY[alias] is MegaCDCHD

    for alias in ('sega-mega-cd', 'sega-cd', 'mcd', 'scd'):
        assert FORMAT_REGISTRY[alias] is MEGA_CD

    for alias in ('sega-mega-cd-iso', 'sega-cd-iso', 'mcd-iso', 'scd-iso'):
        assert FORMAT_REGISTRY[alias] is MegaCDISO

    assert MEGA_CD.META.file_extensions == frozenset({'.bin', '.cue', '.ccd', '.mds', '.nrg', '.chd', '.iso', '.isz', '.toc'})


def test_separate_files(write_disc: DiscWriter) -> None:
    '''Each track may be stored in its own file, and RetroArch derives the disc suffix from the file of track 1.'''
    tracks = (('MODE1/2352', build_track()), ('AUDIO', AUDIO), ('AUDIO', b'\x01' * RAW_SECTOR))
    rom = MegaCDCUE(write_disc(tracks, name='Game (Disc 2)', separate=True))

    assert sorted(rom) == ['data', 'file01', 'file02', 'file03', 'fs0', 'raw', 'track01', 'track02', 'track03']
    assert rom['file03'].name == 'Game (Disc 2) (Track 3).bin'
    assert _read(rom['track03']) == b'\x01' * RAW_SECTOR
    assert rom.info['tracks'] == 3
    assert rom.hashes['libretro_crc'] == 'T-12345-1|serial'


def test_cooked_track(write_disc: DiscWriter) -> None:
    '''Mode 1 tracks with 2048-byte sectors boot, but RetroArch only finds the disc identifier in raw sectors.'''
    track = build_track(raw=False)
    rom = MegaCDCUE(write_disc((('MODE1/2048', track),)))

    assert rom.serial == 'T-12345'
    assert rom.hashes['retroachievements_hash'] == _ra_hash()
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(track):08X}|crc'
    assert rom.disc_regions == {'whole_disc': (rom['track01'],)}


def test_largest_data_track_crc(write_disc: DiscWriter) -> None:
    '''Without a serial number, RetroArch computes the CRC32 of the largest data track.'''
    track = build_track(raw=False)
    larger = bytes(BLOCK) * 32
    rom = MegaCDCUE(write_disc((('MODE1/2048', track), ('MODE1/2048', larger), ('AUDIO', AUDIO)), separate=True))

    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(larger):08X}|crc'


def test_without_filesystem(write_disc: DiscWriter) -> None:
    '''The filesystem is not needed to boot, so track 1 is exposed as raw track data when it has none.'''
    track = build_track(filesystem=False)
    rom = MegaCDCUE(write_disc((('MODE1/2352', track),)))

    assert rom.filesystem is None
    assert 'fs0' not in rom
    assert isinstance(rom['track01'], CUETrack)
    assert _read(rom['track01']) == track
    assert rom.serial == 'T-12345'


@pytest.mark.parametrize('tracks', (
    pytest.param((('MODE2/2352', build_track()),), id='mode2'),
    pytest.param((('AUDIO', AUDIO), ('MODE1/2352', build_track())), id='audio-first'),
    pytest.param((('MODE1/2352', build_track(BootSector(identifier=b'SEGADATADISC'))),), id='data-disc'),
    pytest.param((('MODE1/2352', build_track(BootSector(identifier=b'SEGABOOTDISC'))),), id='other-identifier'),
    pytest.param((('MODE1/2048', bytes(0x100)),), id='short-track'),
))
def test_not_bootable(tracks: tuple[tuple[str, bytes], ...], write_disc: DiscWriter) -> None:
    cue = write_disc(tracks)

    assert MegaCDCUE.file_match(cue) is FormatMatch.BAD_STRUCTURE

    with pytest.raises(InvalidFormat, match='not a Mega CD disc image'):
        MegaCDCUE(cue)


def test_not_cue_sheets(write_disc: DiscWriter, tmp_path: Path) -> None:
    cue = write_disc((('MODE1/2352', build_track()),))
    missing = tmp_path / 'missing.cue'
    missing.write_text(cue.read_text().replace('disc.bin', 'missing.bin'))
    garbage = tmp_path / 'garbage.cue'
    garbage.write_bytes(b'\xff\xfe not a cue sheet')

    for path in (missing, garbage, tmp_path / 'disc.bin'):
        assert MegaCDCUE.file_match(path) is FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('name', ('cd', 'dvd-zlib'))
def test_not_mega_cd_chd(name: str, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''CHD files holding a CD without a Mega CD boot sector or a DVD are rejected.'''
    path = tmp_path / f'{name}.chd'
    shutil.copyfile(get_test_data(f'chd-{name}.chd'), path)

    assert MegaCDCHD.file_match(path) is FormatMatch.BAD_STRUCTURE


def test_not_playstation_disc(write_disc: DiscWriter) -> None:
    '''Mega CD discs use Mode 1 for track 1, so they are not mistaken for PlayStation discs.'''
    assert PlayStationCUE.file_match(write_disc((('MODE1/2352', build_track()),))) is FormatMatch.BAD_STRUCTURE


def test_cue_in_archive(write_disc: DiscWriter, tmp_path: Path) -> None:
    '''BIN files are found next to the CUE sheet within an archive, and archives with several CUE sheets are ambiguous.'''
    cue = write_disc((('MODE1/2352', build_track()),))
    archive = tmp_path / 'disc.zip'

    with ZipFile(archive, 'w') as zf:
        zf.write(cue, 'disc.cue')
        zf.write(tmp_path / 'disc.bin', 'disc.bin')

    assert MegaCDCUE.file_match(archive) is FormatMatch.FULL_MATCH
    assert MegaCDCUE(archive).serial == 'T-12345'

    ambiguous = tmp_path / 'ambiguous.zip'

    with ZipFile(ambiguous, 'w') as zf:
        zf.write(cue, 'a.cue')
        zf.write(cue, 'b.cue')

    assert MegaCDCUE.file_match(ambiguous) is FormatMatch.UNDETECTABLE


def test_structure_match_without_extension(write_disc: DiscWriter, tmp_path: Path) -> None:
    cue = write_disc((('MODE1/2352', build_track()),)).rename(tmp_path / 'disc.txt')

    assert MegaCDCUE.file_match(cue) is FormatMatch.STRUCTURE_MATCH


def test_match_opened_file(write_disc: DiscWriter) -> None:
    with open_file(write_disc((('MODE1/2352', build_track()),))) as opened:
        assert MegaCDCUE.file_match(opened) is FormatMatch.FULL_MATCH


def test_base_load_not_implemented(write_disc: DiscWriter) -> None:
    with open_file(write_disc((('MODE1/2352', build_track()),))) as opened, pytest.raises(NotImplementedError):
        MegaCDDisc._load(opened)


def test_ra_hash_requires_padded_identifier(write_disc: DiscWriter) -> None:
    '''The boot ROM only needs `SEGADISCSYSTEM`, but rcheevos also requires the two spaces padding it.'''
    fields = BootSector(identifier=b'SEGADISCSYSTEM\0\0')
    rom = MegaCDCUE(write_disc((('MODE1/2352', build_track(fields)),)))

    assert rom.system_id['disc_identifier'] == 'SEGADISCSYSTEM'
    assert rom.hashes['retroachievements_hash'] == RA_NOT_SEGA_CD


def test_retroachievements_hash() -> None:
    sector = boot_sector()

    assert retroachievements_hash(sector) == hashlib.md5(sector[:0x200]).hexdigest()
    assert retroachievements_hash(b'SEGA SEGASATURN ' + sector[0x10:]) == hashlib.md5(b'SEGA SEGASATURN ' + sector[0x10:0x200]).hexdigest()
    assert retroachievements_hash(b'SEGADATADISC    ' + sector[0x10:]) == RA_NOT_SEGA_CD


@pytest.mark.parametrize('hash_type', (RAMegaCDHash, LibRetroMegaCDSerial))
def test_hashes_require_mega_cd_disc(hash_type: type[RAMegaCDHash | LibRetroMegaCDSerial]) -> None:
    with pytest.raises(TypeError, match='Mega CD'):
        hash_type().update(cast(ROM, object()))


@pytest.mark.parametrize('product_code, regions, name, expected', (
    (b'GM T-12345 -00', b'U', 'Game', 'T-12345'),
    (b'GM T-12345 -00', b'J', 'Game (Disc 1)', 'T-12345-0'),
    (b'GM T-12345 -00', b'E', 'Game', 'T-12345-50'),
    (b'GM T-12345-50', b'EUJ', 'Game (Disc B)', 'T-12345-50-1'),
    (b'GM  T-6201-01', b'U', 'Game', 'T-6201'),
    (b'GM T-50085', b'U', 'Game', 'T'),
    (b'GM G-6001 -00', b'J', 'Game (Disc 2)', 'G-6001-1'),
    (b'GM MK-4407 -00', b'U', 'Game (Disc 2)', '4407-1'),
    (b'GM MK-4407 -50', b'E', 'Game', '4407-50'),
    (b'GM  MK-4449', b'U', 'Game', '4449'),
    (b'GM 4407-00', b'U', 'Game (Disc 2)', '4407-00'),
    (b'GM  XX 12 34', b'U', 'Game', 'XX 12 34'),
    (b'GM ', b'U', 'Game', ''),
))
def test_libretro_serial(product_code: bytes, regions: bytes, name: str, expected: str) -> None:
    '''detect_scd_game() reads the product code from offset 0x193 and the first region code from offset 0x200.'''
    data = _scan(BootSector(product_code=product_code, regions=regions))

    assert libretro_serial(data, name) == expected


def test_libretro_serial_raw_bytes() -> None:
    '''The product code is read as a C string, and only space, tab, and line breaks count as whitespace.'''
    data = bytearray(_scan(BootSector()))
    data[0x193:0x19e] = b'\vT-12\x0045-00'
    assert libretro_serial(bytes(data), 'Game') == 'T-12'
    data[0x193:0x19e] = b' \f1234\v \t\r '
    assert libretro_serial(bytes(data), 'Game') == '1234\v'


def test_libretro_serial_requires_magic() -> None:
    data = _scan(BootSector())

    assert libretro_serial(boot_sector(), 'Game') is None
    assert libretro_serial(data[:0x200], 'Game') is None
    assert libretro_serial(b'', 'Game') is None


@pytest.mark.parametrize('value, expected', (
    ('GM T-12345 -00', ('T-12345', 0)),
    ('GM MK-4427 -01', ('MK-4427', 1)),
    ('GM  MK-4449', ('MK-4449', None)),
    ('GM T-127015-00', ('T-127015', 0)),
    ('AI 12345-02', ('12345', 2)),
    ('T-12345-00', ('T-12345', 0)),
    ('GM', ('GM', None)),
    ('', (None, None)),
))
def test_split_product_code(value: str, expected: tuple[str | None, int | None]) -> None:
    assert split_product_code(value) == expected


@pytest.mark.parametrize('value, expected', (
    ('JUE', ALL_REGIONS),
    ('U', MDRegion.AMERICAS),
    (' E ', MDRegion.EUROPE),
    ('', MDRegion(0)),
    ('J4', MDRegion.JAPAN | MDRegion.INVALID),
))
def test_parse_regions(value: str, expected: MDRegion) -> None:
    assert parse_regions(value) == expected


def test_parse_system_id() -> None:
    assert parse_system_id(boot_sector()) == SYSTEM_ID

    for data in (boot_sector()[:0x4f], boot_sector(BootSector(identifier=b'SEGADATADISC'))):
        with pytest.raises(ValueError, match='SEGADISCSYSTEM'):
            parse_system_id(data)


def test_parse_disc_id() -> None:
    title = 'シンセ'.encode('shift_jis')
    disc_id = parse_disc_id(boot_sector(BootSector(domestic_title=title, product_code=b'GM T-1\x80')))

    assert disc_id['domestic_title'] == 'シンセ'
    assert disc_id['product_code'] == 'GM T-1\x80'
    assert parse_disc_id(boot_sector(BootSector(domestic_title=b'\x82')))['domestic_title'] == '�'

    with pytest.raises(ValueError, match='too short'):
        parse_disc_id(boot_sector()[:0x1ff])


def test_ccd_mds_nrg(write_disc: DiscWriter) -> None:
    '''CloneCD, MDS/MDF, and NRG images describe the same disc as the BIN/CUE image, with the same RetroAchievements hash.'''
    cue = write_disc((('MODE1/2352', build_track()), ('AUDIO', AUDIO)))
    check_descriptor_formats(cue, MegaCDCUE, MegaCDCCD, MegaCDMDS, ra_hash=True, nrg_format=MegaCDNRG, toc_format=MegaCDTOC)


def test_pregap_crc(tmp_path: Path) -> None:
    '''RetroArch includes the pregap of the data track in the CRC32 if the image stores it, and zero bytes for others in CHD images.'''
    check_cue_pregap(MegaCDCUE, tmp_path, 'MODE1/2048', build_track(raw=False))
    check_chd_pregap(MegaCDCHD, tmp_path, 'MODE1', build_track(raw=False))


def test_pregap_serial(tmp_path: Path) -> None:
    '''RetroArch detects no serial number behind a pregap, so discs that have one are identified by CRC32.'''
    assert libretro_serial(build_track(), 'data.bin') == 'T-12345'
    check_cue_pregap(MegaCDCUE, tmp_path, 'MODE1/2352', build_track())
    check_chd_pregap(MegaCDCHD, tmp_path, 'MODE1_RAW', build_track())


@pytest.mark.parametrize('product_code', (b'', bytes(16), b'GM', b'GM T-', b'GM MK-'))
def test_raw_iso_always_has_libretro_serial(tmp_path: Path, product_code: bytes) -> None:
    '''detect_scd_game() finds a serial number, which can be empty, in any raw track with the disc identifier.

       Files with other extensions are identified by their CRC32.'''
    path = tmp_path / 'disc.iso'
    path.write_bytes(build_track(BootSector(product_code=product_code)))
    rom = MegaCDRaw(path)
    source = rom._disc_source

    assert source is not None
    track = source.tracks[0]
    track.seek(5)
    libretro_id = rom.hashes['libretro_crc']
    assert libretro_id is not None
    assert libretro_id.endswith('|serial')
    assert track.tell() == 5


def test_isz_libretro_id(tmp_path: Path) -> None:
    '''RetroArch does not decode ISZ images, and identifies them by the CRC32 of the file. The derived ID is that of the disc.'''
    check_isz_libretro_id(MegaCDISZ, tmp_path, build_track(raw=False), serial='T-12345')
    check_isz_libretro_id(MegaCDISZ, tmp_path, build_track(raw=False), serial='T-12345-1', name='Game (Disc 2)')


def test_bare_image_libretro_id(tmp_path: Path) -> None:
    '''RetroArch identifies ISO images only by serial number, and images with other extensions by the CRC32 of the file.'''
    check_bare_image_ids(MegaCDISO, tmp_path, build_track(raw=False))
