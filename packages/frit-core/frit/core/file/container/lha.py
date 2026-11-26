# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container plugin for LHA/LZH, LArc, and PMarc archives.'''

from typing import TYPE_CHECKING, Final, Self

from ..node import Archive
from ...types.format import PRIORITY_DIRECTORY
lazy from ..tempfile import SpooledCompressedTempFile

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from pathlib import Path

    from ...types.file import WRBinary

try:
    from frit.native.lhasa._lhasa import extract, is_archive, members, read_prefixes

    class LHA(
        Archive,
        name='LHA archive',
        id='lha',
        aliases=frozenset({'lzh', 'lha-libarchive', 'lzh-libarchive'}),
        file_extensions=frozenset({'.lha', '.lzh', '.lzs', '.pma'}),
        priority=PRIORITY_DIRECTORY,
    ):
        '''Read LHA/LZH, LArc, and PMarc archives through lhasa.'''

        __slots__ = ('__members',)

        def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = frozenset()) -> None:
            super().__init__(path, skip_container_formats=skip_container_formats)
            self.__members = frozendict({name: index for index, name in enumerate(members(self.path))})

        @property
        def members(self: Self) -> Sequence[str]:
            return tuple(self.__members)

        def open_member(self: Self, member: str) -> SpooledCompressedTempFile:
            output = SpooledCompressedTempFile()
            try:
                self.extract_member(member, output)
                output.seek(0)
            except BaseException:
                output.close()
                raise
            return output

        def extract_member(self: Self, member: str, target: WRBinary) -> None:
            extract(self.path, self.__members[member], target)

        def read_member_prefixes(self: Self, members: Sequence[str], size: int, /) -> Mapping[str, bytes]:
            indices = tuple(self.__members[name] for name in members)
            prefixes = read_prefixes(self.path, indices, size)
            return {name: prefixes[index] for name, index in zip(members, indices, strict=True)}

        @classmethod
        def _structure_match(cls: type[LHA], path: Path) -> bool:
            return is_archive(path)
except ImportError:
    pass


#: The formats provided when the lhasa backend is available.
FORMATS: Final = (LHA,) if 'LHA' in globals() else ()
