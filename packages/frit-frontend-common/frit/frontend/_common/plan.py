# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''The plan of the files to write for selected games, shared by the frontends.

   make_plan() turns a SelectionResult into a Plan, which lists every file
   to write before anything is written, so that all clashes between games
   are known in advance. Auxiliary files are only planned once all other
   files are, so that they never keep a game from being written.'''

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, cast
lazy from concurrent.futures import BrokenExecutor, CancelledError
lazy from pathlib import PurePosixPath

from frit.core.types.exceptions import FRITException

lazy from .output_path import PathLayout, UnsafePath, archive_paths, auxiliary_path, member_paths, output_paths, path_key, template_folders
lazy from .scan import ScanFailure, describe_error
lazy from .selection import SkipReason, group_skipped

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path
    from typing import Final, Self

    from .archive_output import Packer
    from .output_path import TargetRules
    from .selection import HeaderResult, SelectedFile, SelectedGame, SelectionResult, SourceRef, TrimResult, UnselectedGame


@dataclass(frozen=True, slots=True, kw_only=True)
class GameName:
    '''The name of a game, and that of its DAT or platform.

       `folder` is the folder from the template for a copy of a game that has
       several, and None for the game as a whole.'''
    group: str
    name: str
    folder: str | None = None

    def __str__(self: Self) -> str:
        name = f'{self.name!r} of {self.group!r}'
        return name if self.folder is None else f'the copy of {name} in {self.folder!r}'


@dataclass(frozen=True, slots=True, kw_only=True)
class PlannedOutput:
    '''A file to write to `path`, relative to the target, with the data of `source`.

       `digests` maps the names of the hashes that are known for the data
       to their values. `header_only` is True for a MAME disk of which only
       the SHA-1 in its header matched. `trim_result` is as for
       SelectedFile.'''
    path: PurePosixPath
    size: int
    source: SourceRef
    digests: frozendict[str, str] = frozendict()
    header_only: bool = False
    trim_result: TrimResult | None = None
    header_result: HeaderResult | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class PlannedConversion:
    '''A ROM to convert to the format with the ID `format`, and to write to `path`, relative to the target.

       `source` refers to the file that the ROM is loaded from. If it has a
       part, this holds the full dump of a trimmed ROM, which is converted
       instead of the ROM itself. The
       conversion may give more files, which are written beside `path`, and
       whose names are only known then. `originals` describes the files that
       would be written if the ROM was copied, with their original names.
       `header_only` and `trim_result` are as for PlannedOutput.'''
    path: PurePosixPath
    source: SourceRef
    format: str
    originals: tuple[PlannedOutput, ...]
    header_only: bool = False
    trim_result: TrimResult | None = None
    header_result: HeaderResult | None = None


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
    '''A game to write, or one of several copies of it.

       `outputs` holds the positions of its files in the outputs of the plan,
       which several games may share. `source` is the position of the game in
       the selection, which is the same for all of its copies.
       `auxiliary_outputs` holds the positions of its auxiliary files in the
       auxiliary outputs of the plan, which are separate.'''
    game: GameName
    outputs: tuple[int, ...]
    source: int = 0
    auxiliary_outputs: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class Clash:
    '''Different data for the same path below the target.

       `games` holds the game that was planned first and the one that is
       skipped, or a single game if the files are both of that game. If a
       game has several copies, these are single copies.'''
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
       that are copied because a game does not use all of their files.

       `copies` maps the positions of the outputs of later copies of a game
       to those with the same data of the copies before them. These come
       later in `outputs` if another game already needed the output.

       `auxiliary_outputs` holds the auxiliary files to write, in the same
       order. None of them has the path of another output.
       `auxiliary_skipped` counts those of the planned games that are left
       out, and `auxiliary_warnings` says why. These files are not in
       `skipped`, unlike the auxiliary files of games that are left out.'''
    outputs: tuple[PlannedFile | PlannedArchive, ...]
    games: tuple[PlannedGame, ...]
    clashes: tuple[Clash, ...] = ()
    skipped: frozendict[SkipReason, tuple[Path, ...]] = frozendict()
    incomplete: tuple[UnselectedGame, ...] = ()
    errors: tuple[ScanFailure, ...] = ()
    not_converted: tuple[Path, ...] = ()
    copies: frozendict[int, tuple[int, ...]] = frozendict()
    auxiliary_outputs: tuple[PlannedOutput, ...] = ()
    auxiliary_skipped: int = 0
    auxiliary_warnings: tuple[str, ...] = ()


