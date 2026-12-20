# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the FAT12/FAT16 reader, using the structures from fatgen103 as built in tests/core/formats/microsoft/helpers.py.'''

lazy from io import BytesIO

import pytest

from frit.core.rom.fs.fat import MEDIA_GEOMETRY, FATDirectory, FATFile, FATImage
lazy from frit.core.rom.base import ROMFSImage
lazy from tests.core.formats.microsoft.helpers import SECTOR, Volume, dir_entry, floppy
lazy from tests.helpers import LockCheckedStream


def _fs(image: bytes, *, media_fallback: bool = False) -> FATImage:
    return FATImage(BytesIO(image), media_fallback=media_fallback)


def _read(node: object) -> bytes:
    assert isinstance(node, FATFile)
    node.seek(0)
    return node.read()


def test_fat12_floppy() -> None:
    '''Files in the root directory MUST be exposed with 8.3 names, attributes, and data truncated to their size.'''
    fs = _fs(bytes(floppy((('HELLO', 'BAS', b'10 PRINT'), ('BIG', '', b'x' * 3000), ('EMPTY', 'TXT', b'')))))
    assert isinstance(fs, ROMFSImage)
    assert (fs.fat_bits, fs.media, fs.oem_name, fs.has_bpb, fs.fs_image, fs.name) == (12, 0xf9, 'MSX_04', True, fs, '')
    assert fs.clusters == (1440 - 1 - 6 - 7) // 2
    assert list(fs.children) == ['HELLO.BAS', 'BIG', 'EMPTY.TXT']
    assert _read(fs.children['HELLO.BAS']) == b'10 PRINT'
    assert _read(fs.children['BIG']) == b'x' * 3000
    assert _read(fs.children['EMPTY.TXT']) == b''
    file = fs.children['HELLO.BAS']
    assert isinstance(file, FATFile)
    assert file.attributes == 0x20


def test_root_listing_batches_directory_records() -> None:
    '''One directory read MUST cover its adjacent 32-byte records.'''
    class CountReads(BytesIO):
        __slots__ = ('reads',)

        def __init__(self: CountReads, data: bytes) -> None:
            super().__init__(data)
            self.reads: list[int | None] = []

        def read(self: CountReads, size: int | None = -1, /) -> bytes:
            self.reads.append(size)
            return super().read(size)

    volume = Volume()
    names = [f'FILE{i:02}' for i in range(80)]
    for i, name in enumerate(names):
        volume.add_root(i, dir_entry(name))
    source = CountReads(bytes(volume.image))
    fs = FATImage(source)
    source.reads.clear()
    assert list(fs.children) == names
    assert len(source.reads) == 1


def test_fragmented_chain() -> None:
    '''Files MUST follow their cluster chain through the FAT, including odd and even FAT12 entries.'''
    volume = Volume()
    first = volume.allocate(b'a' * 1024)
    volume.allocate(b'gap')
    third = volume.allocate(b'b' * 10)
    volume.set_fat(first, third)
    volume.add_root(0, dir_entry('SPLIT', cluster=first, size=1034))
    assert _read(_fs(bytes(volume.image)).children['SPLIT']) == b'a' * 1024 + b'b' * 10


def test_fat16() -> None:
    '''Volumes with more than 4084 clusters MUST be read as FAT16.'''
    volume = Volume(total=20000, per_cluster=4, per_fat=20, root=512, media=0xf8, fat_bits=16)
    volume.add_root(0, dir_entry('DATA', 'BIN', cluster=volume.allocate(b'z' * 5000), size=5000))
    fs = floppy((), volume)
    assert (_fs(bytes(fs)).fat_bits, _read(_fs(bytes(fs)).children['DATA.BIN'])) == (16, b'z' * 5000)


def test_large_total_sectors() -> None:
    '''The 32-bit total sector count MUST be used when the 16-bit count is zero.'''
    volume = Volume(total=0x10000, per_cluster=16, per_fat=16, root=512, media=0xf8, fat_bits=16)
    assert _fs(bytes(volume.image)).fat_bits == 16


def test_fat32_rejected() -> None:
    '''Volumes with more than 65524 clusters MUST be rejected.'''
    volume = Volume(total=70000, per_cluster=1, per_fat=280, root=512, media=0xf8, fat_bits=16)
    with pytest.raises(ValueError):
        _fs(bytes(volume.image))


