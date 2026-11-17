# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''In-memory ROM filesystems with symbolic links, shared between test modules.'''

from __future__ import annotations

__lazy_modules__: Final = ('frit.core.rom.base', 'frit.core.types.frozen', 'io', 'typing')

from io import BytesIO
from typing import TYPE_CHECKING

from frit.core.rom.base import ROMFSDir, ROMFSFile, ROMFSImage
from frit.core.types.frozen import frozendict

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Final, Self

type Tree = Mapping[str, Tree | bytes | str]


class MemoryFile(ROMFSFile):
    '''A file holding `data`, or a symbolic link to `target` without data.'''
    __slots__ = ('_data', '_name', '_image', '_metadata')

    def __init__(self: Self, image: MemoryImage, name: str, data: bytes = b'', target: str | None = None,
                 metadata: Mapping[str, object] | None = None) -> None:
        self._data = BytesIO(data)
        self._name = name
        self._image = image
        self._metadata = frozendict(metadata or {}) | ({} if target is None else {'symlink_target': target})

    @property
    def metadata(self: Self) -> Mapping[str, object]:
        return self._metadata

    def read(self: Self, size: int = -1) -> bytes:
        return self._data.read(size)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        return self._data.seek(offset, whence)

    def tell(self: Self) -> int:
        return self._data.tell()

    @property
    def size(self: Self) -> int:
        return len(self._data.getbuffer())

    @property
    def name(self: Self) -> str:
        return self._name

    @property
    def fs_image(self: Self) -> MemoryImage:
        return self._image


class MemoryDir(ROMFSDir):
    __slots__ = ('_children', '_name', '_image')

    def __init__(self: Self, image: MemoryImage | None, name: str, tree: Tree) -> None:
        self._name = name
        self._image = image if image is not None else self
        self._children = {key: self._child(key, value) for key, value in tree.items()}

    def _child(self: Self, name: str, value: Tree | bytes | str) -> ROMFSDir | ROMFSFile:
        assert isinstance(self._image, MemoryImage)
        if isinstance(value, bytes):
            return MemoryFile(self._image, name, value)
        if isinstance(value, str):
            return MemoryFile(self._image, name, target=value)
        return MemoryDir(self._image, name, value)

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._children

    @property
    def name(self: Self) -> str:
        return self._name

    @property
    def fs_image(self: Self) -> ROMFSImage:
        assert isinstance(self._image, MemoryImage)
        return self._image


class MemoryImage(MemoryDir, ROMFSImage):
    '''A filesystem built from a tree of mappings (directories), bytes (files), and strings (symbolic link targets).'''
    __slots__ = ()

    def __init__(self: Self, tree: Tree) -> None:
        super().__init__(None, '', tree)

    def read(self: Self, size: int = -1) -> bytes:
        return b''

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        return 0

    def tell(self: Self) -> int:
        return 0

    @property
    def size(self: Self) -> int:
        return 0


LINKED_TREE: Final[Tree] = {
    'dir': {'f': b'data', 'up': '..', 'abs': '/dir/f', 'escape': '../../../dir/f', 'self': '.'},
    'rel': 'dir/f',
    'dirlink': 'dir',
    'chain': 'rel',
    'dangling': 'missing',
    'loop': 'loop',
    'root': '/',
    'through': 'dir/f/x',
}
