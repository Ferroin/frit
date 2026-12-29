# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.nec.pcecd

   Disc structure expectations follow the PC Engine CD-ROM documentation at
   http://shu.sheldows.com/shu/download/pcedocs/pce_cdrom.html. RetroAchievements hash expectations follow
   rc_hash_pce_track() in rcheevos (src/rhash/hash_disc.c). RetroArch has no CD-ROM² serial number detection, so
   libretro IDs follow the CRC32 fallback of tasks/task_database_cue.c and the ID format written by
   tasks/task_database.c.

   The real discs are the Super CD-ROM² and CD-ROM² builds of the 240p Test Suite (see tests/data/roms.json). Both
   boot through the same loader, so their IPL information data blocks are identical. Expected hash values are
   computed in the tests from the disc contents, following the algorithms above.
'''

from typing import TYPE_CHECKING, cast
lazy import hashlib
lazy import shutil
lazy import zlib

lazy from io import BytesIO
lazy from zipfile import ZipFile

import pytest

from tests.core.formats.nec.conftest import AUDIO_SECTORS, BLOCK, PROGRAM, RAW_SECTOR, Disc, build_track, ipl_block, user_data
lazy from frit.core.file import open_file
lazy from frit.core.formats.nec import CD_ROM2, CDROM2CHD, CDROM2CUE, CDROM2Disc
lazy from frit.core.formats.nec.pcecd import CDROM2CCD, CDROM2MDS, CDROM2NRG, CDROM2TOC, RACDROM2Hash, parse_ipl, retroachievements_hash
lazy from frit.core.formats.sega import MEGA_CD, SATURN
lazy from frit.core.formats.sony import PLAYSTATION
lazy from frit.core.formats.threedo import THREEDO
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROM, ROMPart
lazy from frit.core.rom.optical.base import CDUserData
lazy from frit.core.rom.optical.cue import CUESheet, CUETrack
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.disc_descriptors import check_descriptor_formats
lazy from tests.pregap_images import check_chd_pregap, check_cue_pregap
lazy from tests.upstream_ids import check_libretro_id, libretro_crc, retroarch_cue_crc

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    from tests.core.formats.nec.conftest import DiscWriter

AUDIO: Final = b'\x5a' * RAW_SECTOR * AUDIO_SECTORS
NOT_PCE_CD: Final = 'Hashing failed: Not a PC Engine CD'

SCD_DIRECTORY: Final = '240pSuite-PCE-SCD'
SCD_FILES: Final = ('240pSuite-00.wav', '240pSuite.iso') + tuple(f'240pSuite-{number:02}.wav' for number in range(2, 7))
CD_ISO_SHA1: Final = '47549615894ab205cd137d56db46979fb533db84'  # pragma: allowlist secret

IPL: Final = {
    'program_sector': 2,
    'program_sectors': 3,
    'load_address': 0x4000,
    'execute_address': 0x4070,
    'mpr': (0, 1, 2, 3, 4),
    'opening_mode': 0x60,
    'opening_graphics_load': False,
    'opening_adpcm_load': False,
    'opening_background_off': True,
    'opening_adpcm_mute': True,
    'opening_adpcm_repeat': False,
    'opening_graphics_sector': 0,
    'opening_graphics_sectors': 0,
    'opening_graphics_address': 0,
    'opening_adpcm_sector': 0,
    'opening_adpcm_sectors': 0,
    'opening_adpcm_rate': 0,
    'system_id': 'PC Engine CD-ROM SYSTEM',
    'copyright': 'Copyright HUDSON SOFT / NEC Home Electronics,Ltd.',
    'program_name': 'SYNTHETIC DISC',
}

# The IPL information data block of both real discs, which load 16 sectors from sector 2 to 0x4000.
REAL_IPL: Final = IPL | {'program_sectors': 16, 'execute_address': 0x4000, 'program_name': 'isoLink'}


def _read(part: ROMPart) -> bytes:
    part.seek(0)
    return part.read()


def _expected_hash(disc: Disc, program: bytes | None = None) -> str:
    '''rc_hash_pce_track(): the MD5 of the last 22 bytes of the IPL information data block and the program.'''
    return hashlib.md5(ipl_block(disc)[106:128] + (disc.program if program is None else program)).hexdigest()


def _user_data(data: bytes) -> CDUserData:
    '''The user data of a cooked track holding the given data.'''
    sheet = CUESheet(BytesIO(b'FILE "a.bin" BINARY\n  TRACK 01 MODE1/2048\n    INDEX 01 00:00:00\n'), files={'a.bin': BytesIO(data)})
    return CDUserData(sheet.tracks[0])


def _hash(disc: Disc) -> str:
    '''The RetroAchievements hash of a disc, computed from a cooked data track.'''
    return retroachievements_hash(_user_data(build_track(disc, raw=False)))


def _real_hash(track: bytes) -> str:
    '''rc_hash_pce_track() for the real discs, whose program is the 16 sectors from sector 2.'''
    return hashlib.md5(track[BLOCK + 106:BLOCK + 128] + track[2 * BLOCK:18 * BLOCK]).hexdigest()


def _check_real_disc(rom: CDROM2Disc, track: bytes) -> None:
    '''Check the values both real discs share, given the contents of their data track.'''
    assert rom.serial is None
    assert rom.program_name == 'isoLink'
    assert rom.ipl == REAL_IPL
    assert rom.data_track is rom['track02']
    assert rom.hashes['retroachievements_hash'] == _real_hash(track)
    assert _read(rom['track02']) == track
    assert rom.disc_regions == {'whole_disc': tuple(rom[f'track{number:02}'] for number in range(1, 8))}

    info = rom.info
    assert info['serial'] is None
    assert info['program_name'] == 'isoLink'
    assert info['data_track'] == 2
    assert info['ipl'] == REAL_IPL
    assert info['tracks'] == 7


@pytest.mark.romtest
def test_real_cue(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''The Super CD-ROM² build, which stores the data track as an ISO file and the audio tracks as WAVE files.'''
    for name in SCD_FILES + ('240pSuite.cue',):
        shutil.copyfile(get_test_data(f'{SCD_DIRECTORY}/{name}'), tmp_path / name)

    path = tmp_path / '240pSuite.cue'

    assert CDROM2CUE.file_match(path) is FormatMatch.FULL_MATCH
    assert CD_ROM2.file_match(path) is FormatMatch.FULL_MATCH

    rom = CD_ROM2(path)
    assert type(rom) is CDROM2CUE
    track = (tmp_path / '240pSuite.iso').read_bytes()
    _check_real_disc(rom, track)
    # The sheet does not end in a line break, so RetroArch reads part of a file name after its last time, and rejects it.
    assert retroarch_cue_crc(path) is None
    check_libretro_id(rom, None)
    assert sorted(rom) == ['data'] + [f'file{n:02}' for n in range(1, 8)] + ['raw'] + [f'track{n:02}' for n in range(1, 8)]
    assert _read(rom['raw']) == path.read_bytes()
    assert tuple(rom[f'file{number:02}'].name for number in range(1, 8)) == SCD_FILES
    assert _read(rom['data']) == b''.join((tmp_path / name).read_bytes() for name in SCD_FILES)

    path.write_bytes(path.read_bytes() + b'\r\n')
    check_libretro_id(CDROM2CUE(path), libretro_crc(track))


