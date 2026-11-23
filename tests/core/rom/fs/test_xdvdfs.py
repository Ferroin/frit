# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.rom.fs.xdvdfs.

   Filesystem expectations follow the XDVDFS description on the Xbox Development Wiki (https://xboxdevwiki.net/XDVDFS)
   and the reader in extract-xiso (https://github.com/XboxDev/extract-xiso, traverse_xiso() and verify_xiso() in
   extract-xiso.c). The 32 MiB limit on directory tables follows XDVDFS_ROOT_MAX in RetroArch
   (libretro-common/formats/xdvdfs/xdvdfs.c). All filesystems are synthetic.
'''

import struct

from typing import TYPE_CHECKING
lazy from io import BytesIO
lazy from threading import Thread

import pytest

from tests.xbox_images import SECTOR, build_xdvdfs, volume_descriptor
lazy from frit.core.rom.base import ROMFSDir, ROMFSFile
lazy from frit.core.rom.fs.xdvdfs import XDVDFSDirectory, XDVDFSFile, XDVDFSImage, has_volume_descriptor, lookup
lazy from tests.helpers import LockCheckedStream

if TYPE_CHECKING:
    from typing import Final

    from tests.xbox_images import Tree

TREE: Final[Tree] = {
    b'default.xbe': b'XBEH' + bytes(0x200),
    b'b.txt': b'bee',
    b'A.txt': b'ay',
    b'empty.bin': b'',
    b'Sub': {b'inner.dat': bytes(range(256)) * 20, b'Deeper': {b'x': b'x'}},
    b'nothing': {},
}


def _image(data: bytes) -> XDVDFSImage:
    return XDVDFSImage(BytesIO(data), name='fs')


def _with_root(entries: bytes, size: int | None = None, *, extra: bytes = b'') -> bytes:
    '''A filesystem whose root directory table at sector 34 holds the given bytes, followed by `extra`.'''
    data = bytearray(34 * SECTOR)
    data[32 * SECTOR:33 * SECTOR] = volume_descriptor(34, len(entries) if size is None else size)
    table = entries + b'\xff' * (-len(entries) % SECTOR)
    return bytes(data + table + extra)


def _entry(name: bytes, *, left: int = 0, right: int = 0, sector: int = 0, size: int = 0, attributes: int = 0x80) -> bytes:
    data = struct.pack('<HHIIBB', left, right, sector, size, attributes, len(name)) + name
    return data + b'\xff' * (-len(data) % 4)


def test_tree() -> None:
    '''Entries MUST be listed in the order of the tree, with their data, attributes, and data offsets.'''
    data = build_xdvdfs(TREE, timestamp=116_444_736_000_000_000)
    image = _image(data)

    assert list(image.children) == ['A.txt', 'b.txt', 'default.xbe', 'empty.bin', 'nothing', 'Sub']
    assert image.metadata == {'created': '1970-01-01T00:00:00+00:00'}
    assert image.fs_image is image
    assert image.name == 'fs'
    assert image.root_sector == int.from_bytes(data[0x1_0014:0x1_0018], 'little')
    assert image.root_size == SECTOR

    ay = image.children['A.txt']
    assert isinstance(ay, XDVDFSFile)
    assert ay.read() == b'ay'
    assert ay.fs_image is image
    assert ay.metadata['attributes'] == 0x80
    assert isinstance(ay.metadata['extent_offset'], int) and ay.metadata['extent_offset'] % SECTOR == 0

    empty = image.children['empty.bin']
    assert isinstance(empty, ROMFSFile)
    assert empty.size == 0 and empty.read() == b''

    sub = image.children['Sub']
    assert isinstance(sub, XDVDFSDirectory)
    assert sub.metadata == {'attributes': 0x10}
    assert sub.name == 'Sub'
    assert sub.fs_image is image
    assert list(sub.children) == ['Deeper', 'inner.dat']
    inner = sub.children['inner.dat']
    assert isinstance(inner, ROMFSFile)
    assert inner.read() == bytes(range(256)) * 20
    deeper = sub.children['Deeper']
    assert isinstance(deeper, ROMFSDir)
    assert isinstance(deeper.children['x'], ROMFSFile)

    # extract-xiso writes empty directories as one sector of padding.
    nothing = image.children['nothing']
    assert isinstance(nothing, ROMFSDir)
    assert len(nothing.children) == 0


def test_lookup_ignores_ascii_case() -> None:
    image = _image(build_xdvdfs(TREE))

    assert lookup(image, 'DEFAULT.XBE') is image.children['default.xbe']
    assert lookup(image, 'sub') is image.children['Sub']
    assert lookup(image, 'missing') is None


def test_large_tree_spans_sectors() -> None:
    '''Entries MUST NOT cross sector boundaries, so large tables pad the end of each sector.'''
    tree = {f'file{index:03}_{"x" * 40}'.encode(): bytes((index,)) for index in range(100)}
    image = _image(build_xdvdfs(tree))

    assert image.root_size > SECTOR
    assert list(image.children) == sorted(name.decode() for name in tree)
    child = image.children['file042_' + 'x' * 40]
    assert isinstance(child, ROMFSFile)
    assert child.read() == b'\x2a'


def test_latin1_names() -> None:
    image = _image(build_xdvdfs({b'caf\xe9': b'1'}))
    assert list(image.children) == ['café']


def test_empty_root() -> None:
    assert len(_image(_with_root(b'', 0)).children) == 0
    assert len(_image(_with_root(b'\xff\xff')).children) == 0


def test_has_volume_descriptor() -> None:
    data = build_xdvdfs(TREE)

    assert has_volume_descriptor(BytesIO(data))
    assert has_volume_descriptor(BytesIO(bytes(0x100) + data), 0x100)
    assert not has_volume_descriptor(BytesIO(data), 0x100)
    assert not has_volume_descriptor(BytesIO(data[:0x10100]))
    broken = bytearray(data)
    broken[0x107ec] ^= 1
    assert not has_volume_descriptor(BytesIO(bytes(broken)))


@pytest.mark.parametrize(('data', 'message'), [
    (bytes(0x10000), 'Truncated XDVDFS volume descriptor'),
    (bytes(0x10800), 'Missing XDVDFS volume descriptor'),
    (_with_root(b'', SECTOR * 2), 'directory table outside image'),
    (_with_root(b'', 0x200_0001), 'directory table outside image'),
])
def test_bad_volume(data: bytes, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        _image(data)


def test_trailing_magic_required() -> None:
    data = bytearray(build_xdvdfs(TREE))
    data[0x107ec:0x10800] = bytes(20)

    with pytest.raises(ValueError, match='Missing XDVDFS volume descriptor'):
        _image(bytes(data))


def _at(entries: dict[int, bytes], size: int = SECTOR) -> bytes:
    '''A directory table holding entries at the given offsets, padded with 0xFF bytes.'''
    table = bytearray(b'\xff' * size)
    for offset, entry in entries.items():
        table[offset:offset + len(entry)] = entry
    return bytes(table)


@pytest.mark.parametrize(('table', 'message'), [
    # A subtree offset pointing to padding, or beyond the table.
    (_entry(b'a', right=4), 'Invalid XDVDFS directory entry'),
    (_entry(b'a', right=0x300), 'outside directory table'),
    # An entry with an empty name.
    (_entry(b''), 'Invalid XDVDFS directory entry'),
    # An entry whose name, or whose fixed fields, would cross the end of the sector.
    (_at({0: _entry(b'z', right=0x7f0 // 4), 0x7f0: _entry(b'n' * 20)}, SECTOR * 2), 'Invalid XDVDFS directory entry'),
    (_at({0: _entry(b'z', right=0x7f8 // 4)}, SECTOR * 2), 'outside directory table'),
    # An entry that is its own left subtree.
    (_at({0: _entry(b'a', right=4), 0x10: _entry(b'b', left=4)}), 'Cyclic XDVDFS directory tree'),
    # File data outside the image.
    (_entry(b'a', sector=100, size=1), 'file data outside image'),
    # A subdirectory table outside the image.
    (_entry(b'a', sector=100, size=1, attributes=0x10), 'directory table outside image'),
    # A subdirectory that is the root directory.
    (_entry(b'a', sector=34, size=SECTOR, attributes=0x10), 'Cyclic XDVDFS directory tree'),
])
def test_bad_directory(table: bytes, message: str) -> None:
    '''Malformed directory tables MUST raise ValueError when they are listed.'''
    image = _image(_with_root(table, SECTOR * -(-len(table) // SECTOR)))

    with pytest.raises(ValueError, match=message):
        list(image.children)


def test_concurrent_reads() -> None:
    '''Files sharing a stream MUST hold its lock while reading, so they can be read from several threads.'''
    image = XDVDFSImage(LockCheckedStream(build_xdvdfs(TREE)), name='fs')
    sub = image.children['Sub']
    assert isinstance(sub, ROMFSDir)
    inner = sub.children['inner.dat']
    assert isinstance(inner, XDVDFSFile)
    results: list[bytes] = []

    def read() -> None:
        stream = XDVDFSFile(inner._source, image, inner._extents, inner.name)
        for _ in range(50):
            stream.seek(0)
            results.append(stream.read())

    threads = [Thread(target=read) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert results == [bytes(range(256)) * 20] * 200
