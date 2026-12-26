# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format registry objects for frit.

   This module exists as a separate module to avoid import loops between
   components within frit, as some components need to care about the
   registries of other components.'''

import functools

from dataclasses import dataclass
from typing import TYPE_CHECKING
lazy from pathlib import Path, PurePosixPath

from .plugin import PluginKind
from .types.cache import Cache
from .types.format import AutodetectionRegistry, FormatMatch, LiteAutodetectionRegistry

if TYPE_CHECKING:
    from typing import Any, Final, Self

    from .file import FileObjectInfo
    from .file.node import Archive, Container
    from .file.patch.base import PatchFormat, _PatchMeta
    from .rom.base import ROM, _CompoundROMMeta

if TYPE_CHECKING:
    _ROMRegistryBase = AutodetectionRegistry[ROM, _CompoundROMMeta]
else:
    # The ROM types cannot be imported at runtime, as they depend on this module.
    _ROMRegistryBase = AutodetectionRegistry

IGNORED_MEMBER_EXTENSIONS: Final = frozenset({'.txt', '.nfo'})
'''Extensions of archive members that are skipped when scanning an archive, in addition to those of containers and patches.'''


@dataclass(slots=True, frozen=True, kw_only=True, eq=False)
class _ExtensionTables:
    '''The extension data archive_candidates() uses, worked out from the extensions of the ROM, container, and patch registries.

       Instances compare and hash by identity, so that they can identify
       the registry state they were worked out from in cache keys.'''
    rom: frozendict[str, tuple[type[ROM], ...]]
    '''The extensions of the ROM registry the tables were worked out from.'''
    containers: frozendict[str, tuple[type[Container], ...]]
    '''The extensions of the container registry the tables were worked out from.'''
    patches: frozendict[str, tuple[type[PatchFormat], ...]]
    '''The extensions of the patch registry the tables were worked out from.'''
    ignored: frozenset[str]
    '''The lowercased extensions of members that are left out unless a format declares support for them.'''
    supporting: frozendict[str, frozenset[str]]
    '''The IDs of the ROM formats declaring support for each lowercased extension.'''

    @staticmethod
    def build(
        rom: frozendict[str, tuple[type[ROM], ...]],
        containers: frozendict[str, tuple[type[Container], ...]],
        patches: frozendict[str, tuple[type[PatchFormat], ...]],
    ) -> _ExtensionTables:
        '''Work out the tables for the given registry extensions.'''
        supporting: dict[str, set[str]] = {}

        for ext, formats in rom.items():
            supporting.setdefault(ext.lower(), set()).update(f.META.id for f in formats)

        return _ExtensionTables(
            rom=rom,
            containers=containers,
            patches=patches,
            ignored=frozenset(ext.lower() for ext in IGNORED_MEMBER_EXTENSIONS | containers.keys() | patches.keys()),
            supporting=frozendict({ext: frozenset(ids) for ext, ids in supporting.items()}),
        )


_EXTENSION_TABLES: Final[Cache[tuple[int, int, int], _ExtensionTables]] = Cache(maxsize=4)
'''Extension tables by the identities of the registry extensions they were worked out from.

   Registries replace their extensions only when their formats change, so
   tables are worked out again only then. Each entry keeps the extensions
   it was worked out from alive, so their identities cannot be reused by
   other objects while the entry exists.'''


@dataclass(slots=True, frozen=True, kw_only=True)
class _IndexedMember:
    '''An archive member that may be checked against a single-file format, with what archive_candidates() needs about it.'''
    index: int
    '''The position of the member in the archive listing.'''
    member: str
    '''The name of the member.'''
    suffixes: frozenset[str]
    '''Every extension of the member, as given by _suffixes().'''
    excluded: bool
    '''Whether the member is left out unless the format declares support for one of its extensions.'''
    supported: int
    '''The number of ROM formats declaring support for any of the extensions of the member.'''
    depth: int
    '''The number of components in the path of the member.'''


@dataclass(slots=True, frozen=True, kw_only=True)
class _MemberIndex:
    '''The members of an archive, worked out once for every format checked against it.'''
    by_depth: tuple[tuple[int, str], ...]
    '''The position and name of every non-directory member with a path, breadth-first, as checked when ignoring extensions.'''
    scored: tuple[_IndexedMember, ...]
    '''The members with an extension a ROM format declares support for, in the order they are listed.'''


@functools.lru_cache(maxsize=16)
def _index_members(members: tuple[str, ...], tables: _ExtensionTables) -> _MemberIndex:
    '''Index the members of an archive for archive_candidates().

       Results are cached, as every single-file format checked against an
       archive needs the same index, and working it out parses every
       member name.'''
    from .file.node import has_member_path

    by_depth = []
    scored = []

    for index, member in enumerate(members):
        if member.endswith('/') or not has_member_path(member):
            continue

        path = PurePosixPath(member)
        depth = len(path.parts)
        by_depth.append((depth, index, member))
        suffixes = _suffixes(path.name)
        supported = len(frozenset[str]().union(*(tables.supporting.get(suffix, ()) for suffix in suffixes)))

        # Members with an extension that no format declares support for are never checked.
        if not supported:
            continue

        scored.append(_IndexedMember(
            index=index,
            member=member,
            suffixes=suffixes,
            excluded=not path.suffix or not tables.ignored.isdisjoint(suffixes),
            supported=supported,
            depth=depth,
        ))

    return _MemberIndex(
        by_depth=tuple((index, member) for _, index, member in sorted(by_depth, key=lambda x: x[0])),
        scored=tuple(scored),
    )


class ROMAutodetectionRegistry(_ROMRegistryBase):
    '''Autodetection registry for ROM formats.

       When a single-file format with declared extensions is checked
       against an archive, every member that may hold a ROM in the format
       is checked, as described for scan_archive(). The strongest match
       found is used for the format. Formats without declared extensions
       check the archive themselves.'''
    __slots__ = ()

    def match(
        self: Self,
        fmt: type[ROM],
        file: Path | FileObjectInfo,
        *args: Any,
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        '''Check a file against one format, scanning the members of archives for single-file formats.

           Container formats listed in the `skip_container_formats`
           keyword argument are excluded when checking whether the file
           is an archive, as described for frit.core.file.node.get_node().'''
        from .file.node import Archive, DirectoryBase, get_node

        node = get_node(file, skip_container_formats=kwargs.get('skip_container_formats', ())) if isinstance(file, Path) else file.node

        if isinstance(node, DirectoryBase) and not isinstance(node, Archive) and not fmt.whole_set:
            return FormatMatch.NO_MATCH

        if ignore_extensions:
            kwargs['ignore_extensions'] = True

        if not isinstance(node, Archive) or fmt.META.multi_file or not fmt.META.file_extensions:
            return fmt.file_match(file, *args, **kwargs)

        return self.scan_archive(fmt, node, *args, **kwargs)[1]

    def archive_candidates(
        self: Self,
        fmt: type[ROM],
        archive: Archive,
        *,
        ignore_extensions: bool = False,
    ) -> tuple[str, ...]:
        '''Return the members of an archive to check against a single-file format, in the order they are checked.

           Directories are never included. For a format without declared
           extensions, its primary member is the only candidate.

           When `ignore_extensions` is False (the default), members with an
           extension of a registered container or patch format, members with
           one of the IGNORED_MEMBER_EXTENSIONS, and members without an
           extension are left out, unless the format declares support for
           their extension. Members with an extension that no registered
           format declares support for are always left out. Members that
           would have been left out, but are included because the format
           declares support for them, come first. The members are then
           ordered by the number of registered formats that declare support
           for their extension, fewest first, and then breadth-first, so
           that members closer to the root of the archive come first.

           When `ignore_extensions` is True, all non-directory members with
           a path, as described for has_member_path(), are
           included and ordered breadth-first.

           Members that are otherwise equal keep the order they are listed
           in the archive.'''
        return tuple(member for _, member in self._candidates(fmt, archive, ignore_extensions))

    def _candidates(self: Self, fmt: type[ROM], archive: Archive, ignore_extensions: bool) -> tuple[tuple[int, str], ...]:
        '''Return the position in the archive listing and the name of each member archive_candidates() returns.'''
        if not fmt.META.file_extensions:
            member = fmt._primary_member(archive)
            return () if member is None else ((archive.members.index(member), member),)

        index = _index_members(tuple(archive.members), self._extension_tables())

        if ignore_extensions:
            return index.by_depth

        declared = {ext.lower() for ext in fmt.META.file_extensions}
        candidates = [
            ((not member.excluded, member.supported, member.depth), member.index, member.member)
            for member in index.scored
            if not member.excluded or not declared.isdisjoint(member.suffixes)
        ]

        return tuple((idx, member) for _, idx, member in sorted(candidates, key=lambda x: x[0]))

    def _extension_tables(self: Self) -> _ExtensionTables:
        '''Return the extension tables for the current formats of this registry and the container and patch registries.'''
        rom = self.extensions
        containers = CONTAINER_REGISTRY.extensions
        patches = PATCH_REGISTRY.extensions
        key = (id(rom), id(containers), id(patches))
        tables = _EXTENSION_TABLES.get(key)

        if tables is None:
            tables = _ExtensionTables.build(rom, containers, patches)
            _EXTENSION_TABLES[key] = tables

        return tables

    def scan_archive(
        self: Self,
        fmt: type[ROM],
        archive: Archive,
        *args: Any,
        first_listed: bool = False,
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> tuple[str | None, FormatMatch]:
        '''Find the member of an archive that best matches a single-file format.

           The members given by archive_candidates() are checked in order
           with the file_match() method of the format, and the member with
           the strongest match is returned along with that match. If there
           are no members to check, (None, FormatMatch.NO_MATCH) is
           returned.

           If `first_listed` is False (the default), the scan stops at the
           first member that is a FormatMatch.FULL_MATCH (or
           FormatMatch.STRUCTURE_MATCH when `ignore_extensions` is True),
           and members that tie for the strongest match are resolved in
           favor of the one checked first. Otherwise, every member is
           checked, and ties are resolved in favor of the member listed
           first in the archive.'''
        from .file.node import join_archive_member

        best: tuple[str | None, FormatMatch] = (None, FormatMatch.NO_MATCH)
        best_index = len(archive.members)
        stop_match = FormatMatch.STRUCTURE_MATCH if ignore_extensions else FormatMatch.FULL_MATCH
        match_kwargs = dict(kwargs)
        if ignore_extensions:
            match_kwargs['ignore_extensions'] = True

        for index, member in self._candidates(fmt, archive, ignore_extensions):
            match = fmt.file_match(join_archive_member(archive.path, member), *args, **match_kwargs)

            if best[0] is None or match > best[1] or (first_listed and match == best[1] and index < best_index):
                best = (member, match)
                best_index = index

            if match >= stop_match and not first_listed:
                break

        return best


def _suffixes(name: str) -> frozenset[str]:
    '''Return every extension a file name has, lowercased, in the sense of frit.core.util.has_extension().

       These are the parts of the name starting at each dot other than a leading one, so 'Game.p8.PNG' has the
       extensions '.p8.png' and '.png'.'''
    lowered = name.lower()
    return frozenset(lowered[i:] for i in range(1, len(lowered)) if lowered[i] == '.')


CONTAINER_REGISTRY: Final[LiteAutodetectionRegistry[Container]] = LiteAutodetectionRegistry(plugin_kind=PluginKind.CONTAINER)
FORMAT_REGISTRY: Final = ROMAutodetectionRegistry(plugin_kind=PluginKind.ROM)
PATCH_REGISTRY: Final[AutodetectionRegistry[PatchFormat, _PatchMeta]] = AutodetectionRegistry(plugin_kind=PluginKind.PATCH)

__all__: Final = (
    'CONTAINER_REGISTRY',
    'FORMAT_REGISTRY',
    'IGNORED_MEMBER_EXTENSIONS',
    'PATCH_REGISTRY',
    'ROMAutodetectionRegistry',
)