def test_subdirectories() -> None:
    '''Subdirectories MUST be listed lazily, skipping the dot entries.'''
    volume = Volume()
    file_cluster = volume.allocate(b'inner')
    directory = dir_entry('.', attributes=0x10) + dir_entry('..', attributes=0x10) + dir_entry('INNER', 'TXT', cluster=file_cluster, size=5)
    sub = volume.allocate(directory.ljust(volume.cluster_size, b'\0'))
    volume.add_root(0, dir_entry('SUB', attributes=0x10, cluster=sub))
    node = _fs(bytes(volume.image)).children['SUB']
    assert isinstance(node, FATDirectory)
    assert node.name == 'SUB'
    assert _read(node.children['INNER.TXT']) == b'inner'


def test_directory_loop() -> None:
    '''Subdirectories referring to an ancestor MUST raise ValueError.'''
    volume = Volume()
    sub = volume.next
    volume.allocate(dir_entry('LOOP', attributes=0x10, cluster=sub).ljust(volume.cluster_size, b'\0'))
    volume.add_root(0, dir_entry('SUB', attributes=0x10, cluster=sub))
    node = _fs(bytes(volume.image)).children['SUB']
    assert isinstance(node, FATDirectory)
    with pytest.raises(ValueError):
        list(node.children)


def test_skipped_entries() -> None:
    '''Deleted, long name, and volume label entries MUST be skipped, and scanning MUST stop at a never-used entry.'''
    volume = Volume()
    volume.add_root(0, dir_entry('MYDISK', attributes=0x08))
    volume.add_root(1, b'\xe5' + dir_entry('GONE')[1:])
    volume.add_root(2, dir_entry('LONG', attributes=0x0f))
    volume.add_root(3, b'\x05' + dir_entry('KANJI', cluster=volume.allocate(b'k'), size=1)[1:])
    volume.add_root(5, dir_entry('HIDDEN', cluster=2, size=1))
    fs = _fs(bytes(volume.image))
    assert fs.name == 'MYDISK'
    assert list(fs.children) == ['\xe5ANJI']


def test_bpb_label() -> None:
    '''The label in the extended boot record MUST be used when there is no label entry.'''
    assert _fs(bytes(Volume(label='BOOTLABEL').image)).name == 'BOOTLABEL'


@pytest.mark.parametrize('opcode', (0x60, 0x00))
def test_non_x86_boot_sector(opcode: int) -> None:
    '''Non-x86 boot opcodes (e.g. 68000 BRA 0x60 or 0x00) MUST require require_x86_jump=False.'''
    volume = Volume()
    volume.image[0] = opcode
    with pytest.raises(ValueError):
        FATImage(BytesIO(bytes(volume.image)))
    fs = FATImage(BytesIO(bytes(volume.image)), require_x86_jump=False)
    assert fs.has_bpb is True
    assert fs.fat_bits == 12
    volume.image[0] = 0x42
    with pytest.raises(ValueError):
        FATImage(BytesIO(bytes(volume.image)), require_x86_jump=False)


@pytest.mark.parametrize('offset, value', (
    (0, 0x00),
    (0xc, 0x03),
    (0xd, 3),
    (0xe, 0),
    (0x10, 0),
    (0x11, 0),
    (0x15, 0x12),
    (0x16, 0),
    (0x14, 0x60),
))
def test_invalid_bpb(offset: int, value: int) -> None:
    '''Boot sectors with invalid BIOS parameter block fields MUST be rejected without the media fallback.'''
    volume = Volume()
    volume.image[offset] = value
    with pytest.raises(ValueError):
        _fs(bytes(volume.image))


def test_no_data_area() -> None:
    '''Volumes whose metadata fill the whole volume MUST be rejected.'''
    volume = Volume(total=14, per_fat=3, root=112)
    with pytest.raises(ValueError):
        _fs(bytes(volume.image))


@pytest.mark.parametrize('media', sorted(MEDIA_GEOMETRY))
def test_media_fallback(media: int) -> None:
    '''Disks without a BIOS parameter block MUST use the standard geometry of the media descriptor in the FAT.'''
    _sector, per_cluster, per_fat, root, total = MEDIA_GEOMETRY[media]
    volume = Volume(total=total, per_cluster=per_cluster, per_fat=per_fat, root=root, media=media, bpb=False)
    volume.add_root(0, dir_entry('FILE', cluster=volume.allocate(b'data'), size=4))
    fs = _fs(bytes(volume.image), media_fallback=True)
    assert (fs.has_bpb, fs.media, fs.oem_name) == (False, media, '')
    assert _read(fs.children['FILE']) == b'data'
    with pytest.raises(ValueError):
        _fs(bytes(volume.image))


