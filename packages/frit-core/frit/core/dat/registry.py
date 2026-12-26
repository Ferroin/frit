# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format registry for ROM database files.'''

from typing import TYPE_CHECKING
lazy from itertools import batched
lazy from pathlib import Path

from frit.core.plugin import PluginKind
from frit.core.types.format import FormatMatch, LiteAutodetectionRegistry
lazy from frit.core.file.node import has_member_path, join_archive_member
lazy from frit.core.types.exceptions import FRITException
lazy from frit.core.util import path_fingerprint

lazy from .base import FileDatabase, _share_probe_prefixes, _use_archive_probe

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any, Final, Self

    from frit.core.file.node import Archive, ArchiveMemberFile
    from frit.core.util import PathDependency

    from .base import _ArchiveProbe

if TYPE_CHECKING:
    _RegistryBase = LiteAutodetectionRegistry[FileDatabase]
else:
    # Avoid forcing the lazy FileDatabase import when constructing the base class.
    _RegistryBase = LiteAutodetectionRegistry

_ARCHIVE_BATCH_SIZE: Final = 16

MINIMUM_MATCH: Final = FormatMatch.STRUCTURE_MATCH
'''The weakest format match for which a file is loaded as a ROM database when scanning.'''


class DatabaseRegistry(_RegistryBase):
    '''Autodetection registry for ROM database file formats.'''
    __slots__ = ()

    def detect_format(self: Self, /, *args: Any, **kwargs: Any) -> list[tuple[type[FileDatabase], FormatMatch]]:
        '''Detect a DAT format, sharing the initial read across base DAT probes.'''
        with _share_probe_prefixes():
            return super().detect_format(*args, **kwargs)

    def best_format(self: Self, *args: Any, **kwargs: Any) -> type[FileDatabase] | None:
        '''Return the format a file is best loaded as, or None if no format matches it at least as well as MINIMUM_MATCH.

           The arguments are passed on to detect_format(). If more than one
           format matches equally well at the same priority, the one with
           the lexically first canonical ID is used, so that the choice
           does not depend on plugin load order.'''
        matches = self.detect_format(*args, **kwargs)

        return min((f for f, _ in matches), key=lambda f: f.META.id) if matches and matches[0][1] >= MINIMUM_MATCH else None

    def scan_archive(self: Self, archive: Archive, /, **kwargs: Any) -> tuple[tuple[str, type[FileDatabase]], ...]:
        '''Find the members of an archive that hold ROM databases.

           Every member that is not a directory is checked with
           best_format(), passing on `kwargs`, and the members that match a
           format are returned with that format, in the order they are
           listed in the archive. Members without a path, as described for
           has_member_path(), and those with a path that refers to a
           different member, as described for Archive.member_name(), are
           left out, as checking them would check the archive itself or
           that member again.'''
        ret = []
        members = tuple(
            member for member in archive.members
            if not member.endswith('/') and has_member_path(member)
            and archive.member_name(join_archive_member(archive.path, member)) == member
        )
        if len(members) != len(set(members)):
            # A name can resolve to different entries on a forward-only reader.
            matches = ((member, self.best_format(join_archive_member(archive.path, member), **kwargs)) for member in members)
            return tuple((member, fmt) for member, fmt in matches if fmt is not None)

        for group in batched(members, _ARCHIVE_BATCH_SIZE):
            with _use_archive_probe(_archive_probe(archive, group)):
                for member in group:
                    fmt = self.best_format(join_archive_member(archive.path, member), **kwargs)
                    if fmt is not None:
                        ret.append((member, fmt))
        return tuple(ret)


def _archive_probe(archive: Archive, members: tuple[str, ...], /) -> _ArchiveProbe:
    '''Read the group only when its first uncached base probe needs bytes.'''
    wanted = tuple(
        member for member in members
        if not Path(member).is_absolute() and '..' not in Path(member).parts and str(Path(member)) == member
    )
    archive_path = archive.path
    size = FileDatabase.PROBE_SIZE
    prefixes: tuple[Mapping[str, bytes], PathDependency] | None = None

    def read(node: ArchiveMemberFile, count: int) -> tuple[bytes, PathDependency] | None:
        nonlocal prefixes
        member = node.member_path
        if node.archive.path != archive_path or type(node.archive) is not type(archive) or member not in wanted or count > size:
            return None
        if prefixes is None:
            fingerprint = path_fingerprint(archive_path)
            try:
                heads = archive.read_member_prefixes(wanted, size)
            except (FRITException, OSError, ValueError, KeyError):
                heads = None
            if heads is None or path_fingerprint(archive_path) != fingerprint:
                heads = {}
            prefixes = heads, (archive_path, fingerprint)

        heads, dependency = prefixes
        head = heads.get(member)
        return None if head is None or path_fingerprint(archive_path) != dependency[1] else (head[:count], dependency)

    return read


DATABASE_REGISTRY: Final = DatabaseRegistry(plugin_kind=PluginKind.DAT)

__all__: Final = (
    'DATABASE_REGISTRY',
    'MINIMUM_MATCH',
    'DatabaseRegistry',
)
