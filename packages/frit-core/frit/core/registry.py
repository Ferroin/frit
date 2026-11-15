# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format registry objects for frit.

   This module exists as a separate module to avoid import loops between
   components within frit, as some components need to care about the
   registries of other components.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.types.format',
    'frit.core.util',
    'pathlib',
    'typing',
)

from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from .types.format import AutodetectionRegistry, FormatMatch, LiteAutodetectionRegistry
from .util import has_extension

if TYPE_CHECKING:
    from collections.abc import Collection
    from typing import Any, Final, Self

    from .file import FileObjectInfo
    from .file.node import Archive, Container
    from .file.patch.base import CreatablePatch, Patch
    from .rom.base import ROM, _CompoundROMMeta

if TYPE_CHECKING:
    _ROMRegistryBase = AutodetectionRegistry[ROM, _CompoundROMMeta]
else:
    # The ROM types cannot be imported at runtime, as they depend on this module.
    _ROMRegistryBase = AutodetectionRegistry

IGNORED_MEMBER_EXTENSIONS: Final = frozenset({'.txt', '.nfo'})
'''Extensions of archive members that are skipped when scanning an archive, in addition to those of containers and patches.'''


class ROMAutodetectionRegistry(_ROMRegistryBase):
    '''Autodetection registry for ROM formats.

       Formats that may consist of more than one file (those with
       `META.multi_file` set) are checked before all other formats,
       which are then checked in the usual priority order.

       Formats that consist of a single file cannot be matched against
       an archive as a whole. When such a format is checked against an
       archive, every member of the archive that may hold a ROM in the
       format is checked instead, as described for scan_archive(), and
       the strongest match found is used for the format.'''
    __slots__ = ()

    def _detection_order(self: Self) -> list[type[ROM]]:
        return sorted(self._formats.values(), key=lambda x: (not x.META.multi_file, x.META.priority))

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
        archive = _archive(file, kwargs.get('skip_container_formats', ()))

        if ignore_extensions:
            kwargs['ignore_extensions'] = True

        if archive is None or fmt.META.multi_file:
            return fmt.file_match(file, *args, **kwargs)

        return self.scan_archive(fmt, archive, *args, **kwargs)[1]

    def archive_candidates(
        self: Self,
        fmt: type[ROM],
        archive: Archive,
        *,
        ignore_extensions: bool = False,
    ) -> tuple[str, ...]:
        '''Return the members of an archive to check against a single-file format, in the order they are checked.

           Directories are never included.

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

           When `ignore_extensions` is True, all non-directory members are
           included and ordered breadth-first.

           Members that are otherwise equal keep the order they are listed
           in the archive.'''
        if ignore_extensions:
            by_depth = [
                (len(PurePosixPath(member).parts), member)
                for member in archive.members
                if not member.endswith('/')
            ]
            return tuple(member for _, member in sorted(by_depth, key=lambda x: x[0]))

        ignored = IGNORED_MEMBER_EXTENSIONS | CONTAINER_REGISTRY.extensions.keys() | PATCH_REGISTRY.extensions.keys()
        candidates = []

        for member in archive.members:
            if member.endswith('/'):
                continue

            path = PurePosixPath(member)
            declared = has_extension(path.name, fmt.META.file_extensions)
            excluded = not path.suffix or has_extension(path.name, ignored)

            if excluded and not declared:
                continue

            supported = sum(1 for f in self._formats.values() if has_extension(path.name, f.META.file_extensions))

            if not supported:
                continue

            candidates.append(((not excluded, supported, len(path.parts)), member))

        return tuple(member for _, member in sorted(candidates, key=lambda x: x[0]))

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
        members = archive.members
        best: tuple[str | None, FormatMatch] = (None, FormatMatch.NO_MATCH)
        best_index = len(members)
        stop_match = FormatMatch.STRUCTURE_MATCH if ignore_extensions else FormatMatch.FULL_MATCH
        match_kwargs = dict(kwargs)
        if ignore_extensions:
            match_kwargs['ignore_extensions'] = True

        for member in self.archive_candidates(fmt, archive, ignore_extensions=ignore_extensions):
            match = fmt.file_match(archive.path / member, *args, **match_kwargs)
            index = members.index(member)

            if best[0] is None or match > best[1] or (first_listed and match == best[1] and index < best_index):
                best = (member, match)
                best_index = index

            if match >= stop_match and not first_listed:
                break

        return best


def _archive(file: Path | FileObjectInfo, skip_container_formats: Collection[str] = ()) -> Archive | None:
    '''Return the archive a path refers to as a whole, or None if it does not refer to one.'''
    # Imported here because frit.core.file depends on this module.
    from .file.node import Archive, get_node

    node = get_node(file, skip_container_formats=skip_container_formats) if isinstance(file, Path) else file.node

    return node if isinstance(node, Archive) else None


CONTAINER_REGISTRY: Final[LiteAutodetectionRegistry[Container]] = LiteAutodetectionRegistry()
FORMAT_REGISTRY: Final = ROMAutodetectionRegistry()
PATCH_REGISTRY: Final[LiteAutodetectionRegistry[CreatablePatch | Patch]] = LiteAutodetectionRegistry()

__all__: Final = (
    'CONTAINER_REGISTRY',
    'FORMAT_REGISTRY',
    'IGNORED_MEMBER_EXTENSIONS',
    'PATCH_REGISTRY',
    'ROMAutodetectionRegistry',
)