@pytest.mark.romtest
def test_real_chd(get_test_data: Callable[[str], Path]) -> None:
    '''The CD-ROM² build, converted to CHD format.'''
    path = get_test_data('240pSuite-PCE-CD.chd')

    assert CDROM2CHD.file_match(path) is FormatMatch.FULL_MATCH
    assert CD_ROM2.file_match(path) is FormatMatch.FULL_MATCH

    rom = CD_ROM2(path)
    assert type(rom) is CDROM2CHD

    track = _read(rom['track02'])
    assert hashlib.sha1(track).hexdigest() == CD_ISO_SHA1
    _check_real_disc(rom, track)
    # The metadata gives track 2 a pregap of 225 sectors that is not stored, for which RetroArch reads zero bytes.
    check_libretro_id(rom, libretro_crc(bytes(225 * 2048) + track))
    assert sorted(rom) == ['data', 'raw'] + [f'track{number:02}' for number in range(1, 8)]
    assert _read(rom['raw']) == path.read_bytes()


def test_cue(write_disc: DiscWriter) -> None:
    track = build_track()
    cue = write_disc((('AUDIO', AUDIO), ('MODE1/2352', track), ('AUDIO', AUDIO)))

    assert CDROM2CUE.file_match(cue) is FormatMatch.FULL_MATCH
    assert CD_ROM2.file_match(cue) is FormatMatch.FULL_MATCH

    rom = CD_ROM2(cue)
    assert type(rom) is CDROM2CUE
    assert rom.serial is None
    assert rom.program_name == 'SYNTHETIC DISC'
    assert rom.ipl == IPL
    assert isinstance(rom.data_track, CUETrack)
    assert rom.data_track is rom['track02']
    assert rom.hashes['retroachievements_hash'] == _expected_hash(Disc())
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(track):08X}|crc'
    assert rom.hashes['sha1'] == hashlib.sha1(AUDIO + track + AUDIO).hexdigest()
    assert sorted(rom) == ['data', 'file01', 'raw', 'track01', 'track02', 'track03']
    assert _read(rom['raw']) == cue.read_bytes()
    assert rom['file01'].name == 'disc.bin'
    assert _read(rom['data']) == AUDIO + track + AUDIO
    assert _read(rom['track01']) == AUDIO
    assert _read(rom['track02']) == track
    assert rom.disc_regions == {'whole_disc': (rom['track01'], rom['track02'], rom['track03'])}
    assert rom.info['data_track'] == 2
    assert rom.info['ipl'] == IPL
    assert rom.info['tracks'] == 3


