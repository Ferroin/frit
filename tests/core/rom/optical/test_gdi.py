# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''GDI tests derived from the syntax read by parse_gdi() in MAME (src/lib/util/cdrom.cpp).

   GDI sheets have no formal specification. The offset field, which MAME ignores, is tested as implemented here.'''

from typing import TYPE_CHECKING
lazy from io import BytesIO

import pytest

lazy from frit.core.rom.optical.cue import CUETrackType
lazy from frit.core.rom.optical.gdi import GDISheet

if TYPE_CHECKING:
    from frit.core.types.file import ROBinary


def files() -> dict[str, ROBinary]:
    return {
        'track01.bin': BytesIO(b'A' * 2352 * 2),
        'track 02.raw': BytesIO(b'B' * 2352 * 3),
        'track03.iso': BytesIO(b'XX' + b'C' * 2048 * 2 + b'YYY'),
    }


def sheet(text: str) -> GDISheet:
    return GDISheet(BytesIO(text.encode()), files=files(), name='disc.gdi')


def test_tracks() -> None:
    '''Tracks may be listed in any order, file names may be quoted, and blank lines are ignored.'''
    image = sheet('﻿3\r\n\r\n3 45000 4 2048 track03.iso 2\r\n1 0 4 2352 track01.bin 0\r\n  2\t2  0  2352  "track 02.raw"  0  \r\n')

    assert image.name == 'disc.gdi'
    assert tuple(track.number for track in image.tracks) == (1, 2, 3)
    assert tuple(track.track_type for track in image.tracks) == (CUETrackType.MODE1_2352, CUETrackType.AUDIO, CUETrackType.MODE1_2048)
    assert tuple(track.file_name for track in image.tracks) == ('track01.bin', 'track 02.raw', 'track03.iso')
    assert tuple(track.read() for track in image.tracks) == (b'A' * 4704, b'B' * 7056, b'C' * 4096)
    assert image.lbas == (0, 2, 45000)


def test_alternate_encoding() -> None:
    sources: dict[str, ROBinary] = {'d\xe9j\xe0.bin': BytesIO(bytes(2352))}

    image = GDISheet(BytesIO('1\n1 0 4 2352 d\xe9j\xe0.bin 0\n'.encode('latin-1')), files=sources, encoding='latin-1')
    assert image.tracks[0].file_name == 'd\xe9j\xe0.bin'
    assert image.name == 'GDI sheet'

    with pytest.raises(UnicodeDecodeError):
        GDISheet(BytesIO('1\n1 0 4 2352 d\xe9j\xe0.bin 0\n'.encode('latin-1')), files=sources)


@pytest.mark.parametrize('text, message', (
    ('', 'track count'),
    ('\n\n', 'track count'),
    ('0\n', 'track count'),
    ('one\n1 0 4 2352 track01.bin 0\n', 'track count'),
    ('100\n', 'track count'),
    ('1\n1 0 4 2352 track01.bin\n', 'line 2: Invalid track entry'),
    ('1\n1 0 4 2352 "track01.bin 0\n', 'line 2: Invalid track entry'),
    ('1\n1 0 4 2352 track01.bin 0 0\n', 'line 2: Invalid track entry'),
    ('1\n1 -1 4 2352 track01.bin 0\n', 'line 2: Invalid track entry'),
    ('1\n2 0 4 2352 track01.bin 0\n', 'line 2: Track number'),
    ('1\n0 0 4 2352 track01.bin 0\n', 'line 2: Track number'),
    ('2\n1 0 4 2352 track01.bin 0\n\n1 2 0 2352 "track 02.raw" 0\n', 'line 4: Track number'),
    ('1\n1 0 4 2336 track01.bin 0\n', 'line 2: Unsupported GDI track type 4 with sector size 2336'),
    ('1\n1 0 0 2048 track01.bin 0\n', 'line 2: Unsupported GDI track type 0'),
    ('1\n1 0 1 2352 track01.bin 0\n', 'line 2: Unsupported GDI track type 1'),
    ('2\n1 0 4 2352 track01.bin 0\n', 'missing tracks'),
    ('1\n1 0 4 2352 track01.bin 2353\n', 'outside its file'),
    ('1\n1 0 4 2352 track01.bin 9999\n', 'outside its file'),
    ('2\n1 0 4 2352 track01.bin 0\n2 1 0 2352 "track 02.raw" 0\n', 'overlap'),
    ('2\n1 5 4 2352 track01.bin 0\n2 0 0 2352 "track 02.raw" 0\n', 'overlap'),
))
def test_invalid_sheets(text: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        sheet(text)


@pytest.mark.parametrize('encoding', ('utf-8-sig', 'latin-1'))
def test_null_byte(encoding: str) -> None:
    '''Sheets containing a null byte are rejected before the files they name are resolved.'''
    with pytest.raises(ValueError, match='null byte'):
        GDISheet(BytesIO(b'1\n1 0 4 2352 track01.bin 0\n\0'), files={}, encoding=encoding)


@pytest.mark.parametrize('encoding', ('utf-16', 'utf-32-le'))
def test_encodings_with_null_bytes(encoding: str) -> None:
    '''Null bytes are not rejected in encodings that use them to encode ASCII text.'''
    image = GDISheet(BytesIO('1\n1 0 4 2352 track01.bin 0\n'.encode(encoding)), files=files(), encoding=encoding)
    assert image.tracks[0].read() == b'A' * 4704


def test_missing_file() -> None:
    with pytest.raises(KeyError):
        sheet('1\n1 0 4 2352 missing.bin 0\n')
