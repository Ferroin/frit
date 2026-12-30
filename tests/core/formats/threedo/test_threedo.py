# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.threedo.threedo

   Disc structure expectations follow the OperaFS format description at
   https://github.com/barbeque/3dodump/blob/master/OperaFS-Format.md, which rcheevos cites for the volume header.
   RetroAchievements hash expectations follow rc_hash_3do() in rcheevos (src/hash/rc_hash_disc.c). RetroArch has no
   3DO serial number detection, so libretro IDs follow the CRC32 fallback of tasks/task_database_cue.c and the ID
   format written by tasks/task_database.c.

   No legally redistributable homebrew 3DO disc image smaller than 8 MiB is available, so all disc images are
   synthetic (see tests/core/formats/threedo/conftest.py and tests/data/3do.md). Expected hash values are computed in
   the tests from the synthetic disc contents, following the algorithms above.
'''

from typing import TYPE_CHECKING, cast
lazy import hashlib
lazy import shutil
lazy import struct
lazy import zlib

lazy from io import BytesIO
lazy from zipfile import ZipFile

import pytest

from tests.core.formats.threedo.conftest import (
    AUDIO_SECTORS,
    BLOCK,
    DIRECTORY_FLAG,
    LAUNCHME,
    RAW_SECTOR,
    ROOT_BLOCK,
    Disc,
    Entry,
    build_track,
    user_data,
)
lazy from frit.core.file import open_file
lazy from frit.core.formats.sega import MEGA_CD, SATURN
lazy from frit.core.formats.sony import PLAYSTATION
lazy from frit.core.formats.threedo import THREEDO, ThreeDOCHD, ThreeDOCooked, ThreeDOCUE, ThreeDODisc, ThreeDOISO
lazy from frit.core.formats.threedo.threedo import (
    RAThreeDOHash,
    ThreeDOCCD,
    ThreeDOISZ,
    ThreeDOMDS,
    ThreeDONRG,
    ThreeDOTOC,
    parse_volume_header,
    retroachievements_hash,
)
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROM, ROMFSDir, ROMFSFile, ROMFSImage, ROMPart
lazy from frit.core.rom.optical.base import CDUserData
lazy from frit.core.rom.optical.cue import CUESheet, CUETrack, CUETrackType
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.disc_descriptors import check_descriptor_formats
lazy from tests.isz_images import check_isz_libretro_id
lazy from tests.pregap_images import check_chd_pregap, check_cue_pregap
lazy from tests.upstream_ids import check_bare_image_ids, check_libretro_id, libretro_crc

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    from tests.core.formats.threedo.conftest import DiscWriter

AUDIO: Final = b'\x5a' * RAW_SECTOR * AUDIO_SECTORS
NOT_3DO: Final = 'Hashing failed: Not a 3DO CD'
NO_LAUNCHME: Final = 'Hashing failed: Could not find LaunchMe'
OTHER: Final = Entry(name=b'other.dat', data=b'OTHER')

VOLUME_HEADER: Final = {
    'volume_flags': 0,
    'volume_comment': '',
    'volume_label': 'CD-ROM',
    'volume_id': 0x1234_5678,
    'block_size': BLOCK,
    'block_count': 6,
    'root_directory_id': 0x0abc_def0,
    'root_directory_blocks': 1,
    'root_directory_block_size': BLOCK,
    'root_directory_copies': 1,
    'root_directory_locations': (ROOT_BLOCK, ROOT_BLOCK),
}


def _read(part: ROMPart) -> bytes:
    part.seek(0)
    return part.read()


def _expected_hash(disc: Disc, launchme: bytes = LAUNCHME) -> str:
    '''rc_hash_3do(): the MD5 of the 132-byte volume header and the contents of LaunchMe.'''
    return hashlib.md5(user_data(disc)[0][:132] + launchme).hexdigest()


def _hash(disc: Disc) -> str:
    '''The RetroAchievements hash of a disc, computed from a cooked track 1.'''
    data = BytesIO(build_track(disc, raw=False))
    sheet = CUESheet(BytesIO(b'FILE "a.bin" BINARY\n  TRACK 01 MODE1/2048\n    INDEX 01 00:00:00\n'), files={'a.bin': data})
    return retroachievements_hash(CDUserData(sheet.tracks[0]))


def _check_filesystem(rom: ROM) -> None:
    fs = rom['fs0']
    assert isinstance(fs, ROMFSImage)
    assert list(fs.children) == ['LaunchMe', 'readme.txt']
    launch = fs.children['LaunchMe']
    assert isinstance(launch, ROMFSFile)
    assert _read(launch) == LAUNCHME


def _check_disc(rom: ThreeDODisc) -> None:
    '''Check the values all images of the default synthetic disc share.'''
    track = build_track()

    _check_filesystem(rom)
    assert rom.serial is None
    assert rom.volume_label == 'CD-ROM'
    assert rom.volume_header == VOLUME_HEADER
    assert rom.hashes['retroachievements_hash'] == _expected_hash(Disc())
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(track):08X}|crc'
    assert isinstance(rom['track01'], CUETrack)
    assert _read(rom['track01']) == track
    assert rom.disc_regions == {'whole_disc': (rom['track01'], rom['track02'])}

    info = rom.info
    assert info['serial'] is None
    assert info['volume_label'] == 'CD-ROM'
    assert info['volume_header'] == VOLUME_HEADER
    assert info['tracks'] == 2


@pytest.mark.romtest
def test_chd(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    path = tmp_path / '3do-synthetic.chd'
    shutil.copyfile(get_test_data('3do-synthetic.chd'), path)

    assert ThreeDOCHD.file_match(path) is FormatMatch.FULL_MATCH
    assert THREEDO.file_match(path) is FormatMatch.FULL_MATCH

    rom = THREEDO(path)
    assert type(rom) is ThreeDOCHD
    _check_disc(rom)
    assert sorted(rom) == ['data', 'fs0', 'raw', 'track01', 'track02']
    assert _read(rom['raw']) == path.read_bytes()
    assert _read(rom['data']) == build_track() + AUDIO
    assert rom.hashes['sha1'] == hashlib.sha1(build_track() + AUDIO).hexdigest()


def test_cue(write_disc: DiscWriter) -> None:
    cue = write_disc((('MODE1/2352', build_track()), ('AUDIO', AUDIO)))

    assert ThreeDOCUE.file_match(cue) is FormatMatch.FULL_MATCH
    assert THREEDO.file_match(cue) is FormatMatch.FULL_MATCH

    rom = THREEDO(cue)
    assert type(rom) is ThreeDOCUE
    _check_disc(rom)
    assert sorted(rom) == ['data', 'file01', 'fs0', 'raw', 'track01', 'track02']
    assert _read(rom['raw']) == cue.read_bytes()
    assert rom['file01'].name == 'disc.bin'
    assert _read(rom['data']) == build_track() + AUDIO
    assert _read(rom['track02']) == AUDIO


@pytest.mark.parametrize('extension', ('.bin', '.iso'))
@pytest.mark.parametrize('raw', (False, True))
def test_single_track(tmp_path: Path, extension: str, raw: bool) -> None:
    track = build_track(raw=raw)
    path = tmp_path / f'disc{extension}'
    reader = ThreeDOISO if raw else ThreeDOCooked
    path.write_bytes(track)

    match = FormatMatch.STRUCTURE_MATCH if extension == '.bin' else FormatMatch.FULL_MATCH
    assert reader.file_match(path) is match
    assert FORMAT_REGISTRY.detect_format(path) == [(reader, match)]
    assert THREEDO.file_match(path) is match

    rom = THREEDO(path)
    assert type(rom) is reader
    _check_filesystem(rom)
    assert rom.volume_header == VOLUME_HEADER
    assert rom.info['tracks'] == 1
    assert sorted(rom) == ['data', 'fs0', 'raw', 'track01']
    assert isinstance(rom['track01'], CUETrack)
    expected_type = CUETrackType.MODE1_2352 if raw else CUETrackType.MODE1_2048
    assert rom['track01'].track_type is expected_type
    assert rom.disc_regions == {'whole_disc': (rom['track01'],)}
    for part in ('data', 'raw', 'track01'):
        assert _read(rom[part]) == track
    assert rom.hashes['sha1'] == hashlib.sha1(track).hexdigest()
    assert rom.hashes['retroachievements_hash'] == _expected_hash(Disc())
    check_libretro_id(rom, None if extension == '.iso' else libretro_crc(track))


def test_opera_directories_and_avatars(tmp_path: Path) -> None:
    '''Read a nested interleaved file after switching to the readable root avatar.'''
    directory = Entry(name=b'data', data=bytes(BLOCK), flags=DIRECTORY_FLAG, entry_type=b'*dir')
    disc = Disc(blocks=((directory,), (OTHER,)), extra_blocks=4)
    image = bytearray(build_track(disc, raw=False))

    # The two root blocks link by directory-relative block index.
    child_block = ROOT_BLOCK + 2
    data_block = child_block + 2
    nested = user_data(Disc(blocks=((Entry(name=b'a/b%z', location=data_block, size=BLOCK + 3, copies=1),),)))
    child_offset = child_block * BLOCK
    image[child_offset:child_offset + BLOCK] = nested[ROOT_BLOCK]
    struct.pack_into('>II', image, child_offset + 0x14 + 0x18, 1, 1)  # One data block, then one gap block.
    struct.pack_into('>I', image, child_offset + 0x14 + 0x44, len(image) // BLOCK)  # Broken first file avatar.
    struct.pack_into('>I', image, 0x64, len(image) // BLOCK)  # Root falls back to its second copy.
    image[data_block * BLOCK:(data_block + 1) * BLOCK] = b'x' * BLOCK
    tail = (data_block + 2) * BLOCK
    image[tail:tail + 3] = b'end'
    path = tmp_path / 'disc.iso'
    path.write_bytes(image)

    fs = ThreeDOCooked(path)['fs0']
    assert isinstance(fs, ROMFSImage)
    assert list(fs.children) == ['data', 'other.dat']
    directory_part = fs.children['data']
    assert isinstance(directory_part, ROMFSDir)
    entry = directory_part.children['a%2Fb%25z']
    assert isinstance(entry, ROMFSFile)
    entry.seek(BLOCK - 1)
    assert entry.read() == b'xend'


def test_opera_cyclic_root(tmp_path: Path) -> None:
    disc = Disc(blocks=((OTHER,), (OTHER,)), next_blocks=(0, -1))
    path = tmp_path / 'disc.iso'
    path.write_bytes(build_track(disc, raw=False))

    assert ThreeDOCooked.file_match(path) is FormatMatch.FULL_MATCH
    rom = ThreeDOCooked(path)
    assert 'fs0' not in rom
    assert _read(rom['track01']) == path.read_bytes()


@pytest.mark.parametrize('raw', (True, False))
def test_convert_iso(write_disc: DiscWriter, tmp_path: Path, raw: bool) -> None:
    source = build_track(raw=raw)
    cue = ThreeDOCUE(write_disc((('MODE1/2352' if raw else 'MODE1/2048', source),)))
    path = tmp_path / 'converted.iso'
    ThreeDOISO.convert(cue, path)
    assert ThreeDOISO(path).volume_header == cue.volume_header
    sectors = path.read_bytes()
    if raw:
        assert sectors == source
    else:
        assert sectors[12:16] == bytes.fromhex('00020001')
        assert b''.join(sectors[i + 16:i + 2064] for i in range(0, len(sectors), 2352)) == source
        assert any(sectors[2064:2068]) and any(sectors[2076:2352])


@pytest.mark.parametrize('invalid', ('empty', 'cooked', 'partial', 'sync', 'mode', 'volume'))
def test_invalid_iso(invalid: str, tmp_path: Path) -> None:
    track = bytearray(build_track())
    match invalid:
        case 'empty':
            track.clear()
        case 'cooked':
            track = bytearray(build_track(raw=False))
        case 'partial':
            track.pop()
        case 'sync':
            track[1] = 0
        case 'mode':
            track[15] = 2
        case 'volume':
            track[16] = 0

    path = tmp_path / 'disc.iso'
    path.write_bytes(track)
    assert ThreeDOISO.file_match(path) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        ThreeDOISO(path)


def test_registry_ids() -> None:
    for alias in ('3do-3do-cue', '3do-cue'):
        assert FORMAT_REGISTRY[alias] is ThreeDOCUE

    for alias in ('3do-3do-chd', '3do-chd'):
        assert FORMAT_REGISTRY[alias] is ThreeDOCHD

    for alias in ('3do-3do-iso', '3do-iso'):
        assert FORMAT_REGISTRY[alias] is ThreeDOISO

    for alias in ('3do-3do', '3do'):
        assert FORMAT_REGISTRY[alias] is THREEDO

    assert THREEDO.META.file_extensions == frozenset({'.bin', '.cue', '.ccd', '.chd', '.iso', '.isz', '.mds', '.nrg', '.toc'})


def test_separate_files_and_cooked_tracks(write_disc: DiscWriter) -> None:
    '''Tracks may be stored in separate files, and the libretro ID is the CRC32 of the largest data track.'''
    track = build_track(raw=False)
    larger = bytes(BLOCK) * 32
    rom = ThreeDOCUE(write_disc((('MODE1/2048', track), ('MODE1/2048', larger), ('AUDIO', AUDIO)), separate=True))

    assert sorted(rom) == ['data', 'file01', 'file02', 'file03', 'fs0', 'raw', 'track01', 'track02', 'track03']
    assert rom['file03'].name == 'disc (Track 3).bin'
    assert rom.info['tracks'] == 3
    assert rom.hashes['retroachievements_hash'] == _expected_hash(Disc())
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(larger):08X}|crc'


@pytest.mark.parametrize('tracks', (
    pytest.param((('MODE2/2352', build_track()),), id='mode2'),
    pytest.param((('AUDIO', AUDIO), ('MODE1/2352', build_track())), id='audio-first'),
    pytest.param((('MODE1/2352', build_track(Disc(signature=b'\x01\x5a\x5a\x5a\x5a\x5a\x02'))),), id='record-version'),
    pytest.param((('MODE1/2352', build_track(Disc(signature=b'\x02\x5a\x5a\x5a\x5a\x5a\x01'))),), id='record-type'),
    pytest.param((('MODE1/2048', bytes(0x100)),), id='short-track'),
))
def test_not_3do(tracks: tuple[tuple[str, bytes], ...], write_disc: DiscWriter) -> None:
    cue = write_disc(tracks)

    assert ThreeDOCUE.file_match(cue) is FormatMatch.BAD_STRUCTURE

    with pytest.raises(InvalidFormat, match='not a 3DO disc image'):
        ThreeDOCUE(cue)


def test_other_platforms(write_disc: DiscWriter) -> None:
    '''3DO discs are not mistaken for discs of the other supported disc-based platforms.'''
    cue = write_disc((('MODE1/2352', build_track()),))

    for fmt in (PLAYSTATION, MEGA_CD, SATURN):
        assert fmt.file_match(cue) is FormatMatch.BAD_STRUCTURE


def test_not_cue_sheets(write_disc: DiscWriter, tmp_path: Path) -> None:
    cue = write_disc((('MODE1/2352', build_track()),))
    missing = tmp_path / 'missing.cue'
    missing.write_text(cue.read_text().replace('disc.bin', 'missing.bin'))
    garbage = tmp_path / 'garbage.cue'
    garbage.write_bytes(b'\xff\xfe not a cue sheet')

    for path in (missing, garbage, tmp_path / 'disc.bin'):
        assert ThreeDOCUE.file_match(path) is FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('name', ('cd', 'dvd-zlib'))
def test_not_3do_chd(name: str, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''CHD files holding a CD without an Opera volume header or a DVD are rejected.'''
    path = tmp_path / f'{name}.chd'
    shutil.copyfile(get_test_data(f'chd-{name}.chd'), path)

    assert ThreeDOCHD.file_match(path) is FormatMatch.BAD_STRUCTURE


