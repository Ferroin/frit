# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ISO tests derived from ECMA-119 clauses 7, 9, 10, 11 and annex C (Joliet).

   https://ecma-international.org/wp-content/uploads/ECMA-119_6th_edition_december_2025.pdf
   ISO 13490 recognition: ECMA-168, part 3, clause 10:
   https://ecma-international.org/wp-content/uploads/ECMA-168_2nd_edition_december_1994.pdf
   Rock Ridge field signatures and extension reference: IEEE P1282, clauses 4.1 and 5:
   https://people.freebsd.org/~emaste/rrip112.pdf
   System Use Entries: IEEE P1281 (SUSP) draft 1.12, sections 4 to 6, distributed with RRIP 1.12 in:
   https://aminet.net/docs/misc/RRIP.lha

   Small constructed volumes isolate uncommon features and malformed metadata
   without requiring copyrighted disc images or external programs at test time.
'''

import logging

from contextlib import contextmanager
from typing import TYPE_CHECKING, Final
lazy import bz2
lazy import lzma
lazy import sys
lazy import zlib

lazy from compression import zstd
lazy from io import BytesIO

import pytest

lazy from frit.core.rom.base import ROMFSDir, ROMFSFile, ROMFSImage
lazy from frit.core.rom.fs.iso9660 import ISO9660Directory, ISO9660File, ISO9660Image, ISO13490Directory
lazy from tests.helpers import LockCheckedStream

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path
    from typing import Self

BLOCK: Final = 0x800


class _Messages(logging.Handler):
    '''Collect the messages of logged warnings.'''

    def __init__(self: Self) -> None:
        super().__init__(logging.WARNING)
        self.messages: list[str] = []

    def emit(self: Self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


@contextmanager
def logged_warnings() -> Iterator[list[str]]:
    '''Collect the messages of the warnings logged by the ISO 9660 reader.'''
    logger = logging.getLogger('frit.core.rom.fs.iso9660')
    handler = _Messages()
    logger.addHandler(handler)

    try:
        yield handler.messages
    finally:
        logger.removeHandler(handler)


def both(value: int, width: int = 4) -> bytes:
    return value.to_bytes(width, 'little') + value.to_bytes(width, 'big')


def record(name: bytes, sector: int, size: int, flags: int = 0, *, system: bytes = b'', unit: int = 0,
           gap: int = 0, attributes: int = 0) -> bytes:
    '''ECMA-119 table 8: fixed fields, identifier, even-byte padding, system use.'''
    data = bytearray(0x21)
    data[1] = attributes
    data[2:0xa] = both(sector)
    data[0xa:0x12] = both(size)
    data[0x19:0x1c] = bytes((flags, unit, gap))
    data[0x1c:0x20] = both(1, 2)
    data[0x20] = len(name)
    data += name
    if len(name) % 2 == 0:
        data += b'\x00'
    data += system
    if len(data) % 2:
        data += b'\x00'
    data[0] = len(data)
    return bytes(data)


def descriptor(kind: int = 1, *, joliet: bytes = b'', label: str = 'TEST_VOLUME', root: int = 20,
               root_size: int = BLOCK, block_size: int = BLOCK) -> bytes:
    '''ECMA-119 tables 3 and 4: primary/supplementary volume descriptor.'''
    data = bytearray(BLOCK)
    data[:7] = bytes((kind,)) + b'CD001\x01'
    encoding = 'utf-16-be' if joliet else 'ascii'
    data[0x28:0x48] = label.ljust(16 if joliet else 32).encode(encoding)
    data[0x50:0x58] = both(40 * BLOCK // block_size)
    data[0x78:0x7c] = both(1, 2)
    data[0x7c:0x80] = both(1, 2)
    data[0x80:0x84] = both(block_size, 2)
    data[0x58:0x58 + len(joliet)] = joliet
    data[0x9c:0xbe] = record(b'\x00', root * BLOCK // block_size, root_size, 2)
    return bytes(data)


def volume(entries: tuple[bytes, ...] = (), *, descriptors: tuple[bytes, ...] = (), root_size: int = BLOCK,
           system: bytes = b'') -> bytearray:
    data = bytearray(40 * BLOCK)
    headers = descriptors or (descriptor(root_size=root_size),)
    for index, header in enumerate((*headers, descriptor(255))):
        data[(16 + index) * BLOCK:(17 + index) * BLOCK] = header
    root = int.from_bytes(headers[0][0x9e:0xa2], 'little')
    block_size = int.from_bytes(headers[0][0x80:0x82], 'little')
    directory = record(b'\x00', root, root_size, 2, system=system) + record(b'\x01', root, root_size, 2)
    directory += b''.join(entries)
    data[root * block_size:root * block_size + len(directory)] = directory
    return data


class ReadOnly:
    '''Deliberately supplies only the three methods required by ROBinary.'''
    __slots__ = ('stream', 'reads', 'limit')

    def __init__(self: Self, data: bytes | bytearray, limit: int = 10_000_000) -> None:
        self.stream = BytesIO(data)
        self.reads: list[tuple[int, int]] = []
        self.limit = limit

    def read(self: Self, size: int = -1) -> bytes:
        self.reads.append((self.tell(), size))
        return self.stream.read(min(size, self.limit) if size >= 0 else self.limit)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        return self.stream.seek(offset, whence)

    def tell(self: Self) -> int:
        return self.stream.tell()


@pytest.mark.parametrize('name', (b'A.TXT;1', b'LONG_LEVEL_TWO_FILENAME.TXT;1', b'NOEXT.;1', b'VERSION;123'))
def test_levels_one_two_and_streams(name: bytes) -> None:
    data = volume((record(name, 23, 5), record(b'EMPTY.;1', 24, 0)))
    data[23 * BLOCK:23 * BLOCK + 5] = b'hello'
    source = ReadOnly(data, limit=97)
    image = ISO9660Image(source)
    assert isinstance(image, ROMFSImage)
    assert image.name == 'TEST_VOLUME'
    assert image.size == len(data)
    assert image.fs_image is image
    assert image.tell() == 0
    assert all(start < 20 * BLOCK for start, _ in source.reads)
    children = image.children
    assert image.children is children
    assert all(start < 20 * BLOCK for start, _ in source.reads)
    key = name.decode().split(';')[0].rstrip('.')
    child = children[key]
    assert isinstance(child, ISO9660File)
    assert isinstance(child, ROMFSFile)
    assert child.fs_image is image
    assert child.name == key
    assert child.size == 5
    count = len(source.reads)
    assert children[key] is child
    assert len(source.reads) == count
    assert child.read(0) == b''
    assert child.read(2) == b'he'
    assert image.read(7) == bytes(data[:7])
    assert child.read() == b'llo'
    assert child.read() == b''
    assert child.tell() == 5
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
    assert set(children) == {key, 'EMPTY'}
    assert len(children) == 2
    empty = children['EMPTY']
    assert isinstance(empty, ROMFSFile)
    assert empty.read() == b''
    with pytest.raises(KeyError):
        children['missing']
    count = len(source.reads)
    with pytest.raises(KeyError):
        children['missing']
    assert len(source.reads) == count
    assert image.seek(-3, 2) == len(data) - 3
    assert len(image.read(500)) == 3
    with image as same:
        assert same is image
    assert not source.stream.closed


def test_lazy_subdirectory_and_sector_padding() -> None:
    data = volume((record(b'SUB', 22, BLOCK, 2),), root_size=2 * BLOCK)
    entry = record(b'SECOND.;1', 24, 1)
    data[21 * BLOCK:21 * BLOCK + len(entry)] = entry
    nested = record(b'\x00', 22, BLOCK, 2) + record(b'\x01', 20, 2 * BLOCK, 2) + record(b'NESTED;1', 23, 1)
    data[22 * BLOCK:22 * BLOCK + len(nested)] = nested
    data[23 * BLOCK] = 42
    image = ISO9660Image(ReadOnly(data))
    sub = image.children['SUB']
    assert isinstance(sub, ISO9660Directory)
    assert isinstance(sub, ROMFSDir)
    assert sub.name == 'SUB'
    assert sub.fs_image is image
    assert len(image.children) == 2
    nested_file = sub.children['NESTED']
    assert isinstance(nested_file, ROMFSFile)
    assert nested_file.read() == b'*'
    assert sub.children is sub.children


def test_level_three_interleave_and_extended_attributes() -> None:
    data = volume((
        record(b'MULTI.BIN;1', 22, BLOCK, 0x80, attributes=1),
        record(b'MULTI.BIN;1', 24, 3),
        record(b'INTER.BIN;1', 25, BLOCK + 3, unit=1, gap=1, attributes=1),
    ))
    data[23 * BLOCK:24 * BLOCK] = b'A' * BLOCK
    data[24 * BLOCK:24 * BLOCK + 3] = b'end'
    data[27 * BLOCK:28 * BLOCK] = b'B' * BLOCK
    data[29 * BLOCK:29 * BLOCK + 3] = b'fin'
    image = ISO9660Image(BytesIO(data))
    multi = image.children['MULTI.BIN']
    inter = image.children['INTER.BIN']
    assert isinstance(multi, ROMFSFile) and isinstance(inter, ROMFSFile)
    assert multi.size == BLOCK + 3
    assert multi.seek(BLOCK - 2) == BLOCK - 2
    assert multi.read() == b'AAend'
    assert inter.read() == b'B' * BLOCK + b'fin'
    inter.seek(BLOCK - 1)
    assert inter.read(3) == b'Bfi'


@pytest.mark.parametrize('escape', (b'%/@', b'%/C', b'%/E'))
def test_joliet(escape: bytes) -> None:
    data = volume((record(b'ASCII.TXT;1', 23, 5),), descriptors=(
        descriptor(), descriptor(2, joliet=escape, label='光ディスク', root=21),
    ))
    root = record(b'\x00', 21, BLOCK, 2) + record(b'\x01', 21, BLOCK, 2)
    root += record('日本語.txt;1'.encode('utf-16-be'), 23, 5)
    data[21 * BLOCK:21 * BLOCK + len(root)] = root
    data[23 * BLOCK:23 * BLOCK + 5] = b'hello'
    with logged_warnings() as caught:
        image = ISO9660Image(BytesIO(data))
        assert image.name == '光ディスク'
        child = image.children['日本語.txt']
        assert isinstance(child, ROMFSFile)
        assert child.read() == b'hello'
    assert not caught


def test_best_joliet_and_ignored_descriptors() -> None:
    data = volume(descriptors=(descriptor(0, root=28), descriptor(root=28), descriptor(root=28),
                               descriptor(2, joliet=b'%/E', label='BEST', root=28),
                               descriptor(2, joliet=b'%/@', label='OTHER', root=28), descriptor(3, root=28)))
    # This test uses the shared empty root (its special identifiers are single bytes).
    assert ISO9660Image(BytesIO(data)).name == 'BEST'


def field(signature: bytes, payload: bytes = b'') -> bytes:
    return signature + bytes((len(payload) + 4, 1)) + payload


def apple(signature: bytes = b'AA', kind: bytes = b'TEXT', creator: bytes = b'ttxt', flags: int = 0x2120) -> bytes:
    '''Apple Technical Note FL36: an HFS (SystemUseID 2) AA extension, whose length byte includes the signature.'''
    return signature + b'\x0e\x02' + kind + creator + flags.to_bytes(2, 'big')


HFS: Final = apple()


@pytest.mark.parametrize('xa', (False, True))
def test_extension_warnings_and_continuations(xa: bool) -> None:
    continuation = field(b'ER', bytes((10, 0, 0, 1)) + b'RRIP_1991A') + field(b'CE', both(30) + both(0) + both(0x40))
    continuation = continuation.ljust(0x40, b'\x00')
    system = (b'\x00' * 14 if xa else b'') + field(b'SP', b'\xbe\xef\x00') + er(b'EXAMPLE_EXT')
    system += field(b'CE', both(30) + both(0) + both(len(continuation)))
    system += HFS + field(b'ST') + apple(b'AB')
    data = volume((record(b'lowercase;1', 23, 1, system=field(b'NM', b'\x00ignored')),
                   record(b'lowercase2;1', 23, 1, system=apple(b'AB'))), system=system)
    data[30 * BLOCK:30 * BLOCK + len(continuation)] = continuation
    with logged_warnings() as caught:
        image = ISO9660Image(BytesIO(data))
        assert set(image.children) == {'ignored', 'lowercase2'}
        assert len(image.children) == 2
    messages = tuple(message.split(' extensions')[0] for message in caught)
    assert sorted(messages) == ['EXAMPLE_EXT']
    assert image.metadata['hfs_type'] == 'TEXT'
    assert image.children['lowercase2'].metadata['hfs_type'] == 'TEXT'
    # Each image logs its own warnings.
    with logged_warnings() as repeated:
        assert len(ISO9660Image(BytesIO(data)).children) == 2
    assert len(repeated) == 1


def test_susp_skip_and_associated_files() -> None:
    data = volume((record(b'DATA;1', 23, 3, 4, system=b'xx' + HFS),
                   record(b'DATA;1', 24, 4, system=b'xx' + field(b'NM', b'\x00alternate') + HFS)),
                  system=field(b'SP', b'\xbe\xef\x02'))
    data[23 * BLOCK:23 * BLOCK + 3] = b'rsc'
    data[24 * BLOCK:24 * BLOCK + 4] = b'data'
    image, messages = extension_messages(data)
    assert messages == []
    child = image.children['alternate']
    assert isinstance(child, ROMFSFile)
    assert child.read() == b'data'
    assert child.metadata['hfs_type'] == 'TEXT'
    fork = child.metadata['resource_fork']
    assert isinstance(fork, ROMFSFile)
    assert fork.read() == b'rsc'


def test_iso13490_hybrid() -> None:
    '''ECMA-168 descriptors accompanying ECMA-119 ones are accepted without warnings; the ECMA-119 hierarchy is used.'''
    primary = bytearray(descriptor())
    primary[8:0x28] = b'APPLE COMPUTER, INC.'.ljust(32)
    extension = bytearray(descriptor())
    extension[1:6] = b'CDW02'
    data = volume(descriptors=(bytes(extension), bytes(primary), bytes(extension)))
    data[20 * BLOCK:21 * BLOCK] = extension
    with logged_warnings() as caught:
        image = ISO9660Image(BytesIO(data))
    assert not caught
    assert image.name == 'TEST_VOLUME'


def test_el_torito_ignored() -> None:
    boot = bytearray(descriptor(0))
    boot[7:0x27] = b'EL TORITO SPECIFICATION'.ljust(32, b'\x00')
    boot[0x47:0x4b] = (0xffffffff).to_bytes(4, 'little')
    data = volume(descriptors=(bytes(boot), descriptor()))
    with logged_warnings() as caught:
        assert len(ISO9660Image(BytesIO(data)).children) == 0
    assert not caught


@pytest.mark.parametrize('mode', ('signature', 'terminator', 'primary', 'version', 'endian', 'block', 'volume_endian'))
def test_invalid_volume(mode: str) -> None:
    data = volume()
    if mode == 'signature':
        data[16 * BLOCK + 1] = 0
    elif mode == 'terminator':
        data = data[:17 * BLOCK]
    elif mode == 'primary':
        data[16 * BLOCK] = 3
    elif mode == 'version':
        data[16 * BLOCK + 6] = 2
    elif mode == 'endian':
        data[16 * BLOCK + 0x82] = 1
    elif mode == 'block':
        data[16 * BLOCK + 0x80:16 * BLOCK + 0x84] = both(3, 2)
    else:
        data[16 * BLOCK + 0x50] ^= 1
    with pytest.raises(ValueError):
        ISO9660Image(BytesIO(data))


@pytest.mark.parametrize('entry', (
    b'\x03ab', record(b'BAD', 50, 1, 2), record(b'BAD', 23, 1, gap=1),
    record(b'MULTI;1', 23, 1, 0x80),
    record(b'MULTI;1', 23, 1, 0x80) + record(b'OTHER;1', 24, 1),
    record(b'SUB', 23, 1, 0x82) + record(b'SUB', 24, 1, 2),
))
def test_invalid_directory(entry: bytes) -> None:
    image = ISO9660Image(BytesIO(volume((entry,))))
    with pytest.raises(ValueError):
        len(image.children)


def test_truncation_after_open() -> None:
    source = BytesIO(volume((record(b'FILE;1', 23, 5),)))
    image = ISO9660Image(source)
    child = image.children['FILE']
    assert isinstance(child, ROMFSFile)
    source.truncate(23 * BLOCK)
    with pytest.raises(ValueError, match='Truncated'):
        child.read()
    source.truncate(0)
    with pytest.raises(ValueError, match='Truncated'):
        image._at(0, 1)
    with pytest.raises(ValueError, match='outside'):
        image._at(-1, 1)


@pytest.mark.parametrize('joliet', (False, True))
def test_independent_writer(get_test_data: Callable[[str], Path], joliet: bool) -> None:
    '''Read independently generated libarchive images, including primary-only RRIP.'''
    filename = 'iso9660-joliet.iso' if joliet else 'iso9660-plain.iso'
    with get_test_data(filename).open('rb') as source, logged_warnings() as caught:
        image = ISO9660Image(source)
        assert image.name == ('FRIT_JOLIET_TEST' if joliet else 'FRIT_ISO_TEST')
        sub = image.children['subdir' if joliet else 'SUBDIR']
        assert isinstance(sub, ROMFSDir)
        child = sub.children['hello.txt' if joliet else 'HELLO.TXT']
        assert isinstance(child, ROMFSFile)
        assert child.read() == b'ISO filesystem test payload\n'
    assert sorted(message.split(' extensions')[0] for message in caught) == []


def test_multi_extent_seek_past_first_extent() -> None:
    data = volume((record(b'FILE;1', 23, BLOCK, 0x80), record(b'FILE;1', 25, 2)))
    data[25 * BLOCK:25 * BLOCK + 2] = b'AB'
    image = ISO9660Image(BytesIO(data))
    child = image.children['FILE']
    assert isinstance(child, ROMFSFile)
    child.seek(BLOCK + 1)
    assert child.read() == b'B'


def test_complete_sector_and_crossing_record() -> None:
    entries = tuple(record(f'{index:02}'.encode(), 22, BLOCK, 2) for index in range(55))
    data = volume(entries)
    assert len(ISO9660Image(BytesIO(data)).children) == 55
    data[21 * BLOCK - 36] = 0xff
    with pytest.raises(ValueError, match='crosses'):
        len(ISO9660Image(BytesIO(data)).children)


def test_recognition_area_to_eof() -> None:
    data = volume()
    recognition = bytearray(BLOCK)
    recognition[1:6] = b'BEA01'
    for index in range(18, 40):
        data[index * BLOCK:(index + 1) * BLOCK] = recognition
    assert ISO9660Image(BytesIO(data)).name == 'TEST_VOLUME'


def test_unrecognized_system_use_is_ignored() -> None:
    data = volume((record(b'FILE;1', 23, 0, system=field(b'ZZ') + b'bad'),))
    with logged_warnings() as caught:
        assert len(ISO9660Image(BytesIO(data)).children) == 1
    assert not caught


def er(identifier: bytes, description: bytes = b'', source: bytes = b'SOURCE') -> bytes:
    '''SUSP 1.12 section 5.5, figure 6.'''
    return field(b'ER', bytes((len(identifier), len(description), len(source), 1)) + identifier + description + source)


def extension_messages(data: bytes | bytearray) -> tuple[ISO9660Image, list[str]]:
    with logged_warnings() as caught:
        image = ISO9660Image(BytesIO(data))
        assert len(image.children) == 1
    return image, sorted(message.split(' extensions')[0] for message in caught)


def test_extension_references() -> None:
    '''ER entries of the root "." record identify extensions in order; unrecognized ones warn once each.'''
    system = field(b'SP', b'\xbe\xef\x00') + er(b'EXAMPLE_EXT', b'An example') + er(b'RRIP_1991A')
    system += field(b'ER', bytes((9, 0, 0, 1)) + b'SHORT') + er(b'EXAMPLE_EXT')
    data = volume((record(b'FILE;1', 23, 0, system=er(b'IGNORED_EXT')),), system=system)
    image, messages = extension_messages(data)
    assert messages == ['EXAMPLE_EXT']
    assert image.metadata['susp_extensions'] == ('EXAMPLE_EXT', 'RRIP_1991A', 'EXAMPLE_EXT')


def test_extension_references_absent() -> None:
    image = ISO9660Image(BytesIO(volume()))
    assert image.metadata['susp_extensions'] == ()


@pytest.mark.parametrize(('selector', 'hfs'), (
    (field(b'ES', b'\x00'), False),
    (field(b'ES', b'\x01'), True),
    (field(b'ES', b'\x05'), False),
    (field(b'ES', b'\x00') + field(b'ES', b'\x01'), True),
    (field(b'ES'), True),
))
def test_extension_selector(selector: bytes, hfs: bool) -> None:
    '''SUSP 1.12 sections 5.6 and 6.2: entries following an ES entry for an unrecognized extension are skipped.'''
    system = field(b'SP', b'\xbe\xef\x00') + er(b'EXAMPLE_EXT') + er(b'RRIP_1991A')
    image, messages = extension_messages(volume((record(b'FILE;1', 23, 0, system=selector + HFS),), system=system))
    assert messages == ['EXAMPLE_EXT']
    assert ('hfs_type' in image.children['FILE'].metadata) is hfs


@pytest.mark.parametrize(('indicator', 'hfs'), (
    (field(b'SP', b'\xbe\xef\x02'), True),
    (field(b'SP', b'\xbe\xee\x02'), False),
    (field(b'SP', b'\xbe\xef\x02\x00'), False),
))
def test_susp_indicator(indicator: bytes, hfs: bool) -> None:
    '''SUSP 1.12 section 5.3: only a valid SP entry sets the bytes skipped in other System Use fields.'''
    image, _ = extension_messages(volume((record(b'FILE;1', 23, 0, system=b'xx' + HFS),), system=indicator))
    assert ('hfs_type' in image.children['FILE'].metadata) is hfs


@pytest.mark.parametrize('empty', (False, True))
def test_root_without_records(empty: bool) -> None:
    data = volume(root_size=0 if empty else BLOCK)
    data[20 * BLOCK:21 * BLOCK] = bytes(BLOCK)
    image = ISO9660Image(BytesIO(data))
    assert image.metadata['susp_extensions'] == ()
    assert len(image.children) == 0


def test_padding_and_terminator() -> None:
    '''SUSP 1.12 sections 5.2 and 5.4: padding content is ignored, and no entries follow ST.'''
    system = field(b'PD', HFS) + field(b'ST') + HFS
    image, messages = extension_messages(volume((record(b'FILE;1', 23, 0, system=system),)))
    assert messages == []
    assert 'hfs_type' not in image.children['FILE'].metadata


def test_foreign_volume() -> None:
    entry = bytearray(record(b'FILE;1', 23, 0))
    entry[0x1c:0x20] = both(2, 2)
    image = ISO9660Image(BytesIO(volume((bytes(entry),))))
    with pytest.raises(ValueError, match='another volume'):
        len(image.children)


@pytest.mark.parametrize('block_size', (0x200, 0x400))
def test_small_logical_blocks(block_size: int) -> None:
    '''Directory padding is per logical sector, even when blocks are smaller.'''
    ratio = BLOCK // block_size
    entries = tuple(record(f'D{index:02}'.encode(), 22 * ratio, BLOCK, 2) for index in range(20))
    data = volume(entries, descriptors=(descriptor(block_size=block_size),))
    image = ISO9660Image(BytesIO(data))
    assert len(image.children) == 20


def test_nonzero_susp_skip_does_not_apply_to_continuation() -> None:
    data = volume(system=field(b'SP', b'\xbe\xef\x02') + field(b'CE', both(30) + both(0) + both(len(HFS))))
    data[30 * BLOCK:30 * BLOCK + len(HFS)] = HFS
    assert ISO9660Image(BytesIO(data)).metadata['hfs_type'] == 'TEXT'


def ce(block: int, offset: int, size: int) -> bytes:
    return field(b'CE', both(block) + both(offset) + both(size))


def susp_warnings(data: bytes | bytearray) -> tuple[ReadOnly, list[str], list[str]]:
    '''Open an image, returning the source with the reads it saw, and the messages about extensions and about limits.'''
    source = ReadOnly(data)
    with logged_warnings() as caught:
        assert len(ISO9660Image(source).children) == 0
    limits = [message for message in caught if message.startswith('Ignoring SUSP')]
    extensions = sorted(message.split(' extensions')[0] for message in caught if message not in limits)
    return source, extensions, limits


def test_continuation_spans_blocks() -> None:
    '''SUSP 1.12 measures a Continuation Area from a block without confining it to that block.'''
    data = volume(system=ce(30, 0x7f0, 0x10 + len(HFS)))
    data[30 * BLOCK + 0x7f0:31 * BLOCK + len(HFS)] = field(b'PD', bytes(12)) + HFS
    _, extensions, limits = susp_warnings(data)
    assert extensions == []
    assert limits == []
    assert ISO9660Image(BytesIO(data)).metadata['hfs_type'] == 'TEXT'


def test_continuation_chain_limit() -> None:
    '''Continuation chains stop after the maximum number of areas with a logged warning.'''
    data = volume(system=ce(30, 0, 0x1c))
    for index in range(70):
        start = 30 * BLOCK + index * 0x1c
        data[start:start + 0x1c] = ce(30, (index + 1) * 0x1c, 0x1c)
    source, _, limits = susp_warnings(data)
    assert limits == ['Ignoring SUSP continuation areas beyond the first 64']
    assert len([read for read in source.reads if read[0] // BLOCK == 30]) == 64


def test_continuation_byte_limit() -> None:
    '''Continuation areas beyond the total byte budget are not read, and a warning is logged.'''
    data = volume(system=ce(1, 0, 0x9000))
    data[BLOCK:BLOCK + 0x1c] = ce(30, 0, 0x8000)
    source, _, limits = susp_warnings(data)
    assert limits == ['Ignoring SUSP continuation areas beyond 65536 bytes in total']
    assert (BLOCK, 0x9000) in source.reads
    assert not any(read[0] == 30 * BLOCK for read in source.reads)


def test_continuation_single_ce_per_area() -> None:
    '''Only the first CE entry in a System Use field is followed, as SUSP 1.12 allows only one.'''
    data = volume(system=ce(35, 0, 4) + ce(30, 0, 4))
    data[30 * BLOCK:30 * BLOCK + len(HFS)] = HFS
    source, extensions, limits = susp_warnings(data)
    assert extensions == []
    assert limits == []
    assert not any(read[0] == 30 * BLOCK for read in source.reads)


def test_continuation_cycle_read_once() -> None:
    '''A continuation area that designates itself, with any length, is read once.'''
    data = volume(system=ce(30, 0, 0x1c))
    data[30 * BLOCK:30 * BLOCK + 0x1c] = ce(30, 0, 0x30)
    source, _, limits = susp_warnings(data)
    assert limits == []
    assert len([read for read in source.reads if read[0] == 30 * BLOCK]) == 1


def test_directory_cycle() -> None:
    '''Directories referring to themselves or an ancestor MUST be rejected only when reached.'''
    loop = record(b'LOOP', 20, BLOCK, 2)
    child = record(b'CHILD', 25, BLOCK, 2)
    shared = record(b'SHARED', 26, BLOCK, 2)
    data = volume((record(b'A;1', 30, 1), child, loop, shared))
    data[25 * BLOCK:26 * BLOCK] = (record(b'\x00', 25, BLOCK, 2) + record(b'\x01', 20, BLOCK, 2)
                                   + record(b'SHARED', 26, BLOCK, 2) + record(b'UP', 20, BLOCK, 2)).ljust(BLOCK, b'\x00')
    data[26 * BLOCK:27 * BLOCK] = (record(b'\x00', 26, BLOCK, 2) + record(b'\x01', 20, BLOCK, 2)).ljust(BLOCK, b'\x00')
    image = ISO9660Image(BytesIO(data))
    assert isinstance(image.children['A'], ROMFSFile)
    directory = image.children['CHILD']
    assert isinstance(directory, ROMFSDir)
    assert isinstance(directory.children['SHARED'], ROMFSDir)
    with pytest.raises(ValueError, match='refers to itself or an ancestor'):
        directory.children['UP']
    with pytest.raises(ValueError, match='refers to itself or an ancestor'):
        image.children['LOOP']


def test_extent_offset() -> None:
    '''ECMA-119 9.1.3 and 9.1.2: the extent starts after any extended attribute record blocks.'''
    data = volume((record(b'PLAIN.;1', 23, 5), record(b'ATTRS.;1', 24, 5, attributes=2)))
    image = ISO9660Image(ReadOnly(data))
    plain = image.children['PLAIN']
    attrs = image.children['ATTRS']
    assert isinstance(plain, ISO9660File)
    assert isinstance(attrs, ISO9660File)
    assert plain.extent_offset == 23 * BLOCK
    assert attrs.extent_offset == 26 * BLOCK
    assert ISO9660File(image, (), 'NONE').extent_offset is None


def test_volume_larger_than_stream() -> None:
    '''A Volume Space Size and file extents beyond the stream are accepted, but directories beyond it are rejected.

       This is a documented deviation from ECMA-119 8.4.8, for mixed-mode CDs whose recorded volume space size
       covers tracks after the data track. Data of files beyond the stream cannot be read.'''
    data = volume((record(b'INSIDE.;1', 23, 5), record(b'OUTSIDE.;1', 30, 5)))[:30 * BLOCK]
    data[23 * BLOCK:23 * BLOCK + 5] = b'hello'
    image = ISO9660Image(BytesIO(data))
    outside = image.children['OUTSIDE']
    assert isinstance(outside, ISO9660File)
    assert outside.size == 5
    assert outside.extent_offset == 30 * BLOCK

    with pytest.raises(ValueError, match='Truncated'):
        outside.read()

    with pytest.raises(ValueError, match='outside image'):
        len(ISO9660Image(BytesIO(volume((record(b'SUB', 30, BLOCK, 2),))[:30 * BLOCK])).children)

    data = volume((record(b'INSIDE.;1', 23, 5),))[:24 * BLOCK]
    data[23 * BLOCK:23 * BLOCK + 5] = b'hello'
    image = ISO9660Image(BytesIO(data))
    inside = image.children['INSIDE']
    assert isinstance(inside, ISO9660File)
    assert inside.read() == b'hello'


def test_session_start() -> None:
    '''ECMA-119 6.1.2 and 6.2.1: descriptors follow the system area of the session, and extents are located from the start of the volume.'''
    session = 100 * BLOCK
    data = bytearray(140 * BLOCK)
    data[session + 16 * BLOCK:session + 18 * BLOCK] = descriptor(root=120) + descriptor(255)
    directory = record(b'\x00', 120, BLOCK, 2) + record(b'\x01', 120, BLOCK, 2) + record(b'A.TXT;1', 123, 5)
    data[120 * BLOCK:120 * BLOCK + len(directory)] = directory
    data[123 * BLOCK:123 * BLOCK + 5] = b'hello'
    image = ISO9660Image(BytesIO(data), session_start=session)
    file = image.children['A.TXT']
    assert isinstance(file, ISO9660File)
    assert file.extent_offset == 123 * BLOCK
    assert file.read() == b'hello'

    with pytest.raises(ValueError, match='volume descriptor'):
        ISO9660Image(BytesIO(data))

    for start in (-BLOCK, 1):
        with pytest.raises(ValueError, match='session start'):
            ISO9660Image(BytesIO(data), session_start=start)


def test_recording_timestamps() -> None:
    '''Files, subdirectories, and the root MUST retain recording time and directory size from their records.'''
    entries = []
    for name, flags in ((b'FILE;1', 0), (b'SUB', 2)):
        entry = bytearray(record(name, 22, BLOCK, flags))
        entry[0x12:0x19] = bytes((124, 2, 29, 12, 34, 56, 4))
        entries.append(bytes(entry))
    header = bytearray(descriptor())
    header[0xae:0xb5] = bytes((124, 2, 29, 12, 34, 56, 4))
    fs = ISO9660Image(BytesIO(volume(tuple(entries), descriptors=(bytes(header),))))
    for child in (fs, *fs.children.values()):
        assert child.metadata['recorded'] == '2024-02-29T12:34:56+01:00'
        if isinstance(child, ROMFSDir):
            assert child.metadata['size'] == BLOCK


def px(mode: int, links: int = 1, uid: int = 0, gid: int = 0, serial: int | None = None) -> bytes:
    '''RRIP 1.12 section 4.1.1, figure 1; RRIP 1.10 entries omit the File Serial Number.'''
    payload = both(mode) + both(links) + both(uid) + both(gid)
    return field(b'PX', payload + (b'' if serial is None else both(serial)))


def sl(flags: int, *components: tuple[int, bytes]) -> bytes:
    '''RRIP 1.12 sections 4.1.3 and 4.1.3.1, figures 3 and 4.'''
    return field(b'SL', bytes((flags,)) + b''.join(bytes((component_flags, len(content))) + content for component_flags, content in components))


def nm(flags: int, content: bytes = b'') -> bytes:
    '''RRIP 1.12 section 4.1.4, figure 5.'''
    return field(b'NM', bytes((flags,)) + content)


RRIP_ER: Final = er(b'IEEE_P1282', b'THE IEEE P1282 PROTOCOL PROVIDES SUPPORT FOR POSIX FILE SYSTEM SEMANTICS.')
RRIP_ROOT: Final = field(b'SP', b'\xbe\xef\x00') + RRIP_ER + px(0o40755, 3)


def directory_at(data: bytearray, sector: int, parent: int, entries: tuple[bytes, ...], *, system: bytes = b'',
                 parent_system: bytes = b'') -> None:
    content = record(b'\x00', sector, BLOCK, 2, system=system) + record(b'\x01', parent, BLOCK, 2, system=parent_system)
    content += b''.join(entries)
    data[sector * BLOCK:sector * BLOCK + len(content)] = content


def test_rock_ridge_attributes_and_names() -> None:
    '''RRIP 1.12 sections 4.1.1, 4.1.4, 4.1.6 and 4.3: attributes, continued Alternate Names, and both TF forms.'''
    stamps = field(b'TF', bytes((0x83,)) + b'2024022912345600\x04' + b'2025010203040500\x00')
    short = field(b'TF', bytes((0x0c,)) + bytes((124, 2, 29, 1, 2, 3, 0)) + bytes((124, 3, 1, 4, 5, 6, 0xfc)))
    system = px(0o100644, 2, 1000, 100, 77) + nm(1, b'Mixed ') + nm(0, 'Café.txt'.encode()) + nm(0, b'ignored') + stamps + short
    data = volume((record(b'MIXED.TXT;1', 23, 5, system=system), record(b'OLD.;1', 23, 5, system=px(0o100600))),
                  system=RRIP_ROOT)
    data[23 * BLOCK:23 * BLOCK + 5] = b'hello'
    image = ISO9660Image(BytesIO(data))
    with logged_warnings() as caught:
        assert set(image.children) == {'Mixed Café.txt', 'OLD'}
    assert not caught
    assert image.metadata['susp_extensions'] == ('IEEE_P1282',)
    assert image.metadata['mode'] == 0o40755
    child = image.children['Mixed Café.txt']
    assert isinstance(child, ROMFSFile)
    assert child.read() == b'hello'
    metadata = child.metadata
    assert (metadata['mode'], metadata['nlink'], metadata['uid'], metadata['gid'], metadata['ino']) == (0o100644, 2, 1000, 100, 77)
    assert metadata['created'] == '2024-02-29T12:34:56+01:00'
    assert metadata['modified'] == '2025-01-02T03:04:05+00:00'
    assert metadata['accessed'] == '2024-02-29T01:02:03+00:00'
    assert metadata['changed'] == '2024-03-01T04:05:06-01:00'
    assert 'ino' not in image.children['OLD'].metadata


@pytest.mark.parametrize(('flags', 'name'), ((2, 'FILE'), (4, 'FILE'), (0x20, 'FILE'), (0, 'other')))
def test_rock_ridge_name_flags(flags: int, name: str) -> None:
    '''RRIP 1.12 section 4.1.4: CURRENT, PARENT and host name Alternate Names carry no name content.'''
    data = volume((record(b'FILE.;1', 23, 0, system=nm(flags, b'other' if not flags else b'')),), system=RRIP_ROOT)
    assert set(ISO9660Image(BytesIO(data)).children) == {name}


def test_rock_ridge_timestamp_flags() -> None:
    '''RRIP 1.12 section 4.1.6: every flagged time stamp occupies a slot, and unspecified or truncated ones are omitted.'''
    system = field(b'TF', bytes((0xf1,)) + bytes(17) + b'2024022912345600\x00' + b'2024022912345600\x00' + b'2024')
    data = volume((record(b'FILE.;1', 23, 0, system=system),), system=RRIP_ROOT)
    metadata = ISO9660Image(BytesIO(data)).children['FILE'].metadata
    assert metadata['backed_up'] == metadata['expires'] == '2024-02-29T12:34:56+00:00'
    assert not {'created', 'effective', 'modified'} & set(metadata)


@pytest.mark.parametrize(('mode', 'device'), ((0o020600, 0x1_0000_0005), (0o060600, 0x1_0000_0005), (0o100600, None)))
def test_rock_ridge_device_numbers(mode: int, device: int | None) -> None:
    '''RRIP 1.12 section 4.1.2: PN applies only to character and block devices.'''
    system = px(mode) + field(b'PN', both(1) + both(5))
    data = volume((record(b'DEV.;1', 23, 0, system=system),), system=RRIP_ROOT)
    assert ISO9660Image(BytesIO(data)).children['DEV'].metadata.get('rdev') == device


@pytest.mark.parametrize(('entries', 'target'), (
    ((sl(1, (8, b''), (0, b'usr'), (1, b'li')), sl(0, (0, b'b'), (0, b'x')), sl(0, (0, b'ignored'))), '/usr/lib/x'),
    ((sl(0, (0, b'usr'), (1, b'li')), sl(0, (0, b'b'))), 'usr/li'),
    ((sl(0, (4, b''), (2, b''), (0x20, b'host'), (0, b'a')),), '.././a'),
    ((sl(0, (8, b'')),), '/'),
    ((sl(0, (0, b'a'), (0x10, b''), (0, b'b')),), '/b'),
    ((sl(0, (1, b'tail')),), 'tail'),
))
def test_rock_ridge_symlinks(entries: tuple[bytes, ...], target: str) -> None:
    '''RRIP 1.12 sections 4.1.3 and 4.1.3.1: SL entries and Component Records are concatenated until CONTINUE is clear.'''
    data = volume((record(b'LINK.;1', 23, 5, system=px(0o120777) + b''.join(entries)),
                   record(b'NOMODE.;1', 23, 5, system=b''.join(entries)),
                   record(b'REGULAR.;1', 23, 5, system=px(0o100644) + b''.join(entries))), system=RRIP_ROOT)
    image = ISO9660Image(BytesIO(data))
    for name in ('LINK', 'NOMODE'):
        link = image.children[name]
        assert isinstance(link, ISO9660File)
        assert link.metadata['symlink_target'] == target
        assert (link.size, link.read(), link.extent_offset) == (0, b'', None)
    regular = image.children['REGULAR']
    assert isinstance(regular, ROMFSFile)
    assert 'symlink_target' not in regular.metadata
    assert regular.size == 5


def test_rock_ridge_relocated_directories() -> None:
    '''RRIP 1.12 section 4.1.5, figure 9: CL records stand in for relocated directories, which RE hides at their new location.'''
    data = volume((record(b'DEEP', 22, BLOCK, 2, system=nm(0, b'deep')),
                   record(b'RR_MOVED', 24, BLOCK, 2, system=nm(0, b'rr_moved'))), system=RRIP_ROOT)
    directory_at(data, 22, 20, (record(b'MOVED', 23, 0, system=nm(0, b'moved') + px(0o100644) + field(b'CL', both(25))),))
    directory_at(data, 24, 20, (record(b'MOVED', 25, BLOCK, 2, system=field(b'RE') + nm(0, b'moved')),))
    directory_at(data, 25, 24, (record(b'FILE.;1', 26, 0, system=nm(0, b'file')),),
                 system=px(0o40700, 2, 5), parent_system=field(b'PL', both(22)))
    image = ISO9660Image(BytesIO(data))
    deep = image.children['deep']
    assert isinstance(deep, ROMFSDir)
    moved = deep.children['moved']
    assert isinstance(moved, ROMFSDir)
    assert set(moved.children) == {'file'}
    assert moved.metadata['mode'] == 0o40700
    assert moved.metadata['uid'] == 5
    rr_moved = image.children['rr_moved']
    assert isinstance(rr_moved, ROMFSDir)
    assert len(rr_moved.children) == 0


@pytest.mark.parametrize('target', (20, 30))
def test_rock_ridge_invalid_relocation(target: int) -> None:
    data = volume((record(b'LOOP', 23, 0, system=field(b'CL', both(target))),), system=RRIP_ROOT)
    image = ISO9660Image(BytesIO(data))
    with pytest.raises(ValueError, match='ancestor' if target == 20 else 'relocated'):
        len(image.children)


def sf(size: int, depth: int) -> bytes:
    '''RRIP 1.12 section 4.1.7, figure 11.'''
    return field(b'SF', both(size >> 32) + both(size & 0xffff_ffff) + bytes((depth,)))


def index(*entries: int) -> bytes:
    '''RRIP 1.12 section 4.1.7.1, table 7: an Index Block of 256 eight-byte Table Entries.'''
    return b''.join(both(entry) for entry in entries).ljust(BLOCK, b'\x00')


EMPTY: Final = 0x8000_0000
TABLE: Final = 0x4000_0000


def sparse_image(entry: bytes, *blocks: bytes, section: int | None = None) -> ISO9660Image:
    size = len(blocks) * BLOCK if section is None else section
    data = volume((record(b'SPARSE.;1', 23, size, system=entry),), system=RRIP_ROOT)
    for number, block in enumerate(blocks):
        data[(23 + number) * BLOCK:(24 + number) * BLOCK] = block
    return ISO9660Image(BytesIO(data))


def test_rock_ridge_sparse_file() -> None:
    '''RRIP 1.12 section 4.1.7.1: data and empty regions of 256 bytes at depth 1, with the tail truncated to the virtual size.'''
    payload = bytes(range(256)) * 2
    image = sparse_image(sf(0x250, 1), sf(0x250, 1).ljust(BLOCK, b'\x00'), index(16, EMPTY, 17), payload.ljust(BLOCK, b'\x00'))
    child = image.children['SPARSE']
    assert isinstance(child, ROMFSFile)
    assert child.size == 0x250
    assert child.read() == payload[:0x100] + bytes(0x100) + payload[0x100:0x150]


def test_rock_ridge_sparse_file_two_levels() -> None:
    '''RRIP 1.12 section 4.1.7.1, table 8: depth 2 regions of 64 KiB refer to depth 1 Index Blocks; unindexed space reads as zeros.'''
    size = 0x1_0000 + 0x200 + 0x100
    image = sparse_image(sf(size, 2), bytes(BLOCK), index(EMPTY, TABLE | 2), index(24, 25), b'A' * 0x100 + b'B' * 0x100 + bytes(0x600))
    child = image.children['SPARSE']
    assert isinstance(child, ROMFSFile)
    assert child.read() == bytes(0x1_0000) + b'A' * 0x100 + b'B' * 0x100 + bytes(0x100)


def test_rock_ridge_sparse_file_beyond_table() -> None:
    '''A virtual size beyond the space described by the First Index Block reads as zeros.'''
    image = sparse_image(sf(0x1_0100, 1), bytes(BLOCK), index(*(EMPTY,) * 0xff, 16), b'C' * 0x100)
    child = image.children['SPARSE']
    assert isinstance(child, ROMFSFile)
    assert child.read() == bytes(0xff00) + b'C' * 0x100 + bytes(0x100)


@pytest.mark.parametrize(('entry', 'table', 'message'), (
    (sf(0x100, 0), index(16), 'depth'),
    (sf(0x100, 8), index(16), 'depth'),
    (sf(0x100, 1), index(TABLE | 1), 'index entry'),
    (sf(0x10000, 2), index(TABLE | EMPTY), 'index entry'),
    (sf(0x10000, 2), index(TABLE | 1), 'index block'),
    (sf(0x10000, 2), index(TABLE | 9), 'index block'),
    (sf(0x100, 1), index(24), 'outside'),
))
def test_rock_ridge_invalid_sparse_file(entry: bytes, table: bytes, message: str) -> None:
    image = sparse_image(entry, bytes(BLOCK), table, bytes(BLOCK))
    with pytest.raises(ValueError, match=message):
        len(image.children)


def test_rock_ridge_sparse_interleaved() -> None:
    data = volume((record(b'SPARSE.;1', 23, BLOCK * 2, system=sf(0x100, 1), unit=1, gap=1),), system=RRIP_ROOT)
    with pytest.raises(ValueError, match='sparse file layout'):
        len(ISO9660Image(BytesIO(data)).children)


@pytest.mark.parametrize('rock_ridge', (False, True))
def test_rock_ridge_preferred_to_joliet(rock_ridge: bool) -> None:
    '''Rock Ridge in the primary hierarchy takes precedence over a Joliet hierarchy; the Joliet volume name is kept.'''
    data = volume((record(b'FILE.;1', 23, 0, system=nm(0, b'posix name')),),
                  descriptors=(descriptor(root=20), descriptor(2, joliet=b'%/E', label='JOLIET', root=28)),
                  system=RRIP_ROOT if rock_ridge else b'')
    entry = record('joliet name'.encode('utf-16-be'), 23, 0)
    directory = record(b'\x00', 28, BLOCK, 2) + record(b'\x01', 28, BLOCK, 2) + entry
    data[28 * BLOCK:28 * BLOCK + len(directory)] = directory
    image = ISO9660Image(BytesIO(data))
    assert image.name == 'JOLIET'
    assert set(image.children) == {'posix name' if rock_ridge else 'joliet name'}
    assert image.metadata['susp_extensions'] == (('IEEE_P1282',) if rock_ridge else ())


def test_joliet_with_unusable_primary_hierarchy() -> None:
    primary = bytearray(descriptor())
    primary[0x80:0x84] = both(0x300, 2)
    data = volume(descriptors=(bytes(primary), descriptor(2, joliet=b'%/E', label='JOLIET')))
    image = ISO9660Image(BytesIO(data))
    assert len(image.children) == 0
    assert image.name == 'JOLIET'


def test_rock_ridge_joliet_names() -> None:
    '''RRIP 1.12 section 3.4.2: name content in a Joliet hierarchy uses its character set.'''
    root = field(b'SP', b'\xbe\xef\x00') + RRIP_ER
    entry = record('x'.encode('utf-16-be'), 23, 0, system=nm(0, 'é'.encode('utf-16-be')))
    data = volume(descriptors=(descriptor(root=28), descriptor(2, joliet=b'%/E', label='JOLIET')))
    directory = record(b'\x00', 20, BLOCK, 2, system=root) + record(b'\x01', 20, BLOCK, 2) + entry
    data[20 * BLOCK:20 * BLOCK + len(directory)] = directory
    assert set(ISO9660Image(BytesIO(data)).children) == {'é'}


def test_rock_ridge_latin1_names() -> None:
    data = volume((record(b'FILE.;1', 23, 0, system=nm(0, b'caf\xe9')),), system=RRIP_ROOT)
    assert set(ISO9660Image(BytesIO(data)).children) == {'café'}


def amiga(flags: int, protection: bytes = b'', comment: bytes | None = None) -> bytes:
    '''Amiga Rock Ridge AS entry: flags, optional protection bits, then a comment preceded by its length including the length byte.

       No published specification was found; the layout follows Get_RR_File_Comment in src/rock.c of CDVDFS:
       https://aminet.net/disk/cdrom/CDVDFS.lha
    '''
    return field(b'AS', bytes((flags,)) + protection + (b'' if comment is None else bytes((len(comment) + 1,)) + comment))


@pytest.mark.parametrize(('entries', 'protection', 'comment'), (
    ((amiga(1, b'\x00\x00\x01\x05'),), 0x105, None),
    ((amiga(3, b'\x80\x00\x00\x0f', b'A comment'),), 0x8000_000f, 'A comment'),
    ((amiga(6, comment=b'Split '), amiga(2, comment=b'caf\xe9'), amiga(2, comment=b'ignored')), None, 'Split café'),
    ((amiga(1, b'\x00\x00\x01\x05'), amiga(2, comment=b'later')), 0x105, 'later'),
    ((amiga(1, b'\x00\x01'), amiga(2)), None, None),
    ((field(b'AS', b'\x02\x00'),), None, ''),
))
def test_amiga_rock_ridge(entries: tuple[bytes, ...], protection: int | None, comment: str | None) -> None:
    data = volume((record(b'FILE.;1', 23, 0, system=px(0o100644) + b''.join(entries)),), system=RRIP_ROOT)
    metadata = ISO9660Image(BytesIO(data)).children['FILE'].metadata
    assert metadata.get('amiga_protection') == protection
    assert metadata.get('amiga_comment') == comment


ZISOFS_MAGIC: Final = bytes.fromhex('37e45396c9dbd607')
ZISOFS2_MAGIC: Final = bytes.fromhex('ef2255a1bc1b95a0')
ZISOFS2_IDS: Final = {b'PZ': 1, b'XZ': 2, b'L4': 3, b'ZD': 4, b'B2': 5}


def compress(algorithm: bytes, data: bytes) -> bytes:
    if algorithm in (b'pz', b'PZ'):
        return zlib.compress(data)
    if algorithm == b'XZ':
        return lzma.compress(data, lzma.FORMAT_XZ)
    if algorithm == b'B2':
        return bz2.compress(data)
    return zstd.compress(data)


def zisofs(algorithm: bytes, blocks: tuple[bytes, ...], size: int, block_log: int = 15) -> tuple[bytes, bytes]:
    '''Build a ZF entry and the file data it describes.

       zisofs: libisofs doc/zisofs_format.txt, "File Header", "Block Pointers", "Data Part" and "ZF System Use Entry Format".
       zisofs2: libisofs doc/zisofs2_format.txt, the same sections, with "Supported compressors".
       https://dev.lovelyhq.com/libburnia/libisofs/src/branch/master/doc
       Empty blocks are recorded as zero-length blocks.'''
    if algorithm == b'pz':
        header = ZISOFS_MAGIC + size.to_bytes(4, 'little') + bytes((4, block_log, 0, 0))
        entry = field(b'ZF', b'pz' + bytes((4, block_log)) + both(size))
        width = 4
    else:
        header = ZISOFS2_MAGIC + bytes((0, 6, ZISOFS2_IDS[algorithm], block_log)) + size.to_bytes(8, 'little') + bytes(4)
        entry = b'ZF\x10\x02' + algorithm + bytes((6, block_log)) + size.to_bytes(8, 'little')
        width = 8
    compressed = tuple(compress(algorithm, block) if block else b'' for block in blocks)
    position = len(header) + (len(blocks) + 1) * width
    pointers = [position]
    for block in compressed:
        position += len(block)
        pointers.append(position)
    return entry, header + b''.join(pointer.to_bytes(width, 'little') for pointer in pointers) + b''.join(compressed)


def zisofs_image(entry: bytes, content: bytes) -> ISO9660Image:
    data = volume((record(b'PACKED.;1', 23, len(content), system=px(0o100644) + entry),), system=RRIP_ROOT)
    data[23 * BLOCK:23 * BLOCK + len(content)] = content
    return ISO9660Image(BytesIO(data))


@pytest.mark.parametrize(('algorithm', 'compression'), (
    (b'pz', 'zisofs'), (b'PZ', 'zisofs2-zlib'), (b'XZ', 'zisofs2-xz'), (b'ZD', 'zisofs2-zstd'), (b'B2', 'zisofs2-bzip2'),
))
def test_zisofs(algorithm: bytes, compression: str) -> None:
    payload = bytes(range(256)) * 0x80 + b'tail' * 0x400
    blocks = (payload[:0x8000], b'', payload[0x8000:])
    expected = payload[:0x8000] + bytes(0x8000) + payload[0x8000:]
    entry, content = zisofs(algorithm, blocks, len(expected))
    image = zisofs_image(entry, content)
    child = image.children['PACKED']
    assert isinstance(child, ISO9660File)
    assert child.size == len(expected)
    assert child.extent_offset == 23 * BLOCK
    assert child.metadata['size'] == len(expected)
    assert child.metadata['compressed_size'] == len(content)
    assert child.metadata['compression'] == compression
    assert child.read() == expected
    child.seek(0x7ffe)
    assert child.read(4) == expected[0x7ffe:0x8002]
    assert child.read(0) == b''
    child.seek(0xfffe)
    assert child.read(4) == expected[0xfffe:0x10002]
    child.seek(len(expected) + 5)
    assert child.read() == b''


def test_zisofs_expansion_limit() -> None:
    '''A compressed file inside a plain ROM image is subject to the expansion limit.'''
    from frit.core.file.expansion import ExpansionLimitError, get_max_expanded_size, set_max_expanded_size

    payload = b'a' * 32768
    entry, content = zisofs(b'pz', (payload,), len(payload))
    image = zisofs_image(entry, content)
    child = image.children['PACKED']
    assert isinstance(child, ISO9660File)
    previous = get_max_expanded_size()
    try:
        set_max_expanded_size(len(payload) - 1)
        with pytest.raises(ExpansionLimitError):
            child.read(1)
        set_max_expanded_size(len(payload))
        assert child.read() == payload
    finally:
        set_max_expanded_size(previous)


def test_zisofs2_z2_signature() -> None:
    '''zisofs2 "Z2 System Use Entry Format": the Z2 signature is otherwise identical to a version 2 ZF entry.'''
    entry, content = zisofs(b'PZ', (b'data',), 4)
    image = zisofs_image(b'Z2' + entry[2:], content)
    child = image.children['PACKED']
    assert isinstance(child, ROMFSFile)
    assert child.read() == b'data'


@pytest.mark.parametrize('entry', (
    b'ZF\x10\x02L4\x06\x0f' + bytes(8),
    b'ZF\x10\x02QQ\x06\x0f' + bytes(8),
    b'ZF\x10\x01PZ\x04\x0f' + bytes(8),
    b'ZF\x10\x01pz\x04\x0e' + bytes(8),
    b'ZF\x10\x01pz\x04\x12' + bytes(8),
    b'Z2\x10\x01pz\x04\x0f' + bytes(8),
))
def test_zisofs_unsupported(entry: bytes) -> None:
    '''Unsupported algorithms and block sizes leave the file data compressed, with a warning.'''
    with logged_warnings() as caught:
        image = zisofs_image(entry, b'raw')
        child = image.children['PACKED']
    assert any('zisofs' in message for message in caught)
    assert isinstance(child, ROMFSFile)
    assert child.read() == b'raw'
    assert 'compression' not in child.metadata


def test_zstd_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, 'compression.zstd', None)
    entry, content = zisofs(b'ZD', (b'data',), 4)
    with logged_warnings() as caught:
        child = zisofs_image(entry, content).children['PACKED']
    assert any('zisofs zstd' in message for message in caught)
    assert isinstance(child, ROMFSFile)
    assert child.read() == content


def corrupt(content: bytes, offset: int, value: bytes) -> bytes:
    return content[:offset] + value + content[offset + len(value):]


@pytest.mark.parametrize(('algorithm', 'change', 'message'), (
    (b'pz', lambda c: corrupt(c, 0, b'\x00'), 'header'),
    (b'pz', lambda c: corrupt(c, 8, b'\x05'), 'header'),
    (b'pz', lambda c: corrupt(c, 0xd, b'\x10'), 'header'),
    (b'PZ', lambda c: corrupt(c, 8, b'\x01'), 'header'),
    (b'PZ', lambda c: corrupt(c, 0xa, b'\x02'), 'header'),
    (b'PZ', lambda c: corrupt(c, 0xc, b'\x05'), 'header'),
    (b'pz', lambda c: c[:0x14], 'Truncated'),
    (b'pz', lambda c: corrupt(c, 0x10, (0x100).to_bytes(4, 'little')), 'pointers'),
    (b'pz', lambda c: corrupt(c, 0x18, b'\xff\xff'), 'compressed block'),
    (b'XZ', lambda c: corrupt(c, 0x30, b'\xff\xff\xff\xff'), 'compressed block'),
    (b'B2', lambda c: corrupt(c, 0x30, b'\xff\xff\xff\xff'), 'compressed block'),
    (b'ZD', lambda c: corrupt(c, 0x28, b'\xff\xff\xff\xff'), 'compressed block'),
    (b'pz', lambda c: c[:-1], 'Truncated'),
))
def test_zisofs_invalid(algorithm: bytes, change: Callable[[bytes], bytes], message: str) -> None:
    entry, content = zisofs(algorithm, (b'data' * 0x10,), 0x40)
    child = zisofs_image(entry, change(content)).children['PACKED']
    assert isinstance(child, ROMFSFile)
    with pytest.raises(ValueError, match=message):
        child.read()


@pytest.mark.parametrize('size', (0x3f, 0x41))
def test_zisofs_block_size_mismatch(size: int) -> None:
    '''Blocks that decompress to more or less than their uncompressed size are rejected.'''
    entry, content = zisofs(b'pz', (b'data' * 0x10,), 0x40)
    entry = entry[:8] + both(size)
    content = content[:8] + size.to_bytes(4, 'little') + content[0xc:]
    child = zisofs_image(entry, content).children['PACKED']
    assert isinstance(child, ROMFSFile)
    with pytest.raises(ValueError, match='compressed block'):
        child.read()


@pytest.mark.parametrize(('system', 'expected'), (
    (b'AA\x07\x01\x06\x00\x20', {'file_type': 6, 'aux_type': 0x2000}),
    (apple(kind=b'APPL', creator=b'\x8eLIT', flags=0xa000), {'hfs_type': 'APPL', 'hfs_creator': 'éLIT', 'finder_flags': 0xa000}),
    (apple(b'AB'), {'hfs_type': 'TEXT', 'hfs_creator': 'ttxt', 'finder_flags': 0x2120}),
    (b'BA\x01\x06\x00\x20', {'file_type': 6, 'aux_type': 0x2000}),
    (b'BA\x06TEXTttxt\x21\x20', {'hfs_type': 'TEXT', 'hfs_creator': 'ttxt', 'finder_flags': 0x2120}),
    (bytes(14) + b'BA\x06TEXTttxt\x21\x20', {'hfs_type': 'TEXT', 'hfs_creator': 'ttxt', 'finder_flags': 0x2120}),
    (b'BA\x01\x06\x00\x20' + b'BA\x06TEXTttxt\x21\x20' + nm(0, b'name'),
     {'file_type': 6, 'aux_type': 0x2000, 'hfs_type': 'TEXT', 'hfs_creator': 'ttxt', 'finder_flags': 0x2120}),
    (b'BA\x06TEXT', {}),
    (b'BA\x01\x06', {}),
    (b'BA\x02\x06\x00\x20', {}),
    (b'AA\x07\x02\x06\x00\x20', {}),
    (b'AA\x0e\x01' + bytes(10), {}),
))
def test_apple_extensions(system: bytes, expected: dict[str, object]) -> None:
    '''Apple Technical Note FL36: ProDOS and HFS SystemUseIDs of AA extensions, and of BA extensions, which have no length byte.

       https://preterhuman.net/macstuff/technotes/fl/fl_36.html'''
    image, messages = extension_messages(volume((record(b'FILE.;1', 23, 0, system=system),)))
    assert messages == []
    metadata = image.children['name' if b'NM' in system else 'FILE'].metadata
    assert {key: metadata[key] for key in metadata if key in ('file_type', 'aux_type', 'hfs_type', 'hfs_creator', 'finder_flags')} == expected


