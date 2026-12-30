# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the fallback disc image formats.

   CUE sheets follow the CDRWIN CUE sheet syntax as documented by the Hydrogenaudio wiki
   (https://wiki.hydrogenaud.io/index.php?title=Cue_sheet), with the `REM HIGH-DENSITY AREA` remark used by Redump
   for GD-ROM images. ISO 9660 and UDF images are the independently generated fixtures described in
   `tests/data/iso9660.md` and `tests/data/udf.md`, and CHD files are the fixtures described in `tests/data/chd.md`.
   CloneCD and MDS/MDF images are written as described in `tests/disc_descriptors.py`.
'''

from typing import TYPE_CHECKING
lazy import hashlib
lazy import shutil

lazy from io import BytesIO

import pytest

from frit.core.formats.fallback import GenericCCD, GenericCHD, GenericCUE, GenericISO9660, GenericMDS, GenericUDF
from frit.core.rom.base import ROMFSDir, ROMMedia, ROMViewRole
from frit.core.rom.fs.iso9660 import ISO9660Image
from frit.core.rom.fs.udf import UDFImage
from frit.core.rom.optical.base import OPTICAL_MEDIA_TYPES, OpticalMedia
lazy from frit.core.file import open_file
lazy from frit.core.formats import REGISTRY
lazy from frit.core.formats.fallback.disc import GenericNRG, GenericTOC, _GenericDescriptorImage, _image_filesystem, image_media
lazy from frit.core.formats.sega import DreamcastCHD
lazy from frit.core.formats.sony import PlayStationCHD, PlayStationCUE
lazy from frit.core.rom.hash import select_hashes
lazy from frit.core.rom.optical.cue import CUETrack
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.core.formats.sony.psp_builder import chd
lazy from tests.core.rom.optical.chd.builder import TRACK1_SHA1, TRACK2_SHA1, TRACK3_SHA1, LegacyHunk, build_legacy
lazy from tests.disc_descriptors import DescriptorTrack, check_descriptor_formats, tracks_from_cue, write_ccd, write_mds, write_toc
lazy from tests.helpers import canonical_files
lazy from tests.upstream_ids import check_bare_image_ids, check_libretro_id, retroarch_chd_crc, retroarch_cue_crc, retroarch_serial

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

AUDIO_SECTOR: Final = 2352


def _write_cue(tmp_path: Path, iso: bytes, *, high_density: bool = False, pregap: str = '', name: str = 'disc.cue') -> Path:
    '''Write a CUE sheet with a cooked Mode 1 data track holding `iso`, followed by an audio track.'''
    (tmp_path / 'data.bin').write_bytes(iso)
    (tmp_path / 'audio.bin').write_bytes(bytes(AUDIO_SECTOR * 4))
    remark = 'REM HIGH-DENSITY AREA\n' if high_density else ''
    gap = f'    PREGAP {pregap}\n' if pregap else ''
    path = tmp_path / name
    path.write_text(
        'FILE "data.bin" BINARY\n  TRACK 01 MODE1/2048\n    INDEX 01 00:00:00\n'
        f'{remark}FILE "audio.bin" BINARY\n  TRACK 02 AUDIO\n{gap}    INDEX 01 00:00:00\n'
    )
    return path


def test_metadata() -> None:
    '''The formats MUST be fallbacks with the specified IDs, aliases, and file extensions.'''
    expected = (
        (GenericCUE, 'unknown-cue', 'cue', {'.cue', '.ins', '.inst'}),
        (GenericISO9660, 'unknown-iso9660', 'iso9660', {'.iso'}),
        (GenericUDF, 'unknown-udf', 'udf', {'.iso', '.img'}),
        (GenericCHD, 'unknown-chd', 'chd', {'.chd'}),
        (GenericCCD, 'unknown-ccd', 'ccd', {'.ccd'}),
        (GenericMDS, 'unknown-mds', 'mds', {'.mds'}),
    )

    for fmt, format_id, alias, extensions in expected:
        assert fmt.META.fallback is True
        assert fmt.META.id == format_id
        assert fmt.META.aliases == frozenset({alias})
        assert fmt.META.file_extensions == extensions
        assert REGISTRY[format_id] is fmt
        assert REGISTRY[alias] is fmt


def test_cue(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''CUE sheets matching no other format MUST be detected and expose data track filesystems and raw audio tracks.'''
    iso = get_test_data('iso9660-plain.iso').read_bytes()
    path = _write_cue(tmp_path, iso)

    assert REGISTRY.detect_format(path) == [(GenericCUE, FormatMatch.FULL_MATCH)]

    rom = GenericCUE(path)

    assert rom.media is OpticalMedia.CD
    assert rom.serial is None
    assert isinstance(rom['track01'], ISO9660Image)
    assert rom['track01'].name == 'FRIT_ISO_TEST'
    assert rom['fs0'] is rom['track01']
    assert 'fs1' not in rom
    assert isinstance(rom['track02'], CUETrack)
    assert rom.disc_regions == {'whole_disc': (rom['track01'], rom['track02'])}
    assert rom['raw'].read() == path.read_bytes()
    assert rom['file01'].read() == iso
    assert rom['data'].read() == iso + bytes(AUDIO_SECTOR * 4)
    assert rom.info['tracks'] == 2
    assert tuple((view.name, view.role, view.part) for view in rom.match_views) == (
        ('disc.cue', ROMViewRole.STORED, 'raw'),
        ('data.bin', ROMViewRole.STORED, 'file01'),
        ('audio.bin', ROMViewRole.STORED, 'file02'),
    )
    assert rom.match_views[1].data is rom['file01']
    assert rom.match_unreproducible == frozenset()
    assert rom.hashes['retroachievements_hash'] == 'Not Supported'
    check_libretro_id(rom, retroarch_cue_crc(path))


@pytest.mark.parametrize('extension', ('.ins', '.inst'))
def test_cue_gog_alias_extensions(extension: str, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''GOG CUE sheets with .ins and .inst extensions referencing .gog tracks MUST be detected as GenericCUE.'''
    iso = get_test_data('iso9660-plain.iso').read_bytes()
    (tmp_path / 'game.gog').write_bytes(iso)
    sheet = tmp_path / f'game{extension}'
    sheet.write_text('FILE "game.gog" BINARY\n  TRACK 01 MODE1/2048\n    INDEX 01 00:00:00\n', encoding='utf-8')

    assert REGISTRY.detect_format(sheet) == [(GenericCUE, FormatMatch.FULL_MATCH)]
    rom = GenericCUE(sheet)
    assert isinstance(rom['track01'], ISO9660Image)
    assert rom['file01'].read() == iso



def test_cue_hashes_read_each_track_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Whole and component hashing MUST feed the same reads to both digest sets.'''
    data = b'\x01' * 0x2000
    audio = bytes(4 * AUDIO_SECTOR)
    hashes = GenericCUE(_write_cue(tmp_path, data)).hashes
    reads: dict[int, int] = {}
    read = CUETrack.read

    def record(track: CUETrack, size: int = -1) -> bytes:
        block = read(track, size)
        reads[track.number] = reads.get(track.number, 0) + len(block)
        return block

    monkeypatch.setattr(CUETrack, 'read', record)
    with select_hashes(('sha256',)):
        assert hashes['sha256'] == hashlib.sha256(data + audio).hexdigest()
        assert hashes.components['track01']['sha256'] == hashlib.sha256(data).hexdigest()
        assert hashes.components['track02']['sha256'] == hashlib.sha256(audio).hexdigest()
    assert reads == {1: len(data), 2: len(audio)}


def test_cue_udf_and_unknown_tracks(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Data tracks MUST be exposed as UDF filesystems when they hold no ISO 9660 filesystem, and raw otherwise.'''
    udf = get_test_data('udf-102.img').read_bytes()
    path = _write_cue(tmp_path, udf)

    assert isinstance(GenericCUE(path)['track01'], UDFImage)

    _write_cue(tmp_path, bytes(0x800 * 4))

    assert isinstance(GenericCUE(path)['track01'], CUETrack)


def test_cue_gd_rom(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''CUE sheets with a high-density area MUST be detected as GD-ROMs with separate regions.'''
    path = _write_cue(tmp_path, get_test_data('iso9660-plain.iso').read_bytes(), high_density=True)
    rom = GenericCUE(path)

    assert rom.media is OpticalMedia.GD_ROM
    assert rom.disc_regions == {'single_density': (rom['track01'],), 'high_density': (rom['track02'],)}


def test_cue_long_cd(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''CUE sheets placing tracks past the start of the GD-ROM high-density area without marking it MUST be CD-ROMs.'''
    path = _write_cue(tmp_path, get_test_data('iso9660-plain.iso').read_bytes(), pregap='11:00:00')
    rom = GenericCUE(path)

    assert rom.media is OpticalMedia.CD
    assert rom.disc_regions == {'whole_disc': (rom['track01'], rom['track02'])}


def test_cue_specific_format_preferred(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''A CUE sheet matching a platform-specific format MUST NOT be detected as a generic one unless all results are requested.'''
    for suffix in ('.cue', '.bin'):
        shutil.copyfile(get_test_data(f'240pTestSuitePS1{suffix}'), tmp_path / f'240pTestSuitePS1{suffix}')

    path = tmp_path / '240pTestSuitePS1.cue'

    assert REGISTRY.detect_format(path) == [(PlayStationCUE, FormatMatch.FULL_MATCH)]
    assert (GenericCUE, FormatMatch.FULL_MATCH) in REGISTRY.detect_format(path, return_all=True)


def test_cue_invalid(tmp_path: Path) -> None:
    '''Files that are not usable CUE sheets MUST be rejected.'''
    path = tmp_path / 'broken.cue'
    path.write_text('FILE "missing.bin" BINARY\n  TRACK 01 MODE1/2048\n    INDEX 01 00:00:00\n')

    assert GenericCUE.file_match(path) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        GenericCUE(path)


@pytest.mark.parametrize('fixture, name, fmt, parser, label', (
    ('iso9660-plain.iso', 'image.iso', GenericISO9660, ISO9660Image, 'FRIT_ISO_TEST'),
    ('udf-102.img', 'image.img', GenericUDF, UDFImage, 'FRIT_UDF'),
    ('udf-102.img', 'image.iso', GenericUDF, UDFImage, 'FRIT_UDF'),
))
def test_filesystem_image(
    fixture: str, name: str, fmt: type[GenericISO9660 | GenericUDF], parser: type[ISO9660Image | UDFImage], label: str,
    get_test_data: Callable[[str], Path], tmp_path: Path,
) -> None:
    '''Filesystem images matching no other format MUST be detected and expose their filesystem as track 1.'''
    path = tmp_path / name
    shutil.copyfile(get_test_data(fixture), path)

    assert REGISTRY.detect_format(path) == [(fmt, FormatMatch.FULL_MATCH)]

    rom = fmt(path)

    assert isinstance(rom['track01'], parser)
    assert isinstance(rom.filesystem, ROMFSDir)
    assert rom['fs0'] is rom.filesystem is rom['track01']
    assert rom.disc_regions == {'whole_disc': (rom['track01'],)}
    assert rom.serial is None
    assert rom.media is ROMMedia.UNKNOWN
    assert rom.info['volume_label'] == label
    rom['raw'].seek(0)
    assert rom['raw'].read() == path.read_bytes()
    rom['data'].seek(0)
    assert rom['data'].read() == path.read_bytes()
    check_bare_image_ids(fmt, tmp_path, path.read_bytes())


def test_filesystem_image_structure_match(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Filesystem images MUST match on structure alone when their extension is not one of the format's, including opened files.'''
    path = tmp_path / 'image.bin'
    shutil.copyfile(get_test_data('iso9660-plain.iso'), path)

    assert GenericISO9660.file_match(path) is FormatMatch.STRUCTURE_MATCH
    with open_file(path) as opened:
        assert GenericISO9660.file_match(opened) is FormatMatch.STRUCTURE_MATCH
    with open_file(tmp_path / 'image.bin') as opened:
        assert GenericCUE.file_match(opened) is FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('fmt', (GenericISO9660, GenericUDF))
def test_filesystem_image_invalid(fmt: type[GenericISO9660 | GenericUDF], tmp_path: Path) -> None:
    '''Images without the format's filesystem MUST be rejected.'''
    path = tmp_path / 'image.iso'
    path.write_bytes(bytes(0x800 * 32))

    assert fmt.file_match(path) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        fmt(path)


def test_no_filesystem_detected(tmp_path: Path) -> None:
    '''Files matching no format, including the fallbacks, MUST NOT be detected.'''
    path = tmp_path / 'image.iso'
    path.write_bytes(bytes(0x800 * 32))

    assert REGISTRY.detect_format(path) == []


def test_undetectable_archive(tmp_path: Path) -> None:
    '''Archives MUST be reported as undetectable rather than checked as a whole.'''
    archive = tmp_path / 'image.zip'
    shutil.make_archive(str(tmp_path / 'image'), 'zip', tmp_path, '.')

    assert GenericISO9660.file_match(archive) is FormatMatch.UNDETECTABLE
    assert GenericCUE.file_match(archive) is FormatMatch.UNDETECTABLE
    assert GenericCUE._match_format(archive) is FormatMatch.UNDETECTABLE
    assert GenericCCD._match_format(archive) is FormatMatch.UNDETECTABLE
    assert GenericMDS._match_format(archive) is FormatMatch.UNDETECTABLE


@pytest.mark.parametrize('size, expected', (
    (OPTICAL_MEDIA_TYPES[OpticalMedia.CD].max_size, ROMMedia.UNKNOWN),
    (OPTICAL_MEDIA_TYPES[OpticalMedia.CD].max_size + 1, OpticalMedia.DVD_5),
    (OPTICAL_MEDIA_TYPES[OpticalMedia.DVD_5].max_size + 1, OpticalMedia.DVD_9),
    (OPTICAL_MEDIA_TYPES[OpticalMedia.DVD_9].max_size + 1, OpticalMedia.BD_SL),
    (OPTICAL_MEDIA_TYPES[OpticalMedia.BD_SL].max_size + 1, OpticalMedia.BD_DL),
    (OPTICAL_MEDIA_TYPES[OpticalMedia.BD_DL].max_size + 1, ROMMedia.UNKNOWN),
))
def test_image_media(size: int, expected: OpticalMedia | ROMMedia) -> None:
    '''Filesystem images MUST report the smallest DVD-ROM or BD-ROM they fit on, and UNKNOWN when ambiguous or too large.'''
    assert image_media(size) is expected


def _copy(get_test_data: Callable[[str], Path], tmp_path: Path, fixture: str, name: str) -> Path:
    path = tmp_path / name
    shutil.copyfile(get_test_data(fixture), path)
    return path


def test_chd_cd(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''CD CHD files matching no other format MUST be detected and expose their tracks.'''
    path = _copy(get_test_data, tmp_path, 'chd-cd.chd', 'disc.chd')

    assert REGISTRY.detect_format(path) == [(GenericCHD, FormatMatch.FULL_MATCH)]

    rom = GenericCHD(path)

    assert rom.media is OpticalMedia.CD
    assert rom.serial is None
    assert rom.info['tracks'] == 3
    assert all(isinstance(rom[f'track{n:02}'], CUETrack) for n in (2, 3))
    assert rom.disc_regions == {'whole_disc': (rom['track01'], rom['track02'], rom['track03'])}
    assert 'file01' not in rom
    rom['raw'].seek(0)
    assert rom['raw'].read() == path.read_bytes()
    assert tuple((view.name, view.role, view.part) for view in rom.match_views) == (
        ('disc.chd', ROMViewRole.STORED, 'raw'),
        ('track01.bin', ROMViewRole.DERIVED, None),
        ('track02.bin', ROMViewRole.DERIVED, None),
        ('track03.bin', ROMViewRole.DERIVED, None),
    )
    rom['data'].seek(0)
    assert b''.join(view.data.read() for view in rom.match_views[1:]) == rom['data'].read()
    files = canonical_files(rom)
    assert files is not None
    # The SHA-1 digests of the original tracks, from tests/data/chd.md. That of track 2 leaves out its pregap.
    files[' (Track 2).bin'] = files[' (Track 2).bin'][5 * AUDIO_SECTOR:]
    assert {name: hashlib.sha1(data, usedforsecurity=False).hexdigest() for name, data in files.items()} == {
        ' (Track 1).bin': TRACK1_SHA1, ' (Track 2).bin': TRACK2_SHA1, ' (Track 3).bin': TRACK3_SHA1,
    }
    assert rom.canonical_data is not None and rom.canonical_data.sheets == ('.cue',)
    assert rom.match_unreproducible == frozenset({'.cue', '.gdi'})
    assert rom.hashes['retroachievements_hash'] == 'Not Supported'
    check_libretro_id(rom, retroarch_chd_crc([('MODE1', files[' (Track 1).bin']), ('AUDIO', files[' (Track 3).bin'])]))


def test_chd_gd_rom(get_test_data: Callable[[str], Path]) -> None:
    '''GD-ROM CHD files MUST be reported as GD-ROMs with separate regions, and a specific format MUST be preferred.'''
    path = get_test_data('dreamcast-synthetic.chd')

    assert REGISTRY.detect_format(path) == [(DreamcastCHD, FormatMatch.FULL_MATCH)]

    rom = GenericCHD(path)

    assert rom.media is OpticalMedia.GD_ROM
    assert set(rom.disc_regions) == {'single_density', 'high_density'}
    assert rom.disc_regions['high_density']
    assert rom.canonical_data is not None and rom.canonical_data.sheets == ('.gdi',)


def test_chd_specific_format_preferred(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''A CHD file matching a platform-specific format MUST NOT be detected as a generic one.'''
    path = _copy(get_test_data, tmp_path, '240pTestSuitePS1.chd', 'disc.chd')

    assert REGISTRY.detect_format(path) == [(PlayStationCHD, FormatMatch.FULL_MATCH)]
    assert isinstance(GenericCHD(path)['track01'], ISO9660Image)


def test_chd_dvd(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''DVD CHD files MUST be detected, exposing their data as track 1 when it holds no filesystem.'''
    path = _copy(get_test_data, tmp_path, 'chd-dvd-zlib.chd', 'disc.chd')

    assert REGISTRY.detect_format(path) == [(GenericCHD, FormatMatch.FULL_MATCH)]

    rom = GenericCHD(path)

    assert rom.media is ROMMedia.UNKNOWN
    assert rom.info['tracks'] == 1
    assert rom.disc_regions == {'whole_disc': (rom['track01'],)}
    rom['track01'].seek(0)
    rom['data'].seek(0)
    assert rom['track01'].read() == rom['data'].read()
    rom['data'].seek(0)
    # The SHA-1 digest of the original image, from tests/data/chd.md.
    data = (canonical_files(rom) or {})['.iso']
    assert hashlib.sha1(data, usedforsecurity=False).hexdigest() == '0bf2ac64efe992e8a45836941c11a0aecd8eb89f'  # pragma: allowlist secret
    check_libretro_id(rom, retroarch_chd_crc([('DVD', data)]))
    assert rom['data'].size % 0x800 == 0
    assert 'fs0' not in rom
    assert tuple((view.role, view.part) for view in rom.match_views) == (
        (ROMViewRole.STORED, 'raw'),
        (ROMViewRole.DERIVED, 'data'),
    )
    assert rom.match_unreproducible == frozenset()


@pytest.mark.parametrize('kind', ('cue', 'chd-cd', 'chd-dvd'))
def test_libretro_serial(kind: str, tmp_path: Path) -> None:
    '''BIN/CUE and CHD images MUST be identified by the serial number that RetroArch detects, although the platform is unknown.'''
    contents = bytearray(0x800 * 32)
    contents[0x8008:0x8010] = b'PSP GAME'
    contents[0x8373:0x837d] = b'ULUS-99999'
    data = bytes(contents)
    rom: GenericCUE | GenericCHD
    if kind == 'cue':
        rom = GenericCUE(_write_cue(tmp_path, data, name='Game (Disc 2).cue'))
    else:
        path = tmp_path / 'Game (Disc 2).chd'
        path.write_bytes(chd(data, cd=kind == 'chd-cd'))
        rom = GenericCHD(path)

    serial = retroarch_serial(data, rom.path.name)
    assert serial == 'ULUS-99999-1'
    assert rom.serial is None
    check_libretro_id(rom, f'{serial}|serial')


@pytest.mark.parametrize('fixture', ('chd-hard-disk.chd', 'chd-laserdisc.chd', 'chd-raw.chd'))
def test_chd_without_tracks_libretro_id(fixture: str, get_test_data: Callable[[str], Path]) -> None:
    '''CHD files without tracks MUST NOT have a libretro ID, as chdstream_open() in RetroArch fails to open a track of them.'''
    check_libretro_id(GenericCHD(get_test_data(fixture)), None)


@pytest.mark.parametrize('fixture, expected', (
    ('iso9660-plain.iso', ISO9660Image),
    ('udf-102.img', UDFImage),
    (None, None),
))
def test_image_filesystem(fixture: str | None, expected: type | None, get_test_data: Callable[[str], Path]) -> None:
    '''Images of 2048-byte sectors MUST be exposed as their UDF or ISO 9660 filesystem, if any.'''
    data = BytesIO(bytes(0x800 * 32) if fixture is None else get_test_data(fixture).read_bytes())
    result = _image_filesystem(data)

    assert (result is None) if expected is None else isinstance(result, expected)


@pytest.mark.parametrize('fixture, name, expected', (
    ('chd-dvd-child.chd', 'child.chd', 'INVALID'),
    ('iso9660-plain.iso', 'image.chd', 'BAD_STRUCTURE'),
))
def test_chd_invalid(fixture: str, name: str, expected: str, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Non-CHD files and CHDs with missing parents MUST be rejected.'''
    path = _copy(get_test_data, tmp_path, fixture, name)

    assert GenericCHD.file_match(path) is FormatMatch[expected]
    with pytest.raises(InvalidFormat):
        GenericCHD(path)


def test_chd_structure_match(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''CHD files MUST match on structure alone without the extension, including opened files, and archives MUST be undetectable.'''
    path = _copy(get_test_data, tmp_path, 'chd-cd.chd', 'disc.bin')

    assert GenericCHD.file_match(path) is FormatMatch.STRUCTURE_MATCH
    with open_file(path) as opened:
        assert GenericCHD.file_match(opened) is FormatMatch.STRUCTURE_MATCH

    shutil.make_archive(str(tmp_path / 'disc'), 'zip', tmp_path, 'disc.bin')
    assert GenericCHD._match_format(tmp_path / 'disc.zip') is FormatMatch.UNDETECTABLE


def test_cue_filesystem_numbering(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Filesystem parts MUST skip raw tracks and follow the order of recognized data tracks.'''
    (tmp_path / 'unknown.bin').write_bytes(bytes(4 * 0x800))
    (tmp_path / 'iso.bin').write_bytes(get_test_data('iso9660-plain.iso').read_bytes())
    (tmp_path / 'udf.bin').write_bytes(get_test_data('udf-102.img').read_bytes())
    path = tmp_path / 'disc.cue'
    path.write_text(
        'FILE "unknown.bin" BINARY\n  TRACK 01 MODE1/2048\n    INDEX 01 00:00:00\n'
        'FILE "iso.bin" BINARY\n  TRACK 02 MODE1/2048\n    INDEX 01 00:00:00\n'
        'FILE "udf.bin" BINARY\n  TRACK 03 MODE1/2048\n    INDEX 01 00:00:00\n'
    )
    rom = GenericCUE(path)
    assert rom['fs0'] is rom['track02']
    assert rom['fs1'] is rom['track03']
    assert 'fs2' not in rom
    (tmp_path / 'iso.bin').write_bytes(bytes(4 * 0x800))
    (tmp_path / 'udf.bin').write_bytes(bytes(4 * 0x800))
    assert 'fs0' not in GenericCUE(path)


@pytest.mark.parametrize('fixture, parser', (('iso9660-plain.iso', ISO9660Image), ('udf-102.img', UDFImage)))
def test_chd_dvd_filesystem(get_test_data: Callable[[str], Path], tmp_path: Path, fixture: str, parser: type) -> None:
    '''DVD CHDs MUST expose recognized filesystems through fs0 and track01.'''
    data = get_test_data(fixture).read_bytes()
    path = tmp_path / 'disc.chd'
    path.write_bytes(build_legacy(
        4, hunk_bytes=0x800, logical_bytes=len(data), compression=0, metadata=[(b'DVD ', b'\0')],
        hunks=[LegacyHunk(kind=2, data=data[start:start + 0x800], no_crc=True) for start in range(0, len(data), 0x800)],
    ))
    rom = GenericCHD(path)
    assert isinstance(rom['fs0'], parser)
    assert rom['fs0'] is rom['track01']
    target = tmp_path / 'export.iso'
    (GenericISO9660 if parser is ISO9660Image else GenericUDF).convert(rom, target)
    assert target.read_bytes() == data
    assert 'fs1' not in rom


def _mode1_raw(iso: bytes) -> bytes:
    '''The raw Mode 1 sectors (ECMA-130 section 14) holding `iso`, with zero sector headers after the sync pattern.'''
    sync = b'\x00' + b'\xff' * 10 + b'\x00'
    return b''.join(sync + b'\x00\x02\x00\x01' + iso[offset:offset + 2048] + bytes(288) for offset in range(0, len(iso), 2048))


def _write_raw_cue(tmp_path: Path, iso: bytes) -> Path:
    (tmp_path / 'data.bin').write_bytes(_mode1_raw(iso))
    (tmp_path / 'audio.bin').write_bytes(bytes(AUDIO_SECTOR * 4))
    path = tmp_path / 'disc.cue'
    path.write_text(
        'FILE "data.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'
        'FILE "audio.bin" BINARY\n  TRACK 02 AUDIO\n    INDEX 01 00:00:00\n'
    )
    return path


def test_ccd_mds(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''CloneCD and MDS/MDF images matching no other format describe the same disc as their BIN/CUE image.'''
    cue = _write_raw_cue(tmp_path, get_test_data('iso9660-plain.iso').read_bytes())
    check_descriptor_formats(cue, GenericCUE, GenericCCD, GenericMDS, nrg_format=GenericNRG, toc_format=GenericTOC)

    rom = GenericCCD(tmp_path / 'disc.ccd')
    assert REGISTRY.detect_format(tmp_path / 'disc.ccd') == [(GenericCCD, FormatMatch.FULL_MATCH)]
    assert REGISTRY.detect_format(tmp_path / 'disc.mds') == [(GenericMDS, FormatMatch.FULL_MATCH)]
    assert rom.serial is None
    assert rom.disc_regions == {'whole_disc': (rom['track01'], rom['track02'])}
    assert rom['file01'].name == 'disc.img'


def test_secondary_paths(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''The secondary paths of descriptor images MUST be their data files and companion files, with `.` and `..` resolved.'''
    cue = _write_raw_cue(tmp_path, get_test_data('iso9660-plain.iso').read_bytes())
    tracks = tracks_from_cue(cue)
    ccd = write_ccd(tmp_path, tracks, name='clone')
    sectors = (tmp_path / 'clone.img').stat().st_size // 2352
    write_ccd(tmp_path, tracks, name='clone', sub=bytes(sectors * 96))
    mds = write_mds(tmp_path, tracks, name='alcohol')
    toc = write_toc(tmp_path, tracks, name='cdrdao')
    sub = tmp_path / 'sub'
    sub.mkdir()
    dotted = sub / 'dotted.cue'
    dotted.write_text(cue.read_text().replace('"data.bin"', '"./../data.bin"').replace('"audio.bin"', '"../sub/../audio.bin"'))

    for rom, expected in (
        (GenericCUE(cue), ('data.bin', 'audio.bin')),
        (GenericCCD(ccd), ('clone.img', 'clone.sub')),
        (GenericMDS(mds), ('alcohol.mdf',)),
        (GenericTOC(toc), ('cdrdao.bin',)),
        (GenericCUE(dotted), ('data.bin', 'audio.bin')),
    ):
        assert rom.primary_path == rom.path
        assert rom.secondary_paths == tuple(tmp_path / name for name in expected)


def test_mds_dvd(get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''MDS files recording a DVD are DVD-ROMs, with the layer count estimated from their size.'''
    udf = get_test_data('udf-102.img').read_bytes()
    path = write_mds(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=udf, lba=0, sector_size=2048),), dvd=True)
    rom = GenericMDS(path)

    assert rom.media is OpticalMedia.DVD_5
    assert isinstance(rom['track01'], UDFImage)

    media = type(OPTICAL_MEDIA_TYPES[OpticalMedia.DVD_5])
    monkeypatch.setattr(
        'frit.core.formats.fallback.disc.OPTICAL_MEDIA_TYPES',
        OPTICAL_MEDIA_TYPES | {OpticalMedia.DVD_5: media(max_size=len(udf) - 1, sector_size=2048)},
    )
    assert rom.media is OpticalMedia.DVD_9


def test_ccd_mds_invalid(tmp_path: Path) -> None:
    for name in ('disc.ccd', 'disc.mds'):
        path = tmp_path / name
        path.write_bytes(b'not a disc image')
        fmt = GenericCCD if name.endswith('.ccd') else GenericMDS

        assert fmt.file_match(path) is FormatMatch.BAD_STRUCTURE
        with open_file(path) as opened:
            assert fmt.file_match(opened) is FormatMatch.BAD_STRUCTURE
        with pytest.raises(InvalidFormat):
            fmt(path)


def test_descriptor_image_base(tmp_path: Path) -> None:
    '''The shared base class of GenericCCD and GenericMDS does not load images itself.'''
    path = tmp_path / 'disc.ccd'
    path.write_bytes(b'')

    with open_file(path) as opened, pytest.raises(NotImplementedError):
        _GenericDescriptorImage._load(opened)


@pytest.mark.parametrize('name', ('chd-raw.chd', 'chd-hard-disk.chd', 'chd-laserdisc.chd'))
def test_chd_without_canonical_data(name: str, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''CHD files that do not hold a disc image MUST NOT have canonical data.'''
    assert GenericCHD(_copy(get_test_data, tmp_path, name, 'disc.chd')).canonical_data is None