def test_registry_ids() -> None:
    names = ('nec-pc-engine-cd', 'nec-cd-rom2', 'nec-super-cd-rom2', 'nec-turbografx-cd', 'cd-rom2', 'pc-engine-cd',
             'pce-cd', 'super-cd-rom2', 'tg-cd', 'turbografx-cd')

    for name in names:
        assert FORMAT_REGISTRY[f'{name}-cue'] is CDROM2CUE
        assert FORMAT_REGISTRY[f'{name}-chd'] is CDROM2CHD
        assert FORMAT_REGISTRY[name] is CD_ROM2

    assert CD_ROM2.META.file_extensions == frozenset({'.cue', '.ccd', '.mds', '.nrg', '.chd', '.toc'})


def test_data_track_first_and_cooked(write_disc: DiscWriter) -> None:
    '''The data track may be track 1 and stored separately, and the libretro ID uses the largest data track.'''
    track = build_track(raw=False)
    larger = bytes(BLOCK) * 32
    rom = CDROM2CUE(write_disc((('MODE1/2048', track), ('MODE1/2048', larger), ('AUDIO', AUDIO)), separate=True))

    assert sorted(rom) == ['data', 'file01', 'file02', 'file03', 'raw', 'track01', 'track02', 'track03']
    assert rom['file03'].name == 'disc (Track 3).bin'
    assert rom.data_track is rom['track01']
    assert rom.info['data_track'] == 1
    assert rom.ipl == IPL
    assert rom.hashes['retroachievements_hash'] == _expected_hash(Disc())
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(larger):08X}|crc'


@pytest.mark.parametrize('tracks', (
    pytest.param((('AUDIO', AUDIO), ('MODE2/2352', build_track())), id='mode2'),
    pytest.param((('AUDIO', AUDIO), ('MODE2/2352', bytes(RAW_SECTOR) * 4), ('MODE1/2352', build_track())), id='mode2-first'),
    pytest.param((('AUDIO', AUDIO),), id='audio-only'),
    pytest.param((('AUDIO', AUDIO), ('MODE1/2352', build_track(Disc(system_id=b'PC Engine CD-ROM SYSTEN\0')))), id='system-id'),
    pytest.param((('AUDIO', AUDIO), ('MODE1/2352', build_track(Disc(system_id=b'\0' + b'PC Engine CD-ROM SYSTEM')))), id='id-offset'),
    pytest.param((('MODE1/2352', build_track()[RAW_SECTOR:]),), id='ipl-in-first-sector'),
    pytest.param((('MODE1/2048', bytes(BLOCK)),), id='one-sector'),
))
def test_not_cd_rom2(tracks: tuple[tuple[str, bytes], ...], write_disc: DiscWriter) -> None:
    cue = write_disc(tracks)

    assert CDROM2CUE.file_match(cue) is FormatMatch.BAD_STRUCTURE

    with pytest.raises(InvalidFormat, match='not a CD-ROM² disc image'):
        CDROM2CUE(cue)