def test_apple_system_identifier() -> None:
    primary = bytearray(descriptor())
    primary[8:0x28] = b'APPLE COMPUTER, INC., TYPE: 0002'
    with logged_warnings() as caught:
        ISO9660Image(BytesIO(volume(descriptors=(bytes(primary),))))
    assert not caught


def test_resource_forks() -> None:
    '''Apple Technical Note FL36 and ECMA-119 9.1.6: an Associated File precedes the file with the same identifier.'''
    data = volume((record(b'A.;1', 23, 3, 4), record(b'A.;1', 24, 4),
                   record(b'B.;1', 23, 3, 4), record(b'C.;1', 24, 4),
                   record(b'D', 23, 3, 4), record(b'D', 25, BLOCK, 2),
                   record(b'E.;1', 23, 3, 4 | 0x80), record(b'E.;1', 23, 3, 4), record(b'E.;1', 24, 4),
                   record(b'F', 25, BLOCK, 6), record(b'F.;1', 24, 4)))
    data[23 * BLOCK:23 * BLOCK + 3] = b'rsc'
    image = ISO9660Image(BytesIO(data))
    assert set(image.children) == {'A', 'C', 'D', 'E', 'F'}
    for name, fork in (('A', b'rsc'), ('E', b'rscrsc')):
        resource_fork = image.children[name].metadata['resource_fork']
        assert isinstance(resource_fork, ISO9660File)
        assert resource_fork.read() == fork
        flags = resource_fork.metadata['flags']
        assert isinstance(flags, int)
        assert flags & 4
    assert 'resource_fork' not in image.children['C'].metadata
    assert 'resource_fork' not in image.children['D'].metadata
    assert 'resource_fork' not in image.children['F'].metadata


