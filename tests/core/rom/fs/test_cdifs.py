# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Philips CD-i filesystems, on synthetic discs laid out as described in tests/cdi_disc.py.

   Where the Green Book does not settle a behavior, such as how the size of a directory is found, the tests follow the
   implementation, as described in the frit.core.rom.fs.cdifs module docstring.'''

from typing import TYPE_CHECKING
lazy from concurrent.futures import ThreadPoolExecutor
lazy from io import BytesIO
lazy from threading import Barrier

import pytest

from frit.core.rom.optical.cue import CUETrack, CUETrackType
from tests.cdi_disc import BLOCK, CD_DA, DIRECTORY, FORM2_SIZE, ROOT_BLOCK, Disc, Sector, directory, directory_record, disc_label, path_table_record
lazy from frit.core.rom.base import ROMFSDir, ROMFSFile
lazy from frit.core.rom.fs.cdifs import CDiFSDirectory, CDiFSFile, CDiFSImage

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from typing import Final

FORM1: Final = bytes(range(256)) * 8
FORM2_A: Final = b'a' * FORM2_SIZE
FORM2_B: Final = b'b' * FORM2_SIZE
TAIL: Final = b'tail data'
#: The recorded size of the mixed file: four sectors counted as 2048 bytes each, the last holding only `TAIL`.
MIXED_SIZE: Final = 3 * BLOCK + len(TAIL)


def _sectors() -> dict[int, Sector]:
    '''A disc holding a mixed-form real-time file, an interleaved file, a subdirectory, a hidden file, and a CD-DA file.'''
    root = directory(ROOT_BLOCK, ROOT_BLOCK, BLOCK, (
        directory_record(b'movie.rtf', 30, MIXED_SIZE, owner=(10, 5), file_number=2, attributes=0x0055),
        directory_record(b'SUB', 20, BLOCK, attributes=DIRECTORY | 0x0555),
        directory_record(b'woven', 40, 2 * BLOCK, interleave=(1, 2), file_number=3),
        directory_record(b'secret', 50, 4, flags=0x01),
        directory_record(b'track2.da', 1000, 2352 * 10, attributes=CD_DA | 0x0555),
    ))
    sub = directory(20, ROOT_BLOCK, BLOCK, (directory_record(b'inner.dat', 25, 5, created=bytes((95, 13, 1, 0, 0, 0))),),
                    parent_size=BLOCK)
    return {
        ROOT_BLOCK: Sector(data=root),
        20: Sector(data=sub),
        25: Sector(data=b'hello'),
        30: Sector(data=FORM1, file_number=2),
        31: Sector(data=FORM2_A, form2=True, file_number=2, submode=0x04),
        32: Sector(data=FORM2_B, form2=True, file_number=2, submode=0x04),
        33: Sector(data=TAIL, file_number=2),
        40: Sector(data=b'x' * BLOCK, file_number=3),
        41: Sector(data=b'-' * BLOCK),
        42: Sector(data=b'-' * BLOCK),
        43: Sector(data=b'y' * BLOCK, file_number=3),
        50: Sector(data=b'hide'),
    }


def _image(disc: Disc | None = None, track_type: CUETrackType = CUETrackType.CDI_2352) -> CDiFSImage:
    disc = Disc(sectors=_sectors()) if disc is None else disc
    match track_type:
        case CUETrackType.CDI_2352 | CUETrackType.MODE2_2352:
            data = disc.raw()
        case CUETrackType.CDI_2336 | CUETrackType.MODE2_2336:
            data = disc.mode2_2336()
        case _:
            data = disc.cooked()
    return CDiFSImage(CUETrack(BytesIO(data), start=0, size=len(data), number=1, track_type=track_type))


def _file(parent: ROMFSDir, *path: str) -> ROMFSFile:
    for name in path[:-1]:
        child = parent.children[name]
        assert isinstance(child, ROMFSDir)
        parent = child
    entry = parent.children[path[-1]]
    assert isinstance(entry, ROMFSFile)
    return entry


@pytest.mark.parametrize('track_type', (CUETrackType.CDI_2352, CUETrackType.MODE2_2352, CUETrackType.CDI_2336, CUETrackType.MODE2_2336))
def test_raw_tracks(track_type: CUETrackType) -> None:
    '''Form 1 sectors contribute 2048 bytes and Form 2 sectors 2324 bytes, and only a final Form 1 sector is truncated.'''
    image = _image(track_type=track_type)
    assert image.name == 'EXAMPLE DISC'
    assert image.fs_image is image
    assert list(image.children) == ['movie.rtf', 'SUB', 'woven', 'secret', 'track2.da']

    movie = _file(image, 'movie.rtf')
    assert isinstance(movie, CDiFSFile)
    assert movie.fs_image is image
    assert movie.size == 2 * BLOCK + 2 * FORM2_SIZE - BLOCK + len(TAIL)
    assert movie.read() == FORM1 + FORM2_A + FORM2_B + TAIL
    assert movie.read() == b''
    movie.seek(BLOCK - 2)
    assert movie.read(4) == FORM1[-2:] + b'aa'
    movie.seek(-len(TAIL), 2)
    assert movie.read() == TAIL


def test_cooked_track() -> None:
    '''Tracks with 2048-byte sectors record no forms, so only the first 2048 bytes of Form 2 sectors are read.'''
    movie = _file(_image(track_type=CUETrackType.MODE2_2048), 'movie.rtf')
    assert movie.size == MIXED_SIZE
    assert movie.read() == FORM1 + FORM2_A[:BLOCK] + FORM2_B[:BLOCK] + TAIL


def test_tree_and_metadata() -> None:
    image = _image()
    assert image.metadata == {'uid': 0, 'gid': 0, 'attributes': DIRECTORY | 0x0555, 'file_number': 0, 'hidden': False,
                              'created': '1995-06-15T12:30:45'}

    sub = image.children['SUB']
    assert isinstance(sub, CDiFSDirectory)
    assert sub.name == 'SUB'
    assert sub.fs_image is image
    assert sub.metadata['attributes'] == DIRECTORY | 0x0555
    inner = _file(image, 'SUB', 'inner.dat')
    assert inner.read() == b'hello'
    # An invalid creation date (month 13) is omitted.
    assert 'created' not in inner.metadata

    assert _file(image, 'movie.rtf').metadata == {
        'uid': 5, 'gid': 10, 'attributes': 0x0055, 'file_number': 2, 'hidden': False, 'created': '1995-06-15T12:30:45',
    }
    assert _file(image, 'secret').metadata['hidden'] is True
    assert _file(image, 'secret').read() == b'hide'


def test_interleaved_file() -> None:
    '''A file interleaved 1:2 occupies the first sector of every three.'''
    woven = _file(_image(), 'woven')
    assert woven.metadata['interleave'] == (1, 2)
    assert woven.metadata['file_number'] == 3
    assert woven.read() == b'x' * BLOCK + b'y' * BLOCK


def test_cd_da_file() -> None:
    '''CD-DA files refer to audio outside the data track, and are empty.'''
    audio = _file(_image(), 'track2.da')
    assert audio.metadata['cd_da'] is True
    assert audio.size == 0
    assert audio.read() == b''


def test_image_reads_user_data() -> None:
    image = _image()
    image.seek(ROOT_BLOCK * BLOCK)
    assert image.read(BLOCK) == _sectors()[ROOT_BLOCK].data


def test_extended_attributes() -> None:
    '''Blocks reserved for extended attributes precede the data of files, directories, and the root directory.'''
    root = directory(ROOT_BLOCK + 1, ROOT_BLOCK + 1, BLOCK, (directory_record(b'file', 30, 3, xar=2),))
    disc = Disc(sectors={
        18: Sector(data=path_table_record(b'\x00', ROOT_BLOCK, 1, xar=1)),
        ROOT_BLOCK + 1: Sector(data=root),
        32: Sector(data=b'abc'),
    })
    assert _file(_image(disc), 'file').read() == b'abc'


def test_multi_block_directory() -> None:
    '''Directory records do not cross blocks, and the unused end of each block is skipped.'''
    names = [f'file{index:03}'.encode() for index in range(60)]
    records = [directory_record(name, 100 + index, 1) for index, name in enumerate(names)]
    data = directory(ROOT_BLOCK, ROOT_BLOCK, 2 * BLOCK, records)
    sectors = {ROOT_BLOCK + index: Sector(data=data[index * BLOCK:(index + 1) * BLOCK]) for index in range(2)}
    sectors |= {100 + index: Sector(data=bytes((index,))) for index in range(len(names))}
    image = _image(Disc(sectors=sectors))
    assert list(image.children) == [name.decode() for name in names]
    assert _file(image, 'file059').read() == bytes((59,))


def test_concurrent_size(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The sectors of a file are found once, by whichever thread first needs them.'''
    calls = []
    sectors = CDiFSFile._sectors

    def counted(self: CDiFSFile) -> Iterator[int]:
        calls.append(self)
        return sectors(self)

    monkeypatch.setattr(CDiFSFile, '_sectors', counted)
    movie = _image().children['movie.rtf']
    assert isinstance(movie, CDiFSFile)
    barrier = Barrier(8)

    def size(_: int) -> int:
        barrier.wait()
        return movie.size

    with ThreadPoolExecutor(8) as executor:
        assert set(executor.map(size, range(8))) == {2 * BLOCK + 2 * FORM2_SIZE - BLOCK + len(TAIL)}
    assert calls == [movie]
    assert movie.read() == FORM1 + FORM2_A + FORM2_B + TAIL