class _GameClash(FRITException):
    '''Raised when a path of a game is needed for other data by the game at the position `other`, or by the game itself for None.'''
    __slots__ = ('other', 'path')

    def __init__(self: Self, path: PurePosixPath, other: int | None) -> None:
        super().__init__(path, other)
        self.path = path
        self.other = other


class _Planner:
    '''Collects the outputs of the games added to it. Instances are not meant to be used from several threads at once.'''
    __slots__ = (
        '__auxiliary_files',
        '__auxiliary_owners',
        '__files',
        '__folders',
        '__hash_source',
        '__owners',
        'auxiliary_outputs',
        'games',
        'outputs',
    )

    def __init__(self: Self, hash_source: Callable[[SourceRef], Mapping[str, str] | None]) -> None:
        #: Returns the hashes of a source, or None if it cannot be read.
        self.__hash_source = hash_source
        #: The position of the output at each path, and of the first game that needs each folder, by the keys of their paths.
        self.__files: dict[str, int] = {}
        self.__folders: dict[str, int] = {}
        #: The position of the first game that needs each output.
        self.__owners: list[int] = []
        #: The position of the auxiliary output at each path, by the key of the path, and that of the first game that needs each of them.
        self.__auxiliary_files: dict[str, int] = {}
        self.__auxiliary_owners: list[int] = []
        self.auxiliary_outputs: list[PlannedOutput] = []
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

        # The second source is not read if the first one cannot be.
        return (hashes := self.__hash_source(a)) is not None and hashes == self.__hash_source(b)

    def members(self: Self, name: GameName, path: PurePosixPath, outputs: Sequence[PlannedFile]) -> tuple[PlannedFile, ...]:
        '''Return the files of a game that the archive at `path` holds, or raise _GameClash if they need the same name for different data.'''
        planner = _Planner(self.__hash_source)

        try:
            planner.add(name, outputs)
        except _GameClash as clash:
            raise _GameClash(path / clash.path, None) from None

        return cast('tuple[PlannedFile, ...]', tuple(planner.outputs))

    def add(self: Self, name: GameName, outputs: Sequence[PlannedFile | PlannedArchive], source: int = 0) -> tuple[int, ...]:
        '''Add a game with all of its files, or raise _GameClash without adding any of them. Returns the position of each of `outputs`.'''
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

        self.games.append(PlannedGame(game=name, outputs=tuple(self.__files[key] for key in files), source=source))
        return tuple(self.__files[path_key(output.path)] for output in outputs)

    def __same_auxiliary(self: Self, first: SourceRef, second: SourceRef, same_size: bool) -> bool:
        '''Return whether two auxiliary files have the same data, which is only read if they are different files of the same size.'''
        if (first.path, first.fingerprints) == (second.path, second.fingerprints):
            return True

        return same_size and (hashes := self.__hash_source(first)) is not None and hashes == self.__hash_source(second)

    def add_auxiliary(self: Self, position: int, output: PlannedOutput) -> tuple[bool, str | None]:
        '''Add an auxiliary file of the game at `position`, once all games are added.

           Returns whether the file will be written, and a message if it is
           left out, or shared with another game. Any other output comes
           first, even if it has the same data.'''
        key = path_key(output.path)
        folders = {path_key(parent) for parent in output.path.parents[:-1]}
        game = self.games[position]
        skipping = f'Skipping the auxiliary file {output.source.path} of {game.game}'

        if key in self.__files or not folders.isdisjoint(self.__files):
            return False, f'{skipping}: a file that belongs to a game needs the path {str(output.path)!r}'
        if key in self.__folders or not folders.isdisjoint(self.__auxiliary_files):
            return False, f'{skipping}: the path {str(output.path)!r} is needed as both a file and a folder'

        message = None

        if key in self.__auxiliary_files:
            index = self.__auxiliary_files[key]
            planned = self.auxiliary_outputs[index]
            other = self.games[self.__auxiliary_owners[index]].game

            if not self.__same_auxiliary(planned.source, output.source, planned.size == output.size):
                return False, f'{skipping}: {other} already needs the path {str(output.path)!r} for an auxiliary file with other data'
            if index in game.auxiliary_outputs:
                return True, None

            message = f'The auxiliary file {str(output.path)!r} is written once for {other} and {game.game}, as it has the same data for both'
        else:
            index = self.__auxiliary_files[key] = len(self.auxiliary_outputs)
            self.auxiliary_outputs.append(output)
            self.__auxiliary_owners.append(position)

            for folder in folders:
                self.__folders.setdefault(folder, position)

        self.games[position] = replace(game, auxiliary_outputs=(*game.auxiliary_outputs, index))
        return True, message


