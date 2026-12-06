# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.rom.optical.mds

   MDS files have no published specification. The files used here follow the structures and constants documented
   by libMirage (images/image-mds/image-mds.h), and the track modes it reads (images/image-mds/parser.c), as written
   by tests/disc_descriptors.py.'''

import struct

from typing import TYPE_CHECKING
lazy from io import BytesIO

import pytest

from frit.core.rom.optical.cue import CUETrack, CUETrackType
from tests.disc_descriptors import RAW_SECTOR, SUBCODE_SIZE, DescriptorTrack, write_mds
lazy from frit.core.rom.optical.chd import _native
lazy from frit.core.rom.optical.mds import InterleavedTrack, MDSDescriptor
lazy from tests.helpers import LockCheckedStream

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_DATA: Final = bytes(range(256)) * (RAW_SECTOR * 4 // 256) + bytes(range(RAW_SECTOR * 4 % 256))
_AUDIO: Final = b'\x33' * RAW_SECTOR * 2


def _files(tmp_path: Path, *names: str) -> dict[str, BytesIO]:
    return {name: BytesIO((tmp_path / name).read_bytes()) for name in names}


def _open(tmp_path: Path, mds: Path, data_file: str = 'disc.mdf') -> MDSDescriptor:
    return MDSDescriptor(BytesIO(mds.read_bytes()), files=_files(tmp_path, data_file), name=mds.name)


def _read(track: CUETrack) -> bytes:
    track.seek(0)
    return track.read()


def test_tracks(tmp_path: Path) -> None:
    '''Tracks are read from their start offset, for the length given by their extra block.'''
    mds = write_mds(tmp_path, (
        DescriptorTrack(number=1, mode='MODE1', data=_DATA, lba=0),
        DescriptorTrack(number=2, mode='AUDIO', data=_AUDIO, lba=6, pregap=2),
    ))
    descriptor = _open(tmp_path, mds)

    assert [track.track_type for track in descriptor.tracks] == [CUETrackType.MODE1_2352, CUETrackType.AUDIO]
    assert descriptor.lbas == (0, 6)
    assert descriptor.dvd is False
    assert descriptor.files_used == ('disc.mdf',)
    assert [_read(track) for track in descriptor.tracks] == [_DATA, _AUDIO]
    assert descriptor.tracks[0].file_name == 'disc.mdf'


@pytest.mark.parametrize(('mode', 'size', 'expected'), (
    (0xA9, RAW_SECTOR, CUETrackType.AUDIO),
    (0xAA, RAW_SECTOR, CUETrackType.MODE1_2352),
    (0xAA, 2048, CUETrackType.MODE1_2048),
    (0xAB, RAW_SECTOR, CUETrackType.MODE2_2352),
    (0xAB, 2336, CUETrackType.MODE2_2336),
    (0xAC, RAW_SECTOR, CUETrackType.MODE2_2352),
    (0xAC, 2048, CUETrackType.MODE2_2048),
    (0xAD, RAW_SECTOR, CUETrackType.MODE2_2352),
    (0xEC, RAW_SECTOR, CUETrackType.MODE2_2352),
    (0x02, RAW_SECTOR, CUETrackType.MODE1_2352),
))
def test_modes(tmp_path: Path, mode: int, size: int, expected: CUETrackType) -> None:
    '''The low bits of the track mode, ignoring bit 3, give the sector type, as libMirage reads them.'''
    mds = write_mds(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=bytes(size * 2), lba=0, sector_size=size),))
    data = bytearray(mds.read_bytes())
    data[0x58 + 24 + 3 * 80] = mode
    mds.write_bytes(data)

    assert _open(tmp_path, mds).tracks[0].track_type is expected


def test_cd_i(tmp_path: Path) -> None:
    mds = write_mds(tmp_path, (DescriptorTrack(number=1, mode='MODE2', data=_DATA, lba=0),), cd_i=True)

    assert _open(tmp_path, mds).tracks[0].track_type is CUETrackType.CDI_2352


def test_control(tmp_path: Path) -> None:
    '''The low four bits of the ADR/control byte of each track block MUST be read as the control field of the track.'''
    mds = write_mds(tmp_path, (
        DescriptorTrack(number=1, mode='MODE1', data=_DATA, lba=0),
        DescriptorTrack(number=2, mode='AUDIO', data=_DATA, lba=4, control=0xB),
    ))
    assert [track.control for track in _open(tmp_path, mds).tracks] == [4, 0xB]


def test_subchannel(tmp_path: Path) -> None:
    '''Interleaved subchannel data following each sector is left out of the track data.'''
    subcode = bytes(range(SUBCODE_SIZE)) * 4
    mds = write_mds(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=_DATA, lba=0, subcode=subcode),))
    track = _open(tmp_path, mds).tracks[0]

    assert isinstance(track, InterleavedTrack)
    assert track.size == len(_DATA)
    assert track.skip == SUBCODE_SIZE
    assert _read(track) == _DATA
    track.seek(RAW_SECTOR - 4)
    assert track.read(8) == _DATA[RAW_SECTOR - 4:RAW_SECTOR + 4]
    assert track.read_skipped(2) == subcode[:SUBCODE_SIZE * 2]
    assert track.read_skipped(10) == subcode
    assert track.subchannel is not None
    assert track.subchannel.read() == subcode


def test_subchannel_truncated(tmp_path: Path) -> None:
    mds = write_mds(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=_DATA, lba=0, subcode=bytes(SUBCODE_SIZE * 4)),))
    track = _open(tmp_path, mds).tracks[0]
    assert isinstance(track, InterleavedTrack)
    track._file = BytesIO(bytes(RAW_SECTOR))

    with pytest.raises(ValueError, match='Truncated'):
        _read(track)


def test_dvd(tmp_path: Path) -> None:
    '''DVD tracks have no extra block, and run to the end of the data file.'''
    data = bytes(range(256)) * 16
    mds = write_mds(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=data, lba=0, sector_size=2048),), dvd=True)
    descriptor = _open(tmp_path, mds)

    assert descriptor.dvd is True
    assert descriptor.tracks[0].track_type is CUETrackType.MODE1_2048
    assert _read(descriptor.tracks[0]) == data


@pytest.mark.parametrize(('data_file', 'wide', 'stored'), (
    ('*.mdf', False, 'disc.mdf'),
    ('*.dat', True, 'disc.dat'),
    ('other.mdf', False, 'other.mdf'),
    ('другой.mdf', True, 'другой.mdf'),
))
def test_file_names(tmp_path: Path, data_file: str, wide: bool, stored: str) -> None:
    '''`*.ext` names the file after the MDS file, and names may be stored as UTF-16.'''
    if not wide:
        mds = write_mds(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=_DATA, lba=0),), data_file=data_file)
    else:
        mds = write_mds(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=_DATA, lba=0),), data_file=data_file, wide=True)

    assert _open(tmp_path, mds, stored).files_used == (stored,)


def test_name_without_extension(tmp_path: Path) -> None:
    mds = write_mds(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=_DATA, lba=0),), name='disc')
    (tmp_path / 'disc.mdf').rename(tmp_path / 'image.mdf')

    descriptor = MDSDescriptor(BytesIO(mds.read_bytes()), files=_files(tmp_path, 'image.mdf'), name='image')
    assert descriptor.files_used == ('image.mdf',)


def _patch(mds: Path, offset: int, fmt: str, *values: int | bytes) -> None:
    data = bytearray(mds.read_bytes())
    struct.pack_into(fmt, data, offset, *values)
    mds.write_bytes(data)


_TRACK: Final = 0x58 + 24 + 3 * 80


@pytest.mark.parametrize(('offset', 'fmt', 'values', 'error', 'match'), (
    (0, '<16s', (b'MEDIA DESCRIPTO!',), ValueError, 'not an MDS file'),
    (0x10, '<B', (2,), NotImplementedError, 'version 2'),
    (0x12, '<H', (0x20,), NotImplementedError, 'medium type 0x20'),
    (0x14, '<H', (0,), ValueError, 'no sessions'),
    (0x50, '<I', (0x10_0000,), ValueError, 'session block lies outside'),
    (0x58 + 0x14, '<I', (0x10_0000,), ValueError, 'track block lies outside'),
    (0x58 + 0xA, '<B', (3,), ValueError, 'no tracks'),
    (_TRACK + 0x30, '<I', (2,), NotImplementedError, 'several data files'),
    (_TRACK + 0x1, '<B', (0x01,), NotImplementedError, 'subchannel mode 0x01'),
    (_TRACK + 0x10, '<H', (2000,), NotImplementedError, 'not supported'),
    (_TRACK + 0x34, '<I', (0x10_0000,), ValueError, 'footer lies outside'),
    (_TRACK + 0xC, '<I', (0x10_0000,), ValueError, 'extra block lies outside'),
    (_TRACK + 0x28, '<Q', (RAW_SECTOR,), ValueError, 'outside its data file'),
))
def test_invalid(tmp_path: Path, offset: int, fmt: str, values: tuple[int | bytes, ...], error: type[Exception], match: str) -> None:
    mds = write_mds(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=_DATA, lba=0),))
    _patch(mds, offset, fmt, *values)

    with pytest.raises(error, match=match):
        _open(tmp_path, mds)


def test_invalid_file_name(tmp_path: Path) -> None:
    mds = write_mds(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=_DATA, lba=0),), data_file='x')
    mds.write_bytes(mds.read_bytes()[:-2] + b'\0\0')

    with pytest.raises(ValueError, match='name is empty'):
        MDSDescriptor(BytesIO(mds.read_bytes()), files={}, name='disc.mds')

    _patch(mds, _TRACK + 80 + 8, '<I', 0x10_0000)
    with pytest.raises(ValueError, match='file name lies outside'):
        MDSDescriptor(BytesIO(mds.read_bytes()), files={}, name='disc.mds')


def test_unterminated_file_name(tmp_path: Path) -> None:
    for wide in (False, True):
        mds = write_mds(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=_DATA, lba=0),), data_file='x.mdf', wide=wide)
        mds.write_bytes(mds.read_bytes()[:-2 if wide else -1])

        assert _open(tmp_path, mds, 'x.mdf').files_used == ('x.mdf',)


def test_overlap_and_duplicates(tmp_path: Path) -> None:
    tracks = (
        DescriptorTrack(number=1, mode='MODE1', data=_DATA, lba=0),
        DescriptorTrack(number=2, mode='AUDIO', data=_AUDIO, lba=2),
    )
    with pytest.raises(ValueError, match='overlap'):
        _open(tmp_path, write_mds(tmp_path, tracks))

    tracks = (tracks[0], DescriptorTrack(number=1, mode='AUDIO', data=_AUDIO, lba=4))
    with pytest.raises(ValueError, match='not unique'):
        _open(tmp_path, write_mds(tmp_path, tracks))


def test_dvd_sector_size(tmp_path: Path) -> None:
    mds = write_mds(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=_DATA, lba=0),), dvd=True)

    with pytest.raises(ValueError, match='2048 bytes'):
        _open(tmp_path, mds)


def test_size_limits() -> None:
    with pytest.raises(ValueError, match='too large'):
        MDSDescriptor(BytesIO(bytes(0x10_0001)), files={})

    with pytest.raises(ValueError, match='too small'):
        MDSDescriptor(BytesIO(b'MEDIA DESCRIPTOR'), files={})


def test_missing_data_file(tmp_path: Path) -> None:
    mds = write_mds(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=_DATA, lba=0),))

    with pytest.raises(KeyError):
        MDSDescriptor(BytesIO(mds.read_bytes()), files={}, name='disc.mds')


@pytest.mark.parametrize('native', (True, False))
def test_interleaved_track_holds_stream_lock(native: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Interleaved tracks MUST position and read their file only while holding its stream_lock().'''
    if native:
        pytest.importorskip('frit.native.chd')
    else:
        monkeypatch.setattr(_native, '_load', lambda: None)

    sector = bytes(range(256)) * 9 + bytes(48)
    data = (sector + b'S' * SUBCODE_SIZE) * 2
    track = InterleavedTrack(
        LockCheckedStream(data), start=0, sectors=2, skip=SUBCODE_SIZE, number=1, track_type=CUETrackType.MODE1_2352,
    )

    assert track.read() == sector * 2
    assert track.read_skipped(2) == b'S' * SUBCODE_SIZE * 2


def test_interleaved_track_truncated_payload() -> None:
    '''A read needs the requested sector payloads and only the padding between them.'''
    first = b'A' * RAW_SECTOR
    second = b'B' * RAW_SECTOR
    source = BytesIO(first + b'P' * SUBCODE_SIZE + second)
    track = InterleavedTrack(source, start=0, sectors=2, skip=SUBCODE_SIZE, number=1, track_type=CUETrackType.MODE1_2352)
    assert track.read() == first + second

    source.truncate(len(source.getvalue()) - 1)
    track.seek(0)
    with pytest.raises(ValueError, match='Truncated MDF data'):
        track.read()
    assert track.tell() == RAW_SECTOR
