# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Writing of planned files to a target directory, shared by the frontends.

   run_plan() writes the files of a Plan. For each file, build_output()
   writes a finished temporary file beside its final path, and
   publish_output() then gives it its final name, so that every file with
   its final name is complete. This includes archives, whose files are not
   written on their own. A converted ROM can have several files, and is
   complete if its primary file has its final name. Nothing in the target
   is replaced unless the options allow it. Auxiliary files are written
   last, so that nothing about them can affect the games.'''

import errno
import logging

from concurrent.futures import BrokenExecutor, CancelledError
from contextlib import contextmanager
from dataclasses import dataclass, replace
from enum import Enum, StrEnum, unique
from typing import TYPE_CHECKING, Any, cast
lazy import os
lazy import shutil
lazy import stat

lazy from functools import partial
lazy from pathlib import Path, PurePosixPath
lazy from tempfile import TemporaryDirectory, mkdtemp
lazy from uuid import uuid4

from frit.core.types.exceptions import FRITException
lazy from frit.core.file.node import FileBase, get_node, join_archive_member
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.hash import hash_data
lazy from frit.core.rom.trim import Padding
lazy from frit.core.util import (
    ReflinkUnsupported,
    bytes_to_iec,
    copy_file_data,
    file_size,
    open_shared,
    path_dependencies_unchanged,
    path_fingerprint,
    publish_new_output,
    publish_outputs,
    reflink_file,
    rename_path,
    set_aside_outputs,
    staged_outputs,
)

lazy from .archive_output import holds_files
lazy from .output_path import TEMPORARY_ARCHIVE, TEMPORARY_PREFIX, path_key
lazy from .plan import PlannedArchive, PlannedConversion, PlannedOutput
lazy from .rom_cache import LoadSettings, cached_roms, open_rom_cache
lazy from .scan import ScanFailure, directory_contains
lazy from .selection import HeaderResult, SourceRef, TrimResult

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
    from concurrent.futures import Executor
    from contextlib import AbstractContextManager
    from typing import Final, Self

    from frit.config.model import CacheConfig
    from frit.core.file.node import Archive, WritableArchive
    from frit.core.file.patch import PatchLimits
    from frit.core.rom.base import ROM
    from frit.core.rom.cache import ROMDiskCache
    from frit.core.rom.convert import ConversionOptionInput
    from frit.core.types.file import ROBinary
    from frit.core.util import PathDependency

    from .archive_output import ArchiveFormat
    from .plan import Clash, GameName, Plan, PlannedFile, PlannedGame
    from .selection import SkipReason, UnselectedGame

_LOGGER: Final = logging.getLogger(__name__)

_FULL: Final = frozenset({errno.ENOSPC, getattr(errno, 'EDQUOT', errno.ENOSPC)})

#: The hashes that data is compared by if none of its hashes are known.
_COMPARED: Final = ('sha256',)

#: The number of bytes copied at once when the copy can be cancelled.
_BLOCK_SIZE: Final = 1024 * 1024


@unique
class Overwrite(StrEnum):
    '''Which existing files are replaced: none, all, or those with other data than the file to write.

       `INVALID` differs from `MISMATCH` only for archives and converted
       ROMs. Archives are then replaced if they cannot be read or do not hold
       the files of the game, and converted ROMs if they cannot be read in
       their format, rather than if the files to write have other data.'''
    NEVER = 'never'
    ALWAYS = 'always'
    MISMATCH = 'mismatch'
    INVALID = 'invalid'


@unique
class Reflink(StrEnum):
    '''Whether files are copied as reflinks, which share their storage with the source until one of them is changed.

       This applies to outputs with the unchanged data of one file on disk.
       `AUTO` copies the data if a reflink is not possible, and with
       `ALWAYS`, this is an error, except for empty files, which have no data
       to share. With both, the further copies of a game are created as
       reflinks of the first one where possible, whatever its source is.'''
    AUTO = 'auto'
    ALWAYS = 'always'
    NEVER = 'never'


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
       is only needed if there are any. `convert_options` holds the options
       to convert ROMs with by the IDs of the formats converted from and to,
       without those configured for a plugin. `cache` holds the settings of the
       ROM cache, or is None to not use it. The other options are those of
       ManageOptions and ScanOptions.'''
    source: Path
    target: Path
    overwrite: Overwrite
    reflink: Reflink
    space_check: bool
    skip_patch_formats: tuple[str, ...]
    skip_container_formats: tuple[str, ...]
    patch_limits: PatchLimits
    archive_format: ArchiveFormat | None = None
    convert_options: Mapping[tuple[str, str], Mapping[str, ConversionOptionInput]] = frozendict()
    cache: CacheConfig | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class BuiltOutput:
    '''The result of build_output() or reflink_output().

       `temporary` is the finished file, which the caller has to publish or
       delete, or None if there was an error, which `error` then describes.
       For a converted ROM, it is a directory with the finished files, whose
       names are given by `names`, with that of the primary file last.
       `full` is True if the error is that the disk is full. If
       `cancelled` is True, there is neither a file nor an error, as the
       run was cancelled.'''
    path: Path
    temporary: Path | None = None
    names: tuple[str, ...] = ()
    error: str | None = None
    full: bool = False
    cancelled: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class ManageSummary:
    '''What a run did.

       `games_written` counts the games of which at least one file was
       written or replaced and all are finished, including those of all
       planned copies of the game. The other numbers count files, with
       those of every copy: those written to a new path, those that replaced
       an existing file, those that were already present, and those not
       attempted after an error in the same copy or because the run stopped,
       for the reason in `stopped`. `header_only_disks` counts the MAME disks in the plan
       that matched only by the SHA-1 in their header, and `not_converted`
       the ROMs that are in a format to convert, but that were to be copied.
       An archive counts as one file, whatever it holds, and so does a
       converted ROM, however many files it has. The other fields are those
       of the Plan, with the errors from writing added.

       `files_untrimmed` counts the files written or already present that
       are the full dumps of trimmed ROMs, and `files_kept_trimmed` those
       that are trimmed ROMs copied or converted as they are.
       `files_unverified` counts the files in `files_untrimmed` that were
       only restored from the footer of the ROM, without a DAT that confirms
       them. Unlike for the other numbers, each member of an archive counts.

       Auxiliary files are only counted by the fields whose names start with
       `auxiliary`, which have the same meaning as those for other files.
       `auxiliary_skipped` counts those that belong to a game that was
       planned, but were left out, for the reasons in `auxiliary_warnings`.'''
    games_written: int
    files_written: int
    files_replaced: int
    files_present: int
    files_not_attempted: int
    skipped: frozendict[SkipReason, tuple[Path, ...]]
    incomplete: tuple[UnselectedGame, ...]
    clashes: tuple[Clash, ...]
    header_only_disks: int
    not_converted: int
    errors: tuple[ScanFailure, ...]
    stopped: StopReason | None = None
    auxiliary_written: int = 0
    auxiliary_replaced: int = 0
    auxiliary_present: int = 0
    auxiliary_not_attempted: int = 0
    auxiliary_skipped: int = 0
    auxiliary_warnings: tuple[str, ...] = ()
    files_untrimmed: int = 0
    files_kept_trimmed: int = 0
    files_header_stripped: int = 0
    files_header_kept: int = 0
    files_unverified: int = 0
    cache_preloaded: int = 0
    cache_reused: int = 0

    @classmethod
    def unwritten(cls: type[Self], stopped: StopReason, errors: tuple[ScanFailure, ...] = ()) -> Self:
        '''Return the summary of a run that was stopped before the files to write were known.'''
        return cls(
            games_written=0, files_written=0, files_replaced=0, files_present=0, files_not_attempted=0, skipped=frozendict(), incomplete=(),
            clashes=(), header_only_disks=0, not_converted=0, errors=errors, stopped=stopped, auxiliary_written=0, auxiliary_replaced=0,
            auxiliary_present=0, auxiliary_not_attempted=0, auxiliary_skipped=0, auxiliary_warnings=(),
        )

    @property
    def data(self: Self) -> dict[str, object]:
        '''The summary as plain data that can be written as YAML or JSON, with skipped files only counted.'''
        def name(game: GameName | UnselectedGame) -> dict[str, object]:
            return {'group': game.group, 'name': game.name}

        return {
            'games_written': self.games_written,
            'cache_preloaded': self.cache_preloaded,
            'cache_reused': self.cache_reused,
            'files_written': self.files_written,
            'files_replaced': self.files_replaced,
            'files_present': self.files_present,
            'files_not_attempted': self.files_not_attempted,
            'files_untrimmed': self.files_untrimmed,
            'files_kept_trimmed': self.files_kept_trimmed,
            'files_header_stripped': self.files_header_stripped,
            'files_header_kept': self.files_header_kept,
            'files_unverified': self.files_unverified,
            'auxiliary_written': self.auxiliary_written,
            'auxiliary_replaced': self.auxiliary_replaced,
            'auxiliary_present': self.auxiliary_present,
            'auxiliary_not_attempted': self.auxiliary_not_attempted,
            'auxiliary_skipped': self.auxiliary_skipped,
            'auxiliary_warnings': list(self.auxiliary_warnings),
            'skipped': {reason.value: len(paths) for reason, paths in self.skipped.items()},
            'incomplete': [name(game) | {'missing': list(game.missing)} for game in self.incomplete],
            'clashes': [{'path': clash.path, 'games': list(map(name, clash.games))} for clash in self.clashes],
            'header_only_disks': self.header_only_disks,
            'not_converted': self.not_converted,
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

    def warn(self: Self, message: str, /) -> None:
        '''An auxiliary file was left out for a reason that was only found while writing, as described by `message`.'''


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

    if message is None and isinstance(error, FRITException):
        # Errors such as CHDError are also an OSError, but only have a message.
        message = str(error)

    return '; '.join((message or type(error).__name__, *getattr(error, '__notes__', ())))


def load_source(
    source: SourceRef, /, *, skip_patch_formats: Collection[str], skip_container_formats: Collection[str], patch_limits: PatchLimits,
) -> ROM:
    '''Load the ROM that a source belongs to, with the options that the scan used.'''
    load = cast('Callable[..., ROM]', FORMAT_REGISTRY[source.format])
    return load(
        source.path,
        # The patches are those found by the scan, not those that would be found now.
        patches=source.patches,
        skip_patch_formats=skip_patch_formats,
        skip_container_formats=skip_container_formats,
        patch_limits=patch_limits,
    )


def _load(source: SourceRef, options: WriteOptions, /) -> ROM:
    return load_source(
        source, skip_patch_formats=options.skip_patch_formats, skip_container_formats=options.skip_container_formats,
        patch_limits=options.patch_limits,
    )


@contextmanager
def cached_source(
    source: SourceRef, rom_path: Path, cache: ROMDiskCache | None, /, *, skip_patch_formats: Collection[str],
    skip_container_formats: Collection[str], patch_limits: PatchLimits,
) -> Iterator[ROM]:
    '''Load the ROM at `rom_path` that a source belongs to, with the hashes that `cache` knows, and store those that the block computes.

       The settings of the cache lookup include whether checksums recorded by
       archives are verified, as get_verify_recorded_hashes() returns it when
       this is entered.'''
    settings = LoadSettings(
        path=rom_path, format=source.format, skip_patch_formats=frozenset(skip_patch_formats),
        skip_container_formats=frozenset(skip_container_formats), patches=source.patches, patch_limits=patch_limits,
    )

    with cached_roms(cache) as roms:
        yield roms.chosen(settings).load(lambda: load_source(
            replace(source, path=rom_path), skip_patch_formats=skip_patch_formats, skip_container_formats=skip_container_formats,
            patch_limits=patch_limits,
        ))


def check_unchanged(source: SourceRef, /) -> None:
    '''Raise WriteError if any of the files that a source is read from changed since the scan.'''
    if not path_dependencies_unchanged(source.fingerprints):
        raise WriteError(f'{source.path} or a file that belongs to it changed since it was scanned')


@contextmanager
def _open_source(source: SourceRef, options: WriteOptions) -> Iterator[ROBinary]:
    '''Open the data of a source, checking when it is opened and closed that no file it is read from changed since the scan.'''
    check_unchanged(source)

    if source.part is not None:
        yield _load(source, options)[source.part]
    elif source.path.is_file():
        with open_shared(source.path) as stream:
            yield stream
    else:
        node = get_node(source.path, skip_container_formats=options.skip_container_formats)

        if not isinstance(node, FileBase):
            raise WriteError(f'{source.path} is no longer a file')

        with node.open('r') as member:
            yield member

    check_unchanged(source)


def _cached_hashes(source: SourceRef, options: WriteOptions, algorithms: tuple[str, ...]) -> Mapping[str, str] | None:
    '''Return the hashes of the data of a source from its ROM, which takes them from the ROM cache or adds them to it.

       Returns None if there is no cache, or if the data has to be read
       without the ROM, such as after an error.'''
    cache = None if options.cache is None or source.rom_path is None else open_rom_cache(options.cache)

    if cache is None or source.rom_path is None:
        return None

    check_unchanged(source)

    try:
        with cached_source(
            source, source.rom_path, cache, skip_patch_formats=options.skip_patch_formats,
            skip_container_formats=options.skip_container_formats, patch_limits=options.patch_limits,
        ) as rom:
            view = next((
                view for view in rom.match_views
                if (view.path == source.path if source.part is None else view.part == source.part)
            ), None)

            if view is None and source.part is not None and (padding := Padding.from_part(source.part)) is not None:
                view = rom.untrimmed_view(padding)

            digests = None if view is None else rom.hashes.match_digests(view, algorithms)
    except (FRITException, OSError, ValueError) as error:
        _LOGGER.debug(f'Hashing {source.path} without its ROM: {error}')
        return None

    cache.flush()
    check_unchanged(source)
    return digests


def hash_source(source: SourceRef, /, options: WriteOptions, algorithms: Iterable[str] = _COMPARED) -> Mapping[str, str]:
    '''Return the hashes of the data of a source by name, using the ROM cache if `options` has its settings.'''
    algorithms = tuple(algorithms)

    if (known := _cached_hashes(source, options, algorithms)) is not None:
        return known

    with _open_source(source, options) as stream:
        return hash_data(stream, algorithms)


def output_folder(output: PlannedFile | PlannedArchive, options: WriteOptions, /) -> Path:
    '''Return the folder that an output is written to, which may not exist yet.

       Raises WriteError if a symbolic link in the target leads the folder
       into the source.'''
    folder = options.target / output.path.parent

    if directory_contains(options.source, folder):
        raise WriteError('A link in the target leads into the source')

    return folder


def _existing_folder(folder: Path, /) -> Path:
    '''Return the closest folder that exists, on whose filesystem the missing folders are created.'''
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent

    return folder


def _reflink_devices(output: PlannedOutput, options: WriteOptions, /) -> tuple[int, int] | None:
    '''Return the devices of the source and the folder of an output, or None if its data is not that of one unchanged file on disk.'''
    source = output.source

    if source.part is not None or not source.path.is_file():
        return None

    return source.path.stat().st_dev, _existing_folder(output_folder(output, options)).stat().st_dev


def check_space(output: PlannedOutput, options: WriteOptions, /) -> None:
    '''Raise OSError with ENOSPC if the filesystem of the folder of an output has too little free space for it.

       Nothing is checked if `options.space_check` is False, or if the
       filesystem does not report its free space. Some, such as those of
       FUSE drivers without support for this, report a total size of 0.'''
    if not options.space_check:
        return

    folder = _existing_folder(output_folder(output, options))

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


def _copy_part(source: SourceRef, path: Path, options: WriteOptions, cancelled: Callable[[], bool] | None, /) -> None:
    '''Write the full dump of a trimmed ROM, which is the part named by its source, to a new file.'''
    assert source.part is not None
    padding = Padding.from_part(source.part)

    with _open_source(source, options) as data, open(path, 'xb') as target:
        if cancelled is None:
            copy_file_data(data, target)
        else:
            copy_file_data(data, target, buffer_size=_BLOCK_SIZE, transform=partial(_pass_block, cancelled))

        expected = file_size(data) if padding is None else padding.size
        size = target.seek(0, os.SEEK_END)

    if size != expected:
        raise WriteError(f'The full dump of the trimmed ROM has the wrong size: {size} bytes')


def _run_converter(output: PlannedConversion, source: SourceRef, path: Path, options: WriteOptions, /) -> object:
    '''Convert a file to the format of `output` with the options for it, returning the result of the converter.

       `source` is the source of `output`, or a temporary file with other data of it in another format.'''
    convert_options = options.convert_options.get((output.source.format, output.format), frozendict())
    return cast('type[ROM]', FORMAT_REGISTRY[output.format]).convert(_load(source, options), path, convert_options)


def _convert_untrimmed(
    output: PlannedConversion, path: Path, options: WriteOptions, cancelled: Callable[[], bool] | None, /,
) -> object:
    '''Convert the full dump of a trimmed ROM to a file, returning the result of the converter.

       Converters only read files, so the dump is first written to a
       temporary file beside the directory of the output, where it is not
       taken for a converted file. This is not needed if the output has the
       format of the dump.'''
    fmt = cast('type[ROM]', FORMAT_REGISTRY[output.source.format])
    rules = fmt.META.trimming
    part_format = fmt.META.id if rules is None or rules.part_format is None else rules.part_format

    if part_format == output.format:
        _copy_part(output.source, path, options, cancelled)
        return None

    extension = FORMAT_REGISTRY.output_extension(cast('type[ROM]', FORMAT_REGISTRY[part_format]))

    with TemporaryDirectory(dir=path.parent.parent, prefix=TEMPORARY_PREFIX) as folder:
        # The name given by the temporary directory may be relative to it.
        full = path.parent.parent / folder / f'full{extension}'
        _copy_part(output.source, full, options, cancelled)
        source = SourceRef(path=full, format=part_format)
        return _run_converter(output, source, path, options)


def _convert_headerless(
    output: PlannedConversion, path: Path, options: WriteOptions, cancelled: Callable[[], bool] | None, /,
) -> object:
    '''Convert a ROM matched by its headerless data to a file, returning the result of the converter.

       The ROM is converted directly if the target can consume its format,
       as the headerless data may not be recognizable by itself. Otherwise,
       the format of the headerless data is detected among those that the
       target can consume.'''
    target = cast('type[ROM]', FORMAT_REGISTRY[output.format])
    converter = target.META.converter

    if converter is not None and output.source.format in converter.formats:
        return _run_converter(output, output.source, path, options)

    formats = (output.format, *sorted(converter.formats)) if converter is not None else (output.format,)
    with TemporaryDirectory(dir=path.parent.parent, prefix=TEMPORARY_PREFIX) as folder:
        stripped = Path(folder) / path.name
        _copy_part(output.source, stripped, options, cancelled)
        matches = FORMAT_REGISTRY.detect_format(stripped, formats=formats, ignore_extensions=True)
        if not matches:
            return NotImplemented
        source_format = matches[0][0].META.id
        if source_format == output.format:
            rename_path(stripped, path)
            return None
        return _run_converter(output, SourceRef(path=stripped, format=source_format), path, options)


def _convert(
    output: PlannedConversion, directory: Path, options: WriteOptions, /, cancelled: Callable[[], bool] | None = None,
) -> tuple[str, ...]:
    '''Convert a ROM, writing its files to an empty directory, and return their names, with that of the primary file last.

       `cancelled` only stops writing the full dump of a trimmed ROM, and
       not the conversion itself.'''
    check_unchanged(output.source)
    name = output.path.name
    result: object

    if output.source.part is None:
        result = _run_converter(output, output.source, directory / name, options)
    elif output.header_result is HeaderResult.STRIPPED:
        result = _convert_headerless(output, directory / name, options, cancelled)
    else:
        result = _convert_untrimmed(output, directory / name, options, cancelled)

    if result is NotImplemented or not (directory / name).is_file():
        raise WriteError(f'The ROM could not be converted to {output.format}')

    check_unchanged(output.source)
    return staged_outputs(directory, name)


def _paths_and_folders(paths: Iterable[PurePosixPath], /) -> set[str]:
    '''Return the keys, as given by path_key(), of paths and of all folders they are in.'''
    return {path_key(each) for path in paths for each in (path, *path.parents[:-1])}


def _convert_members(
    output: PlannedArchive, directory: Path, options: WriteOptions, cancelled: Callable[[], bool] | None, /,
) -> Iterator[tuple[str, Callable[[], AbstractContextManager[ROBinary]]]]:
    '''Return the names and data of the files to add to an archive, converting the ROMs in new folders in `directory`.'''
    taken = _paths_and_folders(member.path for member in output.members)

    for number, member in enumerate(output.members):
        if isinstance(member, PlannedOutput):
            yield str(member.path), partial(_open_member, member, options)
            continue

        folder = directory / f'{number:04}'
        folder.mkdir()

        try:
            names = _convert(member, folder, options, cancelled)

            for name in names[:-1]:
                if (key := path_key(member.path.with_name(name))) in taken:
                    raise WriteError(f'The additional file {name!r} has the path of another file')

                taken.add(key)
        except Exception as error:
            error.add_note(f'while adding {str(member.path)!r}')
            raise

        for name in names:
            yield str(member.path.with_name(name)), partial(open_shared, folder / name)


def _create_archive(output: PlannedArchive, folder: Path, options: WriteOptions, cancelled: Callable[[], bool] | None, /) -> Path:
    '''Create an archive, and return the path of the finished temporary file in `folder`.'''
    cls = _archive_class(options)
    archive_format = cast('ArchiveFormat', options.archive_format)
    temporary = folder / f'{TEMPORARY_PREFIX}{uuid4().hex}'

    try:
        with TemporaryDirectory(dir=folder, prefix=TEMPORARY_PREFIX) as directory:
            path = folder / directory / f'{TEMPORARY_ARCHIVE}{archive_format.extension}'
            cls.create_from_members(_convert_members(output, folder / directory, options, cancelled), path, archive_format.flags)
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


def _remove_built(temporary: Path, /) -> None:
    '''Delete what is left of a built output.'''
    if temporary.is_dir():
        shutil.rmtree(temporary, ignore_errors=True)
    else:
        temporary.unlink(missing_ok=True)


def _failed_output(path: Path, temporary: Path | None, error: BaseException, /) -> BuiltOutput:
    '''Delete what was built of an output, and return the result for the error, or raise it again if it ends the program.'''
    if temporary is not None:
        _remove_built(temporary)
    if not isinstance(error, Exception):
        raise error
    if isinstance(error, CancelledError):
        return BuiltOutput(path=path, cancelled=True)

    # Formats, including those from plugins, may raise any error for damaged data, which must not affect other games.
    return BuiltOutput(path=path, error=_describe(error), full=_is_full(error))


def reflink_output(output: PlannedOutput, options: WriteOptions, /) -> BuiltOutput | None:
    '''Create a reflink of the source of an output as a new temporary file in its folder, which is created if it does not exist.

       The source has to be a file on disk whose data is not changed. If a
       reflink is not possible, the result is None, or describes this as an
       error if `options.reflink` is `ALWAYS`. Otherwise, the same rules
       apply as for build_output(), except that the free space does not
       matter and that this cannot be cancelled.'''
    path = options.target / output.path
    temporary: Path | None = None

    try:
        folder = output_folder(output, options)
        folder.mkdir(parents=True, exist_ok=True)
        candidate = folder / f'{TEMPORARY_PREFIX}{uuid4().hex}'
        check_unchanged(output.source)
        reflink_file(output.source.path, candidate)
        temporary = candidate
        check_unchanged(output.source)
        _check_size(candidate.stat().st_size, output)
    except BaseException as error:
        if isinstance(error, ReflinkUnsupported):
            if options.reflink is not Reflink.ALWAYS:
                return None
            error = WriteError(f'A reflink is not possible: {_describe(error)}')

        return _failed_output(path, temporary, error)

    return BuiltOutput(path=path, temporary=temporary)


def _member_names(output: PlannedFile | PlannedArchive, /) -> frozenset[str]:
    '''Return the exact names of the planned members of an archive, or nothing for any other output.'''
    return frozenset(str(member.path) for member in output.members) if isinstance(output, PlannedArchive) else frozenset()


def _reflink_copy(
    output: PlannedFile | PlannedArchive, first: tuple[PathDependency, ...], options: WriteOptions, /,
) -> BuiltOutput | None:
    '''Create an output as reflinks of the files in the target that were written for another copy of the game, as for build_output().

       `first` holds these files with their states after they were written.
       There are several for a converted ROM, with the primary file last.
       The result is None if a reflink is not possible, and describes any
       other error, such as if one of the files changed.'''
    path = options.target / output.path
    built: Path | None = None

    try:
        folder = output_folder(output, options)
        folder.mkdir(parents=True, exist_ok=True)

        if isinstance(output, PlannedConversion):
            built = folder / mkdtemp(dir=folder, prefix=TEMPORARY_PREFIX)
            files = tuple(built / source.name for source, _ in first)
        else:
            files = (folder / f'{TEMPORARY_PREFIX}{uuid4().hex}',)

        for (source, state), file in zip(first, files, strict=True):
            if not path_dependencies_unchanged(((source, state),)):
                raise WriteError(f'{source} changed since it was written')
            if state is not None and state[4]:
                reflink_file(source, file)
            else:
                # An empty file has no data to share, which reflink_file() refuses.
                file.touch(exist_ok=False)

            built = built or file

            if not path_dependencies_unchanged(((source, state),)):
                raise WriteError(f'{source} changed since it was written')
    except BaseException as error:
        failed = _failed_output(path, built, error)
        return None if isinstance(error, ReflinkUnsupported) else failed

    return BuiltOutput(path=path, temporary=built, names=tuple(file.name for file in files) if isinstance(output, PlannedConversion) else ())


def build_output(
    output: PlannedFile | PlannedArchive, options: WriteOptions, /, cancelled: Callable[[], bool] | None = None,
) -> BuiltOutput:
    '''Write the data of an output to a new temporary file in its folder, which is created if it does not exist.

       Archives are created in a temporary directory in the folder, and
       converted ROMs are left in one, as they may have several files.

       The size of the data, and the state of every file it is read from,
       have to be those found by the scan. No exception is raised for
       errors, which are described by the result, and there is then no
       temporary file. `cancelled` is called between the blocks of the
       data, and the temporary file is deleted if it returns True, except
       that an archive that has to be created and a conversion are always
       finished, unless the full dump of a trimmed ROM is being written for
       them. This can run in a worker process.'''
    path = options.target / output.path
    temporary: Path | None = None

    try:
        folder = output_folder(output, options)
        folder.mkdir(parents=True, exist_ok=True)

        if isinstance(output, PlannedConversion):
            temporary = folder / mkdtemp(dir=folder, prefix=TEMPORARY_PREFIX)
            return BuiltOutput(path=path, temporary=temporary, names=_convert(output, temporary, options, cancelled))

        single = _single_output(output)

        if single is None:
            return BuiltOutput(path=path, temporary=_create_archive(cast('PlannedArchive', output), folder, options, cancelled))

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
        return _failed_output(path, temporary, error)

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


def _same_files(first: Path, second: Path, names: Iterable[str], /) -> frozenset[str]:
    '''Return which of the given names are those of files with the same data in both directories.'''
    return frozenset(name for name in names if _same_contents(first / name, second / name))


def _read_existing[T](function: Callable[[], T], /) -> T | None:
    '''Return the result of a function that reads an existing file, or None if it cannot be read. A full disk is still an error.'''
    try:
        return function()
    except Exception as error:
        # Formats and backends may raise any error for damaged data.
        if _is_full(error):
            raise
        return None


def _converted_files(output: PlannedConversion, path: Path, /) -> tuple[Path, ...]:
    '''Load the existing converted ROM at `path`, and return its additional files. Raises an exception if it cannot be read.'''
    rom = cast('Callable[..., ROM]', FORMAT_REGISTRY[output.format])(path)
    additional = tuple(rom.secondary_paths)

    # Some formats can be loaded without all of their files.
    for each in additional:
        with cast('FileBase', get_node(each)).open('r'):
            pass

    return additional


def verify_conversion(output: PlannedConversion, options: WriteOptions, /) -> tuple[PurePosixPath, ...] | BuiltOutput:
    '''Return the files of the existing converted ROM at the path of an output, or an empty tuple if it cannot be read.

       The paths are relative to the target. Files outside of it, which a
       sheet that was not written by FRIT can name, are left out.
       It is only checked that FRIT can read the ROM in its format, and not
       which ROM it is. No exception is raised for errors, which are
       described by a BuiltOutput instead. This can run in a worker
       process.'''
    path = options.target / output.path

    try:
        additional = _read_existing(partial(_converted_files, output, path))
    except Exception as error:
        return BuiltOutput(path=path, error=_describe(error), full=_is_full(error))

    if additional is None:
        return ()

    # The files are not always beside the primary file, as they are for a ROM that was converted by run_plan().
    target = Path(os.path.abspath(options.target))
    files = (Path(os.path.abspath(each)) for each in additional)
    return (*(PurePosixPath(file.relative_to(target).as_posix()) for file in files if file.is_relative_to(target)), output.path)


def verify_archive(output: PlannedArchive, options: WriteOptions, /) -> bool | BuiltOutput:
    '''Return whether the existing file at the path of an archive can be read, and holds the files of the game.

       The names, sizes, and hashes of the members are compared, but not
       the creation flags. For converted ROMs, it is only checked that they
       can be read in their format, and that the archive has no files that
       belong to none of them. No exception is raised for errors, which are
       described by a BuiltOutput instead. This can run in a worker
       process.'''
    path = options.target / output.path
    cls = _archive_class(options)
    members = {str(member.path): member for member in output.members if isinstance(member, PlannedOutput)}

    def hash_member(archive: Archive, name: str, algorithms: Iterable[str]) -> Mapping[str, str]:
        with archive.open_member(name) as stream:
            return hash_data(stream, algorithms)

    def find_converted(archive: Archive) -> frozenset[str]:
        '''Return the names of the files of the converted ROMs in the archive.'''
        conversions = tuple(member for member in output.members if isinstance(member, PlannedConversion))

        if not {str(member.path) for member in conversions}.issubset(archive.members):
            raise WriteError('The archive does not have all converted ROMs')

        primary = ((member, join_archive_member(path, str(member.path))) for member in conversions)
        files = (file for member, first in primary for file in (first, *_converted_files(member, first)))
        return frozenset('/'.join(file.relative_to(path).parts) for file in files)

    def matches(archive: Archive, converted: frozenset[str]) -> bool:
        '''Compare what the archive records without reading any data.'''
        if not holds_files(archive.members, converted.union(members)):
            return False

        sizes = ((archive.member_recorded_size(name), member.size) for name, member in members.items())
        return all(size is None or size == expected for size, expected in sizes)

    try:
        archive = _read_existing(lambda: cls(path))

        if archive is None:
            return False

        converted = _read_existing(partial(find_converted, archive))

        if converted is None or not _read_existing(partial(matches, archive, converted)):
            return False

        for name in converted:
            # Archives record a checksum of the data, which is only checked when all of it is read.
            if _read_existing(partial(hash_member, archive, name, _COMPARED)) is None:
                return False

        for name, member in members.items():
            expected = member.digests or hash_source(member.source, options)

            if _read_existing(partial(hash_member, archive, name, tuple(expected))) != expected:
                return False
    except Exception as error:
        # The data of the source may have to be read, which can raise any error, as for build_output().
        return BuiltOutput(path=path, error=_describe(error), full=_is_full(error))

    return True


def publish_output(built: BuiltOutput, /, *, replace: bool = False, set_aside: Callable[[Path], bool] | None = None) -> Published:
    '''Give the temporary files of a built output their final names, replacing existing files only if `replace` is True.

       To replace a converted ROM with several files, `set_aside` has to be
       the function yielded by frit.core.util.set_aside_outputs(). It is
       optional for one with a single file, and not used for other outputs.
       The temporary files are deleted if this fails.'''
    assert built.temporary is not None

    try:
        if not built.names:
            publish_new_output(built.temporary, built.path, replace=replace)
        elif replace and set_aside is None:
            assert len(built.names) == 1
            publish_new_output(built.temporary / built.path.name, built.path, replace=True)
        else:
            publish_outputs(built.temporary, built.path.parent, built.path.name, set_aside=set_aside if replace else None)
    finally:
        _remove_built(built.temporary)

    return Published.REPLACED if replace else Published.WRITTEN


@unique
class _State(Enum):
    '''What happened to an output so far.

       A `RESTORED` output was replaced, but the old file was put back. Only
       auxiliary files can be `SKIPPED`.'''
    PENDING = 'pending'
    PRESENT = 'present'
    WRITTEN = 'written'
    REPLACED = 'replaced'
    RESTORED = 'restored'
    FAILED = 'failed'
    SKIPPED = 'skipped'


class _GameFailed(FRITException):
    '''Raised to undo what was replaced for a game after one of its files failed, or the run was stopped.'''
    __slots__ = ()


class _Writer:
    '''Writes the outputs of a plan and keeps track of their states. Instances are not meant to be used from several threads at once.'''
    __slots__ = (
        '__cancelled',
        '__converted',
        '__copy_failed',
        '__counted',
        '__counted_auxiliaries',
        '__executor',
        '__kept',
        '__observer',
        '__options',
        '__plan',
        '__planned',
        '__reflink_failed',
        '__taken',
        '__written',
        'aux_states',
        'auxiliary_warnings',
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
        self.__counted_auxiliaries: set[int] = set()
        #: The paths of the files of each converted ROM in the target by the position of the output, with that of the primary file last.
        self.__converted: dict[int, tuple[PurePosixPath, ...]] = {}
        #: The positions of the converted ROMs by the keys, as given by path_key(), of these paths.
        self.__taken: dict[str, int] = {}
        converts = any(isinstance(output, PlannedConversion) for output in plan.outputs)
        self.__planned = _paths_and_folders(output.path for output in plan.outputs) if converts else set()
        #: The devices of the source and the target for which reflinks are not possible.
        self.__reflink_failed: set[tuple[int, int]] = set()
        #: The same for reflinks between two files in the target.
        self.__copy_failed: set[tuple[int, int]] = set()
        #: The existing files that were kept as outputs, with their states from before they were compared, by position.
        self.__kept: dict[int, PathDependency] = {}
        #: The files of the outputs written in this run, with their states, by position.
        self.__written: dict[int, tuple[PathDependency, ...]] = {}
        self.errors: list[ScanFailure] = []
        self.states = [_State.PENDING] * len(plan.outputs)
        self.aux_states = [_State.PENDING] * len(plan.auxiliary_outputs)
        self.auxiliary_warnings: list[str] = []
        self.stopped: StopReason | None = None

    def written_outputs(self: Self) -> tuple[WrittenOutput, ...]:
        '''Collect final output groups after rollbacks and auxiliary writes.'''
        written = []
        loose: dict[tuple[Path | None, PurePosixPath], list[tuple[int, PlannedOutput]]] = {}
        changed = (_State.WRITTEN, _State.REPLACED)
        for index, (output, state) in enumerate(zip(self.__plan.outputs, self.states, strict=True)):
            # A kept primary still identifies a ROM whose secondary files were replaced.
            if state not in (*changed, _State.PRESENT):
                continue
            if isinstance(output, PlannedOutput) and len(output.source.rom_paths) > 1:
                source = output.source
                root = output.path.parent
                if source.rom_path is not None and source.path != source.rom_path:
                    try:
                        relative = source.path.relative_to(source.rom_path.parent)
                    except ValueError:
                        pass
                    else:
                        if tuple(output.path.parts[-len(relative.parts):]) == relative.parts:
                            root = output.path.parents[len(relative.parts) - 1]
                loose.setdefault((source.rom_path or source.path, root), []).append((index, output))
            elif state in changed:
                paths = self.__converted.get(index, (output.path,))
                written.append(WrittenOutput(
                    output_indices=(index,), paths=tuple(self.__options.target / path for path in paths),
                    output=(output,) if isinstance(output, PlannedOutput) else output,
                    fingerprints=self.__written.get(index, ()),
                ))
        for group in loose.values():
            group.sort(key=lambda item: item[1].source.path != item[1].source.rom_path)
            indices, outputs = zip(*group, strict=True)
            if not any(self.states[index] in changed for index in indices):
                continue
            kept = {index: self.__kept[index] for index in indices if self.states[index] is _State.PRESENT}
            written.append(WrittenOutput(
                output_indices=indices, paths=tuple(self.__options.target / output.path for output in outputs), output=outputs,
                fingerprints=tuple(
                    state for index in indices for state in ((kept[index],) if index in kept else self.__written.get(index, ()))
                ),
                verified=not kept or self.__options.overwrite is not Overwrite.NEVER,
            ))
        return tuple(written)

    def __error(self: Self, path: Path, error: str) -> None:
        self.errors.append(ScanFailure(path=path, error=error))
        self.__observer.error(path, error)

    def advance(self: Self, *positions: int) -> None:
        '''Tell the observer about each of the given outputs that it was not told about before.'''
        for position in positions:
            if position not in self.__counted:
                self.__counted.add(position)
                self.__observer.advance()

    def advance_auxiliaries(self: Self, *positions: int) -> None:
        '''Do the same as advance() for auxiliary outputs.'''
        for position in positions:
            if position not in self.__counted_auxiliaries:
                self.__counted_auxiliaries.add(position)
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

    def __check_additional(self: Self, position: int, output: PlannedConversion, names: Iterable[str]) -> None:
        '''Raise WriteError if an additional file of a converted ROM has the path of any other output.'''
        for name in names:
            key = path_key(output.path.with_name(name))

            if key in self.__planned or self.__taken.get(key, position) != position:
                raise WriteError(f'The additional file {name!r} has the path of another file')

    def __record_written(self: Self, position: int, paths: Iterable[Path]) -> None:
        '''Record the state of the files that were just written for an output, so that later copies can be made from them.'''
        files = tuple((path, path_fingerprint(path)) for path in paths)
        if all(state is not None and state[0] == path for path, state in files):
            self.__written[position] = files

    def __reflink_first(self: Self, position: int, output: PlannedFile | PlannedArchive) -> BuiltOutput | None:
        '''Create an output from the same one of the first copy of the game that was written in this run and is unchanged.

           Returns None if there is none, or if this fails for any reason,
           as the output can then still be made from the source.'''
        if self.__options.reflink is Reflink.NEVER:
            return None

        for earlier in self.__plan.copies.get(position, ()):
            files = self.__written.get(earlier, ())

            if not files or self.states[earlier] not in {_State.WRITTEN, _State.REPLACED} or not path_dependencies_unchanged(files):
                continue
            if isinstance(output, PlannedConversion) and files[-1][0].name != output.path.name:
                # The names of the other files depend on that of the primary file.
                continue
            if isinstance(output, PlannedArchive) and _member_names(output) != _member_names(self.__plan.outputs[earlier]):
                # The output may have been planned for another game, whose names can differ in case or Unicode form.
                continue

            state = files[-1][1]
            assert state is not None
            devices = state[1], _existing_folder(output_folder(output, self.__options)).stat().st_dev

            if devices in self.__copy_failed:
                return None

            built = self.__run(_reflink_copy, output, files, self.__options)

            if built is None:
                _LOGGER.info(f'Copies of games in {self.__options.target / output.path.parent} are made without reflinks, which are not possible')
                self.__copy_failed.add(devices)
            elif built.error is not None:
                _LOGGER.info(f'{built.path} is not created from another copy: {built.error}')
                return None

            return built

        return None

    def __record_converted(self: Self, position: int, paths: tuple[PurePosixPath, ...]) -> None:
        '''Record the files of a converted ROM that are in the target now.'''
        self.__converted[position] = paths
        self.__taken.update((path_key(path), position) for path in paths)

    def __forget_converted(self: Self, position: int) -> tuple[PurePosixPath, ...]:
        '''Return the recorded files of a converted ROM, which are about to be deleted, and no longer keep others from using their paths.'''
        paths = self.__converted.pop(position, ())

        for path in paths:
            self.__taken.pop(path_key(path), None)

        return paths

    def __publish_conversion(
        self: Self, position: int, output: PlannedConversion, built: BuiltOutput, set_aside: Callable[[Path], bool], alone: bool,
    ) -> _State:
        '''Publish the files of a converted ROM, unless they are present, and return the new state.'''
        folder, temporary, overwrite = built.path.parent, cast('Path', built.temporary), self.__options.overwrite
        self.__check_additional(position, output, built.names[:-1])
        present = tuple(name for name in built.names if self.__exists(folder / name))
        complete = output.path.name in present
        # Whether all files are from this run, rather than left by one that was interrupted.
        complete_run = True

        if overwrite is Overwrite.NEVER or (overwrite is Overwrite.MISMATCH and complete):
            same = self.__run(_same_files, temporary, folder, present)

            if len(same) == len(built.names):
                return _State.PRESENT
            if overwrite is Overwrite.NEVER:
                if different := [name for name in present if name not in same]:
                    names = ', '.join(map(repr, different))
                    raise WriteError(f'There is an incomplete set of converted files without {output.path.name!r}, with other data in {names}')

                for name in same:
                    (temporary / name).unlink()

                present = ()
                complete_run = not same

        # A single file is replaced directly, unless it has to be restored if another file of the game fails.
        publish_output(built, replace=bool(present), set_aside=None if alone and len(built.names) == 1 else set_aside)

        if complete_run:
            self.__record_written(position, (folder / name for name in built.names))

        return _State.REPLACED if present else _State.WRITTEN

    def __write_conversion(
        self: Self, position: int, output: PlannedConversion, set_aside: Callable[[Path], bool], alone: bool,
    ) -> tuple[_State, str | None, bool]:
        '''Convert a ROM, with the same result as __write(). `alone` is True if the game has no other outputs.'''
        path = self.__options.target / output.path

        try:
            output_folder(output, self.__options)

            if self.__exists(path):
                if self.__options.overwrite is Overwrite.NEVER:
                    return _State.PRESENT, None, False
                if self.__options.overwrite is Overwrite.INVALID:
                    files = self.__run(verify_conversion, output, self.__options)

                    if isinstance(files, BuiltOutput):
                        return _State.FAILED, files.error, files.full
                    if files:
                        self.__record_converted(position, files)
                        return _State.PRESENT, None, False

            built = self.__reflink_first(position, output) or self.__run(build_output, output, self.__options, self.__cancelled)

            if built.cancelled:
                raise CancelledError
            if built.error is not None:
                return _State.FAILED, built.error, built.full

            try:
                state = self.__publish_conversion(position, output, built, set_aside, alone)
            finally:
                _remove_built(cast('Path', built.temporary))

            self.__record_converted(position, tuple(map(output.path.with_name, built.names)))
            return state, None, False
        except (BrokenExecutor, CancelledError):
            raise
        except Exception as error:
            return _State.FAILED, _describe(error), _is_full(error)

    def __reflink(self: Self, output: PlannedOutput) -> BuiltOutput | None:
        '''Create an output as a reflink, or return None if its data has to be copied.

           With `Reflink.AUTO`, this is not tried again for two filesystems
           between which it was not possible before. It is never tried for an
           empty file, as that always fails.'''
        if self.__options.reflink is Reflink.NEVER or not output.size or (devices := _reflink_devices(output, self.__options)) is None:
            return None
        if devices in self.__reflink_failed:
            return None

        built = self.__run(reflink_output, output, self.__options)

        if built is None:
            _LOGGER.info(f'Files are copied to {self.__options.target / output.path.parent} without reflinks, which are not possible')
            self.__reflink_failed.add(devices)

        return built

    def __write(
        self: Self, position: int | None, output: PlannedOutput | PlannedArchive, set_aside: Callable[[Path], bool] | None,
    ) -> tuple[_State, str | None, bool]:
        '''Write an output, returning its new state, and the description of the error and whether the disk is full if it failed.

           `position` is None for an auxiliary file, which has no copies.
           If `set_aside` is given, an existing file is moved with it
           rather than replaced directly. Raises CancelledError if the run
           was cancelled, and BrokenExecutor if a worker process was lost.'''
        path = self.__options.target / output.path

        try:
            output_folder(output, self.__options)
            exists = self.__exists(path)

            # This is from before the file is compared, so that later changes to it are noticed.
            state = path_fingerprint(path) if exists else None
            keeps = exists and self.__keeps(output, path)

            if isinstance(keeps, BuiltOutput):
                return _State.FAILED, keeps.error, keeps.full
            if keeps:
                if position is not None:
                    self.__kept[position] = path, state
                return _State.PRESENT, None, False

            single = _single_output(output)

            built = None if position is None else self.__reflink_first(position, output)

            if built is None and single is not None:
                built = self.__reflink(single)
            if built is None:
                if single is not None:
                    # The size of an archive is not known before it is created, and a reflink needs no space for the data.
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

            if position is not None:
                self.__record_written(position, (path,))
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

                if isinstance(output, PlannedConversion):
                    assert set_aside is not None
                    result = self.__write_conversion(position, output, set_aside, len(game.outputs) == 1)
                else:
                    result = self.__write(position, output, set_aside)

                self.states[position], error, full = result
            except (BrokenExecutor, CancelledError) as stop:
                # The file was not written, and is not at fault, so it counts as not attempted.
                self.stopped = StopReason.CANCELLED if isinstance(stop, CancelledError) else StopReason.WORKER_LOST
                raise _GameFailed from None

            if error is not None:
                self.__error(self.__options.target / output.path, error)
                self.stopped = StopReason.DISK_FULL if full else None
                raise _GameFailed

            self.advance(position)

    def write_auxiliaries(self: Self, game: PlannedGame) -> None:
        '''Write the auxiliary outputs of a game that are not written yet, once all games were written.

           An error with one of them affects neither the others nor the
           game, unless it stops the run. Those that have the path of a file
           that was added by a conversion are left out.'''
        for position in game.auxiliary_outputs:
            if self.aux_states[position] is not _State.PENDING:
                continue

            output = self.__plan.auxiliary_outputs[position]

            if not self.__taken.keys().isdisjoint(_paths_and_folders((output.path,))):
                message = (
                    f'Skipping the auxiliary file {output.source.path} of {game.game}: '
                    f'a file of a converted ROM needs the path {str(output.path)!r}'
                )
                self.aux_states[position] = _State.SKIPPED
                self.auxiliary_warnings.append(message)
                self.__observer.warn(message)
                self.advance_auxiliaries(position)
                continue

            try:
                if self.__cancelled is not None and self.__cancelled():
                    raise CancelledError

                self.aux_states[position], error, full = self.__write(None, output, None)
            except (BrokenExecutor, CancelledError) as stop:
                self.stopped = StopReason.CANCELLED if isinstance(stop, CancelledError) else StopReason.WORKER_LOST
                return

            if error is not None:
                self.__error(self.__options.target / output.path, error)

            self.advance_auxiliaries(position)

            if full:
                self.stopped = StopReason.DISK_FULL
                return

    def write_game(self: Self, game: PlannedGame) -> None:
        '''Write the outputs of a game that are not written yet, or none of them if one failed before.

           If the game has several files, those that it replaced are
           restored if one of its files fails or the run is stopped. The
           files of a converted ROM that replaced others are deleted first,
           as there may be more of them than there were before.'''
        if any(self.states[position] is _State.FAILED for position in game.outputs):
            return

        done = {position for position in game.outputs if self.states[position] is _State.REPLACED}

        try:
            if len(game.outputs) == 1 and not isinstance(self.__plan.outputs[game.outputs[0]], PlannedConversion):
                self.__write_files(game, None)
                return

            with set_aside_outputs() as set_aside:
                try:
                    self.__write_files(game, set_aside)
                except BaseException:
                    self.__delete_converted(game, done)
                    raise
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

    def __delete_converted(self: Self, game: PlannedGame, done: set[int]) -> None:
        '''Delete the converted files that replaced others for a game, except for the outputs that were `done` before it.'''
        for position in game.outputs:
            if self.states[position] is not _State.REPLACED or position in done:
                continue

            # The primary file is first, so that what is left never looks complete.
            for relative in reversed(self.__forget_converted(position)):
                path = self.__options.target / relative

                try:
                    path.unlink(missing_ok=True)
                except OSError as error:
                    self.__error(path, _describe(error))

    def __undo(self: Self, game: PlannedGame, done: set[int], state: _State) -> None:
        '''Set the state of the outputs that were replaced for a game, other than those `done` before it.'''
        for position in game.outputs:
            if self.states[position] is _State.REPLACED and position not in done:
                self.states[position] = state


def _write_auxiliaries(plan: Plan, writer: _Writer, finished: frozenset[int]) -> None:
    '''Write the auxiliary outputs of the games at the positions in `finished`, until the run is stopped.'''
    # The last game that needs each output.
    last = {position: index for index, game in enumerate(plan.games) for position in game.auxiliary_outputs}

    for index, game in enumerate(plan.games):
        if index in finished:
            writer.write_auxiliaries(game)

            if writer.stopped is not None:
                return

        # Those of a game that failed are left, unless a later game needs them as well.
        writer.advance_auxiliaries(*(position for position in game.auxiliary_outputs if last[position] == index))


@dataclass(frozen=True, slots=True, kw_only=True)
class WrittenOutput:
    '''Files published for one ROM or archive.

       A ROM with several files can include existing ones that were kept.
       `verified` is False if any of these was not compared with its
       source, so its data may differ.'''
    output_indices: tuple[int, ...]
    paths: tuple[Path, ...]
    output: tuple[PlannedOutput, ...] | PlannedArchive | PlannedConversion
    fingerprints: tuple[PathDependency, ...] = ()
    verified: bool = True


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

       As given by `options.reflink`, files that are copied without any
       change are created as reflinks where the filesystem supports it. If a
       game has several copies, the files of the later ones are first tried
       as reflinks of those that were written for an earlier one in this
       run, even if they are extracted, packed, or converted. The free space
       is only checked for files that are not reflinks.

       If a game has several files, the old files that it replaces are set
       aside with frit.core.util.set_aside_outputs() until all of its files
       are written, and restored if one of them fails. This is also done for
       a ROM that is converted to several files. A file that was
       replaced and then restored is not counted in the summary, unless
       another game replaces it later.

       `cancelled` is called before each file, and while the data of a file
       is copied. When it returns True, the run stops, the file being
       written is deleted, and the old files of its game are restored.

       The additional files of a converted ROM are only known once it is
       converted. If one of them has the path of another output, or if an
       existing one has other data and may not be replaced, none of its files
       are published. New files of a converted ROM are deleted if one of them
       cannot be published.

       The auxiliary files of the games are written after all games, and
       only for those of which all files are finished. The options apply to
       them as to other files. If one of them cannot be written, this is an
       error, but the game is kept, and the other auxiliary files are still
       written unless the run stops. One that has the path of a file that a
       conversion added is left out instead, whatever the options are.

       If `executor` is given, the data of the files is read and written by
       its tasks, still one at a time. `cancelled` MUST then be picklable
       if it is a process pool, and the executor MAY cancel its tasks once
       it returns True. The run also stops if the executor breaks.'''
    return _run_plan(plan, options, observer, cancelled, executor)[0]


def _run_plan(
    plan: Plan,
    options: WriteOptions,
    observer: WriteObserver | None = None,
    cancelled: Callable[[], bool] | None = None,
    executor: Executor | None = None,
) -> tuple[ManageSummary, tuple[WrittenOutput, ...]]:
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

    if writer.stopped is None:
        _write_auxiliaries(plan, writer, frozenset(
            index for index, game in enumerate(plan.games) if all(states[position] in finished for position in game.outputs)
        ))

    aux_states = writer.aux_states
    finished_members = [
        member for output, state in zip(plan.outputs, states, strict=True) if state in finished
        for member in (output.members if isinstance(output, PlannedArchive) else (output,))
    ]
    trim_results = [member.trim_result for member in finished_members]
    header_results = [member.header_result for member in finished_members]
    # The outputs of all copies of each game.
    outputs: dict[int, set[int]] = {}

    for game in plan.games:
        outputs.setdefault(game.source, set()).update(game.outputs)

    summary = ManageSummary(
        games_written=sum(
            all(states[position] in finished for position in positions) and any(states[position] in new for position in positions)
            for positions in outputs.values()
        ),
        files_written=states.count(_State.WRITTEN),
        files_replaced=states.count(_State.REPLACED),
        files_present=states.count(_State.PRESENT),
        files_not_attempted=states.count(_State.PENDING),
        skipped=plan.skipped,
        incomplete=plan.incomplete,
        clashes=plan.clashes,
        header_only_disks=sum(
            member.header_only for output in plan.outputs
            for member in (output.members if isinstance(output, PlannedArchive) else (output,))
        ),
        not_converted=len(plan.not_converted),
        errors=(*plan.errors, *writer.errors),
        stopped=writer.stopped,
        auxiliary_written=aux_states.count(_State.WRITTEN),
        auxiliary_replaced=aux_states.count(_State.REPLACED),
        auxiliary_present=aux_states.count(_State.PRESENT),
        auxiliary_not_attempted=aux_states.count(_State.PENDING),
        auxiliary_skipped=plan.auxiliary_skipped + aux_states.count(_State.SKIPPED),
        auxiliary_warnings=(*plan.auxiliary_warnings, *writer.auxiliary_warnings),
        files_untrimmed=trim_results.count(TrimResult.UNTRIMMED) + trim_results.count(TrimResult.UNVERIFIED),
        files_kept_trimmed=trim_results.count(TrimResult.KEPT),
        files_header_stripped=header_results.count(HeaderResult.STRIPPED),
        files_header_kept=header_results.count(HeaderResult.KEPT),
        files_unverified=trim_results.count(TrimResult.UNVERIFIED),
    )

    return summary, writer.written_outputs()


__all__: Final = (
    'BuiltOutput',
    'ManageSummary',
    'Overwrite',
    'Published',
    'Reflink',
    'StopReason',
    'WriteError',
    'WriteObserver',
    'WriteOptions',
    'WrittenOutput',
    'build_output',
    'cached_source',
    'check_directories',
    'check_space',
    'check_unchanged',
    'compare_output',
    'hash_source',
    'load_source',
    'output_folder',
    'publish_output',
    'reflink_output',
    'run_plan',
    'verify_archive',
    'verify_conversion',
)
