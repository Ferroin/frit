# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container class for ZIP archives.'''

from __future__ import annotations

import zipfile

from typing import TYPE_CHECKING, Any, Self

from .base import Archive, WritableContainer
from ...util import copy_file_data

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from ...types.file import ROBinary, WRBinary


class Zip(
    Archive, WritableContainer,
    name='ZIP archive',
    id='zip',
    file_extensions=frozenset({
        '.zip',
    }),
):
    '''Container class for handling of ZIP archive files.'''
    __slots__ = (
        '__zip_ref',
    )

    def __init__(self: Self, path: Path, member: str | None = None, *args: Any) -> None:
        self.__zip_ref = zipfile.ZipFile(self.path, mode='r')

        super().__init__(path, member, *args)

    def _list_members(self: Self) -> Sequence[str]:
        return self.__zip_ref.namelist()

    def extract_member(self: Self, member: str, target: WRBinary) -> None:
        with self.__zip_ref.open(member, mode='r') as zf:
            copy_file_data(zf, target)

    @classmethod
    def create(cls: type[WritableContainer], source: ROBinary, filename: str, target: Path) -> None:
        with zipfile.ZipFile(
            target,
            mode='w',
            compression=zipfile.ZIP_DEFLATED,
        ) as container:
            with container.open(
                filename,
                mode='w',
            ) as f:
                copy_file_data(source, f)

    @classmethod
    def _structure_match(cls: type[Zip], path: Path) -> bool:
        return zipfile.is_zipfile(path)
