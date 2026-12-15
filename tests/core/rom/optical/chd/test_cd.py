# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for CD CHD views.

   Track metadata follows MAME's src/lib/util/cdrom.h and cdrom.cpp: CHT2 and
   CHTR text records, binary CHCD records in the writer's byte order, CHGD
   and legacy CHGT text records for GD-ROMs with their padding frames, frames
   of 2352 sector bytes plus 96 subcode bytes, big-endian audio, and tracks
   padded to a multiple of four frames. Fixture contents are verified against
   the SHA-1 digests of their sources documented in tests/data/chd.md, and
   the synthesized cue text against the syntax accepted by frit.core.rom.optical.cue.
'''

from typing import TYPE_CHECKING
lazy import hashlib

lazy from io import BytesIO

import pytest

lazy import frit.core.struct as binary_struct

lazy from frit.core.rom.optical.chd.cd import CHDCD, CHDTrackType, _needs_parity, _TrackData
lazy from frit.core.rom.optical.chd.codec import CD_FRAME_SIZE
lazy from frit.core.rom.optical.chd.content import open_chd
lazy from frit.core.rom.optical.chd.file import CHDFile
lazy from frit.core.rom.optical.cue import CUESheet, CUETrackType

from .builder import RAW_SHA1, TRACK1_SHA1, TRACK2_SHA1, TRACK3_SHA1, build_legacy, chcd, chgd, cht2, chtr, compressed_hunk

pytestmark = pytest.mark.usefixtures('chd_backend')

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from typing import BinaryIO, Final

FIXTURE_CUE: Final = '''FILE "track01.bin" BINARY
  TRACK 01 MODE1/2048
    INDEX 01 00:00:00
FILE "track02.bin" BINARY
  TRACK 02 AUDIO
    INDEX 00 00:00:00
    INDEX 01 00:00:05
FILE "track03.bin" BINARY
  TRACK 03 AUDIO
    INDEX 01 00:00:00
