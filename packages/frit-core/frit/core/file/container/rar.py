# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container plugins for RAR files using rars or rarfile.

   Self-extracting RAR archives are read by read-only formats of their own
   for each backend.'''

import re

from io import BytesIO
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Final, Self, cast

lazy import rarfile

from ._sfx import SFXArchive
from ..node import Archive
from ...types.file import ROFileBase
from ...types.format import PRIORITY_DIRECTORY, PRIORITY_STEP
lazy from ..expansion import LimitedExpansionReader, check_expanded_size, get_max_expanded_size
lazy from ..sequential import SpooledSequentialFile
lazy from ...types.exceptions import InvalidPath, NotFirstVolume
lazy from ...types.format import FormatMatch
lazy from ...util import note_read_errors, open_shared, record_path_dependency

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Iterator, Sequence
    from os import PathLike

    from .. import FileObjectInfo
    from ...types.file import ROBinaryFile

#: The signatures of RAR 1.5 to 4.x and RAR 5.0 archives.
_SIGNATURES: Final = (b'Rar!\x1a\x07\x00', b'Rar!\x1a\x07\x01\x00')
#: The types of the RAR 5.0 entries that have the data of another entry, which are hard links and copies.
_COPIES: Final = (4, 5)
#: The parts of a file name before, in, and after its last number, which is the number of the volume.
_VOLUME_NAME: Final = re.compile(r'(.*?)([0-9]+)([^0-9]*)', re.DOTALL)
#: The extensions of the later volumes of legacy archives, which start with `.r00`, and continue with `.s00` after `.r99`.
_LEGACY_SUFFIX: Final = re.compile(r'\.[r-z][0-9]{2}', re.IGNORECASE)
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


def _record_volumes(paths: Iterable[str | PathLike[str]]) -> None:
    '''Record the volumes that an archive was read from for frit.core.util.track_path_dependencies().'''
    for path in paths:
        record_path_dependency(Path(path))


def _first_volume_names(path: Path, index: int | None) -> Iterator[Path]:
    '''Yield the paths that the first volume of an archive can have, given a later volume and its position as for _not_first_volume().'''
    if _LEGACY_SUFFIX.fullmatch(path.suffix) is not None:
        for extension in ('.rar', '.RAR', '.exe', '.EXE'):
            yield path.with_suffix(extension)
        return

    if (match := _VOLUME_NAME.fullmatch(path.name)) is None:
        return

    prefix, digits, ending = match.groups()
    number = 1 if index is None else int(digits) - index

    if number >= 0:
        for width in range(len(digits), 0, -1):
            candidate = path.with_name(f'{prefix}{number:0{width}d}{ending}')
            yield candidate
            yield candidate.with_suffix('.exe')
            yield candidate.with_suffix('.EXE')


def _not_first_volume(path: Path, index: int | None) -> NotFirstVolume:
    '''Return the error for opening a later volume of an archive, looking for the first volume by its name.

       `index` is the position of the volume in the archive, counting the
       first volume as 0, or None if it is not known. If the names of the
       volumes are numbered, the first volume is then the one with the
       number 1, and it may have fewer digits than later volumes. In
       legacy archives, only the extensions of later volumes are numbered.
       The first volume may be a self-extracting archive.'''
    for first in _first_volume_names(path, index):
        if first != path and first.is_file():
            return NotFirstVolume(f'This is a later volume of a split RAR archive, open the first volume instead: {first.name}', first)

    return NotFirstVolume('This is a later volume of a split RAR archive, and the first volume, which is needed to read it, was not found')


class _MemberStream(ROFileBase):
    '''A member stream of rarfile, which reads the archive by its path.

       Errors are noted for frit.core.util.track_read_errors(). Instances
       require exclusive use.'''
    __slots__ = ('__stream',)

    def __init__(self: Self, stream: ROBinaryFile) -> None:
        self.__stream = stream

    def read(self: Self, size: int = -1) -> bytes:
        with note_read_errors():
            return self.__stream.read(size)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        # Seeking reads the data up to the new position.
        with note_read_errors():
            return self.__stream.seek(offset, whence)

    def tell(self: Self) -> int:
        return self.__stream.tell()

    def close(self: Self) -> None:
        self.__stream.close()

    @property
    def closed(self: Self) -> bool:
        return self.__stream.closed

    @property
    def name(self: Self) -> str | Path:
        return self.__stream.name


class _RarfileReader(Archive, base=True):
    '''Read RAR archives through rarfile, which needs an external command to decompress them.

       Like rarfile, archives are read from the first RAR signature found
       within the first 2 MiB of the file, skipping the stub of a
       self-extracting archive.

       Members with names that start with `@` are listed, but opening them
       raises InvalidPath, as unrar reads the names of the members to
       extract from the file on the host that follows the `@`. This
       includes opening copies of such members and hard links to them.
       Copies of and hard links to missing members raise it as well.'''
    __slots__ = (
        '__members',
    )

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = frozenset()) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        with self._handle() as handle:
            archive = cast(rarfile.RarFile, handle)
            self.__members = tuple(cast(list[str], archive.namelist()))
            _record_volumes(cast(list[str], archive.volumelist()))

    def _open_handle(self: Self) -> rarfile.RarFile:
        with note_read_errors():
            try:
                return rarfile.RarFile(self.path, mode='r', errors='strict')
            except rarfile.NeedFirstVolume as exc:
                raise _not_first_volume(self.path, cast('int | None', exc.current_volume)) from exc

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
            entry = archive.getinfo(member)
            stored = entry
            if entry.file_redir is not None and entry.file_redir[0] in _COPIES:
                # rarfile reads the member that this is a copy of or a hard link to instead.
                target = cast(str, entry.file_redir[2])
                try:
                    stored = archive.getinfo(target)
                except rarfile.NoRarEntry as exc:
                    raise InvalidPath(f'Member {member!r} has the data of a member that is not in the archive: {target!r}') from exc
            if stored.filename.startswith('@'):
                raise InvalidPath(f'Members with names that start with @ cannot be read safely through rarfile: {stored.filename!r}')
            size = cast(int, entry.file_size)
            if archive.is_solid():
                for predecessor in archive.infolist():
                    if predecessor is entry:
                        break
                    check_expanded_size(cast(int, predecessor.file_size))
            check_expanded_size(size)
            with note_read_errors():
                stream = cast('ROBinaryFile', archive.open(member, mode='r'))
            return SpooledSequentialFile(LimitedExpansionReader(_MemberStream(stream)), size)

    def member_recorded_size(self: Self, member: str) -> int | None:
        with self._handle() as handle:
            return cast(int, cast(rarfile.RarFile, handle).getinfo(member).file_size)


class RAR(
    _RarfileReader,
    name='RAR archive',
    id='rar',
    file_extensions=frozenset({
        '.rar',
    }),
    priority=PRIORITY_DIRECTORY,
):
    '''Container class for handling of RAR archive files.'''
    __slots__ = ()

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
            with open_shared(path) as file:
                signature = file.read(len(_SIGNATURES[1]))
        except OSError:
            return False

        return signature.startswith(_SIGNATURES)


class RARSFX(
    SFXArchive, _RarfileReader,
    name='self-extracting RAR archive',
    id='rar-sfx',
    file_extensions=frozenset({'.exe'}),
    priority=PRIORITY_DIRECTORY,
):
    '''Read-only container class for self-extracting RAR archives, read through rarfile.

       Files are only detected as self-extracting RAR archives when they
       start with a valid executable header, as described in
       frit.core.file.container._sfx, rarfile finds a RAR signature in
       them, and rarfile can find an external command to read them with.'''
    __slots__ = ()

    @classmethod
    def _archive_match(cls: type[RARSFX], path: Path) -> bool:
        try:
            with note_read_errors():
                return rarfile.is_rarfile_sfx(path) and _have_tools()
        except OSError:
            return False


class _MemberFile(BytesIO):
    '''An independent member stream returned by the rars backend.'''

    __slots__ = ('name',)

    def __init__(self: Self, name: str, contents: bytes) -> None:
        super().__init__(contents)
        self.name = name


try:
    import rars

    class _RarsReader(Archive, base=True):
        '''Read RAR archives through rars.

           Like rars, archives are read from the first RAR signature found
           within the first 8 MiB of the file, skipping the stub of a
           self-extracting archive.'''

        __slots__ = ('__members',)

        def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = frozenset()) -> None:
            super().__init__(path, skip_container_formats=skip_container_formats)
            with self._handle() as handle:
                archive = cast(rars.RarFile, handle)
                self.__members = frozendict({
                    entry.filename.rstrip('/') + '/' if entry.is_dir() else entry.filename: entry for entry in archive.infolist()
                })
                _record_volumes(archive.volume_paths())

        def _open_handle(self: Self) -> rars.RarFile:
            with note_read_errors():
                # Given a later volume, rars opens the first one instead unless it is told to read only the given file.
                archive = rars.RarFile(self.path, first_volume_only=True)
                if not archive.is_volume:
                    return archive
                is_first_volume, index = archive.is_first_volume, archive.volume_index
                archive.close()
                if is_first_volume is False:
                    raise _not_first_volume(self.path, index)
                return rars.RarFile(self.path)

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
            check_expanded_size(entry.file_size)
            limit = get_max_expanded_size()
            options = None if limit is None else rars.ReadOptions(max_member_output_bytes=limit)
            with self._handle() as handle:
                archive = cast(rars.RarFile, handle)
                if entry.is_solid:
                    for predecessor in archive.infolist():
                        if predecessor == entry:
                            break
                        check_expanded_size(predecessor.file_size)
                with note_read_errors():
                    contents = archive.read(entry, options=options)
            check_expanded_size(len(contents))
            return _MemberFile(member, contents)

    class RarsRAR(
        _RarsReader,
        name='RAR archive',
        id='rar-rars',
        aliases=frozenset({'rar-libarchive'}),
        file_extensions=frozenset({'.rar'}),
        # Preferred to the other archive formats, including rar, which needs external tools.
        priority=PRIORITY_DIRECTORY - 2 * PRIORITY_STEP,
    ):
        '''Read RAR archives through rars.'''

        __slots__ = ()

        @classmethod
        def _structure_match(cls: type[RarsRAR], path: Path) -> bool:
            try:
                # rars does not report errors here, but open_shared() still notes them.
                with open_shared(path) as file:
                    return rars.is_rarfile(file)
            except OSError:
                return False

    class RarsRARSFX(
        SFXArchive, _RarsReader,
        name='self-extracting RAR archive',
        id='rar-rars-sfx',
        file_extensions=frozenset({'.exe'}),
        # Preferred to the other archive formats, including rar-sfx, which needs external tools.
        priority=PRIORITY_DIRECTORY - 2 * PRIORITY_STEP,
    ):
        '''Read self-extracting RAR archives through rars.

           Files are only detected as self-extracting RAR archives when they
           start with a valid executable header, as described in
           frit.core.file.container._sfx, and rars finds a RAR signature in
           them, followed by archive headers that it can read. Executables
           that only contain the signature, such as RAR tools, are not
           matched.'''

        __slots__ = ()

        @classmethod
        def _archive_match(cls: type[RarsRARSFX], path: Path) -> bool:
            try:
                with open_shared(path) as file:
                    if not rars.is_rarfile_sfx(file):
                        return False
                with note_read_errors():
                    rars.RarFile(path).close()
            except (OSError, rars.Error):
                return False
            return True
except ImportError:
    pass


#: The formats provided by this module.
FORMATS: Final = (RarsRAR, RarsRARSFX, RAR, RARSFX) if 'RarsRAR' in globals() else (RAR, RARSFX)