def test_cue_in_archive(write_disc: DiscWriter, tmp_path: Path) -> None:
    '''BIN files are found next to the CUE sheet within an archive, and archives with several CUE sheets are ambiguous.'''
    cue = write_disc((('MODE1/2352', build_track()),))
    archive = tmp_path / 'disc.zip'

    with ZipFile(archive, 'w') as zf:
        zf.write(cue, 'disc.cue')
        zf.write(tmp_path / 'disc.bin', 'disc.bin')

    assert ThreeDOCUE.file_match(archive) is FormatMatch.FULL_MATCH
    assert ThreeDOCUE(archive).volume_label == 'CD-ROM'

    ambiguous = tmp_path / 'ambiguous.zip'

    with ZipFile(ambiguous, 'w') as zf:
        zf.write(cue, 'a.cue')
        zf.write(cue, 'b.cue')

    assert ThreeDOCUE.file_match(ambiguous) is FormatMatch.UNDETECTABLE


def test_structure_match_without_extension(write_disc: DiscWriter, tmp_path: Path) -> None:
    cue = write_disc((('MODE1/2352', build_track()),)).rename(tmp_path / 'disc.txt')

    assert ThreeDOCUE.file_match(cue) is FormatMatch.STRUCTURE_MATCH


def test_match_opened_file(write_disc: DiscWriter) -> None:
    with open_file(write_disc((('MODE1/2352', build_track()),))) as opened:
        assert ThreeDOCUE.file_match(opened) is FormatMatch.FULL_MATCH