@pytest.mark.parametrize('name', (b'Long lowercase name with spaces, more than thirty-one characters.txt', b'caf\xe9 & co'))
def test_romeo_names(name: bytes) -> None:
    '''Romeo identifiers, which exceed ECMA-119 7.5 limits, are accepted without warnings and decoded as ISO 8859-1.'''
    image, messages = extension_messages(volume((record(name, 23, 0),)))
    assert messages == []
    assert set(image.children) == {name.decode('latin-1')}


STAMP: Final = bytes((124, 2, 29, 12, 34, 56, 0))


def cdw(kind: int, fields: dict[int, bytes] | None = None) -> bytes:
    '''ECMA-168 part 3 section 10: a volume structure descriptor with fields at their byte positions.'''
    data = bytearray(BLOCK)
    data[:7] = bytes((kind,)) + b'CDW02\x02'
    for offset, value in (fields or {}).items():
        data[offset:offset + len(value)] = value
    return bytes(data)


def attribute(kind: int, payload: bytes, *, long: bool = False) -> bytes:
    '''ECMA-168 part 3 tables 27 and 28: short and long form extended attributes.'''
    if long:
        return kind.to_bytes(4, 'little') + b'\x01\xff' + both(len(payload) + 0xe) + payload
    return kind.to_bytes(4, 'little') + bytes((1, len(payload) + 6)) + payload


