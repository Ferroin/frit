# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the DOS 3.3 and ProDOS filesystem readers, using the structures documented in helpers.py.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.apple._filesystem',
    'frit.core.rom.base',
    'io',
    'pytest',
    'tests.core.formats.apple.helpers',
    'typing',
)

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.formats.apple._filesystem import (DOS33File, DOS33Image, ProDOSDirectory, ProDOSFile,
                                                 ProDOSImage, dos33_catalog_sectors, probe_prodos, reorder)
from frit.core.rom.base import ROMFSImage

from .helpers import (BLOCK, DISK_525, SECTOR, TRACK, dos33, dos_name, index_block, prodos,
                      prodos_entry, prodos_header, put_block, swap_order, write_directory)

if TYPE_CHECKING:
    from typing import Final


def _dos(image: bytes) -> DOS33Image:
    return DOS33Image(BytesIO(image))


def _prodos(image: bytes) -> ProDOSImage:
    return ProDOSImage(BytesIO(image))


def _read(file: object) -> bytes:
    assert isinstance(file, (DOS33File, ProDOSFile))
    file.seek(0)
    return file.read()


def test_reorder_round_trip() -> None:
    '''Reordering MUST map each DOS 3.3 sector to its documented ProDOS-order position.'''
    image = b''.join(bytes([i % 251]) * SECTOR for i in range(DISK_525 // SECTOR))
    stream = reorder(BytesIO(image), len(image))
    assert stream.read() == swap_order(image)


def test_reorder_rejects_partial_tracks() -> None:
    '''Images that are not whole 16-sector tracks MUST NOT be reordered.'''
    with pytest.raises(ValueError):
        reorder(BytesIO(bytes(BLOCK)), BLOCK)


def test_dos33_catalog() -> None:
    '''DOS 3.3 catalog entries MUST be exposed with their names, types, flags, and sector data.'''
    image = dos33((
        ('HELLO', 0x02, (b'\x10\x00' + b'10 PRINT', b'more')),
        ('LOCKED BINARY', 0x84, (b'\x00\x08\x02\x00\xea\x60',)),
        ('SPARSE', 0x00, (b'first', None, b'third')),
    ), volume=0x2a)
    fs = _dos(bytes(image))
    assert isinstance(fs, ROMFSImage)
    assert fs.fs_image is fs
    assert (fs.volume, fs.release, fs.tracks, fs.name, fs.size) == (0x2a, 3, 35, '', DISK_525)
    assert list(fs.children) == ['HELLO', 'LOCKED BINARY', 'SPARSE']
    hello = fs.children['HELLO']
    assert isinstance(hello, DOS33File)
    assert (hello.file_type, hello.locked, hello.size, hello.fs_image) == ('A', False, 2 * SECTOR, fs)
    assert _read(hello)[:SECTOR + 4] == (b'\x10\x00' + b'10 PRINT').ljust(SECTOR, b'\0') + b'more'
    binary = fs.children['LOCKED BINARY']
    assert isinstance(binary, DOS33File)
    assert (binary.file_type, binary.locked) == ('B', True)
    sparse = _read(fs.children['SPARSE'])
    assert sparse[SECTOR:2 * SECTOR] == bytes(SECTOR) and sparse[2 * SECTOR:2 * SECTOR + 5] == b'third'


@pytest.mark.parametrize('flags, file_type', (
    (0x00, 'T'), (0x01, 'I'), (0x02, 'A'), (0x04, 'B'), (0x08, 'S'), (0x10, 'R'), (0x20, 'A'), (0x40, 'B'),
))
def test_dos33_file_types(flags: int, file_type: str) -> None:
    '''Each documented DOS 3.3 file type bit MUST map to its type letter.'''
    file = _dos(bytes(dos33((('F', flags, (b'x',)),)))).children['F']
    assert isinstance(file, DOS33File)
    assert file.file_type == file_type


def test_dos33_deleted_and_end_of_catalog() -> None:
    '''Deleted entries MUST be skipped, and scanning MUST stop at the first never-used entry.'''
    deleted = bytes((0xff, 0x12, 0)) + dos_name('GONE') + b'\x01\x00'
    image = dos33((('A', 0, (b'a',)),), extra_entries=(deleted,))
    # A plausible entry after an unused one MUST NOT be listed.
    offset = 0x11 * TRACK + 0xf * SECTOR + 0xb + 3 * 0x23
    image[offset:offset + 3] = bytes((0x12, 0xf, 0))
    assert list(_dos(bytes(image)).children) == ['A']


def test_dos33_multiple_catalog_sectors() -> None:
    '''Catalogs spanning several sectors MUST be followed.'''
    files = tuple((f'F{i}', 0, (bytes([i]),)) for i in range(9))
    assert len(_dos(bytes(dos33(files))).children) == 9


@pytest.mark.parametrize('offset, value', (
    (0x27, 0x7b),
    (0x35, 13),
    (0x37, 0),
    (0x34, 0x11),
    (0x34, 36),
    (1, 35),
    (2, 16),
    (1, 0),
))
def test_dos33_invalid_vtoc(offset: int, value: int) -> None:
    '''Invalid VTOC fields MUST be rejected.'''
    image = dos33()
    image[0x11 * TRACK + offset] = value
    assert dos33_catalog_sectors(BytesIO(bytes(image))) == 0


def test_dos33_catalog_sectors_by_order() -> None:
    '''The catalog chain MUST be followed in full only in the order the disk was written in.'''
    image = bytes(dos33())
    assert dos33_catalog_sectors(BytesIO(image)) == 15
    assert dos33_catalog_sectors(reorder(BytesIO(image), len(image))) == 2


def test_dos33_too_small() -> None:
    '''Images too small to hold a VTOC MUST be rejected.'''
    with pytest.raises(ValueError):
        _dos(bytes(0x11 * TRACK))


def test_dos33_full_catalog() -> None:
    '''A catalog whose sectors are all in use MUST end with its chain.'''
    image = dos33(tuple((f'F{i}', 0, (b'a',)) for i in range(7)))
    image[0x11 * TRACK + 0xf * SECTOR + 1] = 0
    assert len(_dos(bytes(image)).children) == 7


def test_dos33_catalog_loop() -> None:
    '''A catalog chain that loops MUST raise ValueError when listed.'''
    image = dos33(tuple((f'F{i}', 0, (b'a',)) for i in range(7)))
    image[0x11 * TRACK + 0xf * SECTOR + 1:0x11 * TRACK + 0xf * SECTOR + 3] = b'\x11\x0f'
    fs = _dos(bytes(image))
    with pytest.raises(ValueError):
        list(fs.children)


def test_dos33_sector_outside_image() -> None:
    '''Track/sector pairs outside the disk MUST raise ValueError.'''
    image = dos33((('A', 0, (b'a',)),))
    ts_list = 0x12 * TRACK + 0xf * SECTOR
    image[ts_list + 0xc] = 40
    with pytest.raises(ValueError):
        list(_dos(bytes(image)).children)


def test_prodos_volume() -> None:
    '''ProDOS volumes MUST expose their name, size, and files truncated to their end of file.'''
    image = prodos((
        prodos_entry(1, 'SEED', key=7, eof=5, file_type=0x04, aux=0x2000, access=0x21),
        prodos_entry(2, 'SAPLING', key=8, eof=BLOCK + 3, blocks=3),
    ), name='VOL')
    put_block(image, 7, b'hello')
    put_block(image, 8, index_block((9, 0)))
    put_block(image, 9, b'A' * BLOCK)
    fs = _prodos(bytes(image))
    assert (fs.name, fs.blocks, fs.fs_image) == ('VOL', 280, fs)
    seed = fs.children['SEED']
    assert isinstance(seed, ProDOSFile)
    assert (seed.file_type, seed.aux_type, seed.access) == (0x04, 0x2000, 0x21)
    assert _read(seed) == b'hello'
    assert _read(fs.children['SAPLING']) == b'A' * BLOCK + bytes(3)


def test_prodos_contiguous_extents_merge() -> None:
    '''Consecutive blocks of a file MUST be read as one contiguous range.'''
    image = prodos((prodos_entry(2, 'F', key=7, eof=3 * BLOCK),))
    put_block(image, 7, index_block((8, 9, 11)))
    for block, value in ((8, b'a'), (9, b'b'), (11, b'c')):
        put_block(image, block, value * BLOCK)
    file = _prodos(bytes(image)).children['F']
    assert isinstance(file, ProDOSFile)
    assert len(file._extents) == 2
    assert _read(file) == b'a' * BLOCK + b'b' * BLOCK + b'c' * BLOCK


def test_prodos_tree() -> None:
    '''Tree files MUST be read through their master index block, with missing index blocks read as zeros.'''
    eof = 0x100 * BLOCK + 2 * BLOCK + 1
    image = prodos((prodos_entry(3, 'TREE', key=7, eof=eof),), blocks=1600)
    put_block(image, 7, index_block((0, 8)))
    put_block(image, 8, index_block((9, 0, 10)))
    put_block(image, 9, b'x' * BLOCK)
    put_block(image, 10, b'y')
    data = _read(_prodos(bytes(image)).children['TREE'])
    assert len(data) == eof
    assert data[:0x100 * BLOCK] == bytes(0x100 * BLOCK)
    assert data[0x100 * BLOCK:0x101 * BLOCK] == b'x' * BLOCK
    assert data[-1:] == b'y'


def test_prodos_subdirectory() -> None:
    '''Subdirectories MUST be listed lazily and followed across their block chains.'''
    entries = [prodos_entry(1, f'F{i}', key=20 + i, eof=1) for i in range(14)]
    image = prodos((prodos_entry(0xd, 'SUB', key=10, eof=2 * BLOCK, blocks=2, file_type=0x0f), prodos_entry(1, 'AFTER', key=40, eof=1)))
    write_directory(image, (10, 11), prodos_header(0xe, 'SUB', count=len(entries)), entries)
    for i in range(14):
        put_block(image, 20 + i, bytes([0x41 + i]))
    fs = _prodos(bytes(image))
    assert list(fs.children) == ['SUB', 'AFTER']
    sub = fs.children['SUB']
    assert isinstance(sub, ProDOSDirectory)
    assert sub.name == 'SUB'
    assert len(sub.children) == 14
    assert _read(sub.children['F13']) == b'N'


def test_prodos_directory_loop() -> None:
    '''A subdirectory referring to an ancestor MUST raise ValueError.'''
    image = prodos((prodos_entry(0xd, 'SUB', key=10, file_type=0x0f),))
    write_directory(image, (10,), prodos_header(0xe, 'SUB', count=1), (prodos_entry(0xd, 'UP', key=2, file_type=0x0f),))
    sub = _prodos(bytes(image)).children['SUB']
    assert isinstance(sub, ProDOSDirectory)
    with pytest.raises(ValueError):
        list(sub.children)


def test_prodos_block_chain_loop() -> None:
    '''A directory block chain that loops MUST raise ValueError.'''
    image = prodos()
    image[2 * BLOCK + 2] = 2
    with pytest.raises(ValueError):
        list(_prodos(bytes(image)).children)


def test_prodos_directory_block_outside_volume() -> None:
    '''A directory block chain leaving the volume MUST raise ValueError.'''
    image = prodos()
    image[2 * BLOCK + 2:2 * BLOCK + 4] = (300).to_bytes(2, 'little')
    with pytest.raises(ValueError):
        list(_prodos(bytes(image)).children)


def test_prodos_invalid_subdirectory_header() -> None:
    '''A subdirectory whose key block has no subdirectory header MUST raise ValueError.'''
    image = prodos((prodos_entry(0xd, 'SUB', key=10, file_type=0x0f),))
    sub = _prodos(bytes(image)).children['SUB']
    assert isinstance(sub, ProDOSDirectory)
    with pytest.raises(ValueError):
        list(sub.children)


def test_prodos_lowercase_flags() -> None:
    '''GS/OS lowercase flags MUST be applied, with bit 14 for the first character (TN #8 example: Desk.Accs is $B9C0).'''
    image = prodos((prodos_entry(1, 'DESK.ACCS', key=7, case=0xb9c0),), name='VOLUME', case=0x8000 | 0x3e00)
    fs = _prodos(bytes(image))
    assert fs.name == 'Volume'
    assert list(fs.children) == ['Desk.Accs']


def test_prodos_flags_ignored_without_bit_15() -> None:
    '''Version fields without bit 15 set MUST NOT change the case of names.'''
    image = prodos((prodos_entry(1, 'ABC', key=7, case=0x7fff),))
    assert list(_prodos(bytes(image)).children) == ['ABC']


def test_prodos_extended_and_pascal() -> None:
    '''Extended files MUST expose their data fork, and Pascal areas all of their blocks.'''
    image = prodos((
        prodos_entry(5, 'FORKED', key=7, eof=BLOCK),
        prodos_entry(4, 'PASCAL.AREA', key=20, blocks=2),
    ))
    fork = bytearray(BLOCK)
    fork[0:8] = bytes((1,)) + (8).to_bytes(2, 'little') + (1).to_bytes(2, 'little') + (4).to_bytes(3, 'little')
    fork[0x100] = 1
    put_block(image, 7, bytes(fork))
    put_block(image, 8, b'data')
    put_block(image, 20, b'p' * 2 * BLOCK)
    fs = _prodos(bytes(image))
    assert _read(fs.children['FORKED']) == b'data'
    assert _read(fs.children['PASCAL.AREA']) == b'p' * 2 * BLOCK


@pytest.mark.parametrize('entry', (
    prodos_entry(1, 'BIG', key=7, eof=BLOCK + 1),
    prodos_entry(2, 'BIG', key=7, eof=0x100 * BLOCK + 1),
    prodos_entry(1, 'FAR', key=300, eof=1),
    prodos_entry(4, 'FAR', key=279, blocks=2),
    prodos_entry(6, 'ODD', key=7),
))
def test_prodos_invalid_files(entry: bytes) -> None:
    '''Files that are too large for their storage type, lie outside the volume, or have unknown storage types MUST raise ValueError.'''
    with pytest.raises(ValueError):
        list(_prodos(bytes(prodos((entry,)))).children)


def test_prodos_invalid_fork_storage() -> None:
    '''Extended files whose data fork has an invalid storage type MUST raise ValueError.'''
    image = prodos((prodos_entry(5, 'FORKED', key=7),))
    put_block(image, 7, b'\x0d')
    with pytest.raises(ValueError):
        list(_prodos(bytes(image)).children)


def test_prodos_sparse_index_block_pointer_outside_volume() -> None:
    '''Index block entries pointing outside the volume MUST raise ValueError.'''
    image = prodos((prodos_entry(2, 'F', key=7, eof=1),))
    put_block(image, 7, index_block((400,)))
    with pytest.raises(ValueError):
        list(_prodos(bytes(image)).children)


@pytest.mark.parametrize('name', ('', '1ABC', 'AB-C', 'ab'))
def test_prodos_invalid_names(name: str) -> None:
    '''Names MUST start with a letter and hold only uppercase letters, digits, and periods.'''
    assert not probe_prodos(BytesIO(bytes(prodos(name=name))))


@pytest.mark.parametrize('offset, value', (
    (0, 1),
    (4, 0xe4),
    (4 + 0x1f, 0x26),
    (4 + 0x20, 0x0c),
    (4 + 0x26, 2),
))
def test_prodos_invalid_header(offset: int, value: int) -> None:
    '''Invalid volume directory headers MUST be rejected.'''
    image = prodos()
    image[2 * BLOCK + offset] = value
    assert not probe_prodos(BytesIO(bytes(image)))


def test_prodos_too_small() -> None:
    '''Images too small for a volume directory MUST be rejected.'''
    assert not probe_prodos(BytesIO(bytes(2 * BLOCK)))


def test_truncated_reads() -> None:
    '''Metadata outside the stream MUST raise ValueError.'''
    image = prodos((prodos_entry(1, 'F', key=7, eof=1),))
    fs = _prodos(bytes(image))
    with pytest.raises(ValueError):
        fs._at(len(image), 1)


def test_prodos_timestamps() -> None:
    '''Files and subdirectories MUST retain ProDOS creation and modification timestamps.'''
    entries = []
    for storage, key, name in ((1, 7, 'FILE'), (0xd, 8, 'SUB')):
        entry = bytearray(prodos_entry(storage, name, key=key, eof=1))
        for offset in (0x18, 0x21):
            entry[offset:offset + 4] = ((24 << 9) | (2 << 5) | 29).to_bytes(2, 'little') + bytes((34, 12))
        entries.append(bytes(entry))
    fs = _prodos(bytes(prodos(entries)))
    for child in fs.children.values():
        assert child.metadata['created'] == child.metadata['modified'] == '2024-02-29T12:34:00'
