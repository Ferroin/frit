# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.rom.optical.ccd

   CloneCD images have no published specification. The images used here follow the layout described by libMirage
   (images/image-ccd/parser.c), as written by tests/disc_descriptors.py: the IMG file holds the raw sectors of each
   track from its INDEX 00 to the INDEX 00 of the next track of its session, or to the lead-out of the session, and
   the CCD file gives the LBA of each track as the `PLBA` of its TOC entry.'''

from typing import TYPE_CHECKING
lazy from io import BytesIO

import pytest

from frit.core.rom.optical.cue import CUETrack, CUETrackType
from tests.disc_descriptors import RAW_SECTOR, DescriptorTrack, write_ccd
lazy from frit.core.rom.optical.ccd import CCDImage

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_MODE1: Final = b'\x00' + b'\xff' * 10 + b'\x00' + b'\x00\x02\x00\x01' + b'\x11' * (RAW_SECTOR - 16)
_MODE2: Final = b'\x00' + b'\xff' * 10 + b'\x00' + b'\x00\x02\x00\x02' + b'\x22' * (RAW_SECTOR - 16)
_AUDIO: Final = b'\x33' * RAW_SECTOR


def _open(tmp_path: Path, ccd: Path) -> CCDImage:
    return CCDImage(BytesIO(ccd.read_bytes()), image=BytesIO((tmp_path / f'{ccd.stem}.img').read_bytes()))


def _read(track: CUETrack) -> bytes:
    track.seek(0)
    return track.read()


def test_tracks(tmp_path: Path) -> None:
    '''Tracks start at INDEX 01, exclude the pregap of the next track, and end at the lead-out.'''
    ccd = write_ccd(tmp_path, (
        DescriptorTrack(number=1, mode='MODE1', data=_MODE1 * 3, lba=0),
        DescriptorTrack(number=2, mode='AUDIO', data=_AUDIO * 2, lba=5, pregap=2),
        DescriptorTrack(number=3, mode='MODE2', data=_MODE2, lba=7),
    ))
    image = _open(tmp_path, ccd)

    assert [track.number for track in image.tracks] == [1, 2, 3]
    assert [track.track_type for track in image.tracks] == [CUETrackType.MODE1_2352, CUETrackType.AUDIO, CUETrackType.MODE2_2352]
    assert image.lbas == (0, 5, 7)
    assert [_read(track) for track in image.tracks] == [_MODE1 * 3, _AUDIO * 2, _MODE2]
    assert image.tracks[1].start == 5 * RAW_SECTOR
    assert image.tracks[0].file_name == 'disc.img'


def test_multi_session(tmp_path: Path) -> None:
    '''The IMG file does not store the areas between sessions, but LBAs are those of the disc.'''
    ccd = write_ccd(tmp_path, (
        DescriptorTrack(number=1, mode='AUDIO', data=_AUDIO * 2, lba=0),
        DescriptorTrack(number=2, mode='MODE2', data=_MODE2 * 2, lba=11402, session=2),
    ))
    image = _open(tmp_path, ccd)

    assert image.lbas == (0, 11402)
    assert image.tracks[1].start == 2 * RAW_SECTOR
    assert _read(image.tracks[1]) == _MODE2 * 2


def test_cd_i(tmp_path: Path) -> None:
    '''Mode 2 tracks of sessions whose A0 entry has a PSEC of 0x10 are CD-i tracks.'''
    ccd = write_ccd(tmp_path, (DescriptorTrack(number=1, mode='MODE2', data=_MODE2, lba=0),), cd_i=True)

    assert _open(tmp_path, ccd).tracks[0].track_type is CUETrackType.CDI_2352


def _strip_mode(ccd: Path) -> None:
    ccd.write_text('\n'.join(line for line in ccd.read_text().splitlines() if not line.startswith('MODE=')))


@pytest.mark.parametrize(('mode', 'data', 'expected'), (
    ('MODE1', _MODE1, CUETrackType.MODE1_2352),
    ('MODE2', _MODE2, CUETrackType.MODE2_2352),
    ('AUDIO', _AUDIO, CUETrackType.AUDIO),
))
def test_mode_from_sector(tmp_path: Path, mode: str, data: bytes, expected: CUETrackType) -> None:
    '''Without a MODE key, the Control field and the mode byte of the first sector give the track type.'''
    ccd = write_ccd(tmp_path, (DescriptorTrack(number=1, mode=mode, data=data, lba=0),))
    _strip_mode(ccd)

    assert _open(tmp_path, ccd).tracks[0].track_type is expected


def test_syntax(tmp_path: Path) -> None:
    '''Sections and keys are case-insensitive, and blank lines and comments are ignored.'''
    text = '''; comment
[clonecd]
version=3