def _copied_output(path: PurePosixPath, file: SelectedFile) -> PlannedOutput:
    return PlannedOutput(
        path=path, size=file.size, source=file.sources[0], digests=file.digests, header_only=file.header_only, trim_result=file.trim_result,
        header_result=file.header_result,
    )


def _output(path: PurePosixPath, file: SelectedFile) -> PlannedFile:
    if file.convert is None:
        return _copied_output(path, file)

    return PlannedConversion(
        path=path, source=file.sources[0], format=file.convert, header_only=file.header_only, trim_result=file.trim_result,
        header_result=file.header_result,
        originals=tuple(_copied_output(PurePosixPath(original.name), original) for original in file.originals),
    )


def _recorded_size(source: SourceRef) -> int:
    '''Return the size that a file on disk had during the scan.'''
    return next(state[4] for path, state in source.fingerprints if path == source.path and state is not None)


def _packed_outputs(
    game: SelectedGame, name: GameName, planner: _Planner, rules: TargetRules, layout: PathLayout, folders: Sequence[str], packer: Packer,
) -> tuple[tuple[PlannedFile | PlannedArchive, ...], PurePosixPath, tuple[PurePosixPath, ...]]:
    '''Return the archive of a game, followed by its MAME disks. Raises UnsafePath and _GameClash.

       The other values are the path of the archive, and for each file of
       the game its path in the archive, or in the target for a MAME disk.'''
    names = member_paths(game, rules)
    path, disks = archive_paths(game, rules, packer.format.extension, layout, folders)
    members = tuple(_output(member, file) for member, file in zip(names, game.files, strict=True) if member is not None)
    # The selection already put the files of an archive that can be copied first.
    source = packer.find_copy(game.files, names, preferred=True)
    # The size is the one that the scan found, as the archive may be gone by now, which is only an error of this file.
    copy = None if source is None else PlannedOutput(path=path, size=_recorded_size(source), source=source)
    archive = PlannedArchive(path=path, members=planner.members(name, path, members), copy=copy)
    outputs = (archive, *(_output(disk, file) for disk, file in zip(disks, game.files, strict=True) if disk is not None))
    # Each file has either a name in the archive or a path as a disk.
    file_paths = tuple(cast('PurePosixPath', member or disk) for member, disk in zip(names, disks, strict=True))
    return outputs, path, file_paths


@dataclass(frozen=True, slots=True, kw_only=True)
class _PlannedCopy:
    '''A copy of a game that was planned at `position`, with the paths that auxiliary_path() needs.'''
    game: SelectedGame
    position: int
    archive_path: PurePosixPath | None
    file_paths: tuple[PurePosixPath, ...]


