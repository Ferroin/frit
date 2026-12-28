# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.rom.optical.base

   The CUE sheets used here follow the CUE sheet syntax described by the CDRWIN user guide, as for
   tests/core/rom/optical/test_cue.py, and the GDI sheets the syntax described for tests/core/rom/optical/test_gdi.py. The CHD cases
   reuse the CHD test data described in tests/data/chd.md and tests/data/dreamcast.md. ISO images are sequences of
   2048-byte sectors holding only the user data of each sector of a data track, as written by `chdman extractcd` and
   other ripping tools for single-track discs. CloneCD and MDS/MDF images are written as described in
   tests/disc_descriptors.py.'''

from typing import TYPE_CHECKING
lazy import gzip
lazy import shutil

lazy from zipfile import ZipFile

import pytest

from frit.core.rom.optical.cue import CUETrackType
lazy from frit.core.file import open_file
lazy from frit.core.formats.fallback.disc import GenericCHD
lazy from frit.core.formats.media.cd import AudioCDCHD
lazy from frit.core.rom.optical.base import MAX_CUE_SIZE, SiblingFiles, load_ccd, load_chd, load_cue, load_gdi, load_iso, load_mds, load_toc
lazy from frit.core.rom.optical.chd.codec import CD_FRAME_SIZE
lazy from frit.core.rom.optical.subchannel import channels_to_interleaved, interleaved_channel, q_crc, q_frame, sbi_data
lazy from tests.core.rom.optical.chd.builder import build_legacy, cht2, compressed_hunk
lazy from tests.disc_descriptors import DescriptorTrack, write_ccd, write_mds

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

_SECTOR: Final = 2352
_CUE: Final = 'FILE "{name}" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'


def test_sibling_files(tmp_path: Path) -> None:
    '''Files next to a CUE sheet are opened on first use, and kept in that order.'''
    (tmp_path / 'b.bin').write_bytes(b'b')
    (tmp_path / 'a.bin').write_bytes(b'a')
    files = SiblingFiles(tmp_path)

    assert len(files) == 0
    assert files['b.bin'].read() == b'b'
    assert files['a.bin'] is files['a.bin']
    assert list(files) == ['b.bin', 'a.bin']
    assert len(files) == 2
    assert files.path('a.bin') == tmp_path / 'a.bin'

    with pytest.raises(KeyError):
        files['missing.bin']


def test_sibling_files_skip_container_formats(tmp_path: Path) -> None:
    '''Sibling files MUST be opened with the excluded container formats, which MUST be inherited by sheets.'''
    compressed = gzip.compress(b'b')
    (tmp_path / 'b.bin.gz').write_bytes(compressed)

    assert SiblingFiles(tmp_path)['b.bin.gz'].read() == b'b'
    assert SiblingFiles(tmp_path, ('gzip',))['b.bin.gz'].read() == compressed

    (tmp_path / 'disc.bin.gz').write_bytes(gzip.compress(b'\x01' * _SECTOR))
    cue = tmp_path / 'disc.cue'
    cue.write_text(_CUE.format(name='disc.bin.gz'))

    with open_file(cue) as opened:
        track = load_cue(opened).files['disc.bin.gz']
        track.seek(0)
        assert track.read() == b'\x01' * _SECTOR

    # Read without decompression, the track is no longer a whole number of sectors.
    with open_file(cue, skip_container_formats=('gzip',)) as opened, pytest.raises(ValueError, match='not aligned'):
        load_cue(opened)


def test_load_cue(tmp_path: Path) -> None:
    (tmp_path / 'disc.bin').write_bytes(b'\x01' * _SECTOR)
    cue = tmp_path / 'disc.cue'
    cue.write_text(_CUE.format(name='disc.bin'))

    with open_file(cue) as opened:
        source = load_cue(opened)

        assert source.raw.read() == cue.read_bytes()
        assert list(source.files) == ['disc.bin']
        assert source.separate_files
        assert [track.number for track in source.tracks] == [1]
        assert source.libretro_source == str(tmp_path / 'disc.bin')
        assert source.lbas == (0,)


def test_load_cue_latin1(tmp_path: Path) -> None:
    (tmp_path / 'd\xe9j\xe0.bin').write_bytes(bytes(_SECTOR))
    cue = tmp_path / 'latin1.cue'
    cue.write_bytes(_CUE.format(name='d\xe9j\xe0.bin').encode('latin-1'))

    with open_file(cue) as opened:
        assert list(load_cue(opened).files) == ['d\xe9j\xe0.bin']


def test_load_cue_in_archive(tmp_path: Path) -> None:
    '''BIN files are found next to the CUE sheet within an archive.'''
    archive = tmp_path / 'disc.zip'

    with ZipFile(archive, 'w') as zf:
        zf.writestr('dir/disc.cue', _CUE.format(name='disc.bin'))
        zf.writestr('dir/disc.bin', b'\x02' * _SECTOR)

    with open_file(archive / 'dir' / 'disc.cue') as opened:
        data = load_cue(opened).files['disc.bin']
        data.seek(0)
        assert data.read() == b'\x02' * _SECTOR


def test_load_cue_too_large(tmp_path: Path) -> None:
    cue = tmp_path / 'large.cue'
    cue.write_bytes(_CUE.format(name='disc.bin').encode().ljust(MAX_CUE_SIZE + 1, b'\n'))

    with open_file(cue) as opened, pytest.raises(ValueError, match='too large'):
        load_cue(opened)


@pytest.mark.parametrize('suffix', ('ccd', 'cue', 'gdi', 'toc'))
def test_load_sheet_null_byte(suffix: str, tmp_path: Path) -> None:
    '''Sheets containing a null byte are rejected even when they are not valid UTF-8.'''
    (tmp_path / 'disc.img').write_bytes(bytes(_SECTOR))
    loaders = {'ccd': load_ccd, 'cue': load_cue, 'gdi': load_gdi, 'toc': load_toc}
    sheet = tmp_path / f'disc.{suffix}'
    sheet.write_bytes(b'\xff\0')

    with open_file(sheet) as opened, pytest.raises(ValueError, match='null byte'):
        loaders[suffix](opened)


def test_load_chd(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    path = tmp_path / 'cd.chd'
    shutil.copyfile(get_test_data('chd-cd.chd'), path)

    with open_file(path) as opened:
        source = load_chd(opened)

        assert source.raw.read() == path.read_bytes()
        assert not source.separate_files
        assert len(source.files) == len(source.tracks)
        assert source.libretro_source == str(path)
        assert len(source.lbas) == len(source.tracks)
        assert (source.exact, source.sheet) == (True, '.cue')

    with open_file(path) as opened, pytest.raises(ValueError, match='does not contain a GD-ROM'):
        load_chd(opened, gd_rom=True)


@pytest.mark.romtest
def test_load_gd_rom_chd(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    path = tmp_path / 'gd.chd'
    shutil.copyfile(get_test_data('dreamcast-synthetic.chd'), path)

    with open_file(path) as opened:
        source = load_chd(opened, gd_rom=True)

        assert [track.number for track in source.tracks] == [1, 2, 3, 4, 5]
        assert source.lbas == (0, 20, 45000, 45020, 45024)
        assert (source.exact, source.sheet) == (True, '.gdi')

    with open_file(path) as opened, pytest.raises(ValueError, match='does not contain a CD'):
        load_chd(opened)


@pytest.mark.parametrize(('pregap_type', 'exact'), (('VAUDIO', True), ('VMODE1', False), ('AUDIO', True)))
def test_load_chd_pregap(pregap_type: str, exact: bool, tmp_path: Path) -> None:
    '''An image MUST NOT be exact if a pregap stored in it is dropped, as an audio track cannot hold one of data.'''
    data = bytes(CD_FRAME_SIZE * 8)
    path = tmp_path / 'disc.chd'
    path.write_bytes(build_legacy(4, hunk_bytes=len(data), hunks=(compressed_hunk(data),), metadata=(
        cht2(1, 'AUDIO', 4), cht2(2, 'AUDIO', 4, pregap=2, pgtype=pregap_type),
    )))

    with open_file(path) as opened:
        assert load_chd(opened).exact is exact

    assert (GenericCHD(path).canonical_data is not None) is exact
    assert (AudioCDCHD(path).canonical_data is not None) is exact


def test_load_gdi(tmp_path: Path) -> None:
    '''RetroArch reads the serial number from the first track of a GDI sheet that is not an audio track.'''
    (tmp_path / 'track01.raw').write_bytes(b'\x01' * _SECTOR)
    (tmp_path / 'track02.bin').write_bytes(b'\x02' * _SECTOR)
    gdi = tmp_path / 'disc.gdi'
    gdi.write_text('2\n1 0 0 2352 track01.raw 0\n2 45000 4 2352 track02.bin 0\n')

    with open_file(gdi) as opened:
        source = load_gdi(opened)

        assert source.raw.read() == gdi.read_bytes()
        assert list(source.files) == ['track01.raw', 'track02.bin']
        assert source.separate_files
        assert [track.number for track in source.tracks] == [1, 2]
        assert source.lbas == (0, 45000)
        assert source.libretro_source == str(tmp_path / 'track02.bin')

    gdi.write_text('1\n1 0 0 2352 track01.raw 0\n')

    with open_file(gdi) as opened:
        assert load_gdi(opened).libretro_source == str(tmp_path / 'track01.raw')

    gdi.write_bytes(b'1\n1 0 0 2352 track01.raw 0\n'.ljust(MAX_CUE_SIZE + 1, b'\n'))

    with open_file(gdi) as opened, pytest.raises(ValueError, match='too large to be a GDI sheet'):
        load_gdi(opened)


def test_load_chd_rejects_other_files(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    dvd = tmp_path / 'dvd.chd'
    shutil.copyfile(get_test_data('chd-dvd-zlib.chd'), dvd)
    other = tmp_path / 'other.chd'
    other.write_bytes(b'not a CHD file')

    with open_file(dvd) as opened, pytest.raises(ValueError, match='does not contain a CD'):
        load_chd(opened)

    with open_file(other) as opened, pytest.raises(ValueError, match='not a CHD file'):
        load_chd(opened)


def test_load_iso(tmp_path: Path) -> None:
    path = tmp_path / 'disc.iso'
    data = bytes(range(256)) * 16
    path.write_bytes(data)

    with open_file(path) as opened:
        source = load_iso(opened, track_type=CUETrackType.MODE1_2048)

        assert source.raw.read() == data
        assert list(source.files) == ['disc.iso']
        assert not source.separate_files
        assert source.libretro_source == str(path)
        assert source.lbas == (0,)
        assert len(source.tracks) == 1

        track = source.tracks[0]
        assert track.number == 1
        assert track.track_type is CUETrackType.MODE1_2048
        assert track.file_name == 'disc.iso'
        assert track.read() == data


@pytest.mark.parametrize('size', (0, 0x7ff, 0x801, 2352))
def test_load_iso_partial_sectors(size: int, tmp_path: Path) -> None:
    path = tmp_path / 'disc.iso'
    path.write_bytes(bytes(size))

    with open_file(path) as opened, pytest.raises(ValueError, match='whole number of 2048-byte sectors'):
        load_iso(opened, track_type=CUETrackType.MODE2_2048)


@pytest.mark.parametrize('track_type', (CUETrackType.MODE1_2352, CUETrackType.MODE2_2336, CUETrackType.AUDIO))
def test_load_iso_rejects_raw_track_types(track_type: CUETrackType, tmp_path: Path) -> None:
    path = tmp_path / 'disc.iso'
    path.write_bytes(bytes(0x800))

    with open_file(path) as opened, pytest.raises(ValueError, match='cannot be stored in ISO images'):
        load_iso(opened, track_type=track_type)


def test_load_ccd(tmp_path: Path) -> None:
    '''The IMG file next to the CCD file holds the tracks, and is the only file of the source.'''
    data = b'\x01' * _SECTOR * 2
    ccd = write_ccd(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=data, lba=0),), sub=bytes(96 * 2))

    with open_file(ccd) as opened:
        source = load_ccd(opened)
        assert source.raw.read() == ccd.read_bytes()
        assert list(source.files) == ['disc.img']
        assert source.separate_files is True
        assert source.lbas == (0,)
        assert source.dvd is False
        assert source.libretro_source == str(ccd)
        source.tracks[0].seek(0)
        assert source.tracks[0].read() == data


def test_load_ccd_subchannel(tmp_path: Path) -> None:
    '''The SUB file MUST be attached to each track, from its stored pregap, in the interleaved form.'''
    sub = bytes(range(256)) * 3
    ccd = write_ccd(tmp_path, (
        DescriptorTrack(number=1, mode='MODE1', data=b'\x01' * _SECTOR, lba=0),
        DescriptorTrack(number=2, mode='AUDIO', data=bytes(_SECTOR), lba=2, pregap=1),
    ), sub=sub[:96 * 3])

    with open_file(ccd) as opened:
        source = load_ccd(opened)
        assert list(source.auxiliary_files) == ['disc.sub']
        subchannels = [track.subchannel for track in source.tracks]
        assert subchannels[0] is not None and subchannels[1] is not None
        assert subchannels[0].read() == channels_to_interleaved(sub[:96])
        assert subchannels[1].read() == channels_to_interleaved(sub[96:96 * 3])

    (tmp_path / 'disc.sub').write_bytes(sub[:96 * 2])
    with open_file(ccd) as opened, pytest.raises(ValueError, match='outside the SUB file'):
        load_ccd(opened)


def test_load_cue_sbi(tmp_path: Path) -> None:
    '''An SBI file named after the CUE sheet MUST be recorded and its Q frames applied to synthesized subchannels.'''
    (tmp_path / 'disc.bin').write_bytes(bytes(_SECTOR * 3))
    cue = tmp_path / 'disc.cue'
    cue.write_text('FILE "disc.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'
                   '  TRACK 02 AUDIO\n    INDEX 00 00:00:01\n    INDEX 01 00:00:02\n')

    with open_file(cue) as opened:
        assert all(track.subchannel is None for track in load_cue(opened).tracks)

    replaced = bytes(range(10))
    (tmp_path / 'disc.sbi').write_bytes(sbi_data({2: replaced}))
    with open_file(cue) as opened:
        source = load_cue(opened)
        assert list(source.auxiliary_files) == ['disc.sbi']
        first, second = source.tracks
        assert first.subchannel is not None and second.subchannel is not None
        assert interleaved_channel(first.subchannel.read(), 1) == q_frame(control=4, track=1, index=1, relative=0, absolute=0)
        q = interleaved_channel(second.subchannel.read(), 1)
        assert q[:12] == q_frame(control=0, track=2, index=0, relative=-1, absolute=1)
        assert q[12:22] == replaced
        assert q[22:] == bytes(value ^ 0xFF for value in q_crc(replaced))

    # Files without raw sectors have no subchannel data.
    (tmp_path / 'disc.wav').write_bytes(bytes(_SECTOR))
    wave = tmp_path / 'wave.cue'
    wave.write_text('FILE "disc.wav" WAVE\n  TRACK 01 AUDIO\n    INDEX 01 00:00:00\n')
    (tmp_path / 'wave.sbi').write_bytes(sbi_data({}))
    with open_file(wave) as opened:
        source = load_cue(opened)
        assert not source.auxiliary_files
        assert source.tracks[0].subchannel is None

    (tmp_path / 'disc.sbi').write_bytes(b'SBI\0' + bytes((0, 2, 0, 2, 0, 0, 0)))
    with open_file(cue) as opened, pytest.raises(NotImplementedError):
        load_cue(opened)


def test_load_ccd_latin1(tmp_path: Path) -> None:
    ccd = write_ccd(tmp_path, (DescriptorTrack(number=1, mode='AUDIO', data=bytes(_SECTOR), lba=0),))
    ccd.write_bytes(ccd.read_bytes() + b'; caf\xe9\r\n')

    with open_file(ccd) as opened:
        assert load_ccd(opened).tracks[0].track_type is CUETrackType.AUDIO


def test_load_ccd_invalid(tmp_path: Path) -> None:
    ccd = tmp_path / 'disc.ccd'
    ccd.write_bytes(b'[CloneCD]\n')

    with open_file(ccd) as opened, pytest.raises(KeyError):
        load_ccd(opened)

    (tmp_path / 'disc.img').write_bytes(b'')
    with open_file(ccd) as opened, pytest.raises(ValueError, match='no tracks'):
        load_ccd(opened)

    ccd.write_bytes(bytes(MAX_CUE_SIZE + 1))
    with open_file(ccd) as opened, pytest.raises(ValueError, match='too large'):
        load_ccd(opened)


def test_load_mds(tmp_path: Path) -> None:
    data = b'\x01' * _SECTOR * 2
    mds = write_mds(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=data, lba=0),))

    with open_file(mds) as opened:
        source = load_mds(opened)
        assert source.raw.read() == mds.read_bytes()
        assert list(source.files) == ['disc.mdf']
        assert source.separate_files is True
        assert source.dvd is False
        assert source.libretro_source == str(mds)

        with pytest.raises(ValueError, match='does not hold a DVD'):
            load_mds(opened, dvd=True)

        assert load_mds(opened, dvd=None).dvd is False


def test_load_mds_dvd(tmp_path: Path) -> None:
    mds = write_mds(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=bytes(4096), lba=0, sector_size=2048),), dvd=True)

    with open_file(mds) as opened:
        assert load_mds(opened, dvd=True).dvd is True
        assert load_mds(opened, dvd=None).dvd is True

        with pytest.raises(ValueError, match='does not hold a CD'):
            load_mds(opened)


def test_load_mds_invalid(tmp_path: Path) -> None:
    path = tmp_path / 'disc.mds'
    path.write_bytes(b'not an MDS file')

    with open_file(path) as opened, pytest.raises(ValueError, match='not an MDS file'):
        load_mds(opened)
