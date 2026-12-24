# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Writing of planned files to a target directory, shared by the frontends.

   run_plan() writes the files of a Plan. For each file, build_output()
   writes a finished temporary file beside its final path, and
   publish_output() then gives it its final name, so that every file with
   its final name is complete. This includes archives, whose files are not
   written on their own. Nothing in the target is replaced unless the
   options allow it.'''

import errno
import logging

from concurrent.futures import BrokenExecutor, CancelledError
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum, StrEnum, unique
from typing import TYPE_CHECKING, Any, cast
lazy import os
lazy import shutil
lazy import stat

lazy from functools import partial
lazy from tempfile import TemporaryDirectory
lazy from uuid import uuid4

from frit.core.types.exceptions import FRITException
lazy from frit.core.file.node import FileBase, get_node
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.hash import hash_data
lazy from frit.core.util import (
    bytes_to_iec,
    copy_file_data,
    file_size,
    open_shared,
    path_dependencies_unchanged,
    publish_new_output,
    rename_path,
    set_aside_outputs,
)

lazy from .archive_output import holds_files
lazy from .output_path import TEMPORARY_ARCHIVE, TEMPORARY_PREFIX
lazy from .plan import PlannedArchive, PlannedOutput
lazy from .scan import ScanFailure, directory_contains

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping
    from concurrent.futures import Executor
    from pathlib import Path
    from typing import Final, Self

    from frit.core.file.node import Archive, WritableArchive
    from frit.core.file.patch import PatchLimits
    from frit.core.rom.base import ROM
    from frit.core.types.file import ROBinary

    from .archive_output import ArchiveFormat
    from .plan import Clash, GameName, Plan, PlannedGame
    from .selection import SkipReason, SourceRef, UnselectedGame

_LOGGER: Final = logging.getLogger(__name__)

_FULL: Final = frozenset({errno.ENOSPC, getattr(errno, 'EDQUOT', errno.ENOSPC)})

#: The hashes that data is compared by if none of its hashes are known.
_COMPARED: Final = ('sha256',)

#: The number of bytes copied at once when the copy can be cancelled.
_BLOCK_SIZE: Final = 1024 * 1024


@unique
class Overwrite(StrEnum):
    '''Which existing files are replaced: none, all, or those with other data than the file to write.

       `INVALID` differs from `MISMATCH` only for archives. These are then
       replaced if they cannot be read or do not hold the files of the game,
       rather than if the archive to write has other data.'''
    NEVER = 'never'
    ALWAYS = 'always'
    MISMATCH = 'mismatch'
    INVALID = 'invalid'


@unique
class Published(StrEnum):
    '''How a file got its final name.'''
    WRITTEN = 'written'
    REPLACED = 'replaced'


@unique
class StopReason(StrEnum):
    '''Why a run ended before all files were processed.'''
    DISK_FULL = 'disk-full'
    CANCELLED = 'cancelled'
    WORKER_LOST = 'worker-lost'


class WriteError(FRITException):
    '''Raised when a file cannot be written, for a reason other than an error of the system or of a format.'''


@dataclass(frozen=True, slots=True, kw_only=True)
class WriteOptions:
    '''How files are written below `target`, which can be sent to worker processes.

       `source` is the directory that was scanned, which nothing is written
       to. `archive_format` is the format of the archives in the plan, and
       is only needed if there are any. The other options are those of
       ManageOptions and ScanOptions.'''
    source: Path
    target: Path
    overwrite: Overwrite
    space_check: bool
    skip_patch_formats: tuple[str, ...]
    skip_container_formats: tuple[str, ...]
    patch_limits: PatchLimits
    archive_format: ArchiveFormat | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class BuiltOutput:
    '''The result of build_output().

       `temporary` is the finished file, which the caller has to publish or
       delete, or None if there was an error, which `error` then describes.
       `full` is True if the error is that the disk is full. If
       `cancelled` is True, there is neither a file nor an error, as the
       run was cancelled.'''
    path: Path
    temporary: Path | None = None
    error: str | None = None
    full: bool = False
    cancelled: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class ManageSummary:
    '''What a run did.

       `games_written` counts the games of which at least one file was
       written or replaced and none failed, and the other numbers count
       files: those written to a new path, those that replaced an existing
       file, those that were already present, and those not attempted after
       an error in the same game or because the run stopped, for the reason
       in `stopped`. `header_only_disks` counts the MAME disks in the plan
       that matched only by the SHA-1 in their header. An archive counts as
       one file, whatever it holds. The other fields are
       those of the Plan, with the errors from writing added.'''
    games_written: int
    files_written: int
    files_replaced: int
    files_present: int
    files_not_attempted: int
    skipped: frozendict[SkipReason, tuple[Path, ...]]
    incomplete: tuple[UnselectedGame, ...]
    clashes: tuple[Clash, ...]
    header_only_disks: int
    errors: tuple[ScanFailure, ...]
    stopped: StopReason | None = None

    @classmethod
    def unwritten(cls: type[Self], stopped: StopReason, errors: tuple[ScanFailure, ...] = ()) -> Self:
        '''Return the summary of a run that was stopped before the files to write were known.'''
        return cls(
            games_written=0, files_written=0, files_replaced=0, files_present=0, files_not_attempted=0, skipped=frozendict(), incomplete=(),
            clashes=(), header_only_disks=0, errors=errors, stopped=stopped,
        )

    @property
    def data(self: Self) -> dict[str, object]:
        '''The summary as plain data that can be written as YAML or JSON, with skipped files only counted.'''
        def name(game: GameName | UnselectedGame) -> dict[str, object]:
            return {'group': game.group, 'name': game.name}

        return {
            'games_written': self.games_written,
            'files_written': self.files_written,
            'files_replaced': self.files_replaced,
            'files_present': self.files_present,
            'files_not_attempted': self.files_not_attempted,
            'skipped': {reason.value: len(paths) for reason, paths in self.skipped.items()},
            'incomplete': [name(game) | {'missing': list(game.missing)} for game in self.incomplete],
            'clashes': [{'path': clash.path, 'games': list(map(name, clash.games))} for clash in self.clashes],
            'header_only_disks': self.header_only_disks,
            'errors': [{'path': str(failure.path), 'error': failure.error} for failure in self.errors],
            'stopped': None if self.stopped is None else self.stopped.value,
        }


class WriteObserver:
    '''Follows the progress of run_plan(), which calls the methods from the thread it was called from.

       The methods do nothing by default, so that subclasses only have to
       define those they need.'''
    __slots__ = ()

    def advance(self: Self) -> None:
        '''One of the files of the plan was written, found to be present, or failed, or will not be attempted.'''

    def error(self: Self, path: Path, error: str, /) -> None:
        '''The file at `path` could not be written or restored, as described by `error`, which does not name the path.'''


def check_directories(source: Path, target: Path, /) -> None:
    '''Raise ValueError if the source and target are the same directory or one contains the other, after resolving links.'''
    if directory_contains(source, target):
        raise ValueError(f'The target {target} is the source {source}, or is inside it')
    if directory_contains(target, source):
        raise ValueError(f'The source {source} is inside the target {target}')


def _is_full(error: BaseException | None, /) -> bool:
    '''Return whether an error was caused by a full disk, also if a format raised another error because of it.'''
    seen: set[int] = set()

    while error is not None and id(error) not in seen:
        if isinstance(error, OSError) and error.errno in _FULL:
            return True

        seen.add(id(error))
        error = error.__cause__ or error.__context__

    return False


def _describe(error: BaseException, /) -> str:
    '''Describe an error without the paths that an OSError names, which may be that of a temporary file.'''
    message = error.strerror if isinstance(error, OSError) else str(error)
    return '; '.join((message or type(error).__name__, *getattr(error, '__notes__', ())))


@contextmanager
def _open_source(source: SourceRef, options: WriteOptions) -> Iterator[ROBinary]:
    '''Open the data of a source, checking when it is opened and closed that no file it is read from changed since the scan.'''
    def check() -> None:
        if not path_dependencies_unchanged(source.fingerprints):
            raise WriteError(f'{source.path} or a file that belongs to it changed since it was scanned')

    check()

    if source.part is not None:
        # The patches are those found by the scan, not those that would be found now.
        load = cast('Callable[..., ROM]', FORMAT_REGISTRY[source.format])
        yield load(
            source.path,
            patches=source.patches,
            skip_patch_formats=options.skip_patch_formats,
            skip_container_formats=options.skip_container_formats,
            patch_limits=options.patch_limits,
        )[source.part]
    elif source.path.is_file():
        with open_shared(source.path) as stream:
            yield stream
    else:
        node = get_node(source.path, skip_container_formats=options.skip_container_formats)

        if not isinstance(node, FileBase):
            raise WriteError(f'{source.path} is no longer a file')

        with node.open('r') as member:
            yield member

    check()


def hash_source(source: SourceRef, /, options: WriteOptions, algorithms: Iterable[str] = _COMPARED) -> Mapping[str, str]:
    '''Return the hashes of the data of a source by name.'''
    with _open_source(source, options) as stream:
        return hash_data(stream, algorithms)


def output_folder(output: PlannedOutput | PlannedArchive, options: WriteOptions, /) -> Path:
    '''Return the folder that an output is written to, which may not exist yet.

       Raises WriteError if a symbolic link in the target leads the folder
       into the source.'''
    folder = options.target / output.path.parent

    if directory_contains(options.source, folder):
        raise WriteError('A link in the target leads into the source')

    return folder


def check_space(output: PlannedOutput, options: WriteOptions, /) -> None:
    '''Raise OSError with ENOSPC if the filesystem of the folder of an output has too little free space for it.

       Nothing is checked if `options.space_check` is False, or if the
       filesystem does not report its free space. Some, such as those of
       FUSE drivers without support for this, report a total size of 0.'''
    if not options.space_check:
        return

    folder = output_folder(output, options)

    # The missing folders are created on the filesystem of the closest one that exists.
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent

    try:
        usage = shutil.disk_usage(folder)
    except OSError as error:
        _LOGGER.info(f'Could not get the free space of {folder}: {error}')
        return

    if usage.total and usage.free < output.size:
        needed, left = bytes_to_iec(output.size), bytes_to_iec(usage.free)
        raise OSError(errno.ENOSPC, f'Not enough free space: {needed} needed, {left} free')


def _check_size(size: int, output: PlannedOutput, /) -> None:
    '''Raise WriteError if the size of the data read for an output is not the one found by the scan.'''
    if size != output.size:
        raise WriteError(f'The data has {size} bytes instead of the {output.size} found by the scan')


def _single_output(output: PlannedOutput | PlannedArchive, /) -> PlannedOutput | None:
    '''Return the output whose data is copied to a file, or None for an archive that has to be created.'''
    return output.copy if isinstance(output, PlannedArchive) else output


def _archive_class(options: WriteOptions, /) -> type[WritableArchive[Any]]:
    '''Return the class of the archives in the plan.'''
    assert options.archive_format is not None
    return options.archive_format.cls


@contextmanager
def _open_member(member: PlannedOutput, options: WriteOptions) -> Iterator[ROBinary]:
    '''Open the data of a file to add to an archive. The name of the file is added to errors, which do not tell what they are about.'''
    try:
        with _open_source(member.source, options) as source:
            yield source
            _check_size(file_size(source), member)
    except Exception as error:
        error.add_note(f'while adding {str(member.path)!r}')
        raise


def _create_archive(output: PlannedArchive, folder: Path, options: WriteOptions, /) -> Path:
    '''Create an archive, and return the path of the finished temporary file in `folder`.'''
    cls = _archive_class(options)
    archive_format = cast('ArchiveFormat', options.archive_format)
    temporary = folder / f'{TEMPORARY_PREFIX}{uuid4().hex}'

    try:
        with TemporaryDirectory(dir=folder, prefix=TEMPORARY_PREFIX) as directory:
            path = folder / directory / f'{TEMPORARY_ARCHIVE}{archive_format.extension}'
            members = ((str(member.path), partial(_open_member, member, options)) for member in output.members)
            cls.create_from_members(members, path, archive_format.flags)
            rename_path(path, temporary)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise

    return temporary


def _pass_block(cancelled: Callable[[], bool], block: bytes, /) -> bytes:
    '''Return a block that is being copied, or raise CancelledError if the run was cancelled.'''
    if cancelled():
        raise CancelledError

    return block


def build_output(
    output: PlannedOutput | PlannedArchive, options: WriteOptions, /, cancelled: Callable[[], bool] | None = None,
) -> BuiltOutput:
    '''Write the data of an output to a new temporary file in its folder, which is created if it does not exist.

       Archives are created in a temporary directory in the folder.

       The size of the data, and the state of every file it is read from,
       have to be those found by the scan. No exception is raised for
       errors, which are described by the result, and there is then no
       temporary file. `cancelled` is called between the blocks of the
       data, and the temporary file is deleted if it returns True, except
       that an archive that has to be created is always finished. This can
       run in a worker process.'''
    path = options.target / output.path
    temporary: Path | None = None

    try:
        folder = output_folder(output, options)
        folder.mkdir(parents=True, exist_ok=True)
        single = _single_output(output)

        if single is None:
            return BuiltOutput(path=path, temporary=_create_archive(cast('PlannedArchive', output), folder, options))

        candidate = folder / f'{TEMPORARY_PREFIX}{uuid4().hex}'

        with _open_source(single.source, options) as source, open(candidate, 'xb') as target:
            temporary = candidate

            if cancelled is None:
                copy_file_data(source, target)
            else:
                copy_file_data(source, target, buffer_size=_BLOCK_SIZE, transform=partial(_pass_block, cancelled))

            size = target.seek(0, os.SEEK_END)

        _check_size(size, single)
    except BaseException as error:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        if not isinstance(error, Exception):
            raise
        if isinstance(error, CancelledError):
            return BuiltOutput(path=path, cancelled=True)

        # Formats, including those from plugins, may raise any error for damaged data, which must not affect other games.
        return BuiltOutput(path=path, error=_describe(error), full=_is_full(error))

    return BuiltOutput(path=path, temporary=temporary)


def compare_output(output: PlannedOutput, options: WriteOptions, /) -> bool | BuiltOutput:
    '''Return whether the existing file at the path of an output, which has the same size, also has its data.

       No exception is raised for errors, which are described by a
       BuiltOutput instead. This can run in a worker process.'''
    path = options.target / output.path

    try:
        expected = output.digests or hash_source(output.source, options)

        with open_shared(path) as stream:
            return hash_data(stream, expected) == expected
    except Exception as error:
        # The data of the source may have to be read, which can raise any error, as for build_output().
        return BuiltOutput(path=path, error=_describe(error), full=_is_full(error))


def _same_contents(first: Path, second: Path, /) -> bool:
    '''Return whether two files have the same data.'''
    if first.stat().st_size != second.stat().st_size:
        return False

    with open_shared(first) as a, open_shared(second) as b:
        while block := a.read(_BLOCK_SIZE):
            if block != b.read(_BLOCK_SIZE):
                return False

    return True


def _read_archive[T](function: Callable[[], T], /) -> T | None:
    '''Return the result of a function that reads an existing archive, or None if it cannot be read. A full disk is still an error.'''
    try:
        return function()
    except Exception as error:
        # Backends may raise any error for damaged data.
        if _is_full(error):
            raise
        return None


def verify_archive(output: PlannedArchive, options: WriteOptions, /) -> bool | BuiltOutput:
    '''Return whether the existing file at the path of an archive can be read, and holds the files of the game.

       The names, sizes, and hashes of the members are compared, but not
       the creation flags. No exception is raised for errors, which are
       described by a BuiltOutput instead. This can run in a worker
       process.'''
    path = options.target / output.path
    cls = _archive_class(options)
    members = {str(member.path): member for member in output.members}

    def hash_member(archive: Archive, name: str, algorithms: Iterable[str]) -> Mapping[str, str]:
        with archive.open_member(name) as stream:
            return hash_data(stream, algorithms)

    def matches(archive: Archive) -> bool:
        '''Compare what the archive records without reading any data.'''
        if not holds_files(archive.members, members):
            return False

        sizes = ((archive.member_recorded_size(name), member.size) for name, member in members.items())
        return all(size is None or size == expected for size, expected in sizes)

    try:
        archive = _read_archive(lambda: cls(path))

        if archive is None or not _read_archive(partial(matches, archive)):
            return False

        for name, member in members.items():
            expected = member.digests or hash_source(member.source, options)

            if _read_archive(partial(hash_member, archive, name, tuple(expected))) != expected:
                return False
    except Exception as error:
        # The data of the source may have to be read, which can raise any error, as for build_output().
        return BuiltOutput(path=path, error=_describe(error), full=_is_full(error))

    return True


def publish_output(built: BuiltOutput, /, *, replace: bool = False) -> Published:
    '''Give the temporary file of a built output its final name, replacing an existing file only if `replace` is True.

       The temporary file is deleted if this fails.'''
    assert built.temporary is not None

    try:
        publish_new_output(built.temporary, built.path, replace=replace)
    finally:
        built.temporary.unlink(missing_ok=True)

    return Published.REPLACED if replace else Published.WRITTEN


@unique
class _State(Enum):
    '''What happened to an output so far. A `RESTORED` output was replaced, but the old file was put back.'''
    PENDING = 'pending'
    PRESENT = 'present'
    WRITTEN = 'written'
    REPLACED = 'replaced'
    RESTORED = 'restored'
    FAILED = 'failed'


class _GameFailed(Exception):
    '''Raised to undo what was replaced for a game after one of its files failed, or the run was stopped.'''
    __slots__ = ()


class _Writer:
    '''Writes the outputs of a plan and keeps track of their states. Instances are not meant to be used from several threads at once.'''
    __slots__ = (
        '__cancelled',
        '__counted',
        '__executor',
        '__observer',
        '__options',
        '__plan',
        'errors',
        'states',
        'stopped',
    )

    def __init__(
        self: Self, plan: Plan, options: WriteOptions, observer: WriteObserver, cancelled: Callable[[], bool] | None,
        executor: Executor | None,
    ) -> None:
        self.__plan = plan
        self.__options = options
        self.__observer = observer
        self.__cancelled = cancelled
        self.__executor = executor
        #: The positions of the outputs that the observer was told about.
        self.__counted: set[int] = set()
        self.errors: list[ScanFailure] = []
        self.states = [_State.PENDING] * len(plan.outputs)
        self.stopped: StopReason | None = None

    def __error(self: Self, path: Path, error: str) -> None:
        self.errors.append(ScanFailure(path=path, error=error))
        self.__observer.error(path, error)

    def advance(self: Self, *positions: int) -> None:
        '''Tell the observer about each of the given outputs that it was not told about before.'''
        for position in positions:
            if position not in self.__counted:
                self.__counted.add(position)
                self.__observer.advance()

    def __exists(self: Self, path: Path) -> bool:
        '''Return whether there is a file at the path of an output. Raises WriteError if there is something else.'''
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            return False

        if stat.S_ISREG(mode):
            return True

        kind = 'directory' if stat.S_ISDIR(mode) else 'symbolic link' if stat.S_ISLNK(mode) else 'special file'
        raise WriteError(f'There is a {kind} with the name of the file')

    def __run[**P, T](self: Self, function: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs) -> T:
        '''Call a function as a task of the executor, if there is one.'''
        return function(*args, **kwargs) if self.__executor is None else self.__executor.submit(function, *args, **kwargs).result()

    def __keeps(self: Self, output: PlannedOutput | PlannedArchive, path: Path) -> bool | BuiltOutput:
        '''Return whether an existing file is kept instead of being replaced with an output, or the error from comparing them.

           An archive that has to be created first to be compared is not
           kept by this.'''
        match self.__options.overwrite:
            case Overwrite.NEVER:
                return True
            case Overwrite.ALWAYS:
                return False
            case Overwrite.INVALID if isinstance(output, PlannedArchive):
                return self.__run(verify_archive, output, self.__options)
            case Overwrite.MISMATCH | Overwrite.INVALID:
                single = _single_output(output)
                return single is not None and path.stat().st_size == single.size and self.__run(compare_output, single, self.__options)

    def __write(self: Self, output: PlannedOutput | PlannedArchive, set_aside: Callable[[Path], bool] | None) -> tuple[_State, str | None, bool]:
        '''Write an output, returning its new state, and the description of the error and whether the disk is full if it failed.

           If `set_aside` is given, an existing file is moved with it
           rather than replaced directly. Raises CancelledError if the run
           was cancelled, and BrokenExecutor if a worker process was lost.'''
        path = self.__options.target / output.path

        try:
            output_folder(output, self.__options)
            exists = self.__exists(path)

            keeps = exists and self.__keeps(output, path)

            if isinstance(keeps, BuiltOutput):
                return _State.FAILED, keeps.error, keeps.full
            if keeps:
                return _State.PRESENT, None, False

            single = _single_output(output)

            if single is not None:
                # The size of an archive is not known before it is created.
                check_space(single, self.__options)

            built = self.__run(build_output, output, self.__options, self.__cancelled)

            if built.cancelled:
                raise CancelledError
            if built.error is not None:
                return _State.FAILED, built.error, built.full
            if exists:
                temporary = cast('Path', built.temporary)
                compared = single is None and self.__options.overwrite is Overwrite.MISMATCH

                try:
                    if compared and self.__run(_same_contents, temporary, path):
                        temporary.unlink()
                        return _State.PRESENT, None, False
                    if set_aside is not None:
                        set_aside(path)
                except BaseException:
                    temporary.unlink(missing_ok=True)
                    raise

            publish_output(built, replace=exists and set_aside is None)
        except (BrokenExecutor, CancelledError):
            raise
        except Exception as error:
            return _State.FAILED, _describe(error), _is_full(error)

        return _State.REPLACED if exists else _State.WRITTEN, None, False

    def __write_files(self: Self, game: PlannedGame, set_aside: Callable[[Path], bool] | None) -> None:
        '''Write the outputs of a game that are not written yet. Raises _GameFailed if one of them fails, or the run is stopped.'''
        for position in game.outputs:
            if self.states[position] not in {_State.PENDING, _State.RESTORED}:
                continue

            output = self.__plan.outputs[position]

            try:
                if self.__cancelled is not None and self.__cancelled():
                    raise CancelledError

                self.states[position], error, full = self.__write(output, set_aside)
            except (BrokenExecutor, CancelledError) as stop:
                # The file was not written, and is not at fault, so it counts as not attempted.
                self.stopped = StopReason.CANCELLED if isinstance(stop, CancelledError) else StopReason.WORKER_LOST
                raise _GameFailed from None

            if error is not None:
                self.__error(self.__options.target / output.path, error)
                self.stopped = StopReason.DISK_FULL if full else None
                raise _GameFailed

            self.advance(position)

    def write_game(self: Self, game: PlannedGame) -> None:
        '''Write the outputs of a game that are not written yet, or none of them if one failed before.

           If the game has several files, those that it replaced are
           restored if one of its files fails or the run is stopped.'''
        if any(self.states[position] is _State.FAILED for position in game.outputs):
            return

        done = {position for position in game.outputs if self.states[position] is _State.REPLACED}

        try:
            if len(game.outputs) == 1:
                self.__write_files(game, None)
                return

            with set_aside_outputs() as set_aside:
                self.__write_files(game, set_aside)
        except _GameFailed:
            self.__undo(game, done, _State.RESTORED)
        except ExceptionGroup as group:
            # The error that is the context was already handled, unless it is one that ends the program.
            if group.__context__ is not None:
                if not isinstance(group.__context__, _GameFailed):
                    raise group.__context__ from group
                # It is not known which of the old files are missing, so none of these paths are used for other games.
                self.__undo(game, done, _State.FAILED)

            for error in group.exceptions:
                name = getattr(error, 'filename', None)
                self.__error(self.__options.target if name is None else type(self.__options.target)(name), _describe(error))

    def __undo(self: Self, game: PlannedGame, done: set[int], state: _State) -> None:
        '''Set the state of the outputs that were replaced for a game, other than those `done` before it.'''
        for position in game.outputs:
            if self.states[position] is _State.REPLACED and position not in done:
                self.states[position] = state


def run_plan(
    plan: Plan,
    options: WriteOptions,
    observer: WriteObserver | None = None,
    cancelled: Callable[[], bool] | None = None,
    executor: Executor | None = None,
) -> ManageSummary:
    '''Write the files of a plan in order, one at a time, and return what was done.

       Existing files are kept or replaced as given by
       `options.overwrite`. Files that are kept are not built, and are only
       read if their data is compared. A directory, symbolic link, or
       special file at the path of a file is always an error.

       After an error, the remaining files of the same game are not
       attempted, but the new files it already has are kept. A file that
       several games need is written with the first of them, and tried again
       with the next one if that game fails before the file is attempted.
       If the file itself fails, none of the games are completed. If the disk is
       full, the run stops.

       If a game has several files, the old files that it replaces are set
       aside with frit.core.util.set_aside_outputs() until all of its files
       are written, and restored if one of them fails. A file that was
       replaced and then restored is not counted in the summary, unless
       another game replaces it later.

       `cancelled` is called before each file, and while the data of a file
       is copied. When it returns True, the run stops, the file being
       written is deleted, and the old files of its game are restored.

       If `executor` is given, the data of the files is read and written by
       its tasks, still one at a time. `cancelled` MUST then be picklable
       if it is a process pool, and the executor MAY cancel its tasks once
       it returns True. The run also stops if the executor breaks.'''
    if observer is None:
        observer = WriteObserver()

    writer = _Writer(plan, options, observer, cancelled, executor)
    # The last game that needs each output.
    last = {position: index for index, game in enumerate(plan.games) for position in game.outputs}

    for index, game in enumerate(plan.games):
        writer.write_game(game)

        if writer.stopped is not None:
            break

        # The files that failed, or were not attempted because of that, are left. A later game may still write the latter.
        writer.advance(*(
            position for position in game.outputs if writer.states[position] is not _State.PENDING or last[position] == index
        ))

    states = writer.states
    new = {_State.WRITTEN, _State.REPLACED}
    finished = {_State.PRESENT, *new}

    return ManageSummary(
        games_written=sum(
            all(states[position] in finished for position in game.outputs) and any(states[position] in new for position in game.outputs)
            for game in plan.games
        ),
        files_written=states.count(_State.WRITTEN),
        files_replaced=states.count(_State.REPLACED),
        files_present=states.count(_State.PRESENT),
        files_not_attempted=states.count(_State.PENDING),
        skipped=plan.skipped,
        incomplete=plan.incomplete,
        clashes=plan.clashes,
        header_only_disks=sum(isinstance(output, PlannedOutput) and output.header_only for output in plan.outputs),
        errors=(*plan.errors, *writer.errors),
        stopped=writer.stopped,
    )


__all__: Final = (
    'BuiltOutput',
    'ManageSummary',
    'Overwrite',
    'Published',
    'StopReason',
    'WriteError',
    'WriteObserver',
    'WriteOptions',
    'build_output',
    'check_directories',
    'check_space',
    'compare_output',
    'hash_source',
    'output_folder',
    'publish_output',
    'run_plan',
    'verify_archive',
)
