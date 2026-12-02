# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container plugin for LHA/LZH, LArc, and PMarc archives.

   Self-extracting archives are read by the read-only LHASFX class.'''

from typing import TYPE_CHECKING, Final, Self

from ._sfx import SFXArchive
from ..node import Archive
from ...types.format import PRIORITY_DIRECTORY
lazy from ..expansion import check_expanded_size
lazy from ..tempfile import SpooledCompressedTempFile

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from pathlib import Path

    from ...types.file import WRBinary

try:
    from frit.native.lhasa import extract, is_archive, members, read_prefixes

    class _LHAReader(Archive, base=True):
        '''Read LHA/LZH, LArc, and PMarc archives through lhasa.

           Like lhasa, archives are read from the first member header found
           within the first 256 KiB of the file, skipping the stub of a
           self-extracting archive.'''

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
            extract(self.path, self.__members[member], target, check_size=check_expanded_size)

        def read_member_prefixes(self: Self, members: Sequence[str], size: int, /) -> Mapping[str, bytes]:
            indices = tuple(self.__members[name] for name in members)
            prefixes = read_prefixes(self.path, indices, size, check_size=check_expanded_size)
            return {name: prefixes[index] for name, index in zip(members, indices, strict=True)}

    class LHA(
        _LHAReader,
        name='LHA archive',
        id='lha',
        aliases=frozenset({'lzh', 'lha-libarchive', 'lzh-libarchive'}),
        file_extensions=frozenset({'.lha', '.lzh', '.lzs', '.pma'}),
        priority=PRIORITY_DIRECTORY,
    ):
        '''Read LHA/LZH, LArc, and PMarc archives through lhasa.'''

        __slots__ = ()

        @classmethod
        def _structure_match(cls: type[LHA], path: Path) -> bool:
            return is_archive(path)

    class LHASFX(
        SFXArchive, _LHAReader,
        name='self-extracting LHA archive',
        id='lha-sfx',
        file_extensions=frozenset({'.exe'}),
        priority=PRIORITY_DIRECTORY,
    ):
        '''Read self-extracting LHA/LZH, LArc, and PMarc archives through lhasa.

           The file must start with a valid executable header, as described
           in frit.core.file.container._sfx.'''

        __slots__ = ()

        @classmethod
        def _archive_match(cls: type[LHASFX], path: Path) -> bool:
            return is_archive(path)
except ImportError:
    pass


#: The formats provided when the lhasa backend is available.
FORMATS: Final = (LHA, LHASFX) if 'LHA' in globals() else ()
