# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Base class for libarchive-based container plugins.'''

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar, Self, cast

import libarchive

from ..base import Archive, _ContainerMeta
from ....util import copy_file_data

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from ....types.file import WRBinary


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

    def __init__(self: Self, path: Path, member: str | None = None, *args: Any) -> None:
        self.__file = path.open('rb')
        self.__archive = libarchive.SeekableArchive(self.__file, format=self.META.libarchive_format)

        super().__init__(path, member, *args)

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
        libarchive_format: str,
    ) -> None:
        super().__init_subclass__(
            meta=meta,
            base=base,
            name=name,
            id=id,
            aliases=aliases,
            file_extensions=file_extensions,
            libarchive_format=libarchive_format,
        )

    def extract_member(self: Self, member: str, target: WRBinary) -> None:
        copy_file_data(self.__archive.readstream(member), target)

    def _list_members(self: Self) -> Sequence[str]:
        return [x.pathname for x in self.__archive]

    @classmethod
    def _structure_match(cls: type[LibArchive], path: Path) -> bool:
        return cast(bool, libarchive.is_archive(path, formats=(cls.META.libarchive_format,)))