def part3(name: bytes, location: int, size: int, flags: int = 0x20, *, attributes: bytes = b'', unit: int = 0, gap: int = 0,
          volume_sequence: int = 1) -> bytes:
    '''ECMA-168 part 3 table 23: a Directory Record, with its Extended Attribute Area and File Version Number.'''
    area = b'\x00\x00\x00\x00' + attributes
    data = bytearray(2) + both(location) + both(size) + STAMP + bytes((flags, unit, gap)) + both(volume_sequence, 2)
    data += bytes((len(name),)) + name + area + bytes((len(area) + len(name) + 1) % 2) + both(1, 2)
    data[:2] = len(data).to_bytes(2, 'little')
    return bytes(data)


def path_record(name: bytes, location: int, size: int, flags: int, parent: int) -> bytes:
    '''ECMA-168 part 3 table 26: a Path Table Record without extended attributes.'''
    data = bytearray(2) + both(location) + both(size) + STAMP + bytes((flags, 0, 0)) + both(parent, 2)
    data += bytes((len(name),)) + name + bytes((len(name) + 1) % 2)
    data[:2] = len(data).to_bytes(2, 'little')
    return bytes(data)


def pathname(*components: tuple[int, bytes]) -> bytes:
    '''ECMA-168 part 3 table 56: Path Components.'''
    return b''.join(bytes((kind, len(name))) + b'\x00\x00' + name for kind, name in components)