'''


def sha1(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


@pytest.mark.parametrize('native_struct', [True, False], ids=['native-swap', 'array-swap'])
@pytest.mark.parametrize('name', ['cd', 'cd-cdzs'])
def test_fixture_tracks(
    chd_fixture: Callable[[str], BinaryIO], name: str, native_struct: bool, monkeypatch: pytest.MonkeyPatch,
) -> None:
    if native_struct:
        pytest.importorskip('frit.native.struct')
    else:
        # Audio samples are then swapped with array.byteswap().
        monkeypatch.setattr(binary_struct, '_use_native_struct', False)
    cd = open_chd(chd_fixture(name), name='disc.chd')
    assert isinstance(cd, CHDCD)
    assert cd.name == 'disc.chd'
    assert cd.cue_text == FIXTURE_CUE
    assert isinstance(cd.cue_sheet, CUESheet)
    assert cd.cue_sheet.name == 'disc.chd'
    assert [(t.number, t.track_type) for t in cd.tracks] == [(1, CUETrackType.MODE1_2048), (2, CUETrackType.AUDIO), (3, CUETrackType.AUDIO)]
    assert [sha1(t.read()) for t in cd.tracks] == [TRACK1_SHA1, TRACK2_SHA1, TRACK3_SHA1]
    info = cd.track_info[1]
    assert (info.track_type, info.frames, info.first_frame, info.pregap, info.pregap_type, info.pregap_exposed) == \
        (CHDTrackType.AUDIO, 30, 40, 5, CHDTrackType.AUDIO, True)
    assert set(cd.files) == {'track01.bin', 'track02.bin', 'track03.bin'}
    assert cd.chd.header.version == 5


@pytest.mark.parametrize('codec', ['cdzl', 'cdzs', 'cdlz'])
def test_fixture_raw_parity(chd_fixture: Callable[[str], BinaryIO], codec: str) -> None:
    cd = open_chd(chd_fixture(f'raw-{codec}'))
    assert isinstance(cd, CHDCD)
    assert cd.tracks[0].track_type is CUETrackType.MODE1_2352
    assert sha1(cd.tracks[0].read()) == RAW_SHA1


def frame(data: bytes) -> bytes:
    return data.ljust(CD_FRAME_SIZE, b'\0')


DATA_FRAMES: Final = tuple(frame(bytes([i]) * 2048) for i in range(10))
AUDIO_FRAMES: Final = tuple(frame(bytes((i * 3 + j) & 0xff for j in range(2352))) for i in range(6))


def disc(version: int, metadata: Sequence[tuple[bytes, bytes]], frames: Sequence[bytes] | None = None, *,
         frames_per_hunk: int = 4) -> CHDFile:
    '''Ten Mode 1 frames, two padding frames, six audio frames, and two padding frames.'''
    if frames is None:
        frames = [*DATA_FRAMES, frame(b''), frame(b''), *AUDIO_FRAMES, frame(b''), frame(b'')]
    raw = b''.join(frames)
    hunk = frames_per_hunk * CD_FRAME_SIZE
    padded = raw.ljust(-(-len(raw) // hunk) * hunk, b'\0')
    hunks = [compressed_hunk(padded[i:i + hunk]) for i in range(0, len(padded), hunk)]
    return CHDFile(BytesIO(build_legacy(version, hunk_bytes=hunk, hunks=hunks, metadata=metadata, logical_bytes=len(raw))))


def swapped(frames: Sequence[bytes]) -> bytes:
    data = b''.join(f[:2352] for f in frames)
    result = bytearray(len(data))
    result[0::2] = data[1::2]
    result[1::2] = data[0::2]
    return bytes(result)


@pytest.mark.parametrize('version, metadata', [
    pytest.param(3, [chtr(1, 'MODE1', 10), chtr(2, 'AUDIO', 6)], id='v3-chtr'),
    pytest.param(4, [cht2(1, 'MODE1/2048', 10), cht2(2, 'AUDIO', 6)], id='v4-cht2-alias'),
    pytest.param(3, [chcd([(0, 2, 2048, 0, 10, 2), (7, 2, 2352, 0, 6, 2)])], id='v3-chcd-le'),
    pytest.param(3, [chcd([(0, 2, 2048, 0, 10, 2), (7, 2, 2352, 0, 6, 2)], order='>')], id='v3-chcd-be'),
])
def test_legacy_layouts(version: int, metadata: list[tuple[bytes, bytes]]) -> None:
    cd = CHDCD(disc(version, metadata, frames_per_hunk=4 if version == 3 else 8))
    assert [t.track_type for t in cd.tracks] == [CUETrackType.MODE1_2048, CUETrackType.AUDIO]
    assert cd.tracks[0].read() == b''.join(f[:2048] for f in DATA_FRAMES)
    assert cd.tracks[1].read() == swapped(AUDIO_FRAMES)


def test_gaps() -> None:
    # Track 2 stores a 2-frame Mode 1 pregap ahead of its audio, which cannot
    # be expressed as INDEX 00 of an audio track; track 1 has an unstored pregap.
    metadata = [cht2(1, 'MODE1', 10, pregap=150, postgap=2), cht2(2, 'AUDIO', 6, pregap=2, pgtype='VMODE1')]
    cd = CHDCD(disc(4, metadata))
    assert cd.cue_text.splitlines()[2:] == [
        '    PREGAP 00:02:00', '    INDEX 01 00:00:00', '    POSTGAP 00:00:02',
        'FILE "track02.bin" BINARY', '  TRACK 02 AUDIO', '    PREGAP 00:00:02', '    INDEX 01 00:00:00',
    ]
    assert not cd.track_info[1].pregap_exposed
    assert cd.track_info[1].exposed_frames == range(2, 6)
    assert cd.tracks[1].read() == swapped(AUDIO_FRAMES[2:])
    # Track 1 follows its unstored pregap, and INDEX 01 of track 2 follows the postgap of track 1 and its own stored pregap.
    assert cd.lbas == (150, 164)
    assert not cd.gd_rom


def test_gd_rom() -> None:
    '''Padding frames are not part of a track, but the following track is addressed after them.'''
    cd = CHDCD(disc(4, [chgd(1, 'MODE1', 10, pad=4), chgd(2, 'AUDIO', 6, pregap=3)]))
    assert cd.gd_rom
    assert cd.track_info[0].pad == 4
    assert cd.track_info[0].exposed_frames == range(0, 6)
    assert cd.tracks[0].read() == b''.join(f[:2048] for f in DATA_FRAMES[:6])
    assert cd.tracks[1].read() == swapped(AUDIO_FRAMES)
    assert cd.lbas == (0, 13)
    assert 'REM' not in cd.cue_text


def test_legacy_gd_rom_audio() -> None:
    '''Audio in CHDs with legacy CHGT metadata is little-endian, as noted for CD_FLAG_GDROMLE in MAME.'''
    cd = CHDCD(disc(4, [chgd(1, 'MODE1', 10, tag=b'CHGT'), chgd(2, 'AUDIO', 6, tag=b'CHGT')]))
    assert cd.gd_rom
    assert cd.tracks[1].read() == b''.join(f[:2352] for f in AUDIO_FRAMES)


@pytest.mark.parametrize('metadata, message', [
    ([], 'track metadata'),
    ([(b'CHT2', b'TRACK:1 TYPE:MODE1 SUBTYPE:NONE FRAMES:10\0')], 'Incomplete'),
    ([cht2(1, 'MODE3', 10)], 'Unknown CHD track type'),
    ([cht2(2, 'MODE1', 10)], 'consecutive'),
    ([cht2(1, 'MODE1', 0)], 'length'),
    ([cht2(1, 'MODE1', 4, pregap=4, pgtype='VMODE1')], 'length'),
    ([cht2(1, 'MODE1', 30)], 'exceed'),
    ([(b'CHGD', cht2(1, 'MODE1', 10)[1])], 'Incomplete'),
    ([chgd(1, 'MODE1', 10, pad=10)], 'length'),
    ([chgd(1, 'MODE1', 10, pad=6, pregap=4, pgtype='VMODE1')], 'length'),
    ([cht2(1, 'MODE1', 10, postgap=-1)], 'length'),
    ([(b'CHCD', bytes(16))], 'Truncated'),
    ([chcd([(8, 2, 2048, 0, 10, 2)])], 'Unknown CHD track type'),
    ([chcd([(0, 3, 2048, 0, 10, 2)])], 'Unknown CHD track type'),
])
def test_invalid_metadata(metadata: list[tuple[bytes, bytes]], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        CHDCD(disc(4, metadata))


def test_track_data_stream() -> None:
    chd = disc(3, [chtr(1, 'MODE1', 10), chtr(2, 'AUDIO', 6)])
    stream = _TrackData(chd, first=0, frames=10, data_size=2048, audio=False)
    assert stream.seek(2040) == 2040
    assert stream.read(16) == bytes([0]) * 8 + bytes([1]) * 8
    assert stream.tell() == 2056
    assert stream.seek(-8, 1) == 2048
    assert stream.seek(-4, 2) == 20476
    assert stream.read() == bytes([9]) * 4
    assert stream.read() == b''
    with pytest.raises(ValueError):
        stream.seek(0, 3)
    with pytest.raises(ValueError):
        stream.seek(-1)
    beyond = _TrackData(chd, first=18, frames=4, data_size=2048, audio=False)
    with pytest.raises(ValueError, match='Truncated'):
        beyond.read()


@pytest.mark.parametrize('start, end, data_size, expected', [
    (0x18, 0x818, 2352, False),
    (0, 0x81c, 2352, False),
    (0x81b, 0x81d, 2352, True),
    (0x92f, 0x930, 2352, True),
    (0x930, 2352 + 0x81c, 2352, False),
    (0x930, 2352 + 0x81d, 2352, True),
    (2352 + 0x10, 2352 + 0x818, 2352, False),
    (0, 2352, 2352, True),
    (0, 4096, 2048, False),
])
def test_needs_parity(start: int, end: int, data_size: int, expected: bool) -> None:
    '''P and Q parity occupy bytes 0x81C to 0x92F of each raw sector (ECMA-130 section 14).'''
    assert _needs_parity(start, end, data_size) is expected


def test_user_data_reads_match_raw_reads(chd_fixture: Callable[[str], BinaryIO]) -> None:
    '''Reads avoiding parity bytes return the same data as reads of whole sectors.'''
    track = CHDCD(CHDFile(chd_fixture('raw-cdzl'))).tracks[0]
    pieces = []

    for sector in range(8):
        track.seek(sector * 2352 + 0x10)
        pieces.append(track.read(0x800))

    track.seek(0)
    raw = track.read(8 * 2352)
    assert pieces == [raw[i * 2352 + 0x10:i * 2352 + 0x810] for i in range(8)]


def test_subcodes() -> None:
    '''Subcode streams are exposed for tracks with non-NONE subcode metadata.'''
    cd = CHDCD(disc(4, [chtr(1, 'AUDIO', 4, subtype='NONE'), chtr(2, 'AUDIO', 4, subtype='RW')]))
    assert set(cd.subcodes) == {2}
    sub = cd.subcodes[2].read()
    assert len(sub) == 4 * 96
    assert sub == bytes(4 * 96)


def test_cd_frame_stream_and_write_validation() -> None:
    '''Cover _CDFrameStream properties/errors and write_cd_chd track layout validation.'''
    from io import BytesIO

    import pytest

    from frit.core.rom.optical.chd.cd import HIGH_DENSITY_LBA, _CDFrameStream, write_cd_chd
    from frit.core.rom.optical.cue import CUETrack, CUETrackType

    stream = _CDFrameStream([(BytesIO(bytes(100)), 1, 2048, False, False, 0, None)])
    assert stream.name == 'CHD CD frames'
    assert stream.closed is False
    stream.close()
    assert stream.tell() == 0
    with pytest.raises(NotImplementedError, match='only supports seek\\(0\\)'):
        stream.seek(1)
    with pytest.raises(ValueError, match='Truncated CD track data'):
        stream.read(2448)

    t_num2 = CUETrack(BytesIO(bytes(2048)), start=0, size=2048, number=2, track_type=CUETrackType.MODE1_2048)
    with pytest.raises(ValueError, match='numbered consecutively from 1'):
        write_cd_chd(BytesIO(), (t_num2,), (0,))

    t_bad_size = CUETrack(BytesIO(bytes(100)), start=0, size=100, number=1, track_type=CUETrackType.MODE1_2048)
    with pytest.raises(ValueError, match='whole number of sectors'):
        write_cd_chd(BytesIO(), (t_bad_size,), (0,))

    t1 = CUETrack(BytesIO(bytes(2048)), start=0, size=2048, number=1, track_type=CUETrackType.MODE1_2048)
    with pytest.raises(ValueError, match='single-density track before the high-density area'):
        write_cd_chd(BytesIO(), (t1,), (HIGH_DENSITY_LBA,), gd_rom=True)

    t_huge = CUETrack(BytesIO(b''), start=0, size=(HIGH_DENSITY_LBA + 1) * 2048, number=1, track_type=CUETrackType.MODE1_2048)
    t2 = CUETrack(BytesIO(bytes(2048)), start=0, size=2048, number=2, track_type=CUETrackType.MODE1_2048)
    with pytest.raises(ValueError, match='exceed the high-density LBA'):
        write_cd_chd(BytesIO(), (t_huge, t2), (0, HIGH_DENSITY_LBA), gd_rom=True)

    t_pregap = CUETrack(BytesIO(bytes(2048 * 2)), start=2048, size=2048, number=1, track_type=CUETrackType.MODE1_2048, stored_pregap=1)
    with pytest.raises(ValueError, match='cannot be represented in CHD metadata'):
        write_cd_chd(BytesIO(), (t_pregap,), (5,))
