# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for cdrdao descriptor parsing, using the cdrdao manual and TocParser.g.'''

import io
import struct
import wave

from typing import TYPE_CHECKING, Final

import pytest

lazy from frit.core.rom.optical.cue import CUETrackType
lazy from frit.core.rom.optical.toc import TOCSheet, _SwappedAudio, _ZeroBytes

if TYPE_CHECKING:
    from collections.abc import Mapping

    from frit.core.types.file import ROBinary


def _sheet(text: str, files: Mapping[str, ROBinary] = frozendict()) -> TOCSheet:
    return TOCSheet(io.BytesIO(text.encode()), files=files)


@pytest.mark.parametrize(('session', 'mode', 'kind', 'sector_size'), (
    ('CD_ROM', 'MODE1', 'MODE1/2048', 2048),
    ('CD_ROM', 'MODE1_RAW', 'MODE1/2352', 2352),
    ('CD_ROM_XA', 'MODE2', 'MODE2/2336', 2336),
    ('CD_ROM_XA', 'MODE2_RAW', 'MODE2/2352', 2352),
    ('CD_ROM_XA', 'MODE2_FORM1', 'MODE2/2048', 2048),
    ('CD_ROM_XA', 'MODE2_FORM2', 'MODE2/2324', 2324),
    ('CD_ROM_XA', 'MODE2_FORM_MIX', 'MODE2/2336', 2336),
    ('CD_I', 'MODE2', 'CDI/2336', 2336),
    ('CD_I', 'MODE2_RAW', 'CDI/2352', 2352),
))
def test_toc_modes(session: str, mode: str, kind: str, sector_size: int) -> None:
    sheet = _sheet(f'{session}\nTRACK {mode}\nDATAFILE "data.bin"', {'data.bin': io.BytesIO(bytes(sector_size))})
    assert sheet.tracks[0].sector_size == sector_size
    assert sheet.tracks[0].track_type is CUETrackType(kind)


def test_data_ranges_and_index_positions() -> None:
    '''The lengths of data segments may use bytes or sectors, with byte offsets independent of track mode.'''
    first = b'a' * 2048
    second = b'b' * 2048
    source = io.BytesIO(b'header' + first + second)
    sheet = _sheet(
        'CD_ROM\nCATALOG "1234567890123"\nFIRST_TRACK_NO 2\n'
        'CD_TEXT { LANGUAGE 0 { TITLE "Example // with { braces }" } }\n'
        'TRACK MODE1\nNO COPY\nZERO MODE1 00:00:01\nSTART\n'
        'DATAFILE "same//data.bin" #6 2048 // explicit data offset\n'
        'DATAFILE "same//data.bin" # 2054 00:00:01\n'
        'END\nZERO 2048\nINDEX 00:00:01\n'
        'TRACK MODE1\nPREGAP 00:00:02\nDATAFILE "same//data.bin" #6',
        {'same//data.bin': source},
    )
    first_track, second_track = sheet.tracks
    assert (first_track.number, second_track.number) == (2, 3)
    assert sheet.lbas == (1, 6)
    assert first_track.stored_pregap == 1
    assert first_track.indexes == (1, 2)
    assert first_track.read() == first + second + bytes(2048)
    assert second_track.stored_pregap == 0
    assert second_track.read() == first + second
    first_track.seek(-2049, 2)
    assert first_track.read(2) == b'b\0'


@pytest.mark.parametrize('swap', (False, True))
@pytest.mark.parametrize('wav', (False, True))
def test_pcm_audio(swap: bool, wav: bool) -> None:
    '''Audio offsets in samples are stereo frames, and WAVE and raw have opposite byte orders.'''
    source = io.BytesIO()
    if wav:
        with wave.open(source, 'wb') as output:
            output.setparams((2, 2, 44100, 0, 'NONE', 'not compressed'))
            output.writeframes(b'\x07\x06\x05\x04\x01\x02\x03\x04')
    else:
        source.write(b'\x06\x07\x04\x05\x02\x01\x04\x03')
    name = 'audio.wav' if wav else 'audio.raw'
    modifier = ' SWAP' if swap else ''
    track = _sheet(
        f'CD_DA\nTRACK AUDIO\nSILENCE 1\nAUDIOFILE "{name}"{modifier} 1 1',
        {name: source},
    ).tracks[0]
    samples = b'\x02\x01\x04\x03' if swap else b'\x01\x02\x03\x04'
    track.seek(5)
    assert track.read(2) == samples[1:3]
    track.seek(0)
    assert track.read() == bytes(4) + samples + bytes(2344)