def test_base_load_not_implemented(write_disc: DiscWriter) -> None:
    with open_file(write_disc((('MODE1/2352', build_track()),))) as opened, pytest.raises(NotImplementedError):
        ThreeDODisc._load(opened)


def test_hash_requires_3do_disc() -> None:
    with pytest.raises(TypeError, match='3DO'):
        RAThreeDOHash().update(cast(ROM, object()))


@pytest.mark.parametrize('disc, launchme', (
    pytest.param(Disc(blocks=((Entry(name=b'LAUNCHME', data=b'\x07' * 10),),)), b'\x07' * 10, id='case'),
    pytest.param(Disc(blocks=((OTHER,), (Entry(name=b'LaunchMe', data=LAUNCHME),))), LAUNCHME, id='second-block'),
    pytest.param(Disc(blocks=((Entry(name=b'a', data=b'A', copies=3), Entry(name=b'LaunchMe', data=b'L' * BLOCK)),)),
                 b'L' * BLOCK, id='entry-copies'),
    pytest.param(Disc(blocks=((Entry(name=b'LaunchMe', data=b'', location=1),), (Entry(name=b'LaunchMe', data=b'\x09' * 5),)),
                      next_blocks=(2, -1)), b'\x09' * 5, id='empty-launchme'),
))
def test_ra_hash(disc: Disc, launchme: bytes) -> None:
    '''rcheevos finds LaunchMe without regard to case, follows continuation blocks, and skips extra copy locations.

       An empty LaunchMe is skipped, but sets the block location used for the next directory block. Here, that
       turns the next block field of 2 into block 3, the second block of the directory, instead of block 4.'''
    assert _hash(disc) == _expected_hash(disc, launchme)


