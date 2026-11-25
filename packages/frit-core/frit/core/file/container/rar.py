# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container plugins for RAR files.

   frit provides two RAR file handling plugins:

   - RAR: Uses rarfile and thus requires external commands.
   - LibArchiveRAR: Uses libarchive, and thus only supports some RAR files.

   Both require external tooling to be usable.

   The RAR plugin is preferred when both plugins match as it provides
   more comprehensive support for the format.

   rarfile is only imported, and the external commands it uses are only
   looked for, once a file with a RAR file extension or signature is
   checked, or a RAR archive is opened.'''

from threading import Lock
from typing import TYPE_CHECKING, Final, Self, cast

lazy import rarfile

from ..node import Archive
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
    priority=900,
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
        return rarfile.RarFile(self.path, mode='r')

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


try:
    from ._libarchive import LibArchive

    class LibArchiveRAR(
        LibArchive,
        name='RAR archive',
        id='rar-libarchive',
        file_extensions=frozenset({
            '.rar',
        }),
        libarchive_format='rar',
        priority=1000,
    ):
        '''Libarchive-based container class for RAR archives.'''
        __slots__ = ()
except ImportError:
    pass


#: The formats provided by this module. Formats whose backend is not available are not defined, and are left out.
FORMATS: Final = tuple(fmt for name in ('RAR', 'LibArchiveRAR') if (fmt := globals().get(name)) is not None)
