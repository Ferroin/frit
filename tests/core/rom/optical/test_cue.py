# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''CUE parsing tests based on libodraw's documented FILE, TRACK, INDEX, and MSF syntax.

   https://github.com/libyal/libodraw/blob/main/documentation/CUE%20sheet%20format.asciidoc

   Track bytes and cue text are constructed here to isolate boundaries and gaps.
   Encoded audio is deliberately treated as raw bytes, as required by this API.
   Accepting out-of-order tracks and sorting them is an explicit API relaxation.
'''

from typing import TYPE_CHECKING
lazy from io import BytesIO
lazy from threading import RLock

import pytest

lazy from frit.core.rom.base import ROMPart
lazy from frit.core.rom.optical.cue import CUESheet, CUETrack, CUETrackType, _iter_sector_data
lazy from tests.helpers import LockCheckedStream

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Self

    from frit.core.types.file import ROBinary


def sheet(text: str, files: Mapping[str, ROBinary]) -> CUESheet:
    return CUESheet(BytesIO(text.encode()), files=files, name='disc.cue')


class ReadOnly:
    '''The parser MUST accept seekable sources without name, fileno, or close.'''
    __slots__ = ('stream', 'reads')

    def __init__(self: Self, data: bytes) -> None:
        self.stream = BytesIO(data)
        self.reads = 0

    def read(self: Self, size: int = -1) -> bytes:
        self.reads += 1
        return self.stream.read(min(size, 101))

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        return self.stream.seek(offset, whence)

    def tell(self: Self) -> int:
        return self.stream.tell()


def test_raw_cue_and_track_streams() -> None:
    text = b'\xef\xbb\xbfFILE "disc.bin" BINARY\r\n  TRACK 01 AUDIO\r\n    INDEX 01 00:00:00\r\n'
    cue = ReadOnly(text)
    payload = bytes(range(256)) * 147  # 16 audio sectors
    source = ReadOnly(payload)
    image = CUESheet(cue, files={'disc.bin': source}, name='disc.cue')
    assert isinstance(image, ROMPart)
    assert image.name == 'disc.cue'
    assert image.size == len(text)
    assert image.tell() == 0
    assert isinstance(image.tracks, tuple)
    assert image.tracks is image.tracks
    assert len(image.tracks) == 1
    track = image.tracks[0]
    assert isinstance(track, ROMPart)
    assert track.number == 1
    assert track.name == 'Track 01'
    assert track.track_type is CUETrackType.AUDIO
    assert track.track_type == 'AUDIO'
    assert track.sector_size == 2352
    assert track.size == len(payload)
    assert track.tell() == 0
    assert source.reads == 0
    assert image.read() == text
    assert image.read() == b''
    assert image.seek(0) == 0
    assert image.read(0) == b''
    assert image.read(4) == text[:4]
    assert track.read(3) == payload[:3]
    assert track.seek(0, 1) == 3
    assert track.read(2) == payload[3:5]
    assert track.seek(-2, 2) == len(payload) - 2
    assert track.read(1000) == payload[-2:]
    assert track.tell() == len(payload)
    assert track.read() == b''
    assert track.seek(3, 2) == len(payload) + 3
    assert track.read() == b''
    assert track.seek(0) == 0
    assert track.read() == payload
    assert image.seek(1, 1) == 5
    assert image.read(1) == text[5:6]
    assert image.seek(-1, 2) == len(text) - 1
    assert image.read(-50) == text[-1:]
    for part in (image, track):
        for offset, whence in ((-1, 0), (-100_000, 1), (-100_000, 2), (0, 3)):
            with pytest.raises(ValueError):
                part.seek(offset, whence)
        with part as same:
            assert same is part
    assert not cue.stream.closed
    assert not source.stream.closed


@pytest.mark.parametrize('mode, size', (
    ('AUDIO', 2352), ('CDG', 2448), ('MODE1/2048', 2048), ('MODE1/2352', 2352),
    ('MODE2/2048', 2048), ('MODE2/2324', 2324), ('MODE2/2336', 2336), ('MODE2/2352', 2352),
    ('CDI/2336', 2336), ('CDI/2352', 2352),
))
def test_track_types(mode: str, size: int) -> None:
    image = sheet(f'FILE disc.bin BINARY\nTRACK 01 {mode}\nINDEX 01 00:00:00', {'disc.bin': BytesIO(b'A' * size)})
    track = image.tracks[0]
    assert track.track_type == mode
    assert track.sector_size == size
    assert track.size == size
    assert track.read() == b'A' * size


def test_track_order_and_file_relative_indexes() -> None:
    first = BytesIO(b'A' * 2352 + b'B' * 2352)
    second = BytesIO(b'C' * 2352 + b'D' * 2352)
    image = sheet('''FILE second.bin BINARY
    TRACK 04 AUDIO
      INDEX 01 00:00:01
    TRACK 03 AUDIO
      INDEX 01 00:00:00