def test_ra_hash_reads_past_track_end() -> None:
    '''Data beyond the end of the track is taken from the earlier contents of the sector buffer of rcheevos.'''
    disc = Disc(blocks=((Entry(name=b'LaunchMe', location=0x100, size=100),),))

    assert _hash(disc) == hashlib.md5(user_data(disc)[0][:132] + user_data(disc)[ROOT_BLOCK][:100]).hexdigest()


@pytest.mark.parametrize('disc', (
    pytest.param(Disc(blocks=((OTHER,),)), id='missing'),
    pytest.param(Disc(blocks=((Entry(name=b'LaunchMe', data=b'X', flags=DIRECTORY_FLAG),),)), id='directory'),
    pytest.param(Disc(blocks=((OTHER,), (OTHER,)), next_blocks=(1, 0)), id='cycle'),
    pytest.param(Disc(blocks=((Entry(name=b'LaunchMe', data=b'X'),),), end_offsets=(BLOCK,)), id='end-beyond-block'),
    pytest.param(Disc(blocks=((Entry(name=b'LaunchMe', data=b''),),)), id='empty'),
    pytest.param(Disc(blocks=((Entry(name=b'LaunchMe', data=b'', location=0),), (Entry(name=b'LaunchMe', data=b'X'),))),
                 id='empty-redirects'),
))
def test_ra_hash_no_launchme(disc: Disc) -> None:
    '''In the `empty-redirects` case, the empty LaunchMe at block 0 makes rcheevos read block 1, which holds no
       entries, then block 0, whose next block field of 0x5a5a points beyond the track. The stale buffer then
       repeats that block until it is reached a second time.'''
    assert _hash(disc) == NO_LAUNCHME


