# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared access to the virtual root of a ROM's named filesystem parts.'''

from __future__ import annotations

__lazy_modules__: Final = ('frit.core.rom.base', 'typing')

from typing import TYPE_CHECKING

from ..base import ROMFSDir, ROMFSFile, ROMFSImage

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Final

    from ..base import ROM


def resolve_path(rom: ROM, path: str) -> tuple[str, ROMFSDir | ROMFSFile | Mapping[str, ROMFSDir]]:
    '''Resolve a POSIX path beneath the virtual root, retaining directory lookup semantics.'''
    root = {name: part for name, part in rom.items() if isinstance(part, ROMFSImage)}
    stack: list[tuple[str, ROMFSDir | ROMFSFile | Mapping[str, ROMFSDir]]] = [('/', root)]
    for component in path.split('/'):
        if not component:
            continue
        node = stack[-1][1]
        if isinstance(node, ROMFSFile):
            raise ValueError(f'Not a directory: {stack[-1][0]}')
        if component == '.':
            continue
        if component == '..':
            if len(stack) == 1:
                raise ValueError('Path escapes the ROM filesystem root')
            stack.pop()
            continue
        children = node.children if isinstance(node, ROMFSDir) else node
        try:
            stack.append((component, children[component]))
        except KeyError as error:
            raise ValueError(f'No such ROM path: {path}') from error
    if path.endswith('/') and isinstance(stack[-1][1], ROMFSFile):
        raise ValueError(f'Not a directory: {path}')
    return stack[-1]


def list_entries(name: str, entry: ROMFSDir | ROMFSFile | Mapping[str, ROMFSDir]) -> list[dict[str, str]]:
    '''List immediate children, or the file itself, using names from their containing directory.'''
    if isinstance(entry, ROMFSFile):
        entries: Mapping[str, ROMFSDir | ROMFSFile] = {name: entry}
    else:
        entries = entry.children if isinstance(entry, ROMFSDir) else entry
    return [{'name': key, 'type': 'directory' if isinstance(value, ROMFSDir) else 'file'} for key, value in entries.items()]


def stat_entry(name: str, entry: ROMFSDir | ROMFSFile | Mapping[str, ROMFSDir]) -> dict[str, object]:
    '''Report recorded metadata, with null for unknown directory sizes.'''
    metadata = dict(entry.metadata) if isinstance(entry, (ROMFSDir, ROMFSFile)) else {}
    metadata.update(name=name, type='file' if isinstance(entry, ROMFSFile) else 'directory',
                    size=metadata.get('size', entry.size if isinstance(entry, ROMFSFile) else None))
    return metadata
