# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the 3DO Opera filesystem reader.

   Volumes are built from the format description at
   https://github.com/barbeque/3dodump/blob/master/OperaFS-Format.md: directory blocks start with a 20-byte header of
   the next and previous block, flags, the offset of the first free byte, and the offset of the first entry. Each
   entry holds flags, an identifier, a type, the block size, the length in bytes and blocks, the burst and gap of
   interleaved files, a 32-byte name, and the index of the last avatar, followed by the avatar block numbers.
'''

import struct

from dataclasses import dataclass
from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.rom.base import ROMFSDir, ROMFSFile
lazy from frit.core.rom.fs.operafs import OperaFSImage, _Allocation

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final, Self

    from frit.core.rom.base import ROMFSImage

BLOCK: Final = 0x800
FILE: Final = 0x02
DIRECTORY: Final = 0x07
LAST_IN_BLOCK: Final = 0x4000_0000
LAST_IN_DIRECTORY: Final = 0x8000_0000


@dataclass(frozen=True, slots=True, kw_only=True)
class Entry:
    '''A directory entry.'''

    name: bytes
    avatars: Sequence[int]
    flags: int = FILE
    size: int = 3
    blocks: int = 1
    block_size: int = BLOCK
    burst: int = 0
    gap: int = 0
    copies: int | None = None

    def pack(self: Self, last: int) -> bytes:
        copies = len(self.avatars) - 1 if self.copies is None else self.copies
        return struct.pack(
            '>I4s4s5I32sI', self.flags | last, b'\0\0\0\1', b'    ', self.block_size, self.size, self.blocks, self.burst,
            self.gap, self.name, copies,
        ) + b''.join(struct.pack('>I', avatar) for avatar in self.avatars)


@dataclass(frozen=True, slots=True, kw_only=True)
class Block:
    '''A directory block. The last entry is flagged as the last of the directory unless `last` says otherwise.'''

    entries: Sequence[Entry]
    next_block: int = -1
    last: int = LAST_IN_BLOCK | LAST_IN_DIRECTORY
    end: int | None = None
    first: int = 0x14

    def pack(self: Self) -> bytes:
        body = b''.join(entry.pack(self.last if index == len(self.entries) - 1 else 0) for index, entry in enumerate(self.entries))
        end = 0x14 + len(body) if self.end is None else self.end
        return struct.pack('>iiIII', self.next_block, -1, 0, end, self.first) + body


def _root(
    *entries: Entry, next_block: int = -1, last: int = LAST_IN_BLOCK | LAST_IN_DIRECTORY, end: int | None = None, first: int = 0x14,
) -> Block:
    return Block(entries=entries, next_block=next_block, last=last, end=end, first=first)


def _volume(*blocks: bytes | Block, size: int | None = None) -> bytes:
    '''Volume with an unused block 0 followed by the given blocks.'''
    data = bytearray(BLOCK * (len(blocks) + 1))
    for index, block in enumerate(blocks, 1):
        raw = block.pack() if isinstance(block, Block) else block
        data[index * BLOCK:index * BLOCK + len(raw)] = raw
    return bytes(data if size is None else data[:size])


def _image(data: bytes | BytesIO, *, root_block_size: int = BLOCK, root_blocks: int = 1,
           root_avatars: tuple[int, ...] = (1,)) -> OperaFSImage:
    source = BytesIO(data) if isinstance(data, bytes) else data
    return OperaFSImage(source, block_size=BLOCK, block_count=len(source.getvalue()) // BLOCK, root_block_size=root_block_size,
                        root_blocks=root_blocks, root_avatars=root_avatars)


def _default() -> bytes:
    '''Root with /a.bin and /sub/b.bin.'''
    return _volume(
        _root(Entry(name=b'a.bin', avatars=(3,)), Entry(name=b'sub', flags=DIRECTORY, size=BLOCK, avatars=(2,))),
        _root(Entry(name=b'b.bin', avatars=(4,))),
        b'aaa',
        b'bbb',
    )


def _walk(directory: ROMFSImage | ROMFSDir, prefix: str = '') -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    for name, child in directory.children.items():
        if isinstance(child, ROMFSFile):
            files[prefix + name] = child.read()
        else:
            assert isinstance(child, ROMFSDir)
            files |= _walk(child, f'{prefix}{name}/')
    return files


class FaultyStream(BytesIO):
    '''Stream whose reads fail in the given block, and that reports `extra` more bytes than it holds.'''

    __slots__ = ('bad', 'extra')

    def __init__(self: Self, data: bytes, *, bad: int | None = None, extra: int = 0) -> None:
        super().__init__(data)
        self.bad = bad
        self.extra = extra

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        position = super().seek(offset, whence)
        return position + self.extra if whence == 2 else position

    def read(self: Self, size: int | None = -1) -> bytes:
        if self.bad is not None and self.tell() // BLOCK == self.bad:
            raise OSError('bad sector')
        return super().read(size)


def test_volume() -> None:
    image = _image(_default())
    assert image.fs_image is image
    assert _walk(image) == {'a.bin': b'aaa', 'sub/b.bin': b'bbb'}


def test_escaped_names() -> None:
    '''Names MUST be single path components, escaping separators and dot names.'''
    names = (b'.', b'..', b'a/b', b'c\\d:e%')
    data = _volume(_root(*(Entry(name=name, avatars=(2,)) for name in names)), b'xyz')
    assert list(_image(data).children) == ['%2E', '%2E%2E', 'a%2Fb', 'c%5Cd%3Ae%25']


def test_directory_without_last_flags() -> None:
    '''A directory MUST also end at the end of its last block when no entry is flagged as last.'''
    data = _volume(_root(Entry(name=b'a.bin', avatars=(2,)), last=0), b'aaa')
    assert _walk(_image(data)) == {'a.bin': b'aaa'}


def test_interleaved_file() -> None:
    '''Interleaved files MUST skip `gap` blocks after every `burst` blocks.'''
    entry = Entry(name=b'a.bin', avatars=(2,), size=BLOCK + 3, blocks=2, burst=1, gap=1)
    data = bytearray(_volume(_root(entry), b'', b'', b''))
    data[2 * BLOCK:3 * BLOCK] = b'a' * BLOCK
    data[4 * BLOCK:4 * BLOCK + 3] = b'bbb'
    assert _walk(_image(bytes(data))) == {'a.bin': b'a' * BLOCK + b'bbb'}


def test_interleaved_without_burst() -> None:
    data = _volume(_root(Entry(name=b'a.bin', avatars=(2,), gap=1)), b'aaa')
    with pytest.raises(ValueError, match='Invalid OperaFS interleave'):
        _walk(_image(data))


def test_avatar_fallback() -> None:
    '''Reads MUST fall back to later avatars when one fails or is missing.'''
    data = _volume(_root(Entry(name=b'a.bin', avatars=(2, 4, 3))), b'bad', b'aaa')
    source = FaultyStream(data, bad=2, extra=BLOCK)
    image = OperaFSImage(source, block_size=BLOCK, block_count=5, root_block_size=BLOCK, root_blocks=1, root_avatars=(1,))
    assert _walk(image) == {'a.bin': b'aaa'}


def test_no_readable_avatar() -> None:
    data = _volume(_root(Entry(name=b'a.bin', avatars=(2,))), b'bad')
    with pytest.raises(ValueError, match='Unreadable OperaFS file data'):
        _walk(_image(FaultyStream(data, bad=2)))


@pytest.mark.parametrize('size', (0, BLOCK * 2))
def test_invalid_volume_geometry(size: int) -> None:
    with pytest.raises(ValueError, match='Invalid OperaFS volume geometry'):
        OperaFSImage(BytesIO(bytes(size)), block_size=0 if size else BLOCK, block_count=2, root_block_size=BLOCK,
                     root_blocks=1, root_avatars=(1,))


@pytest.mark.parametrize(('block_size', 'blocks'), ((0x10, 1), (BLOCK, 0)))
def test_invalid_directory_geometry(block_size: int, blocks: int) -> None:
    with pytest.raises(ValueError, match='Invalid OperaFS directory geometry'):
        _image(_default(), root_block_size=block_size, root_blocks=blocks)


@pytest.mark.parametrize(('block', 'error'), [
    pytest.param(_root(Entry(name=b'a.bin', avatars=(3,)), next_block=1, last=LAST_IN_BLOCK), 'OperaFS directory link is out of range',
                 id='link'),
    pytest.param(_root(Entry(name=b'a.bin', avatars=(3,)), next_block=0, last=LAST_IN_BLOCK), 'Cyclic or truncated OperaFS directory',
                 id='cycle'),
    pytest.param(_root(Entry(name=b'a.bin', avatars=(3,)), first=0x10), 'Invalid OperaFS directory block', id='first-entry'),
    pytest.param(_root(Entry(name=b'a.bin', avatars=(3,)), end=BLOCK + 1), 'Invalid OperaFS directory block', id='end'),
    pytest.param(_root(Entry(name=b'a.bin', avatars=(3,)), end=0x14 + 0x20), 'Truncated OperaFS directory record', id='record'),
    pytest.param(_root(Entry(name=b'a.bin', avatars=(3,), copies=4)), 'Truncated OperaFS avatar list', id='avatars'),
    pytest.param(_root(Entry(name=b'', avatars=(3,))), 'Empty OperaFS filename', id='name'),
])
def test_invalid_directory_block(block: Block, error: str) -> None:
    '''Each damaged directory block MUST be rejected, and a directory with no readable avatar MUST be an error.'''
    data = _volume(_root(Entry(name=b'sub', flags=DIRECTORY, size=BLOCK, avatars=(2,))), block, b'aaa')
    image = _image(data)
    with pytest.raises(ValueError, match=error):
        image._scan_directory(_Allocation(avatars=(2,), block_size=BLOCK, blocks=1), 2 * BLOCK, frozenset())
    with pytest.raises(ValueError, match='No readable OperaFS directory avatar'):
        _walk(image)


def test_truncated_directory_block() -> None:
    data = _volume(_root(Entry(name=b'a.bin', avatars=(2,))), b'aaa')
    source = FaultyStream(data[:BLOCK + 0x100], extra=len(data) - BLOCK - 0x100)
    with pytest.raises(ValueError, match='No readable OperaFS directory avatar'):
        OperaFSImage(source, block_size=BLOCK, block_count=3, root_block_size=BLOCK, root_blocks=1, root_avatars=(1,))
    valid = _image(data)
    valid._source = source
    with pytest.raises(ValueError, match='Truncated OperaFS directory block'):
        valid._scan_directory(_Allocation(avatars=(1,), block_size=BLOCK, blocks=1), BLOCK, frozenset())


def test_root_avatar_fallback() -> None:
    '''Directories MUST be read from a later avatar when an earlier one is invalid.'''
    data = _volume(_root(Entry(name=b'', avatars=(3,))), _root(Entry(name=b'a.bin', avatars=(3,))), b'aaa')
    assert _walk(_image(data, root_avatars=(1, 2))) == {'a.bin': b'aaa'}


@pytest.mark.parametrize(('entry', 'error'), [
    pytest.param(Entry(name=b'a.bin', avatars=(2,), size=BLOCK + 1), 'Invalid OperaFS file length', id='length'),
    pytest.param(Entry(name=b'a.bin', avatars=(9,)), 'OperaFS file lies outside the volume', id='outside'),
])
def test_invalid_file(entry: Entry, error: str) -> None:
    with pytest.raises(ValueError, match=error):
        _walk(_image(_volume(_root(entry), b'aaa')))