def test_ra_hash_not_3do() -> None:
    data = BytesIO(bytes(BLOCK))
    sheet = CUESheet(BytesIO(b'FILE "a.bin" BINARY\n  TRACK 01 MODE1/2048\n    INDEX 01 00:00:00\n'), files={'a.bin': data})

    assert retroachievements_hash(CDUserData(sheet.tracks[0])) == NOT_3DO


def test_parse_volume_header() -> None:
    assert parse_volume_header(user_data()[0]) == VOLUME_HEADER

    header = parse_volume_header(user_data(Disc(root_copies=9, comment=b'COMMENT', label=b'LABEL'))[0])
    assert header['root_directory_copies'] == 9
    assert header['root_directory_locations'] == (ROOT_BLOCK,) * 8
    assert header['volume_comment'] == 'COMMENT'
    assert header['volume_label'] == 'LABEL'

    for data in (user_data()[0][:131], b'\x01\x5a\x5a\x5a\x5a\x5b\x01' + bytes(200)):
        with pytest.raises(ValueError, match='volume header'):
            parse_volume_header(data)


def test_ccd_mds_nrg(write_disc: DiscWriter) -> None:
    '''CloneCD, MDS/MDF, and NRG images describe the same disc as the BIN/CUE image, with the same RetroAchievements hash.'''
    check_descriptor_formats(
        write_disc((('MODE1/2352', build_track()), ('AUDIO', AUDIO))), ThreeDOCUE, ThreeDOCCD, ThreeDOMDS, ra_hash=True, nrg_format=ThreeDONRG,
        toc_format=ThreeDOTOC,
    )


def test_pregap_crc(tmp_path: Path) -> None:
    '''RetroArch includes the pregap of the data track in the CRC32 if the image stores it, and zero bytes for others in CHD images.'''
    check_cue_pregap(ThreeDOCUE, tmp_path, 'MODE1/2352', build_track())
    check_chd_pregap(ThreeDOCHD, tmp_path, 'MODE1_RAW', build_track())


def test_isz_libretro_id(tmp_path: Path) -> None:
    '''RetroArch does not decode ISZ images, and identifies them by the CRC32 of the file. The derived ID is that of the disc.'''
    check_isz_libretro_id(ThreeDOISZ, tmp_path, b''.join(user_data()), serial=None)


def test_bare_image_libretro_id(tmp_path: Path) -> None:
    '''RetroArch identifies ISO images only by serial number, and images with other extensions by the CRC32 of the file.'''
    check_bare_image_ids(ThreeDOCooked, tmp_path, b''.join(user_data()))
    check_bare_image_ids(ThreeDOISO, tmp_path, build_track())
