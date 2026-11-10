# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Libarchive handling code for frit.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'dataclasses',
    'frit.core.file.node',
    'frit.core.file.tempfile',
    'frit.core.util',
    'libarchive',
    'typing',
)

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, BinaryIO, ClassVar, Final, Self, cast

import libarchive

from ..node import Archive, _ContainerMeta
from ..tempfile import SpooledCompressedTempFile
from ...util import copy_file_data

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from ...types.file import ROBinaryFile, WRBinary


@dataclass(kw_only=True, frozen=True, slots=True)
class _LibArchiveMeta(_ContainerMeta):
    libarchive_format: str


@dataclass(kw_only=True, frozen=True, slots=True)
class _Handle:
    '''An open archive file together with the libarchive reader using it.'''
    file: BinaryIO
    archive: libarchive.SeekableArchive


class LibArchive(
    Archive,
    base=True,
):
    '''Base class for libarchive-based container plugins.'''
    __slots__ = (
        '__members',
    )
    META: ClassVar[_LibArchiveMeta]

    def __init__(self: Self, path: Path, *args: Any) -> None:
        super().__init__(path, *args)

        with self._handle() as handle:
            self.__members = tuple(x.pathname for x in cast(_Handle, handle).archive)

    def _open_handle(self: Self) -> _Handle:
        file = self.path.open('rb')

        try:
            return _Handle(file=file, archive=libarchive.SeekableArchive(file, format=self.META.libarchive_format))
        except BaseException:
            file.close()
            raise

    @staticmethod
    def _close_handle(handle: object) -> None:
        h = cast(_Handle, handle)

        try:
            h.archive.close()
        finally:
            h.file.close()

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
            archive = cast(_Handle, handle).archive
            entry = archive.getentry(member)

            if entry.header_position == archive.header_position:
                # SeekableArchive.seek() treats the current entry as already
                # positioned even when its data has been consumed, so rewind and
                # advance to the entry's header again the same way it does for
                # backward seeks.
                archive.reopen()

                for current in libarchive.Archive.__iter__(archive):
                    if current.header_position == entry.header_position:
                        break
                else:
                    raise RuntimeError(f'Archive entry {member} not found while rewinding {self.path}')

            stream = archive.readstream(member)

            try:
                copy_file_data(stream, target)
            finally:
                # An open stream defers closing the archive, so it MUST be closed here.
                stream.close()

    @classmethod
    def _structure_match(cls: type[LibArchive], path: Path) -> bool:
        return cast(bool, libarchive.is_archive(str(path), formats=(cls.META.libarchive_format,)))