def test_other_platforms(write_disc: DiscWriter) -> None:
    '''CD-ROM² discs are not mistaken for discs of the other supported disc-based platforms.'''
    cue = write_disc((('AUDIO', AUDIO), ('MODE1/2352', build_track())))

    for fmt in (PLAYSTATION, MEGA_CD, SATURN, THREEDO):
        assert fmt.file_match(cue) is FormatMatch.BAD_STRUCTURE


def test_not_cue_sheets(write_disc: DiscWriter, tmp_path: Path) -> None:
    cue = write_disc((('MODE1/2352', build_track()),))
    missing = tmp_path / 'missing.cue'
    missing.write_text(cue.read_text().replace('disc.bin', 'missing.bin'))
    garbage = tmp_path / 'garbage.cue'
    garbage.write_bytes(b'\xff\xfe not a cue sheet')

    for path in (missing, garbage, tmp_path / 'disc.bin'):
        assert CDROM2CUE.file_match(path) is FormatMatch.BAD_STRUCTURE


@pytest.mark.romtest
@pytest.mark.parametrize('name', ('chd-cd.chd', 'chd-dvd-zlib.chd', 'mcd-synthetic.chd', '3do-synthetic.chd'))
def test_not_cd_rom2_chd(name: str, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''CHD files holding a CD without an IPL information data block or a DVD are rejected.'''
    path = tmp_path / name
    shutil.copyfile(get_test_data(name), path)

    assert CDROM2CHD.file_match(path) is FormatMatch.BAD_STRUCTURE


def test_cue_in_archive(write_disc: DiscWriter, tmp_path: Path) -> None:
    '''BIN files are found next to the CUE sheet within an archive, and archives with several CUE sheets are ambiguous.'''
    cue = write_disc((('MODE1/2352', build_track()),))
    archive = tmp_path / 'disc.zip'

    with ZipFile(archive, 'w') as zf:
        zf.write(cue, 'disc.cue')
        zf.write(tmp_path / 'disc.bin', 'disc.bin')

    assert CDROM2CUE.file_match(archive) is FormatMatch.FULL_MATCH
    assert CDROM2CUE(archive).program_name == 'SYNTHETIC DISC'

    ambiguous = tmp_path / 'ambiguous.zip'

    with ZipFile(ambiguous, 'w') as zf:
        zf.write(cue, 'a.cue')
        zf.write(cue, 'b.cue')

    assert CDROM2CUE.file_match(ambiguous) is FormatMatch.UNDETECTABLE


def test_structure_match_without_extension(write_disc: DiscWriter, tmp_path: Path) -> None:
    cue = write_disc((('MODE1/2352', build_track()),)).rename(tmp_path / 'disc.txt')

    assert CDROM2CUE.file_match(cue) is FormatMatch.STRUCTURE_MATCH


def test_match_opened_file(write_disc: DiscWriter) -> None:
    with open_file(write_disc((('MODE1/2352', build_track()),))) as opened:
        assert CDROM2CUE.file_match(opened) is FormatMatch.FULL_MATCH


def test_base_load_not_implemented(write_disc: DiscWriter) -> None:
    with open_file(write_disc((('MODE1/2352', build_track()),))) as opened, pytest.raises(NotImplementedError):
        CDROM2Disc._load(opened)


def test_hash_requires_cd_rom2_disc() -> None:
    with pytest.raises(TypeError, match='CD-ROM²'):
        RACDROM2Hash().update(cast(ROM, object()))


@pytest.mark.parametrize('disc', (
    pytest.param(Disc(), id='default'),
    pytest.param(Disc(program_sector=0x123, program=bytes(range(256)) * 8 * 5, name=b'0123456789abcdef', reserved=b'RESERV'),
                 id='location-and-name'),
    pytest.param(Disc(program=b'', sectors=4), id='empty-program'),
))
def test_ra_hash(disc: Disc) -> None:
    '''The hash covers the program name, the reserved bytes after it, and each sector of the program.'''
    assert _hash(disc) == _expected_hash(disc)


def test_ra_hash_ignores_other_sectors() -> None:
    '''Only the sectors the IPL information data block locates are hashed.'''
    disc = Disc(program_sectors=2, sectors=8)

    assert _hash(disc) == _expected_hash(disc, PROGRAM[:2 * BLOCK])


def test_ra_hash_reads_past_track_end() -> None:
    '''rcheevos hashes its sector buffer again for each sector it cannot read.'''
    disc = Disc(program_sectors=5)

    assert _hash(disc) == _expected_hash(disc, PROGRAM + PROGRAM[-BLOCK:] * 2)


def test_ra_hash_program_beyond_track() -> None:
    '''With no readable program sector, the buffer still starts with the IPL information data block.'''
    disc = Disc(program=b'', program_sector=0x10_0000, program_sectors=2)

    assert _hash(disc) == _expected_hash(disc, ipl_block(disc).ljust(BLOCK, b'\0') * 2)


@pytest.mark.parametrize('data', (
    pytest.param(bytes(BLOCK * 2), id='no-system-id'),
    pytest.param(bytes(BLOCK), id='one-sector'),
))
def test_ra_hash_not_pce_cd(data: bytes) -> None:
    assert retroachievements_hash(_user_data(data)) == NOT_PCE_CD


def test_parse_ipl() -> None:
    assert parse_ipl(user_data()[1]) == IPL

    ipl = parse_ipl(ipl_block(Disc(
        program_sector=0x01_0203,
        program_sectors=0xfe,
        load_address=0x3000,
        execute_address=0x3456,
        mpr=bytes((0x80, 0x81, 0x82, 0x83, 0x84)),
        opening_mode=0x83,
        graphics_sector=0x0a_0b0c,
        graphics_sectors=7,
        graphics_address=0x1234,
        adpcm_sector=0x0d_0e0f,
        adpcm_sectors=9,
        adpcm_rate=0x0e,
        name='CDﾃﾞﾝｼﾞﾝ'.encode('shift_jis'),
    )))

    assert ipl == IPL | {
        'program_sector': 0x01_0203,
        'program_sectors': 0xfe,
        'load_address': 0x3000,
        'execute_address': 0x3456,
        'mpr': (0x80, 0x81, 0x82, 0x83, 0x84),
        'opening_mode': 0x83,
        'opening_graphics_load': True,
        'opening_adpcm_load': True,
        'opening_background_off': False,
        'opening_adpcm_mute': False,
        'opening_adpcm_repeat': True,
        'opening_graphics_sector': 0x0a_0b0c,
        'opening_graphics_sectors': 7,
        'opening_graphics_address': 0x1234,
        'opening_adpcm_sector': 0x0d_0e0f,
        'opening_adpcm_sectors': 9,
        'opening_adpcm_rate': 0x0e,
        'program_name': 'CDﾃﾞﾝｼﾞﾝ',
    }

    # The program name is not terminated when it fills its field.
    assert parse_ipl(ipl_block(Disc(name=b'0123456789abcdef', reserved=b'XXXXXX')))['program_name'] == '0123456789abcdef'

    for data in (ipl_block()[:0x7f], ipl_block(Disc(system_id=b'PC-FX:Hu_CD-ROM'))):
        with pytest.raises(ValueError, match='IPL information data block'):
            parse_ipl(data)


def test_ccd_mds_nrg(write_disc: DiscWriter) -> None:
    '''CloneCD, MDS/MDF, and NRG images describe the same disc as the BIN/CUE image, with the same RetroAchievements hash.'''
    cue = write_disc((('AUDIO', AUDIO), ('MODE1/2352', build_track()), ('AUDIO', AUDIO)))
    check_descriptor_formats(cue, CDROM2CUE, CDROM2CCD, CDROM2MDS, ra_hash=True, nrg_format=CDROM2NRG, toc_format=CDROM2TOC)


def test_pregap_crc(tmp_path: Path) -> None:
    '''RetroArch includes the pregap of the data track in the CRC32 if the image stores it, and zero bytes for others in CHD images.'''
    check_cue_pregap(CDROM2CUE, tmp_path, 'MODE1/2352', build_track(), audio_first=True)
    check_chd_pregap(CDROM2CHD, tmp_path, 'MODE1_RAW', build_track(), audio_first=True)
