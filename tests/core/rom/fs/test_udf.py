# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''UDF tests based on ECMA-167 third edition and ECMA TR/112 (OSTA UDF reissues).

   https://ecma-international.org/wp-content/uploads/ECMA-167_3rd_edition_june_1997.pdf
   https://ecma-international.org/wp-content/uploads/ECMA_TR-112-3_1st_edition_december_2023.pdf
   https://ecma-international.org/wp-content/uploads/ECMA_TR-112-6_1st_edition_december_2023.pdf

   The builders encode the documented structures directly. Independent mkudffs
   fixtures supplement controlled cases for metadata, sparse files, and corruption.
'''

from typing import TYPE_CHECKING, Final, cast
lazy from binascii import crc_hqx
lazy from io import BytesIO

import pytest

lazy from frit.core.rom.base import ROMFSDir, ROMFSFile, ROMFSImage
lazy from frit.core.rom.fs._filesystem import _Extent
lazy from frit.core.rom.fs.udf import UDFDirectory, UDFFile, UDFImage, _slice
lazy from tests.helpers import LockCheckedStream

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Self

    from frit.core.types.file import ROBinary

BLOCK: Final = 0x800


def uint(value: int, width: int = 4) -> bytes:
    return value.to_bytes(width, 'little')


def tagged(kind: int, location: int, body: bytes, *, version: int = 3, crc_length: int | None = None) -> bytes:
    '''ECMA-167 3/7.2 tag and CRC-ITU-T, initially zero, without reflection.'''
    length = len(body) if crc_length is None else crc_length
    tag = bytearray(uint(kind, 2) + uint(version, 2) + b'\x00\x00' + uint(1, 2))
    tag += uint(crc_hqx(body[:length], 0), 2) + uint(length, 2) + uint(location)
    tag[4] = sum(tag) & 0xff
    return bytes(tag) + body


def retag(data: bytes | bytearray, *, kind: int | None = None, location: int | None = None) -> bytes:
    return tagged(int.from_bytes(data[:2], 'little') if kind is None else kind,
                  int.from_bytes(data[0xc:0x10], 'little') if location is None else location, bytes(data[0x10:]))


def compressed(text: str, wide: bool = False) -> bytes:
    return bytes((16 if wide else 8,)) + text.encode('utf-16-be' if wide else 'latin-1')


def dstring(text: str, length: int = 128, *, wide: bool = False) -> bytes:
    value = compressed(text, wide) if text else b''
    return value.ljust(length - 1, b'\x00') + bytes((len(value),))


def regid(name: str, revision: int = 0x250) -> bytes:
    return b'\x00' + name.encode().ljust(23, b'\x00') + uint(revision, 2) + bytes(6)


def long_ad(block: int, reference: int = 0, size: int = BLOCK, state: int = 0) -> bytes:
    return uint(size | state << 30) + uint(block) + uint(reference, 2) + bytes(6)


def short_ad(block: int, size: int, state: int = 0) -> bytes:
    return uint(size | state << 30) + uint(block)


def file_entry(block: int, contents: bytes, size: int, *, file_type: int = 5, allocation: int = 0,
               extended: bool = False, attributes: bytes = b'', strategy: int = 4) -> bytes:
    '''ECMA-167 4/14.9 and 4/14.17: FE/EFE fixed offsets and allocation area.'''
    base = 0xd8 if extended else 0xb0
    data = bytearray(base)
    data[0x14:0x16] = uint(strategy, 2)
    data[0x18:0x1a] = uint(1, 2)
    data[0x1b] = file_type
    data[0x22:0x24] = uint(allocation, 2)
    data[0x38:0x40] = uint(size, 8)
    data[base - 8:base - 4] = uint(len(attributes))
    data[base - 4:base] = uint(len(contents))
    data += attributes + contents
    return tagged(266 if extended else 261, block, bytes(data[0x10:]))


def fid(name: str, block: int, *, reference: int = 0, flags: int = 0, wide: bool = False,
        location: int = 1, implementation: bytes = b'') -> bytes:
    '''ECMA-167 4/14.4, including four-byte descriptor alignment.'''
    identifier = compressed(name, wide) if name else b''
    body = uint(1, 2) + bytes((flags, len(identifier))) + long_ad(block, reference)
    body += uint(len(implementation), 2) + implementation + identifier
    body += bytes(-(len(body) + 0x10) % 4)
    return tagged(257, location, body)


class Volume:
    __slots__ = ('data', 'revision', 'reference', 'base', 'maps', 'root', 'file', 'extended')

    def __init__(self: Self, revision: int = 0x250, *, mapping: str = 'physical', extended: bool = False,
                 name: str = 'hello.txt', wide: bool = False, external_directory: bool = False) -> None:
        self.data = bytearray(600 * BLOCK)
        self.revision = revision
        self.reference = 0 if mapping == 'physical' else 1
        self.base = 300 if mapping == 'physical' else 340
        self.extended = extended
        physical = bytes((1, 6)) + uint(1, 2) + uint(7, 2)
        self.maps = physical
        if mapping != 'physical':
            identifier = '*UDF Metadata Partition' if mapping == 'metadata' else '*UDF Virtual Partition'
            special = bytes((2, 0x40, 0, 0)) + regid(identifier, revision) + uint(1, 2) + uint(7, 2)
            if mapping == 'metadata':
                special += uint(20) + uint(21) + uint(0xffff_ffff) + uint(32) + uint(1, 2) + b'\x01' + bytes(5)
            else:
                special += bytes(24)
            self.maps += special
        self.root = 1
        self.file = 3
        self.put(256, tagged(2, 256, uint(4 * BLOCK) + uint(32) + uint(4 * BLOCK) + uint(48)))
        self.put(32, self.logical())
        pd = bytearray(0xc4)
        pd[0x10:0x14] = uint(1)
        pd[0x16:0x18] = uint(7, 2)
        pd[0xbc:0xc0] = uint(300)
        pd[0xc0:0xc4] = uint(300)
        self.put(33, tagged(5, 33, bytes(pd[0x10:])))
        self.put(34, tagged(8, 34, bytes(0x1f0)))
        self.data[48 * BLOCK:52 * BLOCK] = self.data[32 * BLOCK:36 * BLOCK]
        for index in (48, 49, 50):
            self.put(index, retag(self.block(index), location=index))
        fsd = bytearray(0x200)
        fsd[0x190:0x1a0] = long_ad(1, self.reference)
        self.put(self.base, tagged(256, 0, bytes(fsd[0x10:])))
        directory = fid('', 1, reference=self.reference, flags=8)
        directory += fid(name, 3, reference=self.reference, wide=wide, implementation=b'\x01\x02\x03\x04')
        if external_directory:
            root = file_entry(1, short_ad(2, len(directory)), len(directory), file_type=4, extended=extended)
            self.put(self.base + 2, directory)
        else:
            root = file_entry(1, directory, len(directory), file_type=4, allocation=3, extended=extended)
        self.put(self.base + 1, root)
        self.put(self.base + 3, file_entry(3, short_ad(4, BLOCK), 5, extended=extended))
        self.put(self.base + 4, b'hello' + b'X' * (BLOCK - 5))
        if mapping == 'metadata':
            self.put(320, file_entry(20, short_ad(40, 32 * BLOCK), 32 * BLOCK, file_type=250))
            self.put(321, file_entry(21, short_ad(80, 32 * BLOCK), 32 * BLOCK, file_type=251))
            # Ordinary file data is in physical space, unlike directories and ICBs.
            self.put(343, file_entry(3, long_ad(4, 0), 5, allocation=1, extended=extended))
            self.put(304, b'hello')
            self.data[380 * BLOCK:412 * BLOCK] = self.data[340 * BLOCK:372 * BLOCK]
        elif mapping == 'virtual':
            if external_directory:
                self.put(341, file_entry(1, long_ad(42, 0, len(directory)), len(directory),
                                         file_type=4, allocation=1, extended=extended))
            self.put(343, file_entry(3, long_ad(44, 0), 5, allocation=1, extended=extended))
            table = b''.join(uint(40 + index) for index in range(16))
            if revision < 0x200:
                vat = table + regid('*UDF Virtual Alloc Tbl', revision) + uint(0xffff_ffff)
            else:
                vat = uint(0x98, 2) + uint(0, 2) + dstring('VAT_VOLUME')
                vat += uint(0xffff_ffff) + uint(1) + uint(1) + uint(0x102, 2) * 3 + bytes(2) + table
            self.put(599, file_entry(299, vat, len(vat), file_type=0 if revision < 0x200 else 248, allocation=3))

    def logical(self: Self) -> bytes:
        data = bytearray(0x1b8)
        data[0x10:0x14] = uint(1)
        data[0x54:0xd4] = dstring('UDF_VOLUME')
        data[0xd4:0xd8] = uint(BLOCK)
        data[0xd8:0xf8] = regid('*OSTA UDF Compliant', self.revision)
        data[0xf8:0x108] = long_ad(0, self.reference)
        data[0x108:0x10c] = uint(len(self.maps))
        data[0x10c:0x110] = uint(1 if len(self.maps) == 6 else 2)
        return tagged(6, 32, bytes(data[0x10:]) + self.maps)

    def put(self: Self, block: int, data: bytes) -> None:
        self.data[block * BLOCK:(block + 1) * BLOCK] = data.ljust(BLOCK, b'\x00')

    def block(self: Self, block: int) -> bytes:
        return bytes(self.data[block * BLOCK:(block + 1) * BLOCK])

    def replace(self: Self, block: int, offset: int, value: bytes, *, checksum: bool = True) -> None:
        data = bytearray(self.block(block))
        data[offset:offset + len(value)] = value
        self.put(block, retag(data) if checksum else bytes(data))

    def open(self: Self) -> UDFImage:
        return UDFImage(BytesIO(self.data))


class ReadOnly:
    __slots__ = ('stream', 'reads')

    def __init__(self: Self, data: bytes | bytearray) -> None:
        self.stream = BytesIO(data)
        self.reads: list[tuple[int, int]] = []

    def read(self: Self, size: int = -1) -> bytes:
        self.reads.append((self.tell(), size))
        return self.stream.read(min(size, 97))

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        return self.stream.seek(offset, whence)

    def tell(self: Self) -> int:
        return self.stream.tell()


@pytest.mark.parametrize('revision, extended', (
    (0x100, False), (0x101, False), (0x102, False), (0x150, False),
    (0x200, False), (0x201, False), (0x250, False), (0x200, True), (0x201, True), (0x250, True),
))
def test_revisions_and_main_api(revision: int, extended: bool) -> None:
    volume = Volume(revision, extended=extended)
    source = ReadOnly(volume.data)
    image = UDFImage(source)
    assert isinstance(image, ROMFSImage)
    assert image.fs_image is image
    assert image.name == 'UDF_VOLUME'
    assert image.size == len(volume.data)
    assert image.tell() == 0
    count = len(source.reads)
    assert image.children is image.children
    assert len(source.reads) == count
    child = image.children['hello.txt']
    assert isinstance(child, UDFFile)
    assert isinstance(child, ROMFSFile)
    assert child.fs_image is image
    assert child.name == 'hello.txt'
    assert child.size == 5
    assert child.tell() == 0
    count = len(source.reads)
    assert image.children['hello.txt'] is child
    assert len(source.reads) == count
    assert child.read(0) == b''
    assert child.read(2) == b'he'
    assert image.read(3) == bytes(volume.data[:3])
    assert child.read() == b'llo'
    assert child.read() == b''
    assert child.seek(-2, 2) == 3
    assert child.read(50) == b'lo'
    assert child.seek(1) == 1
    assert child.seek(1, 1) == 2
    assert child.read(1) == b'l'
    assert child.seek(100) == 100
    assert child.read() == b''
    for offset, whence in ((-1, 0), (-200, 1), (-6, 2), (0, 3)):
        with pytest.raises(ValueError):
            child.seek(offset, whence)
    assert len(image.children) == 1
    assert tuple(image.children) == ('hello.txt',)
    with pytest.raises(KeyError):
        image.children['missing']
    count = len(source.reads)
    with pytest.raises(KeyError):
        image.children['missing']
    assert len(source.reads) == count
    assert image.seek(-3, 2) == len(volume.data) - 3
    assert len(image.read(500)) == 3
    with image as same:
        assert same is image
    assert not source.stream.closed


@pytest.mark.parametrize('mapping', ('physical', 'virtual', 'metadata'))
@pytest.mark.parametrize('external', (False, True))
def test_partition_builds(mapping: str, external: bool) -> None:
    image = Volume(mapping=mapping, external_directory=external).open()
    child = image.children['hello.txt']
    assert isinstance(child, UDFFile)
    assert child.read() == b'hello'


@pytest.mark.parametrize('revision', (0x150, 0x200, 0x201, 0x250))
def test_vat_versions_and_label(revision: int) -> None:
    image = Volume(revision, mapping='virtual').open()
    assert image.name == ('UDF_VOLUME' if revision < 0x200 else 'VAT_VOLUME')
    child = image.children['hello.txt']
    assert isinstance(child, UDFFile)
    assert child.read() == b'hello'


@pytest.mark.parametrize('name, wide', (('é.txt', False), ('日本語.txt', True)))
def test_unicode_names_and_labels(name: str, wide: bool) -> None:
    volume = Volume(name=name, wide=wide)
    volume.replace(32, 0x54, dstring(name, wide=wide))
    image = volume.open()
    assert image.name == name
    assert image.children[name].name == name


def test_nested_directory_and_lazy_entry_cache() -> None:
    volume = Volume()
    directory = fid('', 1, flags=8) + fid('subdir', 5, flags=2) + fid('alias', 3) + fid('hello.txt', 3)
    volume.put(301, file_entry(1, directory, len(directory), file_type=4, allocation=3))
    nested = fid('', 1, flags=8) + fid('inner.txt', 3)
    volume.put(305, file_entry(5, nested, len(nested), file_type=4, allocation=3))
    source = ReadOnly(volume.data)
    image = UDFImage(source)
    sub = image.children['subdir']
    assert isinstance(sub, UDFDirectory)
    assert isinstance(sub, ROMFSDir)
    assert sub.name == 'subdir'
    assert sub.fs_image is image
    count = len(source.reads)
    assert sub.children is sub.children
    assert len(source.reads) == count
    inner = sub.children['inner.txt']
    assert isinstance(inner, UDFFile)
    assert inner.read() == b'hello'
    image.children['alias']
    count = len(source.reads)
    other = image.children['hello.txt']
    assert len(source.reads) == count
    assert isinstance(other, UDFFile)
    assert other.tell() == 0
    assert other is not inner
    assert other.read(1) == b'h'
    assert inner.tell() == 5


def test_embedded_sparse_and_fragmented_files() -> None:
    volume = Volume()
    entries = fid('', 1, flags=8) + fid('inline', 3) + fid('sparse', 5) + fid('fragmented', 7)
    volume.put(301, file_entry(1, entries, len(entries), file_type=4, allocation=3))
    volume.put(303, file_entry(3, b'embedded', 8, allocation=3, attributes=bytes(24)))
    ads = short_ad(4, BLOCK) + short_ad(0, BLOCK, 1) + short_ad(0, BLOCK, 2) + short_ad(8, BLOCK)
    volume.put(305, file_entry(5, ads, 3 * BLOCK + 3))
    volume.put(308, b'end')
    ads = long_ad(4, 0) + long_ad(8, 0)
    volume.put(307, file_entry(7, ads, BLOCK + 3, allocation=1))
    image = volume.open()
    inline = image.children['inline']
    sparse = image.children['sparse']
    fragmented = image.children['fragmented']
    assert isinstance(inline, UDFFile) and isinstance(sparse, UDFFile) and isinstance(fragmented, UDFFile)
    assert inline.read() == b'embedded'
    inline.seek(2)
    assert inline.read(3) == b'bed'
    sparse.seek(BLOCK - 2)
    assert sparse.read() == b'XX' + bytes(2 * BLOCK) + b'end'
    fragmented.seek(BLOCK + 1)
    assert fragmented.read() == b'nd'
    fragmented.seek(0)
    assert fragmented.read() == b'hello' + b'X' * (BLOCK - 5) + b'end'


def test_allocation_continuation() -> None:
    volume = Volume()
    volume.put(303, file_entry(3, short_ad(4, BLOCK) + short_ad(6, BLOCK, 3), BLOCK + 3))
    continuation = short_ad(8, BLOCK) + short_ad(0, 0)
    # UDF permits an AED CRC covering just the two fixed Uint32 fields.
    volume.put(306, tagged(258, 6, uint(0) + uint(len(continuation)) + continuation, crc_length=8))
    volume.put(308, b'end')
    child = volume.open().children['hello.txt']
    assert isinstance(child, UDFFile)
    child.seek(BLOCK - 1)
    assert child.read() == b'Xend'


def test_indirect_entries_and_strategy_4096() -> None:
    volume = Volume()
    volume.put(303, tagged(259, 3, bytes(20) + long_ad(5)))
    volume.put(305, file_entry(5, b'old', 3, allocation=3, strategy=4096))
    volume.put(306, tagged(259, 6, bytes(20) + long_ad(7)))
    volume.put(307, file_entry(7, b'new', 3, allocation=3, strategy=4096))
    child = volume.open().children['hello.txt']
    assert isinstance(child, UDFFile)
    assert child.read() == b'new'
    volume.put(308, tagged(260, 8, bytes(20)))
    child = volume.open().children['hello.txt']
    assert isinstance(child, UDFFile)
    assert child.read() == b'new'


@pytest.mark.parametrize('block', (320, 340, 341, 343))
def test_metadata_mirror_recovery(block: int) -> None:
    volume = Volume(mapping='metadata')
    volume.replace(block, 4, b'\xff', checksum=False)
    child = volume.open().children['hello.txt']
    assert isinstance(child, UDFFile)
    assert child.read() == b'hello'


def test_deleted_parent_and_hidden_identifiers() -> None:
    volume = Volume()
    directory = fid('', 1, flags=8) + fid('deleted', 9999, flags=4) + fid('hidden', 3, flags=1)
    volume.put(301, file_entry(1, directory, len(directory), file_type=4, allocation=3))
    assert tuple(volume.open().children) == ('hidden',)


def test_empty_file_and_symlink_data() -> None:
    volume = Volume()
    directory = fid('', 1, flags=8) + fid('empty', 3) + fid('link', 5)
    volume.put(301, file_entry(1, directory, len(directory), file_type=4, allocation=3))
    volume.put(303, file_entry(3, b'', 0))
    components = b'\x05\x04\x00\x00\x08foo'
    volume.put(305, file_entry(5, components, len(components), allocation=3, file_type=12))
    image = volume.open()
    empty, link = image.children['empty'], image.children['link']
    assert isinstance(empty, UDFFile) and isinstance(link, UDFFile)
    assert empty.size == 0
    assert empty.read() == b''
    assert link.read() == components


@pytest.mark.parametrize('filename, label', (
    ('udf-101.img', 'FRIT_UDF_101'), ('udf-102.img', 'FRIT_UDF'), ('udf-200.img', 'FRIT_UDF_200'),
    ('udf-vat150.img', 'FRIT_UDF_VAT150'), ('udf-vat201.img', 'FRIT_UDF_VAT201'), ('udf-vat250.img', 'FRIT_UDF_250'),
))
def test_independent_formatter(get_test_data: Callable[[str], Path], filename: str, label: str) -> None:
    with get_test_data(filename).open('rb') as source:
        image = UDFImage(source)
        assert image.name == label
        assert len(image.children) == 0


@pytest.mark.parametrize('location', (343, 599))
def test_backup_anchors(location: int) -> None:
    volume = Volume()
    volume.put(location, retag(volume.block(256), location=location))
    volume.put(256, bytes(BLOCK))
    assert volume.open().name == 'UDF_VOLUME'


def test_reserve_volume_sequence() -> None:
    volume = Volume()
    volume.replace(32, 4, b'\xff', checksum=False)
    assert volume.open().name == 'UDF_VOLUME'


def test_volume_sequence_continuation_and_prevailing_descriptors() -> None:
    volume = Volume()
    volume.put(40, retag(volume.block(32), location=40))
    volume.replace(40, 0x10, uint(2))
    volume.replace(40, 0x54, dstring('NEW_LABEL'))
    volume.put(41, retag(volume.block(33), location=41))
    volume.replace(41, 0x10, uint(2))
    volume.put(42, retag(volume.block(33), location=42))
    volume.put(43, retag(volume.block(32), location=43))
    volume.put(44, tagged(8, 44, bytes(0x1f0)))
    volume.put(34, tagged(3, 34, uint(1) + uint(5 * BLOCK) + uint(40)))
    assert volume.open().name == 'NEW_LABEL'


def test_file_set_continuation() -> None:
    volume = Volume()
    volume.put(309, retag(volume.block(300), location=9))
    volume.replace(300, 0x1c0, long_ad(9))
    assert tuple(volume.open().children) == ('hello.txt',)


def integrity(block: int = 60, *, minimum: int = 0x102, next_block: int = 0, next_length: int = 0,
              implementation_length: int = 0x2e) -> bytes:
    data = bytearray(0x50 + 8 + implementation_length)
    data[0x20:0x28] = uint(next_length) + uint(next_block)
    data[0x48:0x4c] = uint(1)
    data[0x4c:0x50] = uint(implementation_length)
    if implementation_length >= 0x2e:
        data[0x80:0x82] = uint(minimum, 2)
    return tagged(9, block, bytes(data[0x10:]))


@pytest.mark.parametrize('minimum', (0, 0x102, 0x201, 0x250))
def test_integrity_chain(minimum: int) -> None:
    volume = Volume()
    volume.replace(32, 0x1b0, uint(2 * BLOCK) + uint(60))
    volume.put(60, integrity(minimum=minimum, next_block=62, next_length=2 * BLOCK))
    volume.put(62, integrity(62, minimum=minimum))
    volume.put(63, tagged(8, 63, bytes(0x1f0)))
    assert volume.open().name == 'UDF_VOLUME'


def test_integrity_without_implementation_revision() -> None:
    volume = Volume()
    volume.replace(32, 0x1b0, uint(BLOCK) + uint(60))
    volume.put(60, integrity(implementation_length=0))
    assert volume.open().name == 'UDF_VOLUME'


def test_fids_across_sector_boundaries() -> None:
    volume = Volume()
    entries = [fid('', 1, flags=8, location=20)]
    for index in range(70):
        offset = sum(map(len, entries))
        entries.append(fid(f'file{index:02}', 3, location=20 + offset // BLOCK))
    directory = b''.join(entries)
    volume.put(301, file_entry(1, short_ad(20, len(directory)), len(directory), file_type=4))
    volume.data[320 * BLOCK:320 * BLOCK + len(directory)] = directory
    image = volume.open()
    assert len(image.children) == 70
    assert image.children['file69'].name == 'file69'


def test_virtual_partition_translation_across_blocks() -> None:
    volume = Volume(mapping='virtual')
    vat = volume.block(599)
    # VAT 4 maps to physical block 44, VAT 5 to block 46 instead of block 45.
    volume.put(599, retag(vat[:0xb0 + 0x98 + 5 * 4] + uint(46) + vat[0xb0 + 0x98 + 6 * 4:]))
    volume.put(346, b'end')
    data = volume.open()._logical(1, 4, 2 * BLOCK)
    assert data == b'hello' + b'X' * (BLOCK - 5) + b'end' + bytes(BLOCK - 3)


@pytest.mark.parametrize('revision', (0x99, 0x103, 0x260))
def test_unsupported_revision(revision: int) -> None:
    volume = Volume()
    volume.replace(32, 0xf0, uint(revision, 2))
    with pytest.raises(NotImplementedError, match='revision'):
        volume.open()


@pytest.mark.parametrize('identifier', ('*UDF Sparable Partition', '*Unknown Partition'))
def test_unsupported_partition(identifier: str) -> None:
    volume = Volume(mapping='metadata')
    volume.replace(32, 0x1b8 + 6 + 4, regid(identifier))
    with pytest.raises(NotImplementedError, match='Sparable|partition type'):
        volume.open()


def test_unsupported_strategy() -> None:
    volume = Volume()
    volume.replace(303, 0x14, uint(1, 2))
    with pytest.raises(NotImplementedError, match='strategy'):
        volume.open().children['hello.txt']


@pytest.mark.parametrize('mutation', ('checksum', 'crc', 'version', 'location', 'missing', 'wrong-kind', 'cycle', 'no-partition'))
def test_invalid_volume_descriptors(mutation: str) -> None:
    volume = Volume()
    volume.put(48, bytes(BLOCK))  # Disable the reserve sequence for these cases.
    if mutation == 'checksum':
        volume.replace(32, 4, b'\xff', checksum=False)
    elif mutation == 'crc':
        volume.replace(32, 0x10, uint(77), checksum=False)
    elif mutation == 'version':
        volume.replace(32, 2, uint(9, 2), checksum=False)
    elif mutation == 'location':
        volume.put(32, retag(volume.block(32), location=99))
    elif mutation == 'missing':
        volume.put(32, tagged(8, 32, bytes(0x1f0)))
    elif mutation == 'wrong-kind':
        volume.put(256, retag(volume.block(256), kind=1))
    elif mutation == 'cycle':
        volume.put(32, tagged(3, 32, uint(1) + uint(BLOCK) + uint(32)))
    else:
        volume.put(33, tagged(8, 33, bytes(0x1f0)))
    with pytest.raises(ValueError):
        volume.open()


@pytest.mark.parametrize('offset, value', (
    (0xd9, b'NOT UDF'), (0x54, b'\x07'), (0xd3, b'\xff'), (0xd4, uint(512)),
    (0x108, uint(9999)), (0x10c, uint(5)), (0x10c, uint(0)), (0x108, uint(0)),
    (0x1b8 + 1, b'\x05'), (0x1b8, b'\x03'), (0x1b8 + 4, uint(999, 2)), (0x1b8 + 2, uint(2, 2)),
    (0xf8, uint(0)), (0xf8, uint(0x4000_0800)), (0x100, uint(9, 2)),
    (0x1b0, uint(5) + uint(60)),
))
def test_invalid_logical_volume(offset: int, value: bytes) -> None:
    volume = Volume()
    volume.put(48, bytes(BLOCK))
    volume.replace(32, offset, value)
    with pytest.raises(ValueError):
        volume.open()


@pytest.mark.parametrize('block, offset, value', (
    (300, 0x190, uint(0)), (300, 0x1c0, long_ad(0)), (300, 0x190 + 8, uint(7, 2)),
    (301, 0x1b, b'\x05'), (301, 0xa8, uint(BLOCK)), (301, 0xac, uint(BLOCK)),
))
def test_invalid_root(block: int, offset: int, value: bytes) -> None:
    volume = Volume()
    volume.replace(block, offset, value)
    with pytest.raises(ValueError):
        volume.open()


@pytest.mark.parametrize('kind', (8, 261))
def test_wrong_fileset_descriptor(kind: int) -> None:
    volume = Volume()
    volume.put(300, retag(volume.block(300), kind=kind))
    with pytest.raises(ValueError, match='file set'):
        volume.open()


@pytest.mark.parametrize('mutation', ('cycle', 'wrong-kind', 'length', 'sparse-reference', 'past-partition', 'shorter', 'embedded', 'ad-type'))
def test_invalid_allocation(mutation: str) -> None:
    volume = Volume()
    if mutation == 'cycle':
        volume.put(303, file_entry(3, short_ad(6, BLOCK, 3), 5))
        volume.put(306, tagged(258, 6, uint(0) + uint(8) + short_ad(6, BLOCK, 3)))
    elif mutation == 'wrong-kind':
        volume.put(303, file_entry(3, short_ad(4, BLOCK, 3), 5))
    elif mutation == 'length':
        volume.put(303, file_entry(3, bytes(7), 5))
    elif mutation == 'sparse-reference':
        volume.put(303, file_entry(3, long_ad(4, 9), 5, allocation=1))
    elif mutation == 'past-partition':
        volume.put(303, file_entry(3, short_ad(300, BLOCK), 5))
    elif mutation == 'shorter':
        volume.put(303, file_entry(3, b'', 5))
    elif mutation == 'embedded':
        volume.put(303, file_entry(3, b'123', 5, allocation=3))
    else:
        volume.replace(303, 0x22, uint(2, 2))
    with pytest.raises(ValueError):
        volume.open().children['hello.txt']


def test_truncated_allocation_continuation() -> None:
    volume = Volume()
    volume.put(303, file_entry(3, short_ad(6, BLOCK, 3), 5))
    volume.put(306, tagged(258, 6, uint(0) + uint(BLOCK)))
    with pytest.raises(ValueError, match='Truncated'):
        volume.open().children['hello.txt']


def test_indirect_entry_cycle_and_wrong_type() -> None:
    volume = Volume()
    volume.put(303, tagged(259, 3, bytes(20) + long_ad(3)))
    with pytest.raises(ValueError, match='Cyclic'):
        volume.open().children['hello.txt']
    volume.put(303, tagged(260, 3, bytes(20)))
    with pytest.raises(ValueError, match='file entry'):
        volume.open().children['hello.txt']


@pytest.mark.parametrize('mutation', ('short-header', 'short-name', 'wrong-kind', 'empty', 'flag', 'unicode'))
def test_invalid_fids(mutation: str) -> None:
    volume = Volume()
    if mutation == 'short-header':
        directory = b'\x01'
    elif mutation == 'short-name':
        directory = fid('hello.txt', 3)[:-4]
    elif mutation == 'wrong-kind':
        directory = retag(fid('hello.txt', 3), kind=261)
    elif mutation == 'empty':
        directory = fid('', 3)
    elif mutation == 'flag':
        directory = fid('hello.txt', 3, flags=2)
    else:
        data = bytearray(fid('hello.txt', 3))
        data[0x26] = 7
        directory = retag(data)
    volume.put(301, file_entry(1, directory, len(directory), file_type=4, allocation=3))
    with pytest.raises(ValueError):
        len(volume.open().children)


@pytest.mark.parametrize('mutation', ('missing', 'wrong-type', 'out-of-bounds', 'absent'))
def test_invalid_metadata_files(mutation: str) -> None:
    volume = Volume(mapping='metadata')
    volume.put(321, bytes(BLOCK))
    if mutation == 'missing':
        volume.put(320, bytes(BLOCK))
    elif mutation == 'wrong-type':
        volume.replace(320, 0x1b, b'\x05')
    elif mutation == 'out-of-bounds':
        volume.replace(320, 0xb0 + 4, uint(300))
    else:
        volume.replace(32, 0x1b8 + 6 + 0x28, uint(0xffff_ffff) * 2)
    with pytest.raises(ValueError):
        volume.open()


@pytest.mark.parametrize('mutation', ('crc', 'trailer', 'empty', 'partial', 'header', 'header-beyond', 'header-implementation'))
def test_invalid_vat(mutation: str) -> None:
    revision = 0x150 if mutation == 'trailer' else 0x201
    volume = Volume(revision, mapping='virtual')
    if mutation == 'crc':
        volume.replace(599, 0x38, uint(9999), checksum=False)
    elif mutation == 'trailer':
        volume.replace(599, 0xb0 + 16 * 4 + 1, b'NO')
    elif mutation == 'empty':
        volume.put(599, file_entry(299, b'', 0, file_type=248, allocation=3))
    else:
        vat = bytearray(volume.block(599)[0xb0:0xb0 + 0x98 + 16 * 4])
        if mutation == 'partial':
            vat = vat[:-1]
        elif mutation == 'header':
            vat[:2] = uint(4, 2)
        elif mutation == 'header-beyond':
            vat[:4] = uint(0x1000, 2) + uint(0x1000 - 0x98, 2)
        else:
            vat[2:4] = uint(4, 2)
        volume.put(599, file_entry(299, bytes(vat), len(vat), file_type=248, allocation=3))
    with pytest.raises(ValueError):
        volume.open()


@pytest.mark.parametrize('target', (0xffff_ffff, 300, 100))
def test_bad_virtual_block(target: int) -> None:
    volume = Volume(mapping='virtual')
    volume.replace(599, 0xb0 + 0x98 + 3 * 4, uint(target))
    if target == 100:
        vat = volume.block(599)
        del volume.data[360 * BLOCK:]
        # Keep a valid latest VAT in the truncated image, whose target is now beyond EOF.
        volume.put(359, retag(vat, location=59))
    with pytest.raises(ValueError):
        volume.open().children['hello.txt']


def test_vat_required_read_revision() -> None:
    volume = Volume(mapping='virtual')
    volume.replace(599, 0xb0 + 0x90, uint(0x260, 2))
    with pytest.raises(NotImplementedError, match='revision'):
        volume.open()


def test_invalid_integrity_sequences() -> None:
    volume = Volume()
    volume.replace(32, 0x1b0, uint(BLOCK) + uint(60))
    volume.put(60, integrity(next_block=60, next_length=BLOCK))
    with pytest.raises(ValueError, match='Cyclic'):
        volume.open()
    volume.put(60, tagged(1, 60, bytes(0x1f0)))
    with pytest.raises(ValueError, match='integrity'):
        volume.open()


def test_integrity_requires_newer_revision() -> None:
    volume = Volume()
    volume.replace(32, 0x1b0, uint(BLOCK) + uint(60))
    volume.put(60, integrity(minimum=0x260))
    with pytest.raises(NotImplementedError, match='revision'):
        volume.open()


def test_truncation_after_open() -> None:
    volume = Volume()
    source = BytesIO(volume.data)
    image = UDFImage(source)
    child = image.children['hello.txt']
    assert isinstance(child, UDFFile)
    source.truncate(304 * BLOCK)
    with pytest.raises(ValueError, match='Truncated'):
        child.read()


def test_fragmented_metadata_file() -> None:
    volume = Volume(mapping='metadata')
    allocations = short_ad(40, 32 * BLOCK) + short_ad(140, 32 * BLOCK)
    volume.put(320, file_entry(20, allocations, 64 * BLOCK, file_type=250))
    volume.put(448, retag(volume.block(341), location=40))
    volume.replace(340, 0x190, long_ad(40, 1))
    child = volume.open().children['hello.txt']
    assert isinstance(child, UDFFile)
    assert child.read() == b'hello'


def test_slice_embedded_and_sparse_extents() -> None:
    '''Slicing MUST preserve embedded bytes and sparse data without reading the image.'''
    extents = (_Extent(start=0, size=3, data=b'abc'), _Extent(start=None, size=5), _Extent(start=100, size=3))
    result = _slice(extents, 1, 9)
    assert result == (_Extent(start=1, size=2, data=b'bc'), _Extent(start=None, size=5), _Extent(start=100, size=2))
    assert _slice(extents, 0, 0) == ()


def test_negative_mapping_coordinates() -> None:
    image = Volume().open()
    for reference, block, size in ((-1, 0, 1), (0, -1, 1), (0, 0, -1)):
        with pytest.raises(ValueError):
            image._mapped(reference, block, size)


def test_zero_length_volume_sequence() -> None:
    volume = Volume()
    volume.replace(256, 0x10, uint(0))
    volume.put(48, bytes(BLOCK))
    with pytest.raises(ValueError):
        volume.open()


def test_descriptor_spanning_sectors() -> None:
    volume = Volume()
    # LVD partition tables are variable length and a descriptor may span sectors.
    data = bytearray(volume.block(32)) + bytearray(BLOCK)
    logical = retag(data)
    volume.data[32 * BLOCK:34 * BLOCK] = logical
    volume.put(34, retag(volume.block(49), location=34))
    volume.put(35, tagged(8, 35, bytes(0x1f0)))
    assert tuple(volume.open().children) == ('hello.txt',)


def test_truncated_descriptor_payload() -> None:
    volume = Volume()
    volume.put(599, tagged(2, 599, uint(4 * BLOCK) + uint(32) + uint(4 * BLOCK) + uint(48)))
    # The last anchor advertises a CRC payload longer than the available image.
    volume.replace(599, 0xa, uint(BLOCK, 2), checksum=False)
    volume.put(256, bytes(BLOCK))
    with pytest.raises(ValueError):
        volume.open()


def test_continuation_points_to_wrong_descriptor_type() -> None:
    volume = Volume()
    volume.put(303, file_entry(3, short_ad(5, BLOCK, 3), 5))
    volume.put(305, file_entry(5, b'abc', 3, allocation=3))
    with pytest.raises(ValueError, match='allocation continuation'):
        volume.open().children['hello.txt']


def test_directory_cycle() -> None:
    '''Directories referring to themselves or an ancestor MUST be rejected only when reached.'''
    volume = Volume()
    root = fid('', 1, flags=8) + fid('hello.txt', 3) + fid('subdir', 5, flags=2) + fid('loop', 1, flags=2)
    volume.put(301, file_entry(1, root, len(root), file_type=4, allocation=3))
    nested = fid('', 1, flags=8) + fid('shared', 6, flags=2) + fid('up', 1, flags=2)
    volume.put(305, file_entry(5, nested, len(nested), file_type=4, allocation=3))
    shared = fid('', 5, flags=8)
    volume.put(306, file_entry(6, shared, len(shared), file_type=4, allocation=3))
    image = volume.open()
    assert isinstance(image.children['hello.txt'], UDFFile)
    sub = image.children['subdir']
    assert isinstance(sub, UDFDirectory)
    assert isinstance(sub.children['shared'], UDFDirectory)
    with pytest.raises(ValueError, match='refers to itself or an ancestor'):
        sub.children['up']
    with pytest.raises(ValueError, match='refers to itself or an ancestor'):
        image.children['loop']


@pytest.mark.parametrize('extended', (False, True))
def test_entry_timestamps(extended: bool) -> None:
    '''FE/EFE timestamps and ownership metadata MUST survive on files and directories, including the root.'''
    volume = Volume(extended=extended)
    timestamp = uint(0x1fc4, 2) + uint(2024, 2) + bytes((2, 29, 12, 34, 56, 12, 34, 56))
    offsets = (0x50, 0x5c, 0x68, 0x74) if extended else (0x48, 0x54, 0x60)
    for block in (volume.base + 1, volume.base + 3):
        for offset in offsets:
            volume.replace(block, offset, timestamp)
        volume.replace(block, 0x24, uint(123) + uint(456) + uint(0x1234))
    fs = volume.open()
    for child in (fs, *fs.children.values()):
        assert child.metadata['accessed'] == '2024-02-29T12:34:56.123456-01:00'
        assert child.metadata['modified'] == child.metadata['changed'] == child.metadata['accessed']
        assert ('created' in child.metadata) == extended
        assert (child.metadata['uid'], child.metadata['gid'], child.metadata['permissions']) == (123, 456, 0x1234)


def test_reads_hold_stream_lock() -> None:
    '''Descriptors, file entries, and file data MUST be read from the source only while holding its stream_lock().'''
    image = UDFImage(LockCheckedStream(bytes(Volume(0x250).data)))
    child = image.children['hello.txt']
    assert isinstance(child, UDFFile)
    assert child.read() == b'hello'


def _backward_reads(stream: ReadOnly) -> int:
    '''Count the reads that start before the end of the read made before them.'''
    count = 0
    end = 0
    for offset, size in stream.reads:
        if offset < end:
            count += 1
        end = offset + min(size, 97)
    return count


def test_anchor_search_reads_forward() -> None:
    '''Anchor candidates (ECMA-167 3/8.4.2.1) MUST be read in at most one pass back from the furthest read.'''
    stream = ReadOnly(bytes(600 * BLOCK))
    with pytest.raises(ValueError, match='No valid UDF anchor'):
        UDFImage(cast('ROBinary', stream))
    assert _backward_reads(stream) == 1


def test_anchor_search_primary_anchor_only() -> None:
    '''A valid anchor at block 256 MUST be found without reading any other candidate.'''
    volume = Volume()
    stream = ReadOnly(volume.data)
    assert UDFImage(cast('ROBinary', stream)).name == 'UDF_VOLUME'
    offsets = {offset for offset, _ in stream.reads}
    assert not offsets & {343 * BLOCK, 599 * BLOCK}


class _Truncated(ReadOnly):
    '''A stream that reports a larger size than the data it holds.'''
    __slots__ = ()

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        return 600 * BLOCK + offset if whence == 2 else super().seek(offset, whence)


@pytest.mark.parametrize('blocks', (300, 599))
def test_anchor_search_truncated(blocks: int) -> None:
    '''Anchor candidates past the end of the data MUST be skipped, both when read in order and when read ahead.'''
    with pytest.raises(ValueError, match='No valid UDF anchor'):
        UDFImage(cast('ROBinary', _Truncated(bytes(blocks * BLOCK))))