@pytest.mark.parametrize(('text', 'error'), (
    ('CD_DA', ValueError),
    ('CD_ROM STATUS', ValueError),
    ('TRACK', ValueError),
    ('TRACK MODE0', NotImplementedError),
    ('TRACK MODE1 FIFO "pipe" 2048', NotImplementedError),
    ('TRACK MODE1 DATAFILE "-"', ValueError),
    ('TRACK MODE1 DATAFILE "missing.bin"', KeyError),
    ('TRACK MODE1 DATAFILE "data.bin" #2048 1', ValueError),
    ('TRACK AUDIO FILE "audio.mp3" 0', NotImplementedError),
    ('TRACK AUDIO FILE "bad.wav" 0', ValueError),
    ('TRACK MODE1 START 00:00:01 ZERO 2048', ValueError),
    ('TRACK MODE1 PREGAP 00:00:75 ZERO 2048', ValueError),
    ('TRACK MODE1 ZERO 2048 INDEX 00:00:01', ValueError),
    ('TRACK MODE1 ZERO 2048 END', ValueError),
    ('TRACK MODE1 ZERO 2048 // HIGH-DENSITY AREA', ValueError),
    ('TRACK MODE1 PREGAP 100:00:00 ZERO 2048\n// HIGH-DENSITY AREA\nTRACK MODE1 ZERO 2048', ValueError),
    ('CD_TEXT { LANGUAGE 0 { TITLE "Unterminated block" }', ValueError),
))
def test_invalid_toc(text: str, error: type[Exception]) -> None:
    with pytest.raises(error):
        _sheet(text, {'data.bin': io.BytesIO(bytes(2048)), 'bad.wav': io.BytesIO(b'not a wave file')})


@pytest.mark.parametrize('encoding', ('utf-8-sig', 'latin-1'))
def test_null_byte(encoding: str) -> None:
    '''Descriptors containing a null byte are rejected before the files they name are resolved.'''
    with pytest.raises(ValueError, match='disc.toc: TOC sheet contains a null byte'):
        TOCSheet(io.BytesIO(b'CD_ROM\nTRACK MODE1\nDATAFILE "data.bin"\n\0'), files={}, name='disc.toc', encoding=encoding)


@pytest.mark.parametrize('encoding', ('utf-16', 'utf-32-le'))
def test_encodings_with_null_bytes(encoding: str) -> None:
    '''Null bytes are not rejected in encodings that use them to encode ASCII text.'''
    text = 'CD_ROM\nTRACK MODE1\nDATAFILE "data.bin"\n'
    sheet = TOCSheet(io.BytesIO(text.encode(encoding)), files={'data.bin': io.BytesIO(bytes(2048))}, encoding=encoding)
    assert sheet.tracks[0].sector_size == 2048


def _wave(*chunks: tuple[bytes, bytes], size: int | None = None) -> io.BytesIO:
    body = b'WAVE' + b''.join(kind + len(data).to_bytes(4, 'little') + data for kind, data in chunks)
    return io.BytesIO(b'RIFF' + (len(body) if size is None else size).to_bytes(4, 'little') + body)


STEREO: Final = struct.pack('<HHIIHH', 1, 2, 44100, 176400, 4, 16)


@pytest.mark.parametrize(('text', 'error', 'message'), (
    ('CATALOG 1234567890123', ValueError, 'Expected a quoted TOC string'),
    ('CD_TEXT LANGUAGE', ValueError, 'Expected a TOC CD_TEXT block'),
    ('FIRST_TRACK_NO -1', ValueError, 'Expected a nonnegative TOC integer'),
    ('TRACK MODE1 ZERO 2048 INDEX 1', ValueError, 'Expected a TOC timestamp'),
    ('TRACK MODE1 FILE "data.bin" 0', ValueError, 'FILE requires an audio track'),
    ('TRACK MODE1 ZERO AUDIO 2048', NotImplementedError, 'TOC ZERO changes the track mode'),
    ('TRACK MODE1 RW ZERO RW_RAW 2144', NotImplementedError, 'TOC ZERO changes the subchannel mode'),
    ('TRACK AUDIO SILENCE 0', ValueError, 'SILENCE requires a positive length'),
    ('TRACK MODE1 ZERO 2048 PREGAP 00:00:01', ValueError, 'TOC PREGAP must precede track data'),
    ('TRACK MODE1 START PREGAP 00:00:01 ZERO 2048', ValueError, 'TOC PREGAP must precede track data'),
    ('TRACK MODE1 START START ZERO 2048', ValueError, 'Duplicate TOC track start'),
    ('TRACK MODE1 ZERO 2048 END END', ValueError, 'Duplicate TOC track end'),
    ('TRACK MODE1 NO AUDIO ZERO 2048', ValueError, 'Invalid TOC track flag'),
    ('TRACK MODE1 ISRC ABCDE1234567', ValueError, 'Expected a quoted TOC string'),
    ('TRACK MODE1 MODE2 ZERO 2048', ValueError, 'Unsupported TOC track command: MODE2'),
    ('TRACK MODE1 ZERO 00:00:03 INDEX 00:00:01 END 00:00:01', ValueError, 'Too many or duplicate TOC track indexes'),
    ('TRACK AUDIO FILE "short.wav" 0', ValueError, 'Truncated TOC WAVE chunk'),
    ('TRACK AUDIO FILE "mono.wav" 0', ValueError, 'TOC WAVE requires stereo 44.1 kHz 16-bit PCM'),
    ('TRACK AUDIO FILE "odd.wav" 0', ValueError, 'TOC WAVE requires stereo 44.1 kHz 16-bit PCM'),
    ('TRACK AUDIO FILE "empty.wav" 0', ValueError, 'TOC WAVE has no data chunk'),
))
def test_invalid_toc_statements(text: str, error: type[Exception], message: str) -> None:
    '''Statements outside the cdrdao grammar, or that cdrdao rejects, MUST be rejected with a specific error.'''
    files = {
        'data.bin': io.BytesIO(bytes(2048)),
        'short.wav': io.BytesIO(b'RIFF' + (0x24).to_bytes(4, 'little') + b'WAVEfmt ' + (0x40).to_bytes(4, 'little') + STEREO),
        'mono.wav': _wave((b'fmt ', struct.pack('<HHIIHH', 1, 1, 44100, 88200, 2, 16)), (b'data', bytes(4))),
        'odd.wav': _wave((b'fmt ', STEREO), (b'data', bytes(2))),
        'empty.wav': _wave((b'LIST', b'abcd'), (b'fmt ', STEREO)),
    }
    with pytest.raises(error, match=message):
        _sheet('CD_DA\n' + text if text.startswith('TRACK') else text, files)