def ecma168(root: tuple[bytes, ...] = (), *, charset: int = 2, block_size: int = BLOCK, tables: bool = False,
            path_table: bytes | None = None) -> bytearray:
    '''An ECMA-168 volume: a CD-WO Extended Area (part 3 section 9.1.7) at sector 16, an End Transaction Descriptor
       at 20, a File System Descriptor Set at 21, a path table at 23, and directories at 24 (root), 25 and 26.'''
    data = bytearray(40 * BLOCK)
    name = 'VOLUME'.encode('utf-16-be' if charset == 1 else 'latin-1')
    primary = cdw(1, {8: bytes((charset,)), 0x68: name.ljust(31, b'\x00') + bytes((len(name),)), 0x10c: both(1, 2),
                      0x110: both(block_size), 0x120: both(20)})
    ratio = BLOCK // block_size
    encoding = 'utf-16-be' if charset == 1 else 'latin-1'
    table = path_table if path_table is not None else (
        path_record(b'\x00', 24 * ratio, BLOCK, 0x22, 1) + path_record('OLD'.encode(encoding), 25 * ratio, BLOCK, 2, 1)
        + path_record('Deep'.encode(encoding), 26 * ratio, BLOCK, 0x22, 2))
    if tables:
        information = path_record(b'\x00\x00\x00\x00', 28 * ratio, BLOCK, 0x22, 0)
        listing = part3(b'\x02\x00\x00\x02', 33 * ratio, 0, 0) + part3(b'\x01\x00\x00\x01', 23 * ratio, len(table), 0)
        data[28 * BLOCK:28 * BLOCK + len(listing)] = listing
    else:
        information = part3(b'\x01\x00\x00\x01', 23 * ratio, len(table), 0)
    transaction = cdw(6, {0x58: both(21), 0x190: information})
    for sector, block in ((16, b'\x00BEA01\x01'), (17, primary), (18, cdw(0xff)), (19, b'\x00TEA01\x01'), (20, transaction),
                          (21, cdw(4)), (22, cdw(3, {0x48: bytes((charset,)), 0xa8: both(1, 2)})), (23, table)):
        data[sector * BLOCK:sector * BLOCK + len(block)] = block
    directory = part3(b'\x00', 24 * ratio, BLOCK, 0x22) + part3(b'\x01', 24 * ratio, BLOCK, 0x22) + b''.join(root)
    data[24 * BLOCK:24 * BLOCK + len(directory)] = directory
    old = record(b'\x00', 25 * ratio, BLOCK, 2) + record(b'\x01', 24 * ratio, BLOCK, 2) + record(b'OLD.TXT;1', 30 * ratio, 5)
    old += record(b'IGNORED', 26 * ratio, BLOCK, 2)
    data[25 * BLOCK:25 * BLOCK + len(old)] = old
    data[30 * BLOCK:30 * BLOCK + 5] = b'hello'
    return data


