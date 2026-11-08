# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Libarchive handling code for frit.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'dataclasses',
    'frit.file.node',
    'frit.file.tempfile',
    'frit.util',
    'libarchive',
    'typing',
)

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar, Final, Self, cast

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


class LibArchive(
    Archive,
    base=True,
):
    '''Base class for libarchive-based container plugins.'''
    __slots__ = (
        '__archive',
        '__file',
    )
    META: ClassVar[_LibArchiveMeta]

    def __init__(self: Self, path: Path, *args: Any) -> None:
        self.__file = path.open('rb')

        try:
            self.__archive = libarchive.SeekableArchive(self.__file, format=self.META.libarchive_format)
            super().__init__(path, *args)
        except BaseException:
            self.__file.close()
            raise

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
        return tuple(x.pathname for x in self.__archive)

    def open_member(self: Self, member: str) -> ROBinaryFile:
        ret = SpooledCompressedTempFile()
        copy_file_data(self.__archive.readstream(member), ret)
        ret.seek(0, 0)

        return ret

    def extract_member(self: Self, member: str, target: WRBinary) -> None:
        copy_file_data(self.__archive.readstream(member), target)

    @classmethod
    def _structure_match(cls: type[LibArchive], path: Path) -> bool:
        return cast(bool, libarchive.is_archive(str(path), formats=(cls.META.libarchive_format,)))
