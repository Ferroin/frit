# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the ports of the serial number detection of RetroArch's database scanner.

   Expectations follow detect_system(), intfstream_get_serial(), detect_ps2_game(), detect_psp_game(), and
   detect_wii_game() in RetroArch (tasks/task_database_cue.c), and the handling of ISO files in
   task_database_iterate_start() in RetroArch (tasks/task_database.c).

   https://github.com/libretro/RetroArch/blob/master/tasks/task_database_cue.c
   https://github.com/libretro/RetroArch/blob/master/tasks/task_database.c
'''

from typing import TYPE_CHECKING, cast
lazy import io
lazy import struct
lazy import zlib

lazy from types import SimpleNamespace

import pytest

from frit.core.rom.optical import retroarch
from frit.core.rom.optical.retroarch import LibRetroBareImage, detect_system, ps2_serial, psp_serial, serial, wii_serial
lazy from frit.core.file import open_file
lazy from frit.core.formats.fallback.disc import GenericCHD, GenericCUE
lazy from frit.core.formats.sony.ps1 import PlayStationCUE, PlayStationRaw
lazy from frit.core.rom.base import ROMFile
lazy from frit.core.rom.optical.base import DiscSource, load_chd, load_cue
lazy from frit.core.rom.optical.cue import CUETrack, CUETrackType
lazy from frit.core.rom.systems import dreamcast, gamecube, megacd, playstation, saturn
lazy from tests.core.formats.sony.conftest import Disc, build_track, exe
lazy from tests.core.rom.optical.chd.builder import V5Hunk, build_v5, build_v5_uncompressed, cht2, deflate
lazy from tests.upstream_ids import check_libretro_id, libretro_crc, retroarch_cue_crc

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from pathlib import Path

    from frit.core.rom.optical.chd.file import CHDFile


def _at(offset: int, data: bytes, size: int = 0x10000) -> bytes:
    return bytes(offset) + data + bytes(max(0, size - offset - len(data)))


@pytest.mark.parametrize('system, magic, offset', retroarch.MAGIC_NUMBERS)
def test_detect_system(system: str, magic: bytes, offset: int) -> None:
    data = _at(offset, magic)
    # An earlier entry of the table wins, so the zero bytes around each magic number must match no other entry.
    assert detect_system(data) == system


def test_detect_system_none() -> None:
    assert detect_system(bytes(0x10000)) is None
    assert detect_system(b'') is None
    # Only the first 10 bytes of the CD-i magic number are compared, so the byte after them may be anything.
    assert detect_system(b'\0' + b'\xff' * 11) == 'Philips - CD-i'


@pytest.mark.parametrize('text, expected', (
    (b'SLUS_200.01;1', 'SLUS-20001'),
    (b'SLPS_02.261;1', 'SLPS-02261'),
    (b'SCES_12345;1', 'SCES-12345'),
    (b'SLUS_20\x1201;1', 'SLUS-20\x1201'),
    (b'SLUS_200\x12\x12;', 'SLUS-20033'),
    (b'SLUS_ 2 0 0', 'SLUS-20'),
    (b'ROSE_1\0', 'ROSE-1'),
))
def test_ps2_serial(text: bytes, expected: str) -> None:
    assert ps2_serial(b'BOOT2 = cdrom0:\\' + text) == expected


def test_ps2_serial_limits() -> None:
    assert ps2_serial(b'no serial number') is None
    # detect_ps2_game() tries no position in the last 12 bytes of the 600000 it reads, the last of which is a NUL byte.
    assert ps2_serial(_at(600_000 - 13, b'SLUS_20001', 600_000)) == 'SLUS-20001'
    assert ps2_serial(_at(600_000 - 12, b'SLUS_20001', 600_000)) is None
    assert ps2_serial(_at(600_000, b'SLUS_20001', 600_000)) is None


@pytest.mark.parametrize('data, expected', (
    (b'xxULUS-10041|0001', 'ULUS-10041'),
    (b'NPJZ-0001\0', 'NPJZ-0001'),
    (b'ULUS-1004', None),
    (b'ULUS-10041', 'ULUS-10041'),
    (b'ULUS_10041', None),
))
def test_psp_serial(data: bytes, expected: str | None) -> None:
    assert psp_serial(data) == expected


def test_psp_serial_limit() -> None:
    assert psp_serial(_at(300_000 - 10, b'ULUS-10041', 300_010)) == 'ULUS-10041'
    assert psp_serial(_at(300_000 - 9, b'ULUS-10041', 300_010)) is None


@pytest.mark.parametrize('data, expected', (
    (b'RMGE01', 'RMGE01'),
    (b'RMG\0\0\0', 'RMG'),
    (b'\0MGE01', None),
    (b' MGE01', None),
    (b'WBFS' + bytes(0x1fc) + b'RMGP01', 'RMGP01'),
    (b'RVZ\x01' + bytes(0x54) + b'RMGJ01', 'RMGJ01'),
    (b'WIA\x01' + bytes(0x54) + b'RMGK01', 'RMGK01'),
))
def test_wii_serial(data: bytes, expected: str | None) -> None:
    assert wii_serial(data) == expected


def test_serial_sony() -> None:
    ps2 = _at(0x9320, b'PLAYSTATION', 0x10000) + b'SLUS_200.01;1'
    assert serial(ps2, 'Game (Disc 2).iso') == 'SLUS-20001-1'
    assert serial(_at(0x8008, b'PLAYSTATION'), 'Game.iso') is None
    psp = _at(0x8008, b'PSP GAME') + b'ULUS-10041|'
    assert serial(psp, 'Game (Disc 1).iso') == 'ULUS-10041-0'
    boot = b'BOOT = cdrom:\\SLUS_007.12;1'
    ps1_data = _at(0x100, boot, 0x24f8) + b'Sony Computer Entertainment Inc.'
    assert serial(ps1_data, 'Game.iso') == playstation.libretro_serial(ps1_data) == 'SLUS-00712'
    assert serial(_at(0x24f8, b'Sony Computer '), 'Game.iso') is None


def test_serial_nintendo() -> None:
    wii = b'RMGE01' + bytes(0x12) + b'\x5d\x1c\x9e\xa3'
    assert serial(wii, 'Game (Disc B).iso') == 'RMGE01-1'
    assert serial(b'\0' + wii[1:], 'Game.iso') is None
    gc = b'GALE01' + bytes(0x16) + b'\xc2\x33\x9f\x3d'
    assert serial(gc, 'Game.iso') == gamecube.libretro_serial('GALE', 'Game.iso')
    assert serial(gc, 'Game.iso') is not None


@pytest.mark.parametrize('name, magic', (('dreamcast', b'SEGA SEGAKATANA'), ('megacd', b'SEGADISCSYSTEM'), ('saturn', b'SEGA SEGASATURN')))
def test_serial_sega(name: str, magic: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    module = {'dreamcast': dreamcast, 'megacd': megacd, 'saturn': saturn}[name]
    calls: list[tuple[bytes, str]] = []

    def libretro_serial(data: bytes, name: str) -> str:
        calls.append((data, name))
        return 'T-1'

    monkeypatch.setattr(module, 'libretro_serial', libretro_serial)
    data = _at(0x10, magic)
    assert serial(data, 'Game.iso') == 'T-1'
    assert calls == [(data, 'Game.iso')]


def test_serial_without_one() -> None:
    assert serial(b'\0' + b'\xff' * 10 + b'\0', 'Game (Disc 2).iso') is None
    assert serial(bytes(0x10000), 'Game (Disc 2).iso') is None


def test_bare_image_requires_optical_rom() -> None:
    with pytest.raises(TypeError, match='optical-media'):
        LibRetroBareImage().update(object())  # type: ignore[arg-type]


def test_bare_image_value(tmp_path: Path) -> None:
    '''The ID of a bare image depends only on its extension and stored data.'''
    files = {'SYSTEM.CNF': b'BOOT = cdrom:\\SLUS_007.12;1\n', 'SLUS_007.12': exe(b'example program')}
    data = build_track(Disc(files=files, mode=2))
    for name, expected in (('Game (Disc 2).ISO', 'SLUS-00712-1|serial'), ('Game.bin', f'{zlib.crc32(data):08X}|crc')):
        path = tmp_path / name
        path.write_bytes(data)
        rom = PlayStationRaw(path)
        rom['raw'].seek(7)
        assert rom.hashes['libretro_crc'] == expected
        assert rom['raw'].tell() == 7


def _sheet(*lines: str) -> bytes:
    return ''.join(f'{line}\n' for line in lines).encode()


def test_cue_tokens() -> None:
    tokens = retroarch._CUETokens(b'FILE "a b.bin" BINARY\r\n\tTRACK x"y" "' + b'z' * 300 + b'" END')
    found = []
    while tokens.read():
        found.append(tokens.token)
    assert found == [b'FILE', b'a b.bin', b'BINARY', b'TRACK', b'x', b'y', b'z' * 254, b'z' * 46]
    # A token that the sheet ends in is written over the previous ones, without ending it.
    assert tokens.token == b'END' + b'z' * 43
    assert tokens.next() == b'END' + b'z' * 43


@pytest.mark.parametrize('value, expected', (
    (b'00:00:01', 2352), (b'01:02:03', ((60 + 2) * 75 + 3) * 2352), (b'::', 0), (b'+1:-0:2', (75 * 60 + 2) * 2352),
    (b'00:00', None), (b'+:00:00', None), (b'00:00:00x', None),
    (b' 00:\t00:01 x', 2352), (b'00:00:01\t', 2352), (b'00: :00', None), (b'00:00:01\n', None),
))
def test_index_offset(value: bytes, expected: int | None) -> None:
    assert retroarch._index_offset(value) == expected


def test_cue_track_spans() -> None:
    files = {'a.bin': io.BytesIO(bytes(10 * 2352)), 'b.bin': io.BytesIO(bytes(3 * 2352))}
    sheet = _sheet(
        'FILE "a.bin" BINARY', 'TRACK 01 MODE1/2352', 'INDEX 01 00:00:00', 'TRACK 02 AUDIO', 'INDEX 00 00:00:02',
        'INDEX 01 00:00:03', 'TRACK 03 MODE2/2352', 'INDEX 01 00:00:04', 'FILE "b.bin" BINARY', 'TRACK 04 MODE1/2048',
        'INDEX 01 00:00:00',
    )
    # Track 1 spans to track 2's first INDEX, track 3 to the end of a.bin, and track 4 all of b.bin.
    assert retroarch.cue_track(sheet, files, first=True) == ('a.bin', 0, 2 * 2352)
    assert retroarch.cue_track(sheet, files, first=False) == ('a.bin', 4 * 2352, 6 * 2352)
    later = _sheet('FILE "b.bin" BINARY', 'TRACK 01 AUDIO', 'INDEX 01 00:00:00', 'FILE "a.bin" BINARY', 'TRACK 02 MODE1/2352',
                   'INDEX 01 00:00:00')
    assert retroarch.cue_track(later, files, first=True) == ('a.bin', 0, 10 * 2352)
    two_files = _sheet('FILE "b.bin" BINARY', 'TRACK 01 MODE1/2352', 'INDEX 01 00:00:00', 'FILE "a.bin" BINARY', 'TRACK 02 MODE1/2352',
                       'INDEX 01 00:00:00')
    assert retroarch.cue_track(two_files, files, first=True) == ('b.bin', 0, 3 * 2352)
    assert retroarch.cue_track(two_files, files, first=False) == ('a.bin', 0, 10 * 2352)


@pytest.mark.parametrize('encoding', ('utf-8', 'latin-1'))
def test_cue_track_file_name_encoding(encoding: str) -> None:
    '''File names are decoded as the CUE sheet loader decodes them, so that they are found in the files it loaded.'''
    sheet = 'FILE "café.bin" BINARY\nTRACK 01 MODE1/2352\nINDEX 01 00:00:00\n'.encode(encoding)
    files = {'café.bin': io.BytesIO(bytes(2352))}
    for first in (True, False):
        assert retroarch.cue_track(sheet, files, first=first) == ('café.bin', 0, 2352)


def test_cue_track_split_file_name() -> None:
    '''RetroArch splits tokens that are too long, even within a character, and does not find the file.'''
    name = 'z' * 253 + '\u00e9.bin'
    sheet = f'FILE "{name}" BINARY\nTRACK 01 MODE1/2352\nINDEX 01 00:00:00\n'.encode()
    assert retroarch.cue_track(sheet, {name: io.BytesIO(bytes(2352))}, first=True) is None


def test_cue_track_without_span() -> None:
    files = {'a.bin': io.BytesIO(bytes(4 * 2352))}
    assert retroarch.cue_track(_sheet('FILE "a.bin" BINARY', 'TRACK 01 AUDIO', 'INDEX 01 00:00:00'), files, first=False) is None
    # A missing file has no size, so its last track has no span, and a malformed INDEX fails the whole sheet.
    assert retroarch.cue_track(_sheet('FILE "x.bin" BINARY', 'TRACK 01 MODE1/2352', 'INDEX 01 00:00:00'), files, first=False) is None
    assert retroarch.cue_track(_sheet('FILE "a.bin" BINARY', 'TRACK 01 MODE1/2352', 'INDEX 01 00:00'), files, first=False) is None
    # An INDEX running backwards gives no span.
    backwards = _sheet('FILE "a.bin" BINARY', 'TRACK 01 MODE1/2352', 'INDEX 01 00:00:03', 'TRACK 02 AUDIO', 'INDEX 01 00:00:01')
    assert retroarch.cue_track(backwards, files, first=False) is None


@pytest.mark.parametrize(('name', 'mode', 'expected'), (
    # The last time is read as `00:00:0152` with what is left of `MODE1/2352`.
    ('a.bin', 'MODE1/2352', ('a.bin', 152 * 2352, 48 * 2352)),
    ('abcdefgh.bin', 'MODE2/2336', ('abcdefgh.bin', 136 * 2352, 64 * 2352)),
    # What is left of a name longer than the mode follows it.
    ('abcdefgh', 'CDG', ('abcdefgh', 2352, 199 * 2352)),
    ('abcdefgh.bin', 'CDG', None),
    ('abcdefgh i.bin', 'CDG', ('abcdefgh i.bin', 2352, 199 * 2352)),
))
def test_cue_track_without_final_line_break(name: str, mode: str, expected: tuple[str, int, int] | None) -> None:
    files = {name: io.BytesIO(bytes(200 * 2352))}
    sheet = f'FILE "{name}" BINARY\nTRACK 01 {mode}\nINDEX 01 00:00:01'.encode()

    for first in (False, True):
        assert retroarch.cue_track(sheet, files, first=first) == expected
        assert retroarch.cue_track(sheet + b'\n', files, first=first) == (name, 2352, 199 * 2352)


def test_cue_track_cdi() -> None:
    sync = b'\0' + b'\xff' * 10 + b'\0'
    sheet = _sheet('FILE "a.bin" BINARY', 'TRACK 01 AUDIO', 'INDEX 01 00:00:00')
    assert retroarch.cue_track(sheet, {'a.bin': io.BytesIO(sync + bytes(2340))}, first=False) == ('a.bin', 0, 2352)
    assert retroarch.cue_track(sheet, {'a.bin': io.BytesIO(bytes(2352))}, first=False) is None
    second = _sheet('FILE "a.bin" BINARY', 'TRACK 01 MODE1/2352', 'INDEX 01 00:00:00', 'TRACK 02 AUDIO', 'INDEX 01 00:00:01')
    assert retroarch.cue_track(second, {'a.bin': io.BytesIO(sync + bytes(4692))}, first=False) == ('a.bin', 0, 2352)


@pytest.mark.parametrize('lines, expected', (
    # The first track of the second session spans to the end of its file, the next track, or the next file.
    (('REM SESSION 02', 'TRACK 02 AUDIO', 'INDEX 01 00:00:02'), ('a.bin', 2 * 2352, 2 * 2352)),
    (('REM SESSION 02', 'TRACK 02 AUDIO', 'INDEX 01 00:00:01', 'TRACK 03 AUDIO', 'INDEX 01 00:00:03'), ('a.bin', 2352, 2 * 2352)),
    (('REM SESSION 02', 'TRACK 02 AUDIO', 'INDEX 01 00:00:01', 'FILE "b.bin" BINARY', 'TRACK 03 AUDIO', 'INDEX 01 00:00:00'),
     ('a.bin', 2352, 3 * 2352)),
    (('REM SESSION 02', 'TRACK 02 AUDIO', 'INDEX 00 00:00:01', 'INDEX 01 00:00:02'), ('a.bin', 2352, 3 * 2352)),
    (('REM SESSION 02', 'TRACK 02 AUDIO', 'INDEX 01 00:00:01', 'TRACK 03 AUDIO', 'INDEX 01 00:00:02', 'FILE "b.bin" BINARY',
      'TRACK 04 AUDIO', 'INDEX 01 00:00:00'), ('a.bin', 2352, 2352)),
    # A data track, a third session, or a malformed session number leaves it out.
    (('REM SESSION 02', 'TRACK 02 MODE1/2352', 'INDEX 01 00:00:01'), ('a.bin', 2352, 3 * 2352)),
    (('REM SESSION x', 'TRACK 02 AUDIO', 'INDEX 01 00:00:01'), None),
    # The sheet is read as tokens, ignoring line breaks.
    (('REM', 'SESSION 02', 'TRACK 02 AUDIO', 'INDEX 01 00:00:01'), ('a.bin', 2352, 3 * 2352)),
    (('SESSION 02', 'TRACK 02 AUDIO', 'INDEX 01 00:00:01'), None),
    (('REM SESSION 02', 'TRACK 02 AUDIO', 'INDEX 01 00:00:04'), None),
))
def test_cue_track_second_session(lines: tuple[str, ...], expected: tuple[str, int, int] | None) -> None:
    files = {'a.bin': io.BytesIO(bytes(4 * 2352)), 'b.bin': io.BytesIO(bytes(2352))}
    sheet = _sheet('FILE "a.bin" BINARY', 'TRACK 01 AUDIO', 'INDEX 01 00:00:00', *lines)
    assert retroarch.cue_track(sheet, files, first=False) == expected
    if expected is not None and expected[2] == 3 * 2352 and 'MODE1' in ''.join(lines):
        assert retroarch.cue_track(sheet, files, first=True) == expected
    else:
        assert retroarch.cue_track(sheet, files, first=True) is None


def _track(number: int, track_type: CUETrackType, data: bytes) -> CUETrack:
    return CUETrack(io.BytesIO(data), start=0, size=len(data), number=number, track_type=track_type)


def test_chd_track() -> None:
    audio = _track(1, CUETrackType.AUDIO, bytes(2 * 2352))
    small = _track(2, CUETrackType.MODE1_2048, bytes(2 * 2048))
    large = _track(3, CUETrackType.MODE2_2352, bytes(3 * 2352))
    tie = _track(4, CUETrackType.MODE1_2048, bytes(3 * 2048))
    assert retroarch.chd_track((), first=False) is None
    assert retroarch.chd_track((audio,), first=False) is None
    assert retroarch.chd_track((audio, small, large, tie), first=True) is small
    assert retroarch.chd_track((audio, small, large, tie), first=False) is large
    cdi = _track(1, CUETrackType.AUDIO, b'\0' + b'\xff' * 10 + b'\0' + bytes(2340))
    assert retroarch.chd_track((cdi, large), first=False) is cdi
    # Zero bytes are read ahead of a track with a pregap that is not stored, instead of the sync pattern.
    assert retroarch.chd_track((cdi, large), first=False, pregaps={1: 2}) is large
    # Pregaps that are not stored are not counted when comparing tracks.
    assert retroarch.chd_track((audio, small, large, tie), first=False, pregaps={2: 9}) is large


def _source(name: str, raw: bytes, files: dict[str, bytes], tracks: tuple[CUETrack, ...] = (), *, chd: bool = False) -> DiscSource:
    return DiscSource(
        raw=ROMFile(file=io.BytesIO(raw), name=name), files=frozendict({key: io.BytesIO(value) for key, value in files.items()}),
        separate_files=not chd, tracks=tracks, libretro_source=name, lbas=tuple(0 for _ in tracks),
        # DVD-style images have no track metadata.
        chd=cast('CHDFile', SimpleNamespace(
            header=SimpleNamespace(has_parent=False), find_metadata=lambda _tag: iter(()),
        )) if chd else None,
    )


def test_disc_serial_and_crc_data() -> None:
    track = bytearray(0x10000)
    track[0x8008:0x8010] = b'PSP GAME'
    track[0x9000:0x900a] = b'ULUS-10041'
    data = bytes(track)
    sheet = _sheet('FILE "a.bin" BINARY', 'TRACK 01 MODE1/2048', 'INDEX 01 00:00:00')

    cue = _source('disc.CUE', sheet, {'a.bin': data})
    assert retroarch.disc_serial(cue, 'disc.CUE') == 'ULUS-10041'
    crc_data = retroarch.disc_crc_data(cue, 'disc.CUE')
    assert crc_data is not None
    assert crc_data.read() == data

    # The span from a 2048-byte sector track's INDEX is computed as if sectors held 2352 bytes, and cut at the end of its file.
    offset = _sheet('FILE "a.bin" BINARY', 'TRACK 01 MODE1/2048', 'INDEX 01 00:00:01')
    crc_data = retroarch.disc_crc_data(_source('disc.cue', offset, {'a.bin': data}), 'disc.cue')
    assert crc_data is not None
    assert crc_data.read() == data[2352:]

    missing = _source('disc.cue', sheet, {})
    assert retroarch.disc_serial(missing, 'disc.cue') is None
    assert retroarch.disc_crc_data(missing, 'disc.cue') is None
    no_data = _source('disc.cue', _sheet('FILE "a.bin" BINARY', 'TRACK 01 AUDIO', 'INDEX 01 00:00:00'), {'a.bin': bytes(2352)})
    assert retroarch.disc_serial(no_data, 'disc.cue') is None
    assert retroarch.disc_crc_data(no_data, 'disc.cue') is None

    chd_track = _track(1, CUETrackType.MODE1_2048, data)
    chd = _source('disc.chd', b'MComprHD', {}, (chd_track,), chd=True)
    assert retroarch.disc_serial(chd, 'disc.chd') == 'ULUS-10041'
    assert retroarch.disc_crc_data(chd, 'disc.chd') is chd_track
    audio_chd = _source('disc.chd', b'MComprHD', {}, (_track(1, CUETrackType.AUDIO, bytes(2352)),), chd=True)
    assert retroarch.disc_serial(audio_chd, 'disc.chd') is None

    toc = _source('disc.toc', b'CD_ROM\n', {'a.bin': data})
    assert retroarch.disc_serial(toc, 'disc.toc') is None
    assert retroarch.disc_crc_data(toc, 'disc.toc') is None


@pytest.mark.parametrize(('lead', 'tail', 'expected_serial', 'has_crc'), (
    pytest.param(0, 0, 'ULUS-10041', True, id='from-start'),
    pytest.param(1, 0, None, False, id='offset'),
    # Only the part that is searched for a serial number has to be in the file.
    pytest.param(1, 600 * 1024, 'ULUS-10041', False, id='offset-large'),
))
def test_cue_span_past_end(lead: int, tail: int, expected_serial: str | None, has_crc: bool) -> None:
    '''A span that extends past the end of its file is only read if it starts at the beginning of the file.'''
    track = bytearray(0x10000)
    track[0x8008:0x8010] = b'PSP GAME'
    track[0x9000:0x900a] = b'ULUS-10041'
    data = bytes(lead * 2352) + track + bytes(tail)
    sheet = _sheet(
        'FILE "a.bin" BINARY', 'TRACK 01 MODE1/2048', f'INDEX 01 00:00:{lead:02}', 'TRACK 02 AUDIO', 'INDEX 01 00:10:00',
    )
    source = _source('disc.cue', sheet, {'a.bin': data})

    assert retroarch.disc_serial(source, 'disc.cue') == expected_serial
    crc_data = retroarch.disc_crc_data(source, 'disc.cue')
    if has_crc:
        assert crc_data is not None
        assert crc_data.read() == data
    else:
        assert crc_data is None


@pytest.mark.parametrize('start', (0, 10))
def test_cue_span_past_end_image(tmp_path: Path, start: int) -> None:
    '''Tracks with 2048-byte sectors can span past the end of their file, as RetroArch computes offsets for 2352-byte sectors.'''
    (tmp_path / 'disc.bin').write_bytes(b'\1' * 200 * 2048 + bytes(10 * 2352))
    path = tmp_path / 'disc.cue'
    path.write_text(
        f'FILE "disc.bin" BINARY\n  TRACK 01 MODE1/2048\n    INDEX 01 00:00:{start:02}\n'
        '  TRACK 02 AUDIO\n    INDEX 01 00:02:50\n',
    )
    expected = retroarch_cue_crc(path)

    assert (expected is None) is bool(start)
    check_libretro_id(GenericCUE(path), expected)


def test_disc_crc_data_gdi() -> None:
    '''The largest file holding a track that is not an AUDIO track is read whole, whatever the offset of the track.'''
    files = {'a.bin': bytes(2 * 2352), 'b.raw': b'\1' * 9 * 2352, 'c.bin': b'\2' * (5 * 2352 + 7), 'd.bin': b'\3' * (5 * 2352 + 7)}
    types = (CUETrackType.MODE1_2352, CUETrackType.AUDIO, CUETrackType.MODE1_2352, CUETrackType.MODE1_2352)

    def tracks(kinds: Sequence[CUETrackType]) -> tuple[CUETrack, ...]:
        return tuple(
            CUETrack(io.BytesIO(data), start=0, size=2352, number=number, track_type=kind, file_name=name)
            for number, ((name, data), kind) in enumerate(zip(files.items(), kinds, strict=True), 1)
        )

    crc_data = retroarch.disc_crc_data(_source('disc.GDI', b'4\n', files, tracks(types)), 'disc.GDI')
    assert crc_data is not None
    assert crc_data.name == 'c.bin'
    assert crc_data.read() == files['c.bin']
    audio = _source('disc.gdi', b'4\n', files, tracks((CUETrackType.AUDIO,) * 4))
    assert retroarch.disc_crc_data(audio, 'disc.gdi') is None
    assert retroarch.disc_serial(audio, 'disc.gdi') is None


@pytest.mark.parametrize(('pgtype', 'prefix'), (
    pytest.param('MODE1', bytes(2 * 2048), id='not-stored'),
    pytest.param('VMODE1', b'', id='stored'),
    # Such a pregap is not exposed by the CUE sheet FRIT makes for the image, as its sectors have another size.
    pytest.param('VMODE1_RAW', b'', id='stored-other-size'),
))
def test_chd_pregap(tmp_path: Path, pgtype: str, prefix: bytes) -> None:
    '''All frames stored for the track of a CHD image are read, and zero bytes for a pregap that is not stored.'''
    frames = [bytes((number,)) * 2048 for number in range(1, 41)]
    frames[18] = _at(0x8, b'PSP GAME', 2048)
    frames[20] = b'ULUS-10041'.ljust(2048, b'\0')
    contents = b''.join(frame.ljust(2448, b'\0') for frame in frames)
    image = bytearray(build_v5_uncompressed(
        hunk_bytes=len(contents), blocks=(1,), data=contents, metadata=[cht2(1, 'MODE1', len(frames), pregap=2, pgtype=pgtype)],
    ))
    struct.pack_into('>I', image, 0x3c, 2448)
    path = tmp_path / 'disc.chd'
    path.write_bytes(image)
    source = load_chd(open_file(path))
    crc_data = retroarch.disc_crc_data(source, 'disc.chd')

    assert crc_data is not None
    data = prefix + b''.join(frames)
    assert crc_data.read() == data
    for offset in (0, 2047, 2 * 2048 - 1, 2 * 2048, len(data)):
        crc_data.seek(offset)
        assert crc_data.tell() == offset
        assert crc_data.read(9) == data[offset:offset + 9]
    # The magic number of PSP discs is in sector 16, counting from the start of the data that is read.
    assert retroarch.disc_serial(source, 'disc.chd') == serial(data, '')


def _write_child(directory: Path, data: bytes, inherited: Collection[int], *, cd: bool, compressed: bool = True) -> Path:
    '''Write a CHD image of a disc with one track of 2048-byte sectors, with the `inherited` hunks of 2 sectors only in its parent.'''
    sector = 2448 if cd else 2048
    sectors = [data[offset:offset + 2048].ljust(sector, b'\0') for offset in range(0, len(data), 2048)]
    hunks = [b''.join(sectors[index:index + 2]) for index in range(0, len(sectors), 2)]
    metadata = [cht2(1, 'MODE1', len(sectors)) if cd else (b'DVD ', b'\0')]
    digest = b'\x11' * 20

    def build(stored: Collection[int], parent_sha1: bytes) -> bytearray:
        return bytearray(build_v5(
            hunk_bytes=2 * sector, unit_bytes=sector, codecs=(b'zlib',), metadata=metadata, parent_sha1=parent_sha1,
            symbols=[0 if index in stored else 6 for index in range(len(hunks))],
            hunks=[
                V5Hunk(code=0, data=deflate(hunk), plain=hunk) if index in stored else V5Hunk(code=6, value=index * 2)
                for index, hunk in enumerate(hunks)
            ],
        ))

    parent = build(range(len(hunks)), bytes(20))
    # The SHA-1 digest of the image, which is not checked against its data.
    parent[84:104] = digest
    (directory / 'parent.chd').write_bytes(parent)
    path = directory / 'child.chd'

    if compressed:
        path.write_bytes(build(set(range(len(hunks))) - set(inherited), digest))
    else:
        image = bytearray(build_v5_uncompressed(
            hunk_bytes=2 * sector, blocks=[0 if index in inherited else index + 1 for index in range(len(hunks))],
            data=b''.join(hunks), metadata=metadata, parent_sha1=digest,
        ))
        struct.pack_into('>I', image, 0x3c, sector)
        path.write_bytes(image)

    return path


def _psp_data(serial_offset: int | None) -> bytes:
    data = bytearray(b'\1' * 0x10000)
    data[0x8008:0x8010] = b'PSP GAME'
    if serial_offset is not None:
        data[serial_offset:serial_offset + 10] = b'ULUS-99999'
    return bytes(data)


@pytest.mark.parametrize('cd', (False, True))
@pytest.mark.parametrize(('serial_offset', 'inherited', 'has_serial'), (
    # The serial number is found before the scan reaches data in the parent.
    pytest.param(0x1000, (15,), True, id='after-serial'),
    pytest.param(0x1000, (0,), False, id='before-serial'),
    # The 3072 bytes from 0x1800 are read at once, and part of them is in the parent.
    pytest.param(0x1c00, (2,), False, id='same-window'),
    pytest.param(0x1000, (8,), False, id='magic'),
    pytest.param(None, (15,), False, id='no-serial'),
    pytest.param(None, tuple(range(16)), False, id='all'),
))
def test_chd_child(tmp_path: Path, serial_offset: int | None, inherited: tuple[int, ...], has_serial: bool, cd: bool) -> None:
    '''RetroArch does not open the parent of a CHD image, so it finds no ID if it needs data in the parent.'''
    data = _psp_data(serial_offset)
    path = _write_child(tmp_path, data, inherited, cd=cd)
    rom = GenericCHD(path)

    rom['data'].seek(0)
    assert rom['data'].read() == data
    check_libretro_id(rom, 'ULUS-99999|serial' if has_serial else None)


@pytest.mark.parametrize('cd', (False, True))
def test_chd_child_without_inherited_data(tmp_path: Path, cd: bool) -> None:
    '''A CHD image with a parent it needs no data from is identified as one without a parent.'''
    data = _psp_data(None)
    check_libretro_id(GenericCHD(_write_child(tmp_path, data, (), cd=cd)), libretro_crc(data))


@pytest.mark.parametrize('cd', (False, True))
@pytest.mark.parametrize(('serial_offset', 'inherited', 'has_serial'), ((0x5000, (2,), True), (0x1000, (1,), False)))
def test_chd_child_uncompressed(tmp_path: Path, serial_offset: int, inherited: tuple[int, ...], has_serial: bool, cd: bool) -> None:
    '''RetroArch reads data in the parent of an uncompressed CHD image as zero bytes.'''
    data = _psp_data(serial_offset)
    path = _write_child(tmp_path, data, inherited, cd=cd, compressed=False)
    rom = GenericCHD(path)

    rom['data'].seek(0)
    assert rom['data'].read() == data
    zeroed = bytearray(data)
    for hunk in inherited:
        zeroed[hunk * 4096:(hunk + 1) * 4096] = bytes(4096)
    check_libretro_id(rom, 'ULUS-99999|serial' if has_serial else libretro_crc(bytes(zeroed)))


def test_zeros() -> None:
    stream = retroarch._Zeros(10)

    assert stream.read(4) == bytes(4)
    assert stream.tell() == 4
    assert stream.read() == bytes(6)
    assert stream.read(1) == b''
    assert stream.seek(-3, io.SEEK_END) == 7
    assert stream.seek(1, io.SEEK_CUR) == 8
    assert stream.read(9) == bytes(2)
    assert stream.seek(20) == 20
    assert stream.read() == b''
    with pytest.raises(ValueError, match='Negative seek position'):
        stream.seek(-21, io.SEEK_CUR)
    with pytest.raises(ValueError, match='Invalid seek origin'):
        stream.seek(0, 3)
    assert stream.tell() == 20
    stream.close()
    assert not stream.closed
    assert stream.name == 'Pregap'


@pytest.mark.parametrize('time', ('00:00:-1', '-1:00:00'))
def test_negative_index(tmp_path: Path, time: str) -> None:
    '''RetroArch also reads an INDEX in a remark, and records no ID if it cannot seek to the offset.'''
    track = build_track(Disc(files={'PSX.EXE': exe()}))
    (tmp_path / 'disc.bin').write_bytes(track)
    path = tmp_path / 'disc.cue'
    path.write_text(f'FILE "disc.bin" BINARY\n  TRACK 01 MODE2/2352\n    REM INDEX 01 {time}\n    INDEX 01 00:00:00\n')
    source = load_cue(open_file(path))

    assert retroarch.disc_serial(source, 'disc.cue') is None
    assert retroarch.disc_crc_data(source, 'disc.cue') is None
    assert PlayStationCUE(path).hashes['libretro_crc'] == 'Not Supported'