def test_ecma168() -> None:
    '''ECMA-168 part 3: path table directories, ECMA-119 and ECMA-168 directories, and file sections.'''
    alias = pathname((2, b''), (5, b'OLD'), (5, b'OLD.TXT'))
    root = (
        part3(b'FILE', 30, 5),
        part3(b'INLINE', 0, 6, attributes=attribute(1, b'skipped') + attribute(7, b'inline!')),
        part3(b'LONG', 0, 3, attributes=attribute(7, b'big', long=True)),
        part3(b'MULTI', 0, 9, 0xa0, attributes=attribute(9, both(1, 2) + both(0xffff_ffff) + both(4) + both(1, 2) + both(30) + both(5)),
              volume_sequence=0),
        part3(b'ZERO', 0xffff_ffff, 3),
        part3(b'ALIAS', 31, len(alias), 0x60),
        part3(b'RELATIVE', 32, 12, 0x60),
        part3(b'SUBDIR', 25, BLOCK, 0x22),
        part3(b'FILE', 30, 5, 0x24),
    )
    data = ecma168(root)
    data[31 * BLOCK:31 * BLOCK + len(alias)] = alias
    data[32 * BLOCK:32 * BLOCK + 12] = pathname((3, b''), (6, b''), (4, b''))
    image = ISO9660Image(BytesIO(data))
    assert image.name == 'VOLUME'
    assert image.metadata['recorded'] == '2024-02-29T12:34:56+00:00'
    assert set(image.children) == {'OLD', 'FILE', 'INLINE', 'LONG', 'MULTI', 'ZERO', 'ALIAS', 'RELATIVE'}
    contents = {'FILE': b'hello', 'INLINE': b'inline', 'LONG': b'big', 'MULTI': bytes(4) + b'hello', 'ZERO': bytes(3)}
    for name, expected in contents.items():
        child = image.children[name]
        assert isinstance(child, ROMFSFile)
        assert child.read() == expected
        assert child.metadata['file_version'] == 1
    assert image.children['ALIAS'].metadata['symlink_target'] == '/OLD/OLD.TXT'
    assert image.children['RELATIVE'].metadata['symlink_target'] == '../.'
    old = image.children['OLD']
    assert isinstance(old, ISO13490Directory)
    assert set(old.children) == {'Deep', 'OLD.TXT'}
    assert old.metadata['flags'] == 2
    text = old.children['OLD.TXT']
    assert isinstance(text, ROMFSFile)
    assert text.read() == b'hello'
    deep = old.children['Deep']
    assert isinstance(deep, ROMFSDir)
    assert len(deep.children) == 0