FILE first.bin BINARY
    TRACK 02 AUDIO
      INDEX 01 00:00:01
    TRACK 01 AUDIO
      INDEX 01 00:00:00
''', {'first.bin': first, 'second.bin': second})
    assert tuple(track.number for track in image.tracks) == (1, 2, 3, 4)
    assert tuple(track.read() for track in image.tracks) == tuple(letter * 2352 for letter in (b'A', b'B', b'C', b'D'))
    image.tracks[0].seek(2350)
    image.tracks[1].seek(0)
    assert image.tracks[1].read(1) == b'B'
    assert image.tracks[0].read() == b'AA'


def test_stored_and_generated_gaps() -> None:
    data = b'H' * 2352 + b'A' * 4704 + b'G' * 2352 + b'B' * 4704
    image = sheet('''FILE disc.bin BINARY
TRACK 01 AUDIO
  INDEX 00 00:00:00
  INDEX 01 00:00:01
  INDEX 02 00:00:02
  POSTGAP 00:02:00
TRACK 02 AUDIO
  PREGAP 00:02:00
  INDEX 00 00:00:03
  INDEX 01 00:00:04
  INDEX 02 00:00:05
''', {'disc.bin': BytesIO(data)})
    assert tuple(track.read() for track in image.tracks) == (b'A' * 4704, b'B' * 4704)


def test_mixed_sector_sizes_in_one_file() -> None:
    data = b'D' * 4096 + b'G' * 2352 + b'A' * 4704
    image = sheet('''FILE disc.bin BINARY
TRACK 01 MODE1/2048
  INDEX 01 00:00:00
TRACK 02 AUDIO
  INDEX 00 00:00:02
  INDEX 01 00:00:03
''', {'disc.bin': BytesIO(data)})
    assert tuple(track.read() for track in image.tracks) == (b'D' * 4096, b'A' * 4704)


def test_minutes_seconds_and_frames() -> None:
    offset = (60 + 2) * 75 + 3
    data = b'X' * offset * 2048 + b'Y' * 2048
    image = sheet('FILE disc.bin BINARY\nTRACK 01 MODE1/2048\nINDEX 01 01:02:03', {'disc.bin': BytesIO(data)})
    assert image.tracks[0].read() == b'Y' * 2048


def test_metadata_whitespace_and_literal_filenames() -> None:
    text = '''
; Comment containing " unmatched quotation marks
// Another comment
CATALOG 1234567890123
PERFORMER "Artist"
TITLE "Album"
REM anything at all "
CDTEXTFILE "not opened.bin"
  file  "C:\\music\\a disc's track.bin"  motorola
    track\t1\taudio
      FLAGS DCP PRE
      ISRC USABC1234567
      SONGWRITER "Writer"
      TITLE "Song"
      PERFORMER "Singer"
      index 1 00:00:00
'''
    data = bytes(range(256)) * 147
    text = text.replace('motorola\n', 'motorola   \n')
    image = sheet(text, {"C:\\music\\a disc's track.bin": BytesIO(data)})
    assert image.tracks[0].read() == data


@pytest.mark.parametrize('file_type', ('AIFF', 'WAVE', 'MP3'))
def test_encoded_audio_is_raw(file_type: str) -> None:
    # These bytes are opaque to the parser: headers, codecs, and alignment are irrelevant.
    data = b'opaque audio header\x00\xff' + bytes(range(256))
    image = sheet(f'FILE audio {file_type}\nTRACK 01 AUDIO\nINDEX 01 00:00:00', {'audio': BytesIO(data)})
    assert image.tracks[0].size == len(data)
    assert image.tracks[0].read() == data


@pytest.mark.parametrize('file_type', ('AIFF', 'WAVE', 'MP3'))
def test_encoded_audio_offsets_are_raw_sector_offsets(file_type: str) -> None:
    data = b'H' * 2352 + b'TAIL'
    image = sheet(f'''FILE audio {file_type}