def _plan_auxiliaries(planner: _Planner, copies: Sequence[_PlannedCopy], rules: TargetRules) -> tuple[set[Path], int, tuple[str, ...]]:
    '''Plan the auxiliary files of all copies of the games that are written.

       Returns the paths of those that are written or left out, the number
       of times that one is left out, and the warnings.'''
    handled: set[Path] = set()
    skipped = 0
    warnings: list[str] = []
    seen: set[int] = set()

    for copy in copies:
        game, source = copy.game, planner.games[copy.position].source

        if source not in seen:
            # What the selection left out does not depend on the copy.
            seen.add(source)
            handled.update(game.auxiliary_skipped_paths)
            skipped += len(game.auxiliary_skipped_paths)
            warnings.extend(game.auxiliary_warnings)

        for aux in game.auxiliary_files:
            handled.add(aux.source.path)

            try:
                path = auxiliary_path(game, aux, rules, copy.file_paths, archive_path=copy.archive_path)
                written, message = planner.add_auxiliary(copy.position, PlannedOutput(path=path, size=aux.size, source=aux.source))
            except UnsafePath as error:
                name = planner.games[copy.position].game
                written, message = False, f'Skipping the auxiliary file {aux.source.path} of {name}: {error}'

            skipped += not written

            if message is not None:
                warnings.append(message)

    return handled, skipped, tuple(warnings)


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

       A game gets a copy for each item of template_folders(), except for
       those that have the same paths as another. Each copy is planned like
       a game of its own, so the others are still planned if it is left out.

       If `packer` is given, the games that it packs get an archive with
       the paths of archive_paths() and member_paths(). An archive counts
       as a single file, and the files in it are compared like others.

       `hash_source` returns the hashes of the data of a source by name. It
       is only called for files with the same path and size whose known
       hashes have no name in common, and once at most for each source. If
       it fails, this is a single error, and the source is handled as
       different from all others, except that BrokenExecutor and CancelledError are not
       caught. `warn` is called with a message for each game or copy that is
       left out, as soon as it is.

       The auxiliary files of the games and copies that are not left out are
       planned after all of them, with the paths of auxiliary_path(). Those
       whose path is not possible, or is needed for anything else, are left
       out on their own. Two with the same path and data are written once.
       `warn` is not called for these, as Plan.auxiliary_warnings has the
       messages.'''
    if layout is None:
        layout = PathLayout()

    errors: list[ScanFailure] = []
    hashed: dict[SourceRef, Mapping[str, str] | None] = {}

    def hashes(source: SourceRef) -> Mapping[str, str] | None:
        if source not in hashed:
            try:
                hashed[source] = hash_source(source)
            except (BrokenExecutor, CancelledError):
                raise
            except Exception as error:
                # Any error means that the data cannot be compared, including those of formats from plugins.
                errors.append(ScanFailure(path=source.path, error=describe_error(source.path, error)))
                hashed[source] = None
        return hashed[source]

    planner = _Planner(hashes)
    clashes = []
    used: set[Path] = set()
    not_converted: set[Path] = set()
    refused: list[tuple[SelectedGame, SkipReason]] = []
    copies: dict[int, tuple[int, ...]] = {}
    accepted: list[_PlannedCopy] = []

    for source, game in enumerate(selection.games):
        packs = packer is not None and packer.packs(game)
        targets = template_folders(game, layout, packer.format.extension if packer is not None and packs else None)
        reasons_left_out: list[SkipReason] = []
        # The positions of the outputs of each copy that was planned.
        planned: list[tuple[int, ...]] = []
        # The paths of every copy, including those that were left out.
        tried: set[tuple[str, ...]] = set()

        for folders in targets:
            whole = GameName(group=game.group, name=game.name)
            name = replace(whole, folder='/'.join(folders)) if len(targets) > 1 else whole

            try:
                archive_path = None

                if packer is not None and packs:
                    outputs, archive_path, file_paths = _packed_outputs(game, name, planner, rules, layout, folders, packer)
                else:
                    file_paths = output_paths(game, rules, layout, folders)
                    outputs = tuple(map(_output, file_paths, game.files))

                paths = tuple(path_key(output.path) for output in outputs)

                if paths not in tried:
                    tried.add(paths)
                    planned.append(planner.add(name, outputs, source))
                    accepted.append(_PlannedCopy(
                        game=game, position=len(planner.games) - 1, archive_path=archive_path, file_paths=file_paths,
                    ))
            except UnsafePath as error:
                reasons_left_out.append(error.reason)
                warn(f'Skipping {name}: {error}')
            except _GameClash as error:
                # Files of a single copy that need the same path do so in every copy.
                games = (whole,) if error.other is None else (planner.games[error.other].game, name)
                clash = Clash(path=str(error.path), games=games)
                clashes.append(clash)
                reasons_left_out.append(SkipReason.CLASH)
                warn(str(clash))

                if error.other is None:
                    break

        if planned:
            used.update(game.paths)
            not_converted.update(game.not_converted)
        else:
            refused.extend((game, reason) for reason in reasons_left_out)

        for same in zip(*planned, strict=True):
            for index, position in enumerate(same[1:], 1):
                # The output may already be that of a copy of another game, whose own copies are planned before those of this one.
                copies.setdefault(position, same[:index])

    order = tuple(SkipReason).index
    reasons = {path: reason for reason, paths in selection.skipped.items() for path in paths}

    for game, reason in refused:
        others = (other.path for file in game.files for each in file.originals or (file,) for other in each.sources[1:])

        for path in (*game.paths, *others):
            if path not in used:
                reasons[path] = min(reason, reasons.get(path, reason), key=order)

    handled, auxiliary_skipped, auxiliary_warnings = _plan_auxiliaries(planner, accepted, rules)

    return Plan(
        outputs=tuple(planner.outputs),
        games=tuple(planner.games),
        clashes=tuple(clashes),
        skipped=group_skipped({path: reason for path, reason in reasons.items() if path not in handled}),
        incomplete=selection.incomplete,
        errors=(*selection.errors, *errors),
        not_converted=tuple(sorted(not_converted)),
        copies=frozendict(copies),
        auxiliary_outputs=tuple(planner.auxiliary_outputs),
        auxiliary_skipped=auxiliary_skipped,
        auxiliary_warnings=auxiliary_warnings,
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
