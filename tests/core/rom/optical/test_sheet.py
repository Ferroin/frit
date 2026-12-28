# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.rom.optical.sheet

   The descriptors follow the sources named by the tests of each kind of descriptor, such as
   tests/core/rom/optical/test_cue.py. None of the files that they name exist, unless a test says so.'''

import gzip
import struct

from typing import TYPE_CHECKING

import pytest

from frit.core.rom.optical.base import MAX_CUE_SIZE
from frit.core.rom.optical.sheet import NAMED_EXTENSIONS, referenced_names
lazy from frit.core.file import open_file
lazy from frit.core.types.format import InvalidFormat
lazy from tests.disc_descriptors import RAW_SECTOR, DescriptorTrack, write_mds

if TYPE_CHECKING:
    from pathlib import Path


def _names(path: Path, data: bytes | None = None) -> tuple[str, ...]:
    if data is not None:
        path.write_bytes(data)
    with open_file(path) as file:
        names = referenced_names(file)
        assert file.file.tell() == 0
    return names


@pytest.mark.parametrize(('name', 'text', 'expected'), (
    (
        'disc.cue',
        'CDTEXTFILE "disc.cdt"\nFILE "a 1.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'
        'FILE b.wav WAVE\n  TRACK 02 AUDIO\n    INDEX 01 00:00:00\n'
        'FILE "a 1.bin" BINARY\n  TRACK 03 AUDIO\n    INDEX 01 00:00:00\n',
        ('a 1.bin', 'b.wav', 'disc.cdt'),
    ),
    ('DISC.CUE', 'FILE "a.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n', ('a.bin',)),
    ('disc.gdi', '2\n2 600 0 2352 "track 02.raw" 0\n1 0 4 2352 track01.bin 0\n', ('track01.bin', 'track 02.raw')),
    (
        'disc.toc',
        'CD_ROM\nTRACK MODE1_RAW\nDATAFILE "a.bin"\nTRACK AUDIO\nSILENCE 00:01:00\nFILE "b.wav" 0\nFILE "a.bin" 0 00:01:00\n',
        ('a.bin', 'b.wav'),
    ),
))
def test_text_descriptors(name: str, text: str, expected: tuple[str, ...], tmp_path: Path) -> None:
    '''Every file named by a text descriptor is returned once, whether or not it exists.'''
    assert _names(tmp_path / name, text.encode('ascii')) == expected


def test_compressed_descriptor(tmp_path: Path) -> None:
    '''The extension of a compression format does not hide that of the descriptor.'''
    assert _names(tmp_path / 'disc.ccd.gz', gzip.compress(b'')) == ('disc.img', 'disc.sub')
    assert _names(tmp_path / 'disc.gdi.gz', gzip.compress(b'1\n1 0 4 2352 track01.bin 0\n')) == ('track01.bin',)


@pytest.mark.parametrize('encoding', ('utf-8', 'utf-8-sig', 'latin-1'))
@pytest.mark.parametrize(('name', 'text'), (
    ('disc.cue', 'FILE "d\xe9mo.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'),
    ('disc.gdi', '1\n1 0 4 2352 "d\xe9mo.bin" 0\n'),
    ('disc.toc', 'CD_ROM\nTRACK MODE1_RAW\nDATAFILE "d\xe9mo.bin"\n'),
))
def test_encodings(encoding: str, name: str, text: str, tmp_path: Path) -> None:
    '''Text descriptors are read as UTF-8, or else as Latin-1.'''
    assert _names(tmp_path / name, text.encode(encoding)) == ('d\xe9mo.bin',)


@pytest.mark.parametrize('data', (
    b'', b'not a descriptor', b'\xff\xfe', b'FILE "a.bin" BINARY\n  TRACK 01 MODE1/2352\n\0', b'CD_ROM\nTRACK MODE9\n',
    b'FILE "a.flac" FLAC\n  TRACK 01 AUDIO\n    INDEX 01 00:00:00\n', b' ' * (MAX_CUE_SIZE + 1), b'MEDIA DESCRIPTOR',
))
@pytest.mark.parametrize('extension', sorted(NAMED_EXTENSIONS - {'.ccd'}))
def test_unreadable(data: bytes, extension: str, tmp_path: Path) -> None:
    '''Descriptors that cannot be parsed, or that use unsupported features, are rejected with InvalidFormat.'''
    with pytest.raises(InvalidFormat, match='disc'):
        _names(tmp_path / f'disc{extension}', data)


def test_other_extension(tmp_path: Path) -> None:
    '''Files that are not named as a descriptor are rejected.'''
    with pytest.raises(InvalidFormat, match='extension'):
        _names(tmp_path / 'disc.bin', b'1\n1 0 4 2352 a.bin 0\n')


def test_ccd(tmp_path: Path) -> None:
    '''The files of a CCD file are named after it, also if it is damaged.'''
    assert _names(tmp_path / 'my.disc.CCD', b'\0') == ('my.disc.img', 'my.disc.sub')


@pytest.mark.parametrize('data_file', ('*.mdf', 'other.mdf'))
def test_mds(data_file: str, tmp_path: Path) -> None:
    '''The names in the footers of an MDS file are returned, with wildcards expanded with the name of the file.'''
    mds = write_mds(tmp_path, (
        DescriptorTrack(number=1, mode='MODE1', data=bytes(RAW_SECTOR), lba=0),
        DescriptorTrack(number=2, mode='AUDIO', data=bytes(RAW_SECTOR), lba=1),
    ), data_file=data_file)

    assert _names(mds) == (data_file.replace('*', 'disc'),)


def test_mds_split(tmp_path: Path) -> None:
    '''The names of all files of a track that is split into several files are returned, although such images cannot be loaded.

       According to image-mds.h of libMirage, the footers of the files of a track follow each other.'''
    header = struct.pack('<16s2BHH', b'MEDIA DESCRIPTOR', 1, 3, 0, 1).ljust(0x50, b'\0') + struct.pack('<II', 0x58, 0)
    session = struct.pack('<iiHBBHHII', 0, 1, 1, 1, 0, 1, 1, 0, 0x70)
    track = struct.pack('<4B4B4BIH18xIQII24x', 0xAA, 0, 0x14, 0, 1, 0, 0, 0, 0, 2, 0, 0, 0, RAW_SECTOR, 0, 0, 2, 0xC0)
    footers = struct.pack('<II8xII8x', 0xE0, 0, 0xE6, 1)
    mds = tmp_path / 'disc.mds'

    assert _names(mds, header + session + track + footers + b'*.mdf\0' + 'disc.md1'.encode('utf-16-le') + b'\0\0') == ('disc.mdf', 'disc.md1')


def test_mds_invalid_tracks(tmp_path: Path) -> None:
    '''MDS files with repeated track numbers, or without any tracks, are rejected.'''
    track = DescriptorTrack(number=1, mode='MODE1', data=bytes(RAW_SECTOR), lba=0)

    with pytest.raises(InvalidFormat, match='unique'):
        _names(write_mds(tmp_path, (track, track)))

    empty = struct.pack('<16s2BHH', b'MEDIA DESCRIPTOR', 1, 3, 0, 1).ljust(0x50, b'\0') + struct.pack('<II', 0x58, 0) + bytes(24)

    with pytest.raises(InvalidFormat, match='no data files'):
        _names(tmp_path / 'empty.mds', empty)