TRACK 01 AUDIO
  INDEX 01 00:00:00
TRACK 02 AUDIO
  INDEX 01 00:00:01
''', {'audio': BytesIO(data)})
    assert tuple(track.read() for track in image.tracks) == (b'H' * 2352, b'TAIL')


def test_alternate_encoding() -> None:
    text = 'FILE "é.bin" BINARY\nTRACK 99 MODE1/2048\nINDEX 01 00:00:00'
    image = CUESheet(BytesIO(text.encode('latin-1')), files={'é.bin': BytesIO(b'A' * 2048)}, encoding='latin-1')
    assert image.name == 'CUE sheet'
    assert image.tracks[0].number == 99
    assert image.read() == text.encode('latin-1')


@pytest.mark.parametrize('text', (
    '', 'REM comment', 'FILE x BINARY',
    'FILE x BINARY\nFILE y BINARY\nTRACK 01 AUDIO\nINDEX 01 00:00:00',
    'FILE', 'FILE "unterminated BINARY', 'FILE x',
    'TRACK 01 AUDIO', 'INDEX 01 00:00:00', 'PREGAP 00:00:00', 'POSTGAP 00:00:00',
    'FILE x BINARY\nINDEX 01 00:00:00',
    'FILE x BINARY\nTRACK 01 AUDIO',
    'FILE x BINARY\nTRACK 01 AUDIO\nINDEX 00 00:00:00',
    'FILE x BINARY\nTRACK 01 AUDIO\nINDEX 02 00:00:00',
    'FILE x BINARY\nTRACK 01 AUDIO\nINDEX 01 00:00:00\nTRACK 01 AUDIO',
    'FILE x BINARY\nTRACK 00 AUDIO', 'FILE x BINARY\nTRACK 100 AUDIO', 'FILE x BINARY\nTRACK -1 AUDIO',
    'FILE x BINARY\nTRACK +1 AUDIO', 'FILE x BINARY\nTRACK １ AUDIO',
    'FILE x BINARY\nTRACK 01 UNKNOWN', 'FILE x BINARY\nTRACK',
    'FILE x BINARY\nTRACK 01 AUDIO\nINDEX 100 00:00:00',
    'FILE x BINARY\nTRACK 01 AUDIO\nINDEX 01 00:00:00\nINDEX 01 00:00:01',
    'FILE x BINARY\nTRACK 01 AUDIO\nINDEX 01 00:00:01\nINDEX 02 00:00:00',
    'FILE x BINARY\nTRACK 01 AUDIO\nINDEX 00 00:00:01\nINDEX 01 00:00:00',
    'FILE x BINARY\nTRACK 01 AUDIO\nINDEX 01 00:60:00',
    'FILE x BINARY\nTRACK 01 AUDIO\nINDEX 01 00:00:75',
    'FILE x BINARY\nTRACK 01 AUDIO\nINDEX 01 -1:00:00',
    'FILE x BINARY\nTRACK 01 AUDIO\nINDEX 01 0:00:00',
    'FILE x BINARY\nTRACK 01 AUDIO\nINDEX',
    'FILE x BINARY\nTRACK 01 AUDIO\nPREGAP invalid',
    'FILE x BINARY\nTRACK 01 AUDIO\nINDEX 01 00:00:00\nFILE y BINARY\nINDEX 01 00:00:00',
    'UNKNOWN',
))
def test_invalid_syntax(text: str) -> None:
    with pytest.raises(ValueError):
        sheet(text, {'x': BytesIO(b'X' * 2352), 'y': BytesIO(b'Y' * 2352)})


@pytest.mark.parametrize('encoding', ('utf-8-sig', 'latin-1'))
def test_null_byte(encoding: str) -> None:
    '''Sheets containing a null byte are rejected before their FILE commands are resolved.'''
    data = 'FILE x BINARY\nTRACK 01 AUDIO\nINDEX 01 00:00:00\n\0'.encode()

    with pytest.raises(ValueError, match='null byte'):
        CUESheet(BytesIO(data), files={}, encoding=encoding)


@pytest.mark.parametrize('encoding', ('utf-16', 'utf-32-le'))
def test_encodings_with_null_bytes(encoding: str) -> None:
    '''Null bytes are not rejected in encodings that use them to encode ASCII text.'''
    text = 'FILE x BINARY\nTRACK 01 AUDIO\nINDEX 01 00:00:00\n'
    image = CUESheet(BytesIO(text.encode(encoding)), files={'x': BytesIO(b'X' * 2352)}, encoding=encoding)
    assert image.tracks[0].number == 1


def test_unsupported_file_type() -> None:
    with pytest.raises(NotImplementedError, match='FLAC'):
        sheet('FILE x FLAC\nTRACK 01 AUDIO\nINDEX 01 00:00:00', {})


def test_missing_file() -> None:
    with pytest.raises(KeyError, match='missing.bin'):
        sheet('FILE missing.bin BINARY\nTRACK 01 AUDIO\nINDEX 01 00:00:00', {})


@pytest.mark.parametrize('text, size', (
    ('TRACK 01 AUDIO\nINDEX 01 00:00:00', 0),
    ('TRACK 01 AUDIO\nINDEX 01 00:00:01', 2352),
    ('TRACK 01 AUDIO\nINDEX 01 00:00:00', 2353),
    ('TRACK 01 AUDIO\nINDEX 01 00:00:00\nINDEX 02 00:00:02', 2352),
    ('TRACK 01 AUDIO\nINDEX 01 00:00:02\nTRACK 02 AUDIO\nINDEX 01 00:00:01', 7056),
    ('TRACK 01 AUDIO\nINDEX 01 00:00:00\nTRACK 02 AUDIO\nINDEX 01 00:00:02', 2352),
    ('TRACK 01 AUDIO\nINDEX 00 00:00:00\nINDEX 01 00:00:02\nTRACK 02 AUDIO\nINDEX 01 00:00:01', 7056),
))
def test_invalid_boundaries(text: str, size: int) -> None:
    with pytest.raises(ValueError):
        sheet('FILE x BINARY\n' + text, {'x': BytesIO(b'X' * size)})


@pytest.mark.parametrize('start, size, number', ((-1, 2352, 1), (0, 0, 1), (0, -1, 1), (0, 2352, 0), (0, 2352, 100)))
def test_invalid_track_region(start: int, size: int, number: int) -> None:
    with pytest.raises(ValueError, match='region'):
        CUETrack(BytesIO(b'X' * 2352), start=start, size=size, number=number, track_type=CUETrackType.AUDIO)


def test_source_truncated_after_parsing() -> None:
    data = BytesIO(b'A' * 2352)
    image = sheet('FILE x BINARY\nTRACK 01 AUDIO\nINDEX 01 00:00:00', {'x': data})
    data.truncate(0)
    with pytest.raises(ValueError, match='Truncated'):
        image.tracks[0].read()


def test_track_file_names() -> None:
    '''Each track records the FILE name containing it, exactly as written in the sheet.'''
    image = sheet('''FILE "Disc (Track 1).bin" BINARY
    TRACK 01 MODE2/2352
      INDEX 01 00:00:00