@pytest.mark.parametrize('fat', (b'\xf0\xff\xff', b'\xf9\xff\x00'))
def test_media_fallback_invalid(fat: bytes) -> None:
    '''Unknown media descriptors and FATs without reserved entries MUST be rejected.'''
    image = bytearray(1440 * SECTOR)
    image[SECTOR:SECTOR + 3] = fat
    with pytest.raises(ValueError):
        _fs(bytes(image), media_fallback=True)


@pytest.mark.parametrize('size', (0x100, 0x201))
def test_too_small(size: int) -> None:
    '''Images too small for a boot sector, or for the volume they describe, MUST be rejected.'''
    with pytest.raises(ValueError):
        _fs(bytes(size), media_fallback=True)
    image = bytes(Volume().image)
    with pytest.raises(ValueError):
        _fs(image[:-SECTOR])


@pytest.mark.parametrize('next_cluster', (1, 0x700, None))
def test_bad_chains(next_cluster: int | None) -> None:
    '''Chains leaving the volume or looping, and chains shorter than their file, MUST raise ValueError.'''
    volume = Volume()
    first = volume.allocate(b'x' * 2048)
    volume.set_fat(first, first if next_cluster is None else next_cluster)
    volume.add_root(0, dir_entry('BAD', cluster=first, size=2048))
    with pytest.raises(ValueError):
        list(_fs(bytes(volume.image)).children)


def test_chain_shorter_than_file() -> None:
    '''Files larger than their chain MUST raise ValueError.'''
    volume = Volume()
    volume.add_root(0, dir_entry('SHORT', cluster=volume.allocate(b'x'), size=4096))
    with pytest.raises(ValueError):
        list(_fs(bytes(volume.image)).children)


def test_full_root_directory() -> None:
    '''Directories without a never-used entry MUST be read to their end.'''
    volume = Volume(root=16)
    for index in range(16):
        volume.add_root(index, dir_entry(f'F{index}', cluster=volume.allocate(b'?'), size=1))
    fs = _fs(bytes(volume.image))
    assert fs.name == ''
    assert len(fs.children) == 16


def test_chain_longer_than_file() -> None:
    '''Files MUST be truncated to their size when their chain holds more clusters.'''
    volume = Volume()
    volume.add_root(0, dir_entry('LONG', cluster=volume.allocate(b'y' * 3000), size=10))
    assert _read(_fs(bytes(volume.image)).children['LONG']) == b'y' * 10


def test_entry_timestamps() -> None:
    '''FAT files and directories MUST expose recorded timestamps through common metadata.'''
    volume = Volume()
    for index, attributes in enumerate((0x20, 0x10)):
        entry = bytearray(dir_entry(f'ENTRY{index}', attributes=attributes, cluster=volume.allocate(bytes(volume.cluster_size))))
        entry[0x16:0x1a] = bytes.fromhex('5c64955d')  # 2026-12-21 12:34:56, fatgen103 packed fields.
        volume.add_root(index, bytes(entry))
    fs = _fs(bytes(volume.image))
    for child in fs.children.values():
        assert child.metadata['modified'] == '2026-12-21T12:34:56'
        assert child.metadata['attributes'] in (0x20, 0x10)


def test_reads_hold_stream_lock() -> None:
    '''The FAT, directories, and file data MUST be read from the source only while holding its stream_lock().'''
    volume = Volume()
    file_cluster = volume.allocate(b'inner')
    directory = dir_entry('.', attributes=0x10) + dir_entry('..', attributes=0x10) + dir_entry('INNER', 'TXT', cluster=file_cluster, size=5)
    sub = volume.allocate(directory.ljust(volume.cluster_size, b'\0'))
    volume.add_root(0, dir_entry('SUB', attributes=0x10, cluster=sub))
    fs = FATImage(LockCheckedStream(bytes(volume.image)))
    node = fs.children['SUB']
    assert isinstance(node, FATDirectory)
    assert _read(node.children['INNER.TXT']) == b'inner'