def test_wave_skips_padded_chunks() -> None:
    '''RIFF chunks of odd size MUST be followed by a pad byte before the next chunk.'''
    source = _wave((b'LIST', b'abc\0'), (b'fmt ', STEREO), (b'data', b'\x01\x02\x03\x04'))
    raw = source.getvalue()
    # Rewrite the LIST chunk size as 3, keeping its pad byte.
    source = io.BytesIO(raw[:0x10] + (3).to_bytes(4, 'little') + raw[0x14:])
    track = _sheet('CD_DA\nTRACK AUDIO\nFILE "a.wav" 0', {'a.wav': source}).tracks[0]
    assert track.read(4) == b'\x01\x02\x03\x04'


def test_track_metadata_statements() -> None:
    '''Flags, ISRC codes, and channel statements MUST be accepted and ignored.'''
    sheet = _sheet(
        'CD_DA\nTRACK AUDIO\nCOPY\nNO PRE_EMPHASIS\nPRE_EMPHASIS\nTWO_CHANNEL_AUDIO\nFOUR_CHANNEL_AUDIO\n'
        'ISRC "USABC1234567"\nSILENCE 588',
    )
    assert sheet.tracks[0].read() == bytes(2352)


def test_cdg_zero_audio() -> None:
    '''ZERO AUDIO with matching subchannels MUST be accepted in an audio track with subchannels.'''
    track = _sheet('CD_DA\nTRACK AUDIO RW\nZERO AUDIO RW 1').tracks[0]
    assert track.track_type is CUETrackType.CDG
    assert track.read() == bytes(2448)


def test_end_after_pregap() -> None:
    '''An END time MUST be counted from the start of the track data, excluding the PREGAP.'''
    track = _sheet('CD_ROM\nTRACK MODE1\nPREGAP 00:00:01\nZERO 00:00:03\nEND 00:00:03').tracks[0]
    assert track.indexes == (2,)


def test_zero_bytes() -> None:
    zero = _ZeroBytes(4)
    assert zero.seek(-1, 2) == 3
    assert zero.tell() == 3
    assert zero.read() == bytes(1)
    assert zero.read(5) == b''
    with pytest.raises(ValueError, match='Invalid seek origin'):
        zero.seek(0, 3)
    with pytest.raises(ValueError, match='Negative seek position'):
        zero.seek(-1)
    assert zero.tell() == 4


def test_swapped_audio_end() -> None:
    audio = _SwappedAudio(io.BytesIO(b'\x01\x02\x03\x04'), start=0, size=4, name='audio.raw')
    audio.seek(3)
    assert audio.read() == b'\x03'
    assert audio.read() == b''


def test_high_density_area() -> None:
    '''Tracks after the high-density marker MUST start at LBA 45000.'''
    sheet = _sheet('CD_ROM\nTRACK MODE1\nZERO 2048\n// HIGH-DENSITY AREA\nTRACK MODE1\nZERO 2048')
    assert sheet.gd_rom
    assert sheet.lbas == (0, 45000)


def test_data_with_subchannels() -> None:
    '''Data tracks with RW subchannels MUST expose the sector data without the interleaved subchannel bytes.'''
    sector = b'd' * 2048 + b's' * 96
    track = _sheet('CD_ROM\nTRACK MODE1 RW_RAW\nDATAFILE "data.bin"', {'data.bin': io.BytesIO(sector * 2)}).tracks[0]
    assert track.read() == b'd' * 4096