FILE audio.bin BINARY
    TRACK 02 AUDIO
      INDEX 01 00:00:00
''', {'Disc (Track 1).bin': BytesIO(b'A' * 2352), 'audio.bin': BytesIO(b'B' * 2352)})
    assert tuple(track.file_name for track in image.tracks) == ('Disc (Track 1).bin', 'audio.bin')
    assert CUETrack(BytesIO(b'A'), start=0, size=1, number=1, track_type=CUETrackType.AUDIO).file_name == ''


def test_lbas() -> None:
    '''Tracks are addressed by the position of INDEX 01, counting files in order and gaps that are not stored.'''
    files = {'a.bin': BytesIO(bytes(6 * 2352)), 'b.bin': BytesIO(bytes(2 * 2048 + 2352))}
    image = sheet('''FILE a.bin BINARY
TRACK 01 AUDIO
  INDEX 00 00:00:00
  INDEX 01 00:00:01
  POSTGAP 00:02:00
TRACK 02 AUDIO
  PREGAP 00:02:00
  INDEX 00 00:00:03
  INDEX 01 00:00:04
FILE b.bin BINARY
TRACK 04 AUDIO
  INDEX 01 00:00:02
TRACK 03 MODE1/2048
  INDEX 01 00:00:00
''', files)
    assert tuple(track.number for track in image.tracks) == (1, 2, 3, 4)
    assert image.lbas == (1, 304, 306, 308)


def test_high_density_area() -> None:
    '''Tracks after a `REM HIGH-DENSITY AREA` remark are addressed from LBA 45000, starting with INDEX 00 if present.'''
    files = {name: BytesIO(bytes(4 * 2352)) for name in ('a.bin', 'b.bin', 'c.bin')}
    image = sheet('''REM SINGLE-DENSITY AREA