@pytest.mark.parametrize('block_size', (0x200, BLOCK))
def test_ecma168_path_tables_location_directory(block_size: int) -> None:
    '''ECMA-168 part 3 section 13.3.4: the path table of the first file set, found through the Path Tables Location Directory.'''
    image = ISO9660Image(BytesIO(ecma168(tables=True, block_size=block_size)))
    assert set(image.children) == {'OLD'}


def test_ecma168_cs1() -> None:
    image = ISO9660Image(BytesIO(ecma168((part3('Ünï'.encode('utf-16-be'), 30, 5),), charset=1)))
    assert image.name == 'VOLUME'
    assert set(image.children) == {'OLD', 'Ünï'}
    old = image.children['OLD']
    assert isinstance(old, ROMFSDir)
    assert set(old.children) == {'Deep', 'OLD.TXT'}


def corrupt_ecma168(change: Callable[[bytearray], object]) -> bytearray:
    data = ecma168()
    change(data)
    return data


@pytest.mark.parametrize(('data', 'message'), (
    (corrupt_ecma168(lambda d: d.__setitem__(slice(17 * BLOCK + 0x110, 17 * BLOCK + 0x118), both(0x300))), 'block size'),
    (corrupt_ecma168(lambda d: d.__setitem__(20 * BLOCK, 5)), 'End Transaction'),
    (corrupt_ecma168(lambda d: d.__setitem__(slice(22 * BLOCK, 23 * BLOCK), cdw(0xff))), 'File Set Descriptor'),
    (corrupt_ecma168(lambda d: d.__setitem__(slice(22 * BLOCK, 23 * BLOCK), bytes(BLOCK))), 'File Set Descriptor'),
    (ecma168(tables=True, path_table=b''), 'Empty'),
    (ecma168(path_table=path_record(b'\x00', 24, BLOCK, 0x22, 2)), 'parent'),
    (ecma168(path_table=path_record(b'\x00', 24, BLOCK, 0x22, 1) + path_record(b'A', 25, BLOCK, 2, 3)), 'parent'),
    (ecma168(path_table=path_record(b'\x00', 24, BLOCK, 0x22, 1)[:-1] + bytes(0x30)), 'path table record'),
    (ecma168(path_table=path_record(b'\x00', 99, BLOCK, 0x22, 1)), 'outside'),
))
def test_ecma168_invalid_volume(data: bytearray, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        ISO9660Image(BytesIO(data))


def test_ecma168_missing_path_table() -> None:
    data = ecma168(tables=True)
    data[28 * BLOCK:29 * BLOCK] = part3(b'\x02\x00\x00\x02', 33, 0, 0).ljust(BLOCK, b'\x00')
    with pytest.raises(ValueError, match='Missing ISO 13490 path table'):
        ISO9660Image(BytesIO(data))


@pytest.mark.parametrize(('entry', 'message'), (
    (part3(b'FILE', 30, 5, volume_sequence=2), 'another volume'),
    (part3(b'INLINE', 0, 9, attributes=attribute(7, b'short')), 'Truncated'),
    (b'\x10\x00' + bytes(14), 'directory record'),
))
def test_ecma168_invalid_files(entry: bytes, message: str) -> None:
    image = ISO9660Image(BytesIO(ecma168((entry,))))
    with pytest.raises(ValueError, match=message):
        len(image.children)


def test_ecma168_extended_attribute_padding() -> None:
    '''ECMA-168 part 3 figure 7: #00 padding, or a truncated attribute, ends the Extended Attribute Area.'''
    for attributes in (bytes(8) + attribute(7, b'unseen'), attribute(7, b'cut')[:-3], b'\x07\x00'):
        image = ISO9660Image(BytesIO(ecma168((part3(b'FILE', 30, 5, attributes=attributes),))))
        child = image.children['FILE']
        assert isinstance(child, ROMFSFile)
        assert child.read() == b'hello'


def test_ecma168_after_cd001_terminator_is_ignored() -> None:
    '''An ECMA-119 volume with a later CD-WO Extended Area keeps using its ECMA-119 hierarchy.'''
    data = volume((record(b'A.;1', 23, 0),))
    data[18 * BLOCK:19 * BLOCK] = cdw(1)
    data[19 * BLOCK:20 * BLOCK] = descriptor(255)
    assert set(ISO9660Image(BytesIO(data)).children) == {'A'}


def test_ecma168_without_terminator() -> None:
    '''Without CD-WO descriptors, a volume recognition area of other descriptors needs an ECMA-119 terminator.'''
    with pytest.raises(ValueError, match='terminator'):
        ISO9660Image(BytesIO(bytes(16 * BLOCK) + b'\x00BEA01\x01'.ljust(BLOCK, b'\x00')))


def test_ecma168_directory_filled_by_records() -> None:
    '''ECMA-168 part 3 figure 4: #00 bytes after the last Directory Record of a sector are optional.'''
    entry = part3(b'FILE', 30, 5)
    size = len(part3(b'\x00', 24, BLOCK, 0x22)) * 2 + len(entry)
    image = ISO9660Image(BytesIO(ecma168((entry,), path_table=path_record(b'\x00', 24, size, 0x22, 1))))
    assert set(image.children) == {'FILE'}


def test_iso9660_concurrent_children_and_file_reads() -> None:
    '''Concurrent directory iteration, metadata loading, and distinct file reads MUST stay synchronized.'''
    from threading import Barrier, Thread
    from time import sleep

    data = volume((record(b'A.;1', 23, 5), record(b'B.;1', 24, 5)))
    data[23 * BLOCK:23 * BLOCK + 5] = b'AAAAA'
    data[24 * BLOCK:24 * BLOCK + 5] = b'BBBBB'

    class SlowSource(BytesIO):
        __slots__ = ('inside', 'overlaps')

        def __init__(self: SlowSource, raw: bytes) -> None:
            super().__init__(raw)
            self.inside = 0
            self.overlaps = 0

        def read(self: SlowSource, size: int | None = -1) -> bytes:
            self.inside += 1
            if self.inside > 1:
                self.overlaps += 1
            sleep(0.002)
            try:
                return super().read(size)
            finally:
                self.inside -= 1

    source = SlowSource(bytes(data))
    image = ISO9660Image(source)
    barrier = Barrier(4)
    errors: list[BaseException] = []

    def list_and_meta() -> None:
        barrier.wait()
        try:
            _ = image.metadata
            assert set(image.children) == {'A', 'B'}
        except BaseException as exc:
            errors.append(exc)

    def read_file(name: str, expected: bytes) -> None:
        barrier.wait()
        try:
            child = image.children[name]
            assert isinstance(child, ROMFSFile)
            assert child.read() == expected
        except BaseException as exc:
            errors.append(exc)

    threads = [
        Thread(target=list_and_meta),
        Thread(target=list_and_meta),
        Thread(target=read_file, args=('A', b'AAAAA')),
        Thread(target=read_file, args=('B', b'BBBBB')),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert source.overlaps == 0


def test_iso9660_reads_hold_stream_lock() -> None:
    '''Metadata, directory records, and file data MUST be read from the source only while holding its stream_lock().'''
    data = volume((record(b'SUB', 22, BLOCK, 2),), root_size=2 * BLOCK)
    entry = record(b'SECOND.;1', 24, 1)
    data[21 * BLOCK:21 * BLOCK + len(entry)] = entry
    nested = record(b'\x00', 22, BLOCK, 2) + record(b'\x01', 20, 2 * BLOCK, 2) + record(b'NESTED;1', 23, 1)
    data[22 * BLOCK:22 * BLOCK + len(nested)] = nested
    data[23 * BLOCK] = 42
    image = ISO9660Image(LockCheckedStream(bytes(data)))

    assert image.metadata['susp_extensions'] == ()
    assert set(image.children) == {'SUB', 'SECOND'}
    sub = image.children['SUB']
    assert isinstance(sub, ROMFSDir)
    nested_file = sub.children['NESTED']
    assert isinstance(nested_file, ROMFSFile)
    assert nested_file.read() == b'*'


def test_warnings_logged_once() -> None:
    '''A warning MUST only be logged once for each filesystem, as every record of a damaged one could cause it.'''
    image = ISO9660Image(BytesIO(volume()))
    with logged_warnings() as caught:
        for message in ('first', 'second', 'first'):
            image._warn(message)
    assert caught == ['first', 'second']
