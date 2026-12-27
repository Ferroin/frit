# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container plugin for LHA/LZH, LArc, and PMarc archives.

   Self-extracting archives are read by the read-only LHASFX class.'''

from contextlib import contextmanager
from typing import TYPE_CHECKING, Final, Self

from ._sfx import SFXArchive
from ..node import Archive
from ...types.format import PRIORITY_DIRECTORY
lazy from ..exceptions import ContainerError
lazy from ..expansion import check_expanded_size
lazy from ..tempfile import SpooledCompressedTempFile
lazy from ...util import open_shared

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
    from pathlib import Path

    from ...types.file import WRBinary

_is_archive: Callable[[Path], bool] | None
try:
    from frit.native.lhasa import ArchiveError, extract, is_archive, members, read_prefixes
except ImportError:
    _is_archive = None
else:
    _is_archive = is_archive

_IS_ARCHIVE: Final = _is_archive


@contextmanager
def _container_errors() -> Iterator[None]:
    '''Raise the errors reported by lhasa as ContainerError.'''
    try:
        yield
    except ArchiveError as exc:
        raise ContainerError(str(exc)) from exc


def _header_match(path: Path) -> bool:
    '''Recognize a member header at the start of a plain LHA, LArc, or PMarc archive.'''
    try:
        with open_shared(path) as source:
            prefix = source.read(32)
            if len(prefix) < 22:
                return False
            method = prefix[2:7]
            if not (
                method.startswith((b'-lh', b'-pm')) and method.endswith(b'-') and method != b'-pms-'
                or method in (b'-lz4-', b'-lz5-', b'-lzs-')
            ):
                return False

            level = prefix[20]
            if level in (0, 1):
                size = prefix[0]
                if size < (22 if level == 0 else 25) + prefix[21]:
                    return False
                source.seek(2)
                header = source.read(size)
                return len(header) == size and sum(header) & 0xff == prefix[1]

            size = int.from_bytes(prefix[:2], 'little')
            if level == 2:
                # OS-9/68k puts the length after the size field in that field.
                return size >= 26 and source.seek(0, 2) >= size + (prefix[23:24] == b'K')
            if level == 3 and size == 4 and len(prefix) == 32:
                size = int.from_bytes(prefix[24:28], 'little')
                return 32 <= size <= min(1024 * 1024, source.seek(0, 2))
    except OSError:
        return False
    return False


class _LHAReader(Archive, base=True):
    '''Read LHA/LZH, LArc, and PMarc archives through lhasa.

       Like lhasa, archives are read from the first member header found
       within the first 256 KiB of the file, skipping the stub of a
       self-extracting archive.'''

    __slots__ = ('__members',)

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = frozenset()) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)
        if _IS_ARCHIVE is None:
            raise RuntimeError('Install frit-core[lha] to read this archive')
        with _container_errors():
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
        with _container_errors():
            extract(self.path, self.__members[member], target, check_size=check_expanded_size)

    def read_member_prefixes(self: Self, members: Sequence[str], size: int, /) -> Mapping[str, bytes]:
        indices = tuple(self.__members[name] for name in members)
        with _container_errors():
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
        return _IS_ARCHIVE(path) if _IS_ARCHIVE is not None else _header_match(path)


if _IS_ARCHIVE is not None:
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
            return _IS_ARCHIVE is not None and _IS_ARCHIVE(path)


FORMATS: Final = (LHA, LHASFX) if _IS_ARCHIVE is not None else (LHA,)