FILE a.bin BINARY
TRACK 01 AUDIO
  INDEX 01 00:00:00
REM  high-density   area
FILE b.bin BINARY
TRACK 02 AUDIO
  INDEX 00 00:00:00
  INDEX 01 00:00:02
REM HIGH-DENSITY AREA
FILE c.bin BINARY
TRACK 03 AUDIO
  INDEX 01 00:00:01
''', files)
    assert image.lbas == (0, 45002, 45005)

    image = sheet('''FILE a.bin BINARY
TRACK 01 AUDIO
  INDEX 01 00:00:00
REM HIGH-DENSITY
REM HIGH-DENSITY AREA
TRACK 02 AUDIO
  INDEX 01 00:00:02
FILE b.bin BINARY
TRACK 03 AUDIO
  INDEX 01 00:00:00
''', files)
    assert image.lbas == (0, 45000, 45002)

    with pytest.raises(ValueError, match='overlaps the high-density area'):
        sheet('FILE a.bin BINARY\nTRACK 01 AUDIO\nINDEX 01 00:00:00\nPOSTGAP 10:00:00\nREM HIGH-DENSITY AREA\nTRACK 02 AUDIO\nINDEX 01 00:00:02',
              files)


@pytest.mark.parametrize(('indexes', 'lbas'), (
    ('INDEX 01 00:00:01', (0, 45150, 45153)),
    ('INDEX 00 00:00:01\nINDEX 01 00:00:03', (0, 45152, 45153)),
))
@pytest.mark.parametrize('postgap', (0, 44999))
def test_high_density_pregap(indexes: str, lbas: tuple[int, ...], postgap: int) -> None:
    '''The PREGAP of the first track of the high-density area MUST be at the start of that area, not before it.'''
    files = {'a.bin': BytesIO(bytes(4 * 2352)), 'b.bin': BytesIO(bytes(2352))}
    image = sheet(f'''FILE a.bin BINARY
TRACK 01 AUDIO
  INDEX 01 00:00:00
  POSTGAP {postgap // 4500:02}:{postgap // 75 % 60:02}:{postgap % 75:02}
REM HIGH-DENSITY AREA
TRACK 02 AUDIO
  PREGAP 00:02:00
  {indexes}
FILE b.bin BINARY
TRACK 03 AUDIO
  INDEX 01 00:00:00
''', files)
    assert image.lbas == lbas


def test_tracks_hold_stream_lock() -> None:
    '''Tracks of one file MUST position and read it only while holding its stream_lock(), and keep their own positions.'''
    text = 'FILE "disc.bin" BINARY\n  TRACK 01 MODE1/2048\n    INDEX 01 00:00:00\n  TRACK 02 MODE1/2048\n    INDEX 01 00:00:01\n'
    payload = b'A' * 2048 + b'B' * 2048
    image = CUESheet(LockCheckedStream(text.encode()), files={'disc.bin': LockCheckedStream(payload)}, name='disc.cue')
    first, second = image.tracks

    assert first.read(1024) == b'A' * 1024
    assert second.read(1024) == b'B' * 1024
    assert first.read() == b'A' * 1024
    assert second.read() == b'B' * 1024
    assert image.read() == text.encode()


def test_flags_set_control() -> None:
    '''FLAGS MUST set the control field bits DCP (0x2), 4CH (0x8), and PRE (0x1), and data tracks MUST set 0x4.'''
    text = '''FILE disc.bin BINARY
  TRACK 01 MODE1/2352
    FLAGS DCP
    INDEX 01 00:00:00
  TRACK 02 AUDIO
    FLAGS dcp 4ch PRE SCMS UNKNOWN
    INDEX 01 00:00:01
  TRACK 03 AUDIO
    INDEX 01 00:00:02
'''
    image = sheet(text, {'disc.bin': BytesIO(bytes(2352 * 3))})
    assert [track.control for track in image.tracks] == [0x6, 0xB, 0x0]


def test_iter_sector_data_contiguous_multi_sector() -> None:
    '''_iter_sector_data with stride == size MUST return contiguous multi-sector reads directly.'''
    payload = b'A' * 2048 + b'B' * 2048
    chunks = list(_iter_sector_data(BytesIO(payload), RLock(), start=0, stride=2048, offset=0, size=2048, position=0, count=4096))
    assert chunks == [(payload, 4096)]