[entry 0]
session=1
point=0xA2
plba=1
[Entry 1]
Session=1
Point=1
Control=0x04
PLBA=0
[Track 1]
Mode=1
'''
    image = CCDImage(BytesIO(text.encode()), image=BytesIO(_MODE1))

    assert _read(image.tracks[0]) == _MODE1


def test_latin1(tmp_path: Path) -> None:
    text = '[CloneCD]\n[Entry 0]\nSession=1\nPoint=0xa2\nPLBA=1\n[Entry 1]\nSession=1\nPoint=1\nPLBA=0\n; caf\xe9\n'
    image = CCDImage(BytesIO(text.encode('latin-1')), image=BytesIO(_AUDIO), encoding='latin-1')

    assert image.tracks[0].track_type is CUETrackType.AUDIO


_VALID: Final = '[CloneCD]\n[Entry 0]\nSession=1\nPoint=0xa2\nPLBA=1\n[Entry 1]\nSession=1\nPoint=1\nPLBA=0\n'


@pytest.mark.parametrize(('text', 'error', 'match'), (
    ('[Disc]\n', ValueError, 'not a CCD file'),
    ('[CloneCD]\n[CloneCD]\n', ValueError, 'Duplicate section'),
    ('[CloneCD]\nnot a key\n', ValueError, 'Invalid line'),
    ('Version=3\n[CloneCD]\n', ValueError, 'Invalid line'),
    ('[CloneCD]\n', ValueError, 'no tracks'),
    ('[CloneCD]\n[Entry 0]\nSession=1\nPoint=zz\n', ValueError, 'Invalid CCD number'),
    ('[CloneCD]\n[Entry 0]\nPoint=1\n', ValueError, 'no SESSION key'),
    (_VALID + '[Entry 2]\nSession=1\nPoint=1\nPLBA=0\n', ValueError, 'not unique'),
    (_VALID.replace('Point=0xa2', 'Point=0xa1'), ValueError, 'no lead-out'),
    (_VALID.replace('PLBA=1', 'PLBA=0'), ValueError, 'invalid indexes'),
    (_VALID.replace('PLBA=1', 'PLBA=2'), ValueError, 'outside the IMG'),
    (_VALID + '[TRACK 1]\nMODE=4\n', NotImplementedError, 'mode 4'),
))
def test_invalid(text: str, error: type[Exception], match: str) -> None:
    with pytest.raises(error, match=match):
        CCDImage(BytesIO(text.encode()), image=BytesIO(_AUDIO))


def test_too_large() -> None:
    with pytest.raises(ValueError, match='too large'):
        CCDImage(BytesIO(_VALID.encode().ljust(0x1_0001, b'\n')), image=BytesIO(_AUDIO))


@pytest.mark.parametrize('encoding', ('utf-8-sig', 'latin-1'))
def test_null_byte(encoding: str) -> None:
    with pytest.raises(ValueError, match='CCD file contains a null byte'):
        CCDImage(BytesIO(_VALID.encode() + b'\0'), image=BytesIO(_AUDIO), encoding=encoding)


@pytest.mark.parametrize('encoding', ('utf-16', 'utf-32-le'))
def test_encodings_with_null_bytes(encoding: str) -> None:
    '''Null bytes are not rejected in encodings that use them to encode ASCII text.'''
    image = CCDImage(BytesIO(_VALID.encode(encoding)), image=BytesIO(_AUDIO), encoding=encoding)
    assert image.lbas == (0,)


def test_control_and_indexes(tmp_path: Path) -> None:
    '''The `Control` of each track entry MUST be the control field of the track, and indexes after INDEX 1 MUST be
       read relative to it until the first one missing.'''
    ccd = write_ccd(tmp_path, (
        DescriptorTrack(number=1, mode='MODE1', data=_MODE1 * 2, lba=0),
        DescriptorTrack(number=2, mode='AUDIO', data=_AUDIO * 6, lba=2),
    ))
    text = ccd.read_bytes().decode('ascii').replace('Control=0x00', 'Control=0x02')
    ccd.write_bytes(text.replace('INDEX 1=2\r\n', 'INDEX 1=2\r\nINDEX 2=4\r\nINDEX 3=5\r\nINDEX 5=6\r\n').encode('ascii'))
    image = _open(tmp_path, ccd)

    assert [track.control for track in image.tracks] == [0x4, 0x2]
    assert [track.indexes for track in image.tracks] == [(), (2, 3)]


@pytest.mark.parametrize('indexes', ('INDEX 2=2', 'INDEX 2=8', 'INDEX 2=5\r\nINDEX 3=4'))
def test_invalid_later_indexes(indexes: str, tmp_path: Path) -> None:
    '''Indexes after INDEX 1 MUST increase and lie within the track.'''
    ccd = write_ccd(tmp_path, (
        DescriptorTrack(number=1, mode='MODE1', data=_MODE1 * 2, lba=0),
        DescriptorTrack(number=2, mode='AUDIO', data=_AUDIO * 6, lba=2),
    ))
    ccd.write_bytes(ccd.read_bytes().decode('ascii').replace('INDEX 1=2\r\n', f'INDEX 1=2\r\n{indexes}\r\n').encode('ascii'))

    with pytest.raises(ValueError, match='invalid indexes'):
        _open(tmp_path, ccd)
