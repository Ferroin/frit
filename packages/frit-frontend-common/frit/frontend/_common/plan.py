# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''The plan of the files to write for selected games, shared by the frontends.

   make_plan() turns a SelectionResult into a Plan, which lists every file
   to write before anything is written, so that all clashes between games
   are known in advance.'''

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast
lazy from concurrent.futures import BrokenExecutor, CancelledError
lazy from pathlib import PurePosixPath

lazy from .output_path import UnsafePath, archive_paths, member_paths, output_paths, path_key
lazy from .scan import ScanFailure, describe_error
lazy from .selection import SkipReason, group_skipped

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from pathlib import Path
    from typing import Final, Self

    from .archive_output import Packer
    from .output_path import PathLayout, TargetRules
    from .selection import SelectedFile, SelectedGame, SelectionResult, SourceRef, UnselectedGame


@dataclass(frozen=True, slots=True, kw_only=True)
class GameName:
    '''The name of a game, and that of its DAT or platform.'''
    group: str
    name: str

    def __str__(self: Self) -> str:
        return f'{self.name!r} of {self.group!r}'


@dataclass(frozen=True, slots=True, kw_only=True)
class PlannedOutput:
    '''A file to write to `path`, relative to the target, with the data of `source`.

       `digests` maps the names of the hashes that are known for the data
       to their values. `header_only` is True for a MAME disk of which only
       the SHA-1 in its header matched.'''
    path: PurePosixPath
    size: int
    source: SourceRef
    digests: frozendict[str, str] = frozendict()
    header_only: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class PlannedConversion:
    '''A ROM to convert to the format with the ID `format`, and to write to `path`, relative to the target.

       `source` refers to the file that the ROM is loaded from. The
       conversion may give more files, which are written beside `path`, and
       whose names are only known then. `originals` describes the files that
       would be written if the ROM was copied, with their original names.
       `header_only` is as for PlannedOutput.'''
    path: PurePosixPath
    source: SourceRef
    format: str
    originals: tuple[PlannedOutput, ...]
    header_only: bool = False


type PlannedFile = PlannedOutput | PlannedConversion
'''A file of a game, which is written on its own or as a member of an archive.'''


@dataclass(frozen=True, slots=True, kw_only=True)
class PlannedArchive:
    '''An archive to write to `path`, relative to the target.

       `members` holds the files in it, whose paths are relative to the
       archive. `copy` is the output for an existing archive that is copied
       without any change, or None if the archive has to be created.'''
    path: PurePosixPath
    members: tuple[PlannedFile, ...]
    copy: PlannedOutput | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class PlannedGame:
    '''A game to write. `outputs` holds the positions of its files in the outputs of the plan, which several games may share.'''
    game: GameName
    outputs: tuple[int, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Clash:
    '''Different data for the same path below the target.

       `games` holds the game that was planned first and the one that is
       skipped, or a single game if the files are both of that game.'''
    path: str
    games: tuple[GameName, ...]

    def __str__(self: Self) -> str:
        if len(self.games) == 1:
            return f'Skipping {self.games[0]}: several of its files need the path {self.path!r}'
        return f'Skipping {self.games[1]}: {self.games[0]} already needs the path {self.path!r} for other data'


@dataclass(frozen=True, slots=True, kw_only=True)
class Plan:
    '''The files to write, in order, and what is left out.

       `outputs` is ordered by the first game that needs each file.
       `skipped` groups the files in the source that are not used by
       reason, `incomplete` lists the entries of DATs that lack files, and
       `errors` the paths that could not be processed. `not_converted` lists
       the primary files of the ROMs that are in a format to convert, but
       that are copied because a game does not use all of their files.'''
    outputs: tuple[PlannedFile | PlannedArchive, ...]
    games: tuple[PlannedGame, ...]
    clashes: tuple[Clash, ...] = ()
    skipped: frozendict[SkipReason, tuple[Path, ...]] = frozendict()
    incomplete: tuple[UnselectedGame, ...] = ()
    errors: tuple[ScanFailure, ...] = ()
    not_converted: tuple[Path, ...] = ()


class _GameClash(Exception):
    '''Raised when a path of a game is needed for other data by the game at the position `other`, or by the game itself for None.'''
    __slots__ = ('other', 'path')

    def __init__(self: Self, path: PurePosixPath, other: int | None) -> None:
        super().__init__(path, other)
        self.path = path
        self.other = other


class _Planner:
    '''Collects the outputs of the games added to it. Instances are not meant to be used from several threads at once.'''
    __slots__ = (
        '__files',
        '__folders',
        '__hash_source',
        '__owners',
        'errors',
        'games',
        'outputs',
    )

    def __init__(self: Self, hash_source: Callable[[SourceRef], Mapping[str, str]]) -> None:
        self.__hash_source = hash_source
        #: The position of the output at each path, and of the first game that needs each folder, by the keys of their paths.
        self.__files: dict[str, int] = {}
        self.__folders: dict[str, int] = {}
        #: The position of the first game that needs each output.
        self.__owners: list[int] = []
        self.errors: list[ScanFailure] = []
        self.games: list[PlannedGame] = []
        self.outputs: list[PlannedFile | PlannedArchive] = []

    def __same_data(self: Self, first: PlannedFile | PlannedArchive, second: PlannedFile | PlannedArchive) -> bool:
        '''Return whether two outputs have the same data, which is only read if nothing else decides it.

           Archives are the same if they hold the same files, and converted
           ROMs if they have the same formats and are made from the same
           data. Both always differ from any other file.'''
        if isinstance(first, PlannedArchive) and isinstance(second, PlannedArchive):
            files, others = ({path_key(member.path): member for member in archive.members} for archive in (first, second))
            return files.keys() == others.keys() and all(self.__same_data(member, others[key]) for key, member in files.items())
        if isinstance(first, PlannedConversion) and isinstance(second, PlannedConversion):
            return (
                (first.format, first.source.format, len(first.originals)) == (second.format, second.source.format, len(second.originals))
                and all(map(self.__same_data, first.originals, second.originals))
            )
        if not (isinstance(first, PlannedOutput) and isinstance(second, PlannedOutput)):
            return False

        a, b = first.source, second.source

        if first.size != second.size:
            return False
        if (a.path, a.part, a.patches) == (b.path, b.part, b.patches) and (a.part is None or a.format == b.format):
            return True
        if common := first.digests.keys() & second.digests.keys():
            return all(first.digests[name] == second.digests[name] for name in common)

        digests = []

        for source in (a, b):
            try:
                digests.append(self.__hash_source(source))
            except (BrokenExecutor, CancelledError):
                raise
            except Exception as error:
                # Any error means that the data cannot be compared, including those of formats from plugins.
                self.errors.append(ScanFailure(path=source.path, error=describe_error(source.path, error)))
                return False

        return digests[0] == digests[1]

    def members(self: Self, name: GameName, path: PurePosixPath, outputs: Iterable[PlannedFile]) -> tuple[PlannedFile, ...]:
        '''Return the files of a game that the archive at `path` holds, or raise _GameClash if they need the same name for different data.'''
        planner = _Planner(self.__hash_source)

        try:
            planner.add(name, outputs)
        except _GameClash as clash:
            raise _GameClash(path / clash.path, None) from None
        finally:
            self.errors.extend(planner.errors)

        return cast('tuple[PlannedFile, ...]', tuple(planner.outputs))

    def add(self: Self, name: GameName, outputs: Iterable[PlannedFile | PlannedArchive]) -> None:
        '''Add a game with all of its files, or raise _GameClash without adding any of them.'''
        files: dict[str, PlannedFile | PlannedArchive] = {}
        folders: dict[str, PurePosixPath] = {}

        for output in outputs:
            key = path_key(output.path)

            if key in files:
                if not self.__same_data(files[key], output):
                    raise _GameClash(output.path, None)
                continue

            if key in self.__folders:
                raise _GameClash(output.path, self.__folders[key])
            if key in self.__files and not self.__same_data(self.outputs[self.__files[key]], output):
                raise _GameClash(output.path, self.__owners[self.__files[key]])

            files[key] = output
            folders.update((path_key(parent), parent) for parent in output.path.parents[:-1])

        for key, folder in folders.items():
            if key in files:
                raise _GameClash(folder, None)
            if key in self.__files:
                raise _GameClash(folder, self.__owners[self.__files[key]])

        position = len(self.games)

        for key, output in files.items():
            if key not in self.__files:
                self.__files[key] = len(self.outputs)
                self.outputs.append(output)
                self.__owners.append(position)
        for key in folders:
            self.__folders.setdefault(key, position)

        self.games.append(PlannedGame(game=name, outputs=tuple(self.__files[key] for key in files)))


def _copied_output(path: PurePosixPath, file: SelectedFile) -> PlannedOutput:
    return PlannedOutput(path=path, size=file.size, source=file.sources[0], digests=file.digests, header_only=file.header_only)


def _output(path: PurePosixPath, file: SelectedFile) -> PlannedFile:
    if file.convert is None:
        return _copied_output(path, file)

    return PlannedConversion(
        path=path, source=file.sources[0], format=file.convert, header_only=file.header_only,
        originals=tuple(_copied_output(PurePosixPath(original.name), original) for original in file.originals),
    )


def _recorded_size(source: SourceRef) -> int:
    '''Return the size that a file on disk had during the scan.'''
    return next(state[4] for path, state in source.fingerprints if path == source.path and state is not None)


def _packed_outputs(
    game: SelectedGame, name: GameName, planner: _Planner, rules: TargetRules, layout: PathLayout | None, packer: Packer,
) -> tuple[PlannedFile | PlannedArchive, ...]:
    '''Return the archive of a game, followed by its MAME disks. Raises UnsafePath and _GameClash.'''
    names = member_paths(game, rules)
    path, disks = archive_paths(game, rules, packer.format.extension, layout)
    members = (_output(member, file) for member, file in zip(names, game.files, strict=True) if member is not None)
    # The selection already put the files of an archive that can be copied first.
    source = packer.find_copy(game.files, names, preferred=True)
    # The size is the one that the scan found, as the archive may be gone by now, which is only an error of this file.
    copy = None if source is None else PlannedOutput(path=path, size=_recorded_size(source), source=source)
    archive = PlannedArchive(path=path, members=planner.members(name, path, members), copy=copy)
    return archive, *(_output(disk, file) for disk, file in zip(disks, game.files, strict=True) if disk is not None)


def make_plan(
    selection: SelectionResult,
    rules: TargetRules,
    /,
    *,
    hash_source: Callable[[SourceRef], Mapping[str, str]],
    warn: Callable[[str], None],
    layout: PathLayout | None = None,
    packer: Packer | None = None,
) -> Plan:
    '''Plan the files to write for the selected games, in their order.

       The paths are those of output_paths() for `rules` and `layout`. A
       game is left out as a whole if one of its paths is not possible, or
       is needed for other data by the game itself or a game before it.
       Paths are compared as described for path_key(), and a path also
       cannot be both a file and a folder. Files with the same path and
       data are written once. Files that a conversion adds are not known
       yet, so they can only be checked once they are written.

       If `packer` is given, the games that it packs get an archive with
       the paths of archive_paths() and member_paths(). An archive counts
       as a single file, and the files in it are compared like others.

       `hash_source` returns the hashes of the data of a source by name. It
       is only called for files with the same path and size whose known
       hashes have no name in common. If it fails, the files are handled as
       different, except that BrokenExecutor and CancelledError are not
       caught. `warn` is called with a message for each game that is
       left out, as soon as it is.'''
    planner = _Planner(hash_source)
    clashes = []
    used: set[Path] = set()
    not_converted: set[Path] = set()
    refused: list[tuple[SelectedGame, SkipReason]] = []

    for game in selection.games:
        name = GameName(group=game.group, name=game.name)

        try:
            if packer is not None and packer.packs(game):
                planner.add(name, _packed_outputs(game, name, planner, rules, layout, packer))
            else:
                planner.add(name, map(_output, output_paths(game, rules, layout), game.files))
        except UnsafePath as error:
            refused.append((game, error.reason))
            warn(f'Skipping {name}: {error}')
        except _GameClash as error:
            others = () if error.other is None else (planner.games[error.other].game,)
            clash = Clash(path=str(error.path), games=(*others, name))
            clashes.append(clash)
            refused.append((game, SkipReason.CLASH))
            warn(str(clash))
        else:
            used.update(game.paths)
            not_converted.update(game.not_converted)

    order = tuple(SkipReason).index
    reasons = {path: reason for reason, paths in selection.skipped.items() for path in paths}

    for game, reason in refused:
        copies = (source.path for file in game.files for each in file.originals or (file,) for source in each.sources[1:])

        for path in (*game.paths, *copies):
            if path not in used:
                reasons[path] = min(reason, reasons.get(path, reason), key=order)

    return Plan(
        outputs=tuple(planner.outputs),
        games=tuple(planner.games),
        clashes=tuple(clashes),
        skipped=group_skipped(reasons),
        incomplete=selection.incomplete,
        errors=(*selection.errors, *planner.errors),
        not_converted=tuple(sorted(not_converted)),
    )


__all__: Final = (
    'Clash',
    'GameName',
    'Plan',
    'PlannedArchive',
    'PlannedConversion',
    'PlannedFile',
    'PlannedGame',
    'PlannedOutput',
    'make_plan',
)