def _disc(root_records: Sequence[bytes] = (), *, sectors: Mapping[int, Sector] | None = None, path_table_size: int = 10) -> Disc:
    return Disc(label=disc_label(path_table_size=path_table_size), sectors={
        ROOT_BLOCK: Sector(data=directory(ROOT_BLOCK, ROOT_BLOCK, BLOCK, root_records)), **(sectors or {}),
    })


@pytest.mark.parametrize(('disc', 'error'), (
    (Disc(label=disc_label(standard_id=b'CD001')), 'File Structure Volume Descriptor'),
    (Disc(label=disc_label(record_type=0xff)), 'File Structure Volume Descriptor'),
    (Disc(label=disc_label(version=2)), 'File Structure Volume Descriptor'),
    (_disc(path_table_size=8), 'Path Table size'),
    (Disc(sectors={18: Sector(data=path_table_record(b'AB', ROOT_BLOCK, 1))}), 'Path Table root'),
    (Disc(sectors={18: Sector(data=path_table_record(b'\x00', ROOT_BLOCK, 2))}), 'Path Table root'),
    (Disc(sectors={ROOT_BLOCK: Sector(data=directory_record(b'ROOT', ROOT_BLOCK, BLOCK, attributes=DIRECTORY))}), 'root directory'),
    (Disc(sectors={ROOT_BLOCK: Sector(data=directory_record(b'\x00', ROOT_BLOCK, BLOCK))}), 'root directory'),
    (Disc(sectors={ROOT_BLOCK: Sector()}), 'Truncated'),
    (Disc(sectors={ROOT_BLOCK: Sector(data=b'\x10' + bytes(15))}), 'Truncated'),
    # A record without a name, and a record too short to hold the fields after its name.
    (Disc(sectors={ROOT_BLOCK: Sector(data=directory_record(b'\x00', ROOT_BLOCK, BLOCK)[:0x20] + b'\x00' * 12)}),
     'Invalid CD-i directory record'),
    (Disc(sectors={ROOT_BLOCK: Sector(data=b'\x22' + directory_record(b'\x00', ROOT_BLOCK, BLOCK)[1:0x22])}),
     'Invalid CD-i directory record'),
    (Disc(label=disc_label(path_table=10_000)), 'outside image'),
))
def test_invalid_image(disc: Disc, error: str) -> None:
    with pytest.raises(ValueError, match=error):
        _image(disc)


