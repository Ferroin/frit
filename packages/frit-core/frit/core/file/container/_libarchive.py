# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Libarchive handling code for frit.

   libarchive is used through the optional frit.native.archive package.
   Importing this module raises ImportError when it is not installed.'''

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar, Self, cast

# This import is intentionally not lazy: frit.native.archive is optional, and its absence MUST be reported when this
# module is imported so that the libarchive-based container classes are not registered without it.
from frit.native.archive import ArchiveReader, is_archive

from ..node import Archive, _ContainerMeta
lazy from ..tempfile import SpooledCompressedTempFile
lazy from ...util import copy_file_data

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from pathlib import Path

    from ...types.file import ROBinary, ROBinaryFile, WRBinary


@dataclass(kw_only=True, frozen=True, slots=True)
class _LibArchiveMeta(_ContainerMeta):
    libarchive_format: str


class LibArchive(
    Archive,
    base=True,
):
    '''Base class for libarchive-based container plugins.'''
    __slots__ = (
        '__members',
    )
    META: ClassVar[_LibArchiveMeta]

    def __init__(self: Self, path: Path, *args: Any, skip_container_formats: Collection[str] = frozenset()) -> None:
        super().__init__(path, *args, skip_container_formats=skip_container_formats)

        with self._handle() as handle:
            self.__members = tuple(x.pathname for x in cast(ArchiveReader, handle))

    def _open_handle(self: Self) -> ArchiveReader:
        return ArchiveReader(self.path, formats=(self.META.libarchive_format,))

    @staticmethod
    def _close_handle(handle: object) -> None:
        cast(ArchiveReader, handle).close()

    @classmethod
    def __init_subclass__(
        cls: type[LibArchive],
        /, *,
        meta: type[_LibArchiveMeta] = _LibArchiveMeta,
        base: bool = False,
        name: str | None = None,
        id: str | None = None,
        aliases: frozenset[str] = frozenset(),
        file_extensions: frozenset[str] = frozenset(),
        priority: int = -1,
        libarchive_format: str,
    ) -> None:
        super().__init_subclass__(
            meta=meta,
            base=base,
            name=name,
            id=id,
            aliases=aliases,
            file_extensions=file_extensions,
            priority=priority,
            libarchive_format=libarchive_format,
        )

    @property
    def members(self: Self) -> Sequence[str]:
        return self.__members

    def open_member(self: Self, member: str) -> ROBinaryFile:
        ret = SpooledCompressedTempFile()

        try:
            self.extract_member(member, ret)
            ret.seek(0, 0)
        except BaseException:
            ret.close()
            raise

        return ret

    def extract_member(self: Self, member: str, target: WRBinary) -> None:
        with self._handle() as handle:
            reader = cast(ArchiveReader, handle)
            # The reader rereads the archive as needed to reach members that precede its current position.
            reader.seek_entry(member)
            # A reader is a forward-only stream of the data of its current entry, which copy_file_data() supports.
            copy_file_data(cast('ROBinary', reader), target)

    def read_member_prefixes(self: Self, members: Sequence[str], size: int, /) -> Mapping[str, bytes]:
        prefixes = {}
        with self._handle() as handle:
            reader = cast(ArchiveReader, handle)
            for member in members:
                reader.seek_entry(member)
                prefixes[member] = reader.read(size)
                # Consume the rest so a late read or checksum error is
                # reported as it is when opening the whole member.
                while reader.read(65536):
                    pass
        return prefixes

    @classmethod
    def _structure_match(cls: type[LibArchive], path: Path) -> bool:
        return is_archive(path, formats=(cls.META.libarchive_format,))
