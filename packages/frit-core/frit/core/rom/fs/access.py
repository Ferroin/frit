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


# Maximum number of symbolic links followed while resolving one path, as with Linux.
MAX_SYMLINKS: Final = 40

type Node = ROMFSDir | ROMFSFile | Mapping[str, ROMFSDir]
type Stack = list[tuple[str, Node]]


def symlink_target(entry: Node) -> str | None:
    '''Return the target of a symbolic link, as recorded in `symlink_target` file metadata, or None for other entries.'''
    target = entry.metadata.get('symlink_target') if isinstance(entry, ROMFSFile) else None
    return target if isinstance(target, str) else None


def resolve_path(rom: ROM, path: str, *, follow: bool = True) -> tuple[str, Node]:
    '''Resolve a POSIX path beneath the virtual root, retaining directory lookup semantics.

       Symbolic links in intermediate components are always followed, and a final
       one is followed if `follow` is set or the path ends with `/`. See `follow_link`.'''
    return resolve_entries(rom, path, follow=follow)[-1]


def resolve_entries(rom: ROM, path: str, *, follow: bool = True) -> Stack:
    '''Resolve a path like `resolve_path`, returning every entry leading to it from the virtual root.'''
    root = {name: part for name, part in rom.items() if isinstance(part, ROMFSImage)}
    return _walk([('/', root)], path, follow=follow)


def follow_link(stack: Stack) -> Stack:
    '''Resolve the symbolic link at the end of `stack`, the path of entries leading to it from the virtual root.

       Targets are confined to the filesystem containing the link, as if it were the
       root directory: absolute targets start from it, and `..` stops at it. Raises
       ValueError for dangling links and after MAX_SYMLINKS links.'''
    return _walk(stack, '', follow=True)


def _walk(stack: Stack, path: str, *, follow: bool) -> Stack:
    stack = list(stack)
    # Components still to be resolved, last first, flagged if they come from a link target.
    pending = [(component, False) for component in reversed(path.split('/'))]
    links = 0
    while True:
        target = symlink_target(stack[-1][1])
        if target is not None and (pending or follow):
            links += 1
            if links > MAX_SYMLINKS:
                raise ValueError(f'Too many levels of symbolic links: {path or stack[-1][0]}')
            stack.pop()
            if target.startswith('/'):
                del stack[2:]
            pending.extend((component, True) for component in reversed(target.split('/')))
            continue
        if not pending:
            break
        component, linked = pending.pop()
        if not component or component == '.':
            if component and isinstance(stack[-1][1], ROMFSFile):
                raise ValueError(f'Not a directory: {stack[-1][0]}')
            continue
        node = stack[-1][1]
        if isinstance(node, ROMFSFile):
            raise ValueError(f'Not a directory: {stack[-1][0]}')
        if component == '..':
            if linked and len(stack) <= 2:
                continue
            if len(stack) == 1:
                raise ValueError('Path escapes the ROM filesystem root')
            stack.pop()
            continue
        children = node.children if isinstance(node, ROMFSDir) else node
        try:
            stack.append((component, children[component]))
        except KeyError as error:
            raise ValueError(f'Dangling symbolic link: {component}' if linked else f'No such ROM path: {path}') from error
    if path.endswith('/') and isinstance(stack[-1][1], ROMFSFile):
        raise ValueError(f'Not a directory: {path}')
    return stack


def list_entries(name: str, entry: Node) -> list[dict[str, str]]:
    '''List immediate children, or the file itself, using names from their containing directory.

       Symbolic links have the type `symlink` and a `target`.'''
    if isinstance(entry, ROMFSFile):
        entries: Mapping[str, ROMFSDir | ROMFSFile] = {name: entry}
    else:
        entries = entry.children if isinstance(entry, ROMFSDir) else entry
    return [_describe(key, value) for key, value in entries.items()]


def _describe(name: str, entry: Node) -> dict[str, str]:
    target = symlink_target(entry)
    if target is not None:
        return {'name': name, 'type': 'symlink', 'target': target}
    return {'name': name, 'type': 'file' if isinstance(entry, ROMFSFile) else 'directory'}


def stat_entry(name: str, entry: Node) -> dict[str, object]:
    '''Report recorded metadata, with null for unknown directory sizes.

       Symbolic links have the type `symlink`, and their target is reported as `target`.
       Files held in metadata, such as `resource_fork`, are reported as their size, under a `_size` suffix.'''
    metadata = dict(entry.metadata) if isinstance(entry, (ROMFSDir, ROMFSFile)) else {}
    metadata.pop('symlink_target', None)
    # Files in metadata, such as resource forks, are reported by size.
    for key, value in tuple(metadata.items()):
        if isinstance(value, ROMFSFile):
            del metadata[key]
            metadata[f'{key}_size'] = value.size
    metadata.update(_describe(name, entry))
    metadata['size'] = metadata.get('size', entry.size if isinstance(entry, ROMFSFile) else None)
    return metadata