def test_unsupported_track_type() -> None:
    track = CUETrack(BytesIO(bytes(2352 * 20)), start=0, size=2352 * 20, number=1, track_type=CUETrackType.MODE1_2352)
    with pytest.raises(ValueError, match='do not hold CD-i filesystems'):
        CDiFSImage(track)


@pytest.mark.parametrize(('records', 'error'), (
    ((directory_record(b'a/b', 30, 1),), 'Invalid CD-i file name'),
    ((directory_record(b'..', 30, 1),), 'Invalid CD-i file name'),
    ((directory_record(b'LOOP', ROOT_BLOCK, BLOCK, attributes=DIRECTORY),), 'loop'),
    # Eight 244-byte records follow the two 44-byte records of the directory and its parent, so the next record
    # starts 8 bytes before the end of the block, and its length crosses into the next block.
    ((*(directory_record(b'F' * 200 + bytes((0x30 + index,)), 30, 1) for index in range(8)), b'\x2c' + b'\x01' * 7),
     'crosses a block boundary'),
))
def test_invalid_directory(records: Sequence[bytes], error: str) -> None:
    data = directory(ROOT_BLOCK, ROOT_BLOCK, BLOCK, ())[:0x58] + b''.join(records)
    assert len(data) <= BLOCK
    image = _image(Disc(sectors={ROOT_BLOCK: Sector(data=data)}))
    with pytest.raises(ValueError, match=error):
        list(image.children)


def test_invalid_subdirectory() -> None:
    '''A subdirectory must start with a record for itself.'''
    image = _image(_disc((directory_record(b'SUB', 20, BLOCK, attributes=DIRECTORY),),
                         sectors={20: Sector(data=directory_record(b'X', 20, BLOCK))}))
    sub = image.children['SUB']
    assert isinstance(sub, ROMFSDir)
    with pytest.raises(ValueError, match='Invalid CD-i directory'):
        list(sub.children)


def test_truncated_file() -> None:
    '''Files extending past the end of the track cannot be read.'''
    image = _image(_disc((directory_record(b'big', 20, 100 * BLOCK),)))
    entry = _file(image, 'big')
    with pytest.raises(ValueError, match='Truncated CD-i file data'):
        entry.read()


def test_truncated_cooked_file() -> None:
    entry = _file(_image(_disc((directory_record(b'big', 20, 100 * BLOCK),)), CUETrackType.MODE2_2048), 'big')
    assert entry.size == 100 * BLOCK
    with pytest.raises(ValueError, match='Truncated CD-i file data'):
        entry.read()
