# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Choice of the archives that selected games are written to, shared by the frontends.

   archive_format() checks the format that the user gave. A Packer then
   decides which games are packed, and which existing archives can be
   copied instead of being created again.'''

from dataclasses import dataclass
from enum import StrEnum, unique
from typing import TYPE_CHECKING, cast
lazy import re

lazy from fnmatch import translate
lazy from stat import S_ISREG

lazy from frit.core.file.node import WritableArchive, get_node
lazy from frit.core.registry import CONTAINER_REGISTRY
lazy from frit.core.util import track_path_dependencies

lazy from .output_path import file_name
lazy from .selection import SourceRef

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
    from pathlib import Path, PurePosixPath
    from typing import Any, Final, Self

    from frit.core.file.node import CreateFlagValue

    from .selection import SelectedFile, SelectedGame

ARCHIVE_ALIASES: Final = frozendict({
    'rvzstd': ('zip', frozendict({'type': 'rvzstd'})),
    'torrentzip': ('zip', frozendict({'type': 'torrentzip'})),
})
'''Names that stand for an archive format together with some of its creation flags.'''


@unique
class CopyContainers(StrEnum):
    '''Which archives that hold exactly the files of a game are copied: none, all in the right format, or those create() could have written.'''
    NONE = 'none'
    ALWAYS = 'always'
    VALID = 'valid'


@dataclass(frozen=True, slots=True, kw_only=True)
class ArchiveFormat:
    '''The format of the archives to write, with the creation flags including defaults. It can be sent to worker processes.'''
    id: str
    flags: frozendict[str, CreateFlagValue]

    @property
    def cls(self: Self) -> type[WritableArchive[Any]]:
        '''The class of the format.'''
        return cast('type[WritableArchive[Any]]', CONTAINER_REGISTRY[self.id])

    @property
    def extension(self: Self) -> str:
        '''The extension that archives get, which is the shortest one of the format.'''
        return min(self.cls.META.file_extensions, key=lambda extension: (len(extension), extension))


def archive_aliases() -> tuple[str, ...]:
    '''Return the names in ARCHIVE_ALIASES whose format is available, as the plugin that provides it can be disabled.'''
    return tuple(name for name, (fmt, _) in ARCHIVE_ALIASES.items() if fmt in CONTAINER_REGISTRY)


def _resolve(name: str, /) -> tuple[str, frozendict[str, str]]:
    '''Return the ID of an archive format, given by its ID or one of the names in ARCHIVE_ALIASES, and the flags that the name stands for.'''
    name = name.lower()

    if name in archive_aliases():
        return ARCHIVE_ALIASES[name]

    known = {str(key).lower(): str(key) for key in (*CONTAINER_REGISTRY, *CONTAINER_REGISTRY.aliases)}

    if name not in known:
        raise ValueError(f'Unknown container format: {name!r}')

    return CONTAINER_REGISTRY.resolve(known[name]), frozendict()


def archive_class(name: str, /) -> type[WritableArchive[Any]]:
    '''Return the class of an archive format by its ID, an alias, or one of the names in ARCHIVE_ALIASES, ignoring case.

       Raises ValueError if the format is not known, or if FRIT cannot
       write archives with several files in it.'''
    cls = CONTAINER_REGISTRY[_resolve(name)[0]]

    if not issubclass(cls, WritableArchive):
        raise ValueError(f'{name} is not an archive format that FRIT can write several files to')

    return cls


def archive_format(name: str, flags: Mapping[str, CreateFlagValue], /) -> ArchiveFormat:
    '''Return the format with the given name, as for archive_class(), and creation flags.

       Raises ValueError as archive_class() does, for flags that the format
       does not accept, and for those that contradict the name.'''
    cls = archive_class(name)
    implied = _resolve(name)[1]

    for flag, value in implied.items():
        if flags.get(flag, value) != value:
            raise ValueError(f'The container format {name} cannot be combined with the flag {flag}={flags[flag]}')

    return ArchiveFormat(id=cls.META.id, flags=cls.check_flags({**implied, **flags}))


def glob_pattern(glob: str, /) -> re.Pattern[str]:
    '''Return a regular expression that matches names as a glob does, ignoring case. `*` also matches `/`.'''
    return re.compile(translate(glob), re.IGNORECASE)


def holds_files(members: Collection[str], names: Collection[str], /) -> bool:
    '''Return whether the members of an archive are files with exactly the given names, and at most folders that one of them is in.'''
    files = tuple(member for member in members if not member.endswith('/'))
    return (
        len(files) == len(names) and set(files) == set(names)
        and all(any(name.startswith(folder) for name in names) for folder in set(members).difference(files))
    )


class Packer:
    '''Decides which games are written to archives, and which existing archives are copied for that.

       `copy` selects the archives that may be copied. A game with a file
       whose name matches any of the patterns in `exclude` is not packed.
       `skip_container_formats` are those of the scan. `check` is called
       before an archive is opened, and may raise an exception to stop.

       What is known about the archives is kept, so an instance should only
       be used for a single run. Instances are not meant to be used from
       several threads at once.'''
    __slots__ = (
        '__check',
        '__copy',
        '__exclude',
        '__known',
        '__skip_container_formats',
        'format',
    )

    def __init__(
        self: Self, fmt: ArchiveFormat, *, copy: CopyContainers = CopyContainers.VALID, exclude: Iterable[re.Pattern[str]] = (),
        skip_container_formats: Collection[str] = (), check: Callable[[], None] = lambda: None,
    ) -> None:
        self.format = fmt
        self.__check = check
        self.__copy = copy
        self.__exclude = tuple(exclude)
        self.__skip_container_formats = frozenset(skip_container_formats)
        #: The members of the archives that may be copied, by path, or None for other files.
        self.__known: dict[Path, tuple[str, ...] | None] = {}

    def packs(self: Self, game: SelectedGame, /) -> bool:
        '''Return whether a game is written to an archive, which needs a file that is not a MAME disk.'''
        if all(file.disk for file in game.files):
            return False

        names = tuple(file_name(game, file) for file in game.files)
        return not any(pattern.search(name) for pattern in self.__exclude for name in names)

    def __members(self: Self, path: Path) -> tuple[str, ...] | None:
        '''Return the members of the archive at a path if it is a single file on disk that the mode allows to be copied, whatever it holds.'''
        self.__check()

        if not path.is_file():
            return None

        try:
            with track_path_dependencies() as dependencies:
                node = get_node(path, skip_container_formats=self.__skip_container_formats)

            if not isinstance(node, self.format.cls):
                return None
            if any(state is not None and S_ISREG(state[3]) and state[0] != path for _, state in dependencies):
                # The archive is split into several files, or needs others.
                return None

            valid = self.__copy is CopyContainers.ALWAYS or self.format.cls.is_valid_output(path, self.format.flags)
            return tuple(node.members) if valid else None
        except Exception:
            # Backends may raise any error for damaged files. The files in the archive are then read one by one, which reports it.
            return None

    def find_copy(
        self: Self, files: Sequence[SelectedFile], names: Sequence[PurePosixPath | None], /, *, preferred: bool = False,
    ) -> SourceRef | None:
        '''Return an existing archive that can be copied to hold the files of a game, or None if there is none.

           `names` holds the names of the files in the archive, or None for
           those that are not packed. The archive has to hold exactly these
           files. If there are several, the lowest path is used. If
           `preferred` is True, only the first source of each file counts.
           No archive holds the files of a game with a converted ROM.'''
        if self.__copy is CopyContainers.NONE or any(file.convert is not None for file in files):
            return None

        packed = tuple((file.sources[:1] if preferred else file.sources, name) for file, name in zip(files, names, strict=True) if name is not None)
        found: list[dict[Path, SourceRef]] = []

        if not packed:
            return None

        for sources, name in packed:
            depth = len(name.parts)
            # Data that is decompressed or patched is not what the archive holds, and has a part.
            found.append({
                source.path.parents[depth - 1]: source
                for source in sources if source.contained and source.part is None and source.path.parts[-depth:] == name.parts
            })

        wanted = {str(name) for _, name in packed}

        for path in sorted(set.intersection(*map(set, found))):
            if path not in self.__known:
                self.__known[path] = self.__members(path)

            members = self.__known[path]

            if members is not None and holds_files(members, wanted):
                states = {state for sources in found for state in sources[path].fingerprints if state[0] == path}
                return SourceRef(path=path, format=self.format.id, fingerprints=tuple(sorted(states)))

        return None


__all__: Final = (
    'ARCHIVE_ALIASES',
    'ArchiveFormat',
    'CopyContainers',
    'Packer',
    'archive_aliases',
    'archive_class',
    'archive_format',
    'glob_pattern',
    'holds_files',
)
