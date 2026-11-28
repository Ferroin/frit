# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container plugins for RAR files using rars or rarfile.'''

from io import BytesIO
from threading import Lock
from typing import TYPE_CHECKING, Final, Self, cast

lazy import rarfile

from ..node import Archive
from ...types.format import PRIORITY_DIRECTORY, PRIORITY_EXTENSION, PRIORITY_STEP
lazy from ..sequential import SpooledSequentialFile
lazy from ...types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from pathlib import Path

    from .. import FileObjectInfo
    from ...types.file import ROBinaryFile

#: The signatures of RAR 1.5 to 4.x and RAR 5.0 archives.
_SIGNATURES: Final = (b'Rar!\x1a\x07\x00', b'Rar!\x1a\x07\x01\x00')
_TOOLS_LOCK: Final = Lock()
_tools_available: bool | None = None


def _have_tools() -> bool:
    '''Indicate whether rarfile can find an external command to read RAR archives with.

       The commands are only looked for on the first call, and the result
       is reused by later calls.'''
    global _tools_available

    if (available := _tools_available) is not None:
        return available

    # rarfile is imported before the lock is taken, so that no import lock is waited for while holding it.
    setup = rarfile.tool_setup
    error = rarfile.RarCannotExec

    with _TOOLS_LOCK:
        if (available := _tools_available) is None:
            try:
                setup()
            except error:
                available = False
            else:
                available = True

            _tools_available = available

    return available


class RAR(
    Archive,
    name='RAR archive',
    id='rar',
    file_extensions=frozenset({
        '.rar',
    }),
    priority=PRIORITY_EXTENSION,
):
    '''Container class for handling of RAR archive files.

       Files are only detected as RAR archives when rarfile can find an
       external command to read them with.'''
    __slots__ = (
        '__members',
    )

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = frozenset()) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        with self._handle() as handle:
            self.__members = tuple(cast(list[str], cast(rarfile.RarFile, handle).namelist()))

    def _open_handle(self: Self) -> rarfile.RarFile:
        return rarfile.RarFile(self.path, mode='r', errors='strict')

    @staticmethod
    def _close_handle(handle: object) -> None:
        cast(rarfile.RarFile, handle).close()

    @property
    def members(self: Self) -> Sequence[str]:
        return self.__members

    def open_member(self: Self, member: str) -> ROBinaryFile:
        # Member streams decompress again from the start to seek backwards, so they are wrapped to only be read sequentially.
        with self._handle() as handle:
            archive = cast(rarfile.RarFile, handle)
            stream = cast('ROBinaryFile', archive.open(member, mode='r'))
            return SpooledSequentialFile(stream, cast(int, archive.getinfo(member).file_size))

    def member_recorded_size(self: Self, member: str) -> int | None:
        with self._handle() as handle:
            return cast(int, cast(rarfile.RarFile, handle).getinfo(member).file_size)

    @classmethod
    def _match_format(
        cls: type[RAR],
        file: Path | FileObjectInfo,
        *,
        ignore_extensions: bool = False,
    ) -> FormatMatch:
        match = super()._match_format(file, ignore_extensions=ignore_extensions)

        # A file matching only by name is not a RAR archive when the archive could not be read anyway.
        return FormatMatch.NO_MATCH if match is FormatMatch.EXTENSION_MATCH and not _have_tools() else match

    @classmethod
    def _structure_match(cls: type[RAR], path: Path) -> bool:
        try:
            with path.open('rb') as file:
                signature = file.read(len(_SIGNATURES[1]))
        except OSError:
            return False

        return signature.startswith(_SIGNATURES) and _have_tools()


class _MemberFile(BytesIO):
    '''An independent member stream returned by the rars backend.'''

    __slots__ = ('name',)

    def __init__(self: Self, name: str, contents: bytes) -> None:
        super().__init__(contents)
        self.name = name


try:
    import rars

    class RarsRAR(
        Archive,
        name='RAR archive',
        id='rar-rars',
        aliases=frozenset({'rar-libarchive'}),
        file_extensions=frozenset({'.rar'}),
        # Preferred to the other archive formats, including rar, which needs external tools.
        priority=PRIORITY_DIRECTORY - 2 * PRIORITY_STEP,
    ):
        '''Read RAR archives through rars.'''

        __slots__ = ('__members',)

        def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = frozenset()) -> None:
            super().__init__(path, skip_container_formats=skip_container_formats)
            with self._handle() as handle:
                self.__members = frozendict({
                    entry.filename.rstrip('/') + '/' if entry.is_dir() else entry.filename: entry
                    for entry in cast(rars.RarFile, handle).infolist()
                })

        def _open_handle(self: Self) -> rars.RarFile:
            archive = rars.RarFile(self.path)
            if archive.is_volume and archive.is_first_volume is False:
                archive.close()
                raise rars.VolumeOrderError('Open the first RAR volume to read the archive')
            return archive

        @staticmethod
        def _close_handle(handle: object) -> None:
            cast(rars.RarFile, handle).close()

        @property
        def members(self: Self) -> Sequence[str]:
            return tuple(self.__members)

        def open_member(self: Self, member: str) -> ROBinaryFile:
            entry = self.__members[member]
            if entry.is_dir():
                return _MemberFile(member, b'')
            with self._handle() as handle:
                contents = cast(rars.RarFile, handle).read(entry)
            return _MemberFile(member, contents)

        @classmethod
        def _structure_match(cls: type[RarsRAR], path: Path) -> bool:
            try:
                return rars.is_rarfile(path) or rars.is_rarfile_sfx(path)
            except OSError:
                return False
except ImportError:
    pass


#: The formats provided by this module.
FORMATS: Final = (RarsRAR, RAR) if 'RarsRAR' in globals() else (RAR,)
