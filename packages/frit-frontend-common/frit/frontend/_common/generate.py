# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Generation of DATs from the ROMs in a directory or archive, shared by the frontends.

   run_generate() finds the ROMs with the same scan as run_manage() without
   a DAT, hashes those that pass the filters in a second pass, names them,
   and writes the DAT. A GenerateOptions holds the options of the command,
   and frontends subclass GenerateFrontend for the functions that differ
   between them.

   Every entry is matched against its ROM before it is accepted, and
   checksums recorded by archives are verified, so that a DAT never lists a
   file that was already damaged according to its archive.'''

import logging

from concurrent.futures import BrokenExecutor, CancelledError
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from enum import StrEnum, unique
from typing import TYPE_CHECKING
lazy import os
lazy import re

lazy from collections import deque
lazy from concurrent.futures import FIRST_COMPLETED, wait
lazy from datetime import datetime
lazy from functools import cache, partial
lazy from pathlib import Path, PurePath, PurePosixPath

from frit.core.dat.types import FILE_HASHES, DatabaseMetadata
from frit.core.types.exceptions import FRITException
lazy from frit.core.dat.base import MemoryDatabase
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.dat.match import MatchKind, MatchSubject
lazy from frit.core.dat.types import MATCH_HASHES, DatabaseEntry, EntryItem
lazy from frit.core.dat.write import (
    DATConversionError,
    convert_collection,
    convert_database,
    output_extension,
    output_file,
    output_name,
    writable_format,
)
lazy from frit.core.file import open_file
lazy from frit.core.file.node import Archive, ArchiveMemberFile, CompressedFile, get_node, join_sibling
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROMViewRole, ViewDerivation
lazy from frit.core.rom.hash import hash_data, verify_recorded_hashes
lazy from frit.core.rom.optical.sheet import NAMED_EXTENSIONS, referenced_names
lazy from frit.core.util import refuse_existing_path

from .write import StopReason
lazy from .auxiliary import AuxiliaryFilter
lazy from .entry_names import NamedGame, name_entries
lazy from .manage import first_format
lazy from .output_path import path_key, refused_name
lazy from .rom_cache import open_rom_cache
lazy from .scan import SCAN_BATCH_SIZE, RunCancelled, ScanOptions, describe_error, scan_root
lazy from .selection import (
    RAW_FORMAT,
    GameKind,
    SelectedFile,
    SelectedGame,
    SkipReason,
    describe_canonical_data,
    describe_views,
    detect_roms,
    file_views,
    group_skipped,
    keep_referenced_names,
    strip_extension,
)
lazy from .write import cached_source, check_unchanged

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
    from concurrent.futures import Executor, Future
    from contextlib import AbstractContextManager
    from typing import Final, Self

    from frit.config import Config
    from frit.config.model import CacheConfig
    from frit.core.dat.filter import EntryFilter
    from frit.core.dat.write import WritableDatabase, WriteReport
    from frit.core.file.node import CreateFlagValue
    from frit.core.file.patch import PatchLimits
    from frit.core.rom.base import ROM, ROMView
    from frit.core.rom.cache import ROMDiskCache

    from .entry_names import NamedEntry
    from .scan import ChooseFormat, ScanObserver
    from .selection import DetectedROMs, FoundROM

_LOGGER: Final = logging.getLogger(__name__)

#: The size of data up to which several ROMs are hashed by one task, so that a run can be cancelled between large ROMs.
_BATCH_BYTES: Final = 64 * 1024 * 1024

#: The extensions of files that may hold the tracks, the subchannel data or the CD-TEXT of a disc.
_TRACK_EXTENSIONS: Final = frozenset({
    '.aif', '.aiff', '.ape', '.bin', '.cdt', '.flac', '.img', '.iso', '.mdf', '.mp3', '.ogg', '.raw', '.sub', '.wav', '.wv',
})

#: What follows the name of a disc in the name of one of its tracks, without the extension.
_TRACK_NUMBER: Final = r'(?i)\s*\(track \d+\)\Z'


class GenerateUsageError(FRITException):
    '''Raised when the options of a run cannot be used, before any data is hashed.'''


class _LeftOutError(FRITException):
    '''Raised for a ROM that cannot be listed, with the reason.'''


@unique
class ArchiveMode(StrEnum):
    '''What is listed for archives and compressed files.'''
    CONTENTS = 'contents'
    FILES = 'files'


@unique
class ROMForm(StrEnum):
    '''The form of the ROMs whose hashes are listed.'''
    STORED = 'stored'
    CANONICAL = 'canonical'


@dataclass(frozen=True, slots=True, kw_only=True)
class GenerateOptions:
    '''The options of a run.

       `source` is a directory, or an archive or a directory in one. `output`
       is the file to write, an existing directory to write to, or None for
       the current directory. With `split_by_platform`, one DAT is written
       for each platform, and `output` is the directory for them, which is
       created if it does not exist.

       `dat_format` is the ID or alias of a DAT format that can be written,
       `flags` holds the write flags for it, and with `strict`, nothing is
       written if it cannot hold all of the data. `hashes` holds the names
       of the MATCH_HASHES to record, as given by select_match_hashes().

       `header` holds the values for the header of the DAT. If it has no
       name, one is made from the time the run was started. If it has no
       description, that is the same as the name.

       With ArchiveMode.FILES as `archives`, every archive or compressed
       file that holds a ROM is listed as the file that it is on disk.
       With ROMForm.CANONICAL as `form`, ROMs are listed as described by
       ROM.canonical_data, if their formats have it. The two cannot be used
       together.

       `include_extensions` and `exclude_extensions` hold extensions of
       primary files, with or without the dot and in any case. If the first
       is not empty, only ROMs with these extensions are listed.
       `entry_filter` is applied to an entry that only has the name of the
       ROM, and `dat_only_filters` names those of its options that need data
       from a DAT, which cannot be used here. The other options are those of
       ManageOptions. `option_name` returns the spelling of the frontend for
       the name of a field.'''
    source: Path
    output: Path | None = None
    dat_format: str = 'fdat'
    flags: Mapping[str, CreateFlagValue] = frozendict()
    strict: bool = False
    hashes: tuple[str, ...] = FILE_HASHES
    archives: ArchiveMode = ArchiveMode.CONTENTS
    form: ROMForm = ROMForm.STORED
    split_by_platform: bool = False
    header: DatabaseMetadata = field(default_factory=DatabaseMetadata)
    include_extensions: tuple[str, ...] = ()
    exclude_extensions: tuple[str, ...] = ()
    entry_filter: EntryFilter | None = None
    dat_only_filters: tuple[str, ...] = ()
    autopatch: bool = True
    raw_fallback: bool = False
    exclude_rom_formats: tuple[str, ...] = ()
    exclude_patch_formats: tuple[str, ...] = ()
    exclude_container_formats: tuple[str, ...] = ()
    option_name: Callable[[str], str] = str


@dataclass(frozen=True, slots=True, kw_only=True)
class GenerateFailure:
    '''A path that could not be scanned, or a ROM that could not be read, in the given phase of the run, which is `scan` or `hash`.'''
    path: Path
    phase: str
    error: str

    @property
    def data(self: Self) -> dict[str, object]:
        return {'path': str(self.path), 'phase': self.phase, 'error': self.error}


@dataclass(frozen=True, slots=True, kw_only=True)
class LeftOutGame:
    '''A game that was found, but is not in the DAT. `files` are the other files that are not listed because of it.'''
    name: str
    path: Path
    phase: str
    reason: str
    files: tuple[Path, ...] = ()

    @property
    def data(self: Self) -> dict[str, object]:
        return {
            'name': self.name, 'path': str(self.path), 'phase': self.phase, 'reason': self.reason, 'files': list(map(str, self.files)),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class GenerateSummary:
    '''What a run did.

       `reports` describes the DATs written, which are none if `stopped`
       gives a reason why the run ended early, or if there was nothing to
       list. `errors` holds the paths that could not be scanned and belong
       to none of the games in `left_out`. `duplicates` maps the path of
       each game that is identical to a listed one to the path of that one.
       `renamed` holds the path, original name and final name of games,
       `patched` the names of those with applied patches, `stored_instead`
       the names of those that were to be listed in canonical form, but have
       no exact one, `without_data` the names of those with a sheet that is
       listed without a size and hashes, and `decoded_names` the names of games and of their files that have the
       name of a compressed file, but the hashes of its unpacked data.
       `refused_names` holds the names of games that run_manage() may skip,
       and the reasons. `settings` holds the options that were used, and
       `match_options` those that a check of the source against the DAT
       needs, both by the names of the fields of GenerateOptions, with
       `match_hashes` for the hashes.'''
    entries: int = 0
    reports: tuple[WriteReport, ...] = ()
    errors: tuple[GenerateFailure, ...] = ()
    left_out: tuple[LeftOutGame, ...] = ()
    skipped: frozendict[SkipReason, tuple[Path, ...]] = frozendict()
    duplicates: frozendict[Path, Path] = frozendict()
    renamed: tuple[tuple[Path, str, str], ...] = ()
    patched: tuple[str, ...] = ()
    stored_instead: tuple[str, ...] = ()
    without_data: tuple[str, ...] = ()
    decoded_names: tuple[tuple[str, str], ...] = ()
    refused_names: tuple[tuple[str, str], ...] = ()
    settings: frozendict[str, object] = frozendict()
    match_options: frozendict[str, object] = frozendict()
    warnings: tuple[str, ...] = ()
    stopped: StopReason | None = None

    @property
    def incomplete(self: Self) -> bool:
        '''Whether anything is missing from the DAT because of a failure.'''
        return bool(self.errors or self.left_out)

    @property
    def data(self: Self) -> dict[str, object]:
        '''The summary as plain data that can be written as YAML or JSON, with skipped files only counted.'''
        return {
            'errors': [failure.data for failure in self.errors],
            'left_out': [game.data for game in self.left_out],
            'entries': self.entries,
            'skipped': {reason.value: len(paths) for reason, paths in self.skipped.items()},
            'duplicates': [{'path': str(path), 'same_as': str(listed)} for path, listed in self.duplicates.items()],
            'renamed': [{'path': str(path), 'from': old, 'to': new} for path, old, new in self.renamed],
            'patched': list(self.patched),
            'stored_instead': list(self.stored_instead),
            'without_data': list(self.without_data),
            'decoded_names': [{'game': game, 'file': name} for game, name in self.decoded_names],
            'refused_names': [{'game': game, 'reason': reason} for game, reason in self.refused_names],
            'reports': [report.serializable_info for report in self.reports],
            'settings': dict(self.settings),
            'match_options': dict(self.match_options),
            'warnings': list(self.warnings),
            'stopped': None if self.stopped is None else self.stopped.value,
        }


class GenerateObserver:
    '''Follows the progress of a phase, from the thread that run_generate() was called from. The methods do nothing by default.'''
    __slots__ = ()

    def advance(self: Self) -> None:
        '''A ROM was hashed, or could not be, or a DAT was written.'''

    def error(self: Self, path: Path, error: str, /) -> None:
        '''The ROM at `path` cannot be listed, as described by `error`.'''


class GenerateFrontend:
    '''The parts of a run that depend on the frontend.

       The defaults show nothing, and use the format whose ID sorts first
       when several match a file equally well. The methods are called from
       the thread that called run_generate().'''
    __slots__ = ()

    def scanning(self: Self) -> AbstractContextManager[tuple[ChooseFormat, ScanObserver | None]]:
        '''Return a context manager for the scan, yielding the function that chooses formats and the observer of the scan.

           This is called twice if archives are listed as files.'''
        return nullcontext((first_format, None))

    def hashing(self: Self, total: int, /) -> AbstractContextManager[GenerateObserver | None]:
        '''Return a context manager for hashing `total` ROMs, yielding the observer.'''
        return nullcontext()

    def writing(self: Self, total: int, /) -> AbstractContextManager[GenerateObserver | None]:
        '''Return a context manager for writing `total` DATs, yielding the observer.'''
        return nullcontext()

    def warn(self: Self, message: str, /) -> None:
        '''Show a warning that the user has to see. The summary holds the warnings as well.'''
        _LOGGER.warning(message)


def _start_time() -> datetime:
    '''Return the local time, which names the DATs that are given no name.'''
    return datetime.now()


def _extensions(names: Iterable[str], /) -> frozenset[str]:
    '''Return extensions in lowercase and with a dot.'''
    return frozenset(f'.{name.strip().lstrip(".").lower()}' for name in names if name.strip().lstrip('.'))


@dataclass(frozen=True, slots=True, kw_only=True)
class CheckedOptions:
    '''What check_options() finds out.

       `format` is the DAT format, `hashes` are those that it can hold,
       `header` is that of an unsplit DAT, and `output` is the path of the
       DAT, or of the directory for split DATs. `warnings` holds messages
       about the hashes.'''
    format: type[WritableDatabase]
    hashes: tuple[str, ...]
    header: DatabaseMetadata
    output: Path
    warnings: tuple[str, ...] = ()


def _check_hashes(options: GenerateOptions, fmt: type[WritableDatabase], /) -> tuple[tuple[str, ...], tuple[str, ...]]:
    '''Return the hashes to record, and the warnings about them.'''
    stored = fmt.stored_hashes()
    selected = tuple(name for name in MATCH_HASHES if name in options.hashes)
    hashes = tuple(name for name in selected if name in stored)

    if not hashes:
        raise GenerateUsageError(
            f'{options.option_name("hashes")}: {options.dat_format} DAT files can hold none of the selected hashes '
            f'({", ".join(selected)}), only {", ".join(name for name in MATCH_HASHES if name in stored)}'
        )

    warnings = []

    if dropped := [name for name in selected if name not in stored]:
        warnings.append(f'{options.dat_format} DAT files cannot hold these hashes, so they are left out: {", ".join(dropped)}')
    if hashes == ('crc32',):
        warnings.append(
            'crc32 is the only hash that is recorded, so different ROMs with the same name, size and crc32 are listed as one. '
            'Select another hash as well to avoid this'
        )
    if not set(hashes).intersection(FILE_HASHES):
        warnings.append(
            f'None of the recorded hashes ({", ".join(hashes)}) is used for matching by default, so they have to be selected to use the DAT'
        )

    return hashes, tuple(warnings)


def _check_output(options: GenerateOptions, fmt: type[WritableDatabase], name: str, /) -> Path:
    '''Return the path of the DAT, or of the directory for split DATs. Raises GenerateUsageError if it cannot be written.'''
    output = Path() if options.output is None else options.output

    if options.split_by_platform:
        path = output

        if os.path.lexists(path) and not path.is_dir():
            raise GenerateUsageError(f'Output already exists, and is not a directory: {path}')

        # The directories that are missing are created later.
        folder = next(parent for parent in (path.absolute(), *path.absolute().parents) if parent.exists())
    else:
        path = output_file(output, name, fmt)
        folder = path.parent

        try:
            refuse_existing_path(path)
        except FileExistsError as error:
            raise GenerateUsageError(f'Output already exists: {path}') from error

    if not folder.is_dir():
        raise GenerateUsageError(f'Cannot write {path}: {folder} is not an existing directory')
    if not os.access(folder, os.W_OK):
        raise GenerateUsageError(f'Cannot write {path}: {folder} is not writable')

    return path


def check_options(options: GenerateOptions, /, *, started: datetime | None = None) -> CheckedOptions:
    '''Check everything that can be checked before the scan, for a run started at the given time, or now.

       Raises GenerateUsageError as run_generate() does, which calls this
       itself. Nothing is scanned or written.'''
    if options.dat_only_filters:
        raise GenerateUsageError(f'{", ".join(options.dat_only_filters)} cannot be used, as the data they need is only in DATs')

    try:
        fmt = writable_format(options.dat_format)
        fmt.check_flags(options.flags)
    except (DATConversionError, ValueError) as error:
        raise GenerateUsageError(str(error)) from error

    if options.archives is ArchiveMode.FILES and options.form is ROMForm.CANONICAL:
        raise GenerateUsageError(
            f'{options.option_name("archives")} and {options.option_name("form")}: archives can only be listed as files in stored form'
        )
    if options.archives is ArchiveMode.FILES and not options.source.exists():
        # The archive that holds the source is not opened if its format is excluded.
        raise GenerateUsageError(
            f'{options.option_name("archives")}: archives can only be listed as files if the source is on disk, and not in an archive: '
            f'{options.source}'
        )

    time = _start_time() if started is None else started
    name = options.header.name or f'frit-dat-generate-{time:%Y-%m-%dT%H-%M-%S}'
    header = replace(options.header, name=name, description=options.header.description or name)
    hashes, warnings = _check_hashes(options, fmt)
    return CheckedOptions(format=fmt, hashes=hashes, header=header, output=_check_output(options, fmt, name), warnings=warnings)


def _tie_key(rom: FoundROM, /, *, split: bool) -> object:
    '''Return what has to be equal for two formats of a file to give the same entry.'''
    if rom.container is not None:
        # The container is listed, whatever is in it.
        return rom.container, rom.name, rom.group if split else None

    return (
        rom.name,
        rom.kind,
        tuple((file.name, file.size, file.unmovable) for file in rom.files),
        tuple((view.name, view.role, view.derivations, view.size, view.path) for view in rom.views),
        rom.canonical,
        rom.group if split else None,
    )


def _is_converted(rom: FoundROM, /) -> bool:
    '''Return whether a ROM without canonical data is not in its canonical form, as FRIT presents other data for it.'''
    derivations = frozenset().union(*(view.derivations for view in rom.views))
    return rom.canonical is None and (
        not derivations.isdisjoint((ViewDerivation.EXTRACTED, ViewDerivation.HEADER_REMOVED))
        or ViewDerivation.DECOMPRESSED in derivations and len(rom.files) == 1
    )


def _path_key(path: Path, /) -> str:
    return path_key(PurePosixPath(path.as_posix()))


def _sheet_name(path: Path, skip_container_formats: Collection[str], /) -> str | None:
    '''Return the name of a disc image descriptor without the extension of its compression, or None for any other file.'''
    if NAMED_EXTENSIONS.isdisjoint(suffix.lower() for suffix in path.suffixes[-2:]):
        return None

    try:
        name = get_node(path, skip_container_formats=frozenset(skip_container_formats)).file_name
    except (FRITException, OSError, ValueError):
        name = path.name

    return name if PurePath(name).suffix.lower() in NAMED_EXTENSIONS else None


@dataclass(frozen=True, slots=True, kw_only=True)
class _Selection:
    '''The ROMs to hash, and everything that is not listed.'''
    roms: tuple[FoundROM, ...]
    skipped: Mapping[Path, SkipReason]
    errors: tuple[GenerateFailure, ...]
    left_out: tuple[LeftOutGame, ...]


def _source_key(rom: FoundROM, /) -> object:
    '''Return what has to be equal for a ROM to be the same in two scans.'''
    return tuple((file.name, file.size, file.sources[0].path, file.sources[0].part) for file in rom.files), rom.views, rom.reference.patches


def _changed(first: FoundROM, second: FoundROM, path: Path, /) -> bool:
    '''Return whether the file at a path changed between two scans that read it for the given ROMs.'''
    states = {state for rom in (first, second) for found, state in rom.reference.fingerprints if found == path}
    return len(states) > 1


def _unlistable(rom: FoundROM, /) -> str | None:
    '''Return why a ROM cannot be listed, or None if it can.'''
    if unmovable := [file.name for file in rom.files if file.unmovable]:
        return f'it refers to files outside of its folder: {", ".join(unmovable)}'
    if hidden := [file.name for file, view in zip(rom.files, file_views(rom.views, rom.files), strict=True) if view is None]:
        return f'its format does not present the data of these files: {", ".join(hidden)}'

    return None


def _container_entry(container: Path, name: str, roms: Sequence[FoundROM], found: FoundROM | None, /) -> FoundROM | str:
    '''Return an archive or compressed file that holds `roms` as a ROM of its own with the given name, or why it cannot be listed.

       `roms` are all ROMs that the first scan found in it, including those
       that the filters leave out. `found` is what a scan returned for the
       file with its format excluded.'''
    if roms[0].volumes:
        return 'the archive is split into several files'
    if found is None:
        return 'it is not recognized as a file of its own if its format is excluded'
    if any(_changed(rom, found, container) for rom in roms):
        return 'it changed during the scan'
    if found.reference.patches:
        return f'this patch would be applied to it when it is matched: {found.reference.patches[0]}'
    if [file.sources[0].path for file in found.files] != [container] or found.files[0].sources[0].part is not None:
        return 'it is recognized as a ROM with other files if its format is excluded'

    # Files that are only listed because of raw fallback have no platform, and say nothing about that of the ROMs.
    groups = {rom.group for rom in roms if rom.reference.format != RAW_FORMAT}
    platform = groups.pop() if len(groups) == 1 else FORMAT_REGISTRY[RAW_FORMAT].META.platform
    return replace(found, name=name, group=platform)


def _list_containers(
    selection: _Selection, first: DetectedROMs, found: DetectedROMs, skip_container_formats: Collection[str], /,
) -> _Selection:
    '''Return a selection with the files on disk in place of the ROMs in archives and compressed files.

       `selection` was chosen from `first`, the result of the first scan, and
       `found` is the result of a scan in which all container formats of
       these files are excluded, as they have to be to match the DAT. ROMs
       that are different then are left out. `skip_container_formats` holds
       the formats that were already excluded in the first scan.'''
    second = {rom.source: rom for rom in found.roms}
    errors = {failure.path: failure.error for failure in found.errors}
    selected: dict[Path, FoundROM] = {}
    roms: list[FoundROM] = []
    left_out: list[LeftOutGame] = []
    volumes: set[Path] = set()

    for rom in selection.roms:
        if rom.container is not None:
            selected.setdefault(rom.container, rom)
            continue

        same = second.get(rom.source)

        if same is not None and any(_changed(rom, same, path) for path in rom.paths):
            reason = 'it changed during the scan'
        elif same is None or _source_key(same) != _source_key(rom):
            reason = 'it is recognized differently if archives and compressed files are not opened, as when the DAT is used'
        else:
            roms.append(same)
            continue

        left_out.append(LeftOutGame(
            name=rom.name, path=rom.source, phase='scan', reason=reason,
            files=tuple(path for path in rom.paths if path != rom.source),
        ))

    containers: dict[Path, list[FoundROM]] = {container: [] for container in selected}

    for rom in first.roms:
        if rom.container in containers:
            containers[rom.container].append(rom)

    for container, members in containers.items():
        node = get_node(container, skip_container_formats=frozenset(skip_container_formats))
        # The name of a compressed file is that of the ROM in it, without the extensions of both.
        name = strip_extension(container.name, node.META.file_extensions) if isinstance(node, Archive) else selected[container].name
        entry = errors[container] if container in errors else _container_entry(container, name, members, second.get(container))

        if not isinstance(entry, str):
            entry = _unlistable(entry) or entry
        if isinstance(entry, str):
            left_out.append(LeftOutGame(name=name, path=container, phase='scan', reason=entry, files=members[0].volumes))
            volumes.update(members[0].volumes)
        else:
            roms.append(entry)

    def covered(path: Path) -> bool:
        '''Return whether a path belongs to an archive or compressed file that was dealt with.'''
        return path in volumes or not containers.keys().isdisjoint((path, *path.parents))

    return _Selection(
        roms=tuple(sorted(roms, key=lambda rom: rom.source)),
        skipped={path: reason for path, reason in selection.skipped.items() if not covered(path)},
        # A member that could not be read is still worth reporting.
        errors=tuple(failure for failure in selection.errors if failure.path not in volumes),
        left_out=(*(game for game in selection.left_out if not covered(game.path)), *left_out),
    )


class _Selector:
    '''Chooses which of the ROMs found by a scan are listed.'''
    __slots__ = ('__errors', '__exclude', '__found', '__include', '__left_out', '__options', '__roms', '__skipped')

    def __init__(self: Self, found: DetectedROMs, options: GenerateOptions) -> None:
        self.__errors = {failure.path: failure.error for failure in found.errors}
        self.__exclude = _extensions(options.exclude_extensions)
        self.__found = found
        self.__include = _extensions(options.include_extensions)
        self.__left_out: list[LeftOutGame] = []
        self.__options = options
        self.__roms = {rom.source: rom for rom in found.roms}
        self.__skipped = dict(found.skipped)

    def __passes(self: Self, name: str, extension: str) -> bool:
        '''Return whether the filters select a ROM with the given name and extension.'''
        if extension in self.__exclude or (self.__include and extension not in self.__include):
            return False

        entry_filter = self.__options.entry_filter
        return entry_filter is None or bool(entry_filter(DatabaseEntry(name=name)))

    def __is_excluded(self: Self, sheet: Path) -> bool:
        '''Return whether a sheet was not loaded because the user excluded its format.'''
        excluded = self.__options.exclude_rom_formats

        if not excluded:
            return False

        try:
            return bool(FORMAT_REGISTRY.detect_format(
                sheet, formats=excluded, skip_container_formats=self.__options.exclude_container_formats,
            ))
        except (FRITException, OSError, ValueError):
            return False

    def __failed_sheets(self: Self) -> dict[Path, str]:
        '''Map the paths of the sheets that failed to load to their names.'''
        used = {path for rom in self.__found.roms if rom.reference.format != RAW_FORMAT for path in rom.paths}
        candidates = {
            *(path for path, reason in self.__skipped.items() if reason is SkipReason.UNRECOGNIZED),
            *self.__errors,
            *(rom.source for rom in self.__found.roms if rom.reference.format == RAW_FORMAT),
        }
        skip = self.__options.exclude_container_formats
        return {
            path: name for path in sorted(candidates - used)
            if (name := _sheet_name(path, skip)) is not None and not self.__is_excluded(path)
        }

    def __named_files(self: Self, sheet: Path) -> tuple[Path, ...] | None:
        '''Return the paths of the files that a sheet refers to, or None if they cannot be read.'''
        skip = frozenset(self.__options.exclude_container_formats)

        try:
            with open_file(sheet, skip_container_formats=skip) as file:
                names = referenced_names(file)
        except (FRITException, OSError, ValueError):
            return None

        paths = []

        for name in names:
            try:
                paths.append(Path(os.path.normpath(join_sibling(sheet.parent, name, skip))))
            except (FRITException, ValueError):
                # The name cannot be that of a file.
                continue

        return tuple(paths)

    def __withhold_for(self: Self, sheet: Path, name: str, named: tuple[Path, ...] | None, protected: Collection[str]) -> tuple[Path, ...]:
        '''Take the files of a sheet that failed to load out of the ROMs, and return their paths.'''
        if named is None:
            stem = _path_key(sheet.with_name(PurePath(name).stem))
            withheld = {
                rom.source for rom in self.__roms.values()
                if (rom.raw_sectors or rom.reference.format == RAW_FORMAT and rom.extension in _TRACK_EXTENSIONS)
                and rom.source.parent == sheet.parent
                and _path_key(sheet.with_name(re.sub(_TRACK_NUMBER, '', PurePath(rom.file_name).stem) or rom.file_name)) == stem
            }
        else:
            keys = {_path_key(path) for path in named}.difference(protected)
            withheld = {path for path in (*self.__roms, *self.__skipped, *self.__errors) if _path_key(path) in keys}

        withheld.discard(sheet)
        files = {path for source in withheld for path in (self.__roms[source].paths if source in self.__roms else (source,))}

        for path in (sheet, *withheld):
            self.__roms.pop(path, None)
            self.__skipped.pop(path, None)
            self.__errors.pop(path, None)

        return tuple(sorted(files))

    def __withhold(self: Self) -> None:
        '''Take the files of all sheets that failed to load out of the ROMs, as each of them would be listed as a game of its own.'''
        sheets = self.__failed_sheets()

        if not sheets:
            return

        errors = dict(self.__errors)
        known = {_path_key(path) for path in (*self.__roms, *self.__skipped, *self.__errors)}
        # ROMs that were loaded from another sheet keep their files.
        protected = {
            _path_key(path) for rom in self.__found.roms
            if rom.path not in sheets and _sheet_name(rom.path, self.__options.exclude_container_formats) is not None for path in rom.paths
        }

        for sheet, name in sheets.items():
            named = self.__named_files(sheet)
            files = self.__withhold_for(sheet, name, named, protected)

            if not self.__passes(PurePath(name).stem, PurePath(name).suffix.lower()):
                self.__skipped.update(dict.fromkeys((sheet, *files), SkipReason.FILTERED))
                continue

            reason = errors.get(sheet, 'no format recognizes the sheet')

            if missing := [path.name for path in named or () if _path_key(path) not in known | protected]:
                reason = f'{reason} (not found: {", ".join(missing)})'

            self.__left_out.append(LeftOutGame(name=PurePath(name).stem, path=sheet, phase='scan', reason=reason, files=files))

    def select(self: Self) -> _Selection:
        self.__withhold()
        roms = []

        for rom in self.__roms.values():
            if not self.__passes(rom.name, rom.extension):
                self.__skipped.update(dict.fromkeys(rom.paths, SkipReason.FILTERED))
            elif rom.container is None and (reason := _unlistable(rom)) is not None:
                self.__left_out.append(LeftOutGame(name=rom.name, path=rom.source, phase='scan', reason=reason))
            else:
                roms.append(rom)

        return _Selection(
            roms=tuple(roms),
            skipped=self.__skipped,
            errors=tuple(GenerateFailure(path=path, phase='scan', error=error) for path, error in self.__errors.items()),
            left_out=tuple(self.__left_out),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class _HashSettings:
    '''What the tasks that hash ROMs need to know.'''
    hashes: tuple[str, ...]
    form: ROMForm
    skip_patch_formats: tuple[str, ...]
    skip_container_formats: tuple[str, ...]
    patch_limits: PatchLimits
    cache: CacheConfig


@dataclass(frozen=True, slots=True, kw_only=True)
class _HashedROM:
    '''The files of a ROM for its entry, and the names of those that have the hashes of unpacked data.'''
    items: tuple[EntryItem, ...]
    decoded_names: tuple[str, ...]


def _is_compressed(file: SelectedFile, settings: _HashSettings, /) -> bool:
    '''Return whether a file is listed under the name of a compressed file, although its hashes are those of the data in it.'''
    path = file.sources[0].path

    if file.name != path.name:
        return False

    return isinstance(get_node(path, skip_container_formats=frozenset(settings.skip_container_formats)), CompressedFile)


def _verified_digests(
    rom: ROM, view: ROMView | None, file: SelectedFile, hashes: Iterable[str], settings: _HashSettings, /,
) -> dict[str, str]:
    '''Return the given hashes of the view that presents a file, after checking the file against the checksums that its archive records.

       Raises _LeftOutError if one of these differs. If there is no such
       view, there MUST NOT be any `hashes`.'''
    path = file.sources[0].path
    hashes = tuple(hashes)
    node = get_node(path, skip_container_formats=frozenset(settings.skip_container_formats))
    recorded = tuple(node.archive.member_digests(node.member_path).values()) if isinstance(node, ArchiveMemberFile) else ()
    types = tuple(digest.type for digest in recorded)

    if view is not None and view.role is ROMViewRole.STORED and file.sources[0].part is None:
        # The view presents what the archive holds, so nothing has to be read twice.
        stored = digests = rom.hashes.match_digests(view, tuple(dict.fromkeys((*hashes, *types))))
    else:
        digests = rom.hashes.match_digests(view, hashes) if view is not None else frozendict()
        stored = frozendict()

        if isinstance(node, ArchiveMemberFile):
            with node.open('r') as stream:
                stored = frozendict(hash_data(stream, types))

    for digest in recorded:
        if stored[digest.type] != digest.value:
            raise _LeftOutError(f'{path} is damaged: its {digest.type} is {stored[digest.type]}, but the archive records {digest.value}')

    return {name: digests[name] for name in hashes}


def _hash_rom(found: FoundROM, disk_cache: ROMDiskCache | None, settings: _HashSettings, /) -> _HashedROM:
    '''Hash the files of a ROM, and check that an entry with these hashes matches it.'''
    check_unchanged(found.reference)
    items: list[EntryItem] = []
    decoded = []

    with cached_source(
        found.reference, found.path, disk_cache, skip_patch_formats=settings.skip_patch_formats,
        skip_container_formats=settings.skip_container_formats, patch_limits=settings.patch_limits,
    ) as rom:
        views = rom.match_views

        if (describe_views(rom, found.parts), describe_canonical_data(rom)) != (found.views, found.canonical):
            raise _LeftOutError(f'{found.path} has other contents than when it was scanned')

        stored = tuple((file, None if index is None else views[index]) for file, index in zip(
            found.files, file_views(found.views, found.files), strict=True,
        ))

        if settings.form is ROMForm.CANONICAL and found.canonical is not None:
            for file, view in stored:
                _verified_digests(rom, view, file, (), settings)

            # FRIT does not make up a sheet, as other tools would report the original as wrong.
            items.extend(EntryItem(name=f'{found.name}{sheet}') for sheet in found.canonical.sheets)

            for index, ending in found.canonical.files:
                data = views[index].data
                digests = rom.hashes.match_digests(views[index], settings.hashes)
                items.append(EntryItem(name=f'{found.name}{ending}', size=data.size, hashes=digests))
        else:
            for file, view in stored:
                assert view is not None
                hashes = _verified_digests(rom, view, file, settings.hashes, settings)
                items.append(EntryItem(name=file.name, size=view.data.size, hashes=frozendict(hashes)))

                if _is_compressed(file, settings):
                    decoded.append(file.name)

        entry = DatabaseEntry(name=found.name, items=tuple(items))

        if not DatabaseCollection((MemoryDatabase((entry,)),)).match_subject(MatchSubject(rom, settings.hashes), minimum=MatchKind.DERIVED):
            raise _LeftOutError(f'{found.path} does not match an entry with its own hashes')

    check_unchanged(found.reference)
    return _HashedROM(items=entry.items, decoded_names=tuple(decoded))


def _check_cancelled(cancelled: Callable[[], bool] | None, /) -> None:
    if cancelled is not None and cancelled():
        raise RunCancelled


def _hash_batch(
    roms: tuple[FoundROM, ...], /, *, settings: _HashSettings, cancelled: Callable[[], bool] | None = None,
) -> tuple[_HashedROM | str, ...]:
    '''Hash several ROMs, with the description of the error in place of each that fails.

       Everything that uses the ROM cache is in one block that verifies the
       checksums of archives, as the setting is part of the key that results
       are looked up and stored by.'''
    results: list[_HashedROM | str] = []

    with verify_recorded_hashes():
        disk_cache = open_rom_cache(settings.cache)

        try:
            for rom in roms:
                _check_cancelled(cancelled)

                try:
                    results.append(_hash_rom(rom, disk_cache, settings))
                except Exception as error:
                    # The data may be damaged, and not every exception can be sent between processes.
                    results.append(describe_error(rom.path, error))
        finally:
            if disk_cache is not None:
                disk_cache.flush()

    return tuple(results)


def _batches(roms: Iterable[FoundROM], /) -> tuple[tuple[FoundROM, ...], ...]:
    '''Divide ROMs into groups to hash together, which are small enough to cancel a run between them.'''
    batches: list[list[FoundROM]] = []
    size = 0

    for rom in roms:
        needed = sum(file.size for file in rom.files)

        if not batches or len(batches[-1]) >= SCAN_BATCH_SIZE or size + needed > _BATCH_BYTES:
            batches.append([])
            size = 0

        batches[-1].append(rom)
        size += needed

    return tuple(map(tuple, batches))


def _hash_roms(
    roms: tuple[FoundROM, ...], settings: _HashSettings, observer: GenerateObserver, executor: Executor | None, max_pending: int,
    cancelled: Callable[[], bool] | None,
) -> dict[Path, _HashedROM | str]:
    '''Hash ROMs, returning the results by their primary paths.'''
    results: dict[Path, _HashedROM | str] = {}
    queue = deque(_batches(roms))

    def record(batch: tuple[FoundROM, ...], hashed: tuple[_HashedROM | str, ...]) -> None:
        for rom, result in zip(batch, hashed, strict=True):
            results[rom.source] = result

            if isinstance(result, str):
                observer.error(rom.path, result)

            observer.advance()

    if executor is None:
        for batch in queue:
            record(batch, _hash_batch(batch, settings=settings, cancelled=cancelled))

        return results

    task = partial(_hash_batch, settings=settings)
    futures: dict[Future[tuple[_HashedROM | str, ...]], tuple[FoundROM, ...]] = {}

    try:
        while queue or futures:
            while queue and len(futures) < max_pending:
                _check_cancelled(cancelled)
                batch = queue.popleft()
                futures[executor.submit(task, batch)] = batch

            done, _ = wait(futures, return_when=FIRST_COMPLETED)
            # The tasks may have ended because they were cancelled.
            _check_cancelled(cancelled)

            for future in done:
                record(futures.pop(future), future.result())
    finally:
        # Tasks that cannot be cancelled still read the files, which the caller may change once this returns.
        wait(tuple(future for future in futures if not future.cancel()))

    return results


def _folder_names(root: Path, skip_container_formats: Collection[str], /) -> Callable[[FoundROM], tuple[str, ...]]:
    '''Return a function that returns the names of the folders below `root` that hold a ROM, with archives named without their extension.'''
    @cache
    def below(folder: Path) -> tuple[str, ...]:
        if folder == root or not folder.is_relative_to(root):
            return ()

        name = folder.name

        if folder.is_file():
            node = get_node(folder, skip_container_formats=frozenset(skip_container_formats))
            name = strip_extension(name, node.META.file_extensions) if isinstance(node, Archive) else name

        return (*below(folder.parent), name)

    # The ROM may be `root` itself.
    return lambda rom: () if rom.location == root else below(rom.location.parent)


def _split_header(header: DatabaseMetadata, platform: str, /) -> DatabaseMetadata:
    return replace(header, name=f'{header.name} - {platform}', description=f'{header.description} - {platform}')


def _check_split_outputs(platforms: Iterable[str], checked: CheckedOptions, /) -> None:
    '''Raise GenerateUsageError if the DAT of any of the platforms exists.'''
    used: set[str] = set()

    for platform in platforms:
        path = checked.output / output_name(_split_header(checked.header, platform).name or '', output_extension(checked.format), used)

        if os.path.lexists(path):
            raise GenerateUsageError(f'Output already exists: {path}')


def _refusal(entry: NamedEntry, /) -> str | None:
    '''Return why run_manage() may skip an entry because of the name of one of its files, or None.'''
    files = tuple(SelectedFile(name=item.name, size=item.size or 0, sources=()) for item in entry.items)
    return refused_name(SelectedGame(group='', name=entry.name, kind=GameKind.ITEMS, files=keep_referenced_names(files)))


def _settings(
    options: GenerateOptions, checked: CheckedOptions, containers: Collection[str], /,
) -> tuple[frozendict[str, object], frozendict[str, object]]:
    '''Return the settings of a run, and the options that a check of the source against its DAT needs.

       `containers` holds the IDs of the container formats that were excluded
       to list files in them as they are on disk.'''
    excluded: dict[str, object] = {
        'exclude_rom_formats': list(options.exclude_rom_formats),
        'exclude_patch_formats': list(options.exclude_patch_formats),
        'exclude_container_formats': list(options.exclude_container_formats),
    }
    settings: dict[str, object] = {
        'dat_format': checked.format._meta().id,
        'hashes': list(checked.hashes),
        'archives': options.archives.value,
        'form': options.form.value,
        'split_by_platform': options.split_by_platform,
        'include_extensions': sorted(_extensions(options.include_extensions)),
        'exclude_extensions': sorted(_extensions(options.exclude_extensions)),
        'autopatch': options.autopatch,
        'raw_fallback': options.raw_fallback,
        **excluded,
    }
    needed = {name: value for name, value in excluded.items() if value}

    if not options.autopatch:
        needed['autopatch'] = False
    if containers:
        needed['exclude_container_formats'] = sorted({*options.exclude_container_formats, *containers})
    if options.raw_fallback or containers:
        needed['raw_fallback'] = True
    if not set(checked.hashes).intersection(FILE_HASHES):
        needed['match_hashes'] = list(checked.hashes)

    return frozendict(settings), frozendict(needed)


class _Generator:
    '''Does the work of run_generate(), collecting the warnings.'''
    __slots__ = (
        '__cancelled', '__checked', '__chosen', '__config', '__containers', '__executor', '__frontend', '__max_pending', '__options', '__root',
        'warnings',
    )

    def __init__(
        self: Self, options: GenerateOptions, checked: CheckedOptions, config: Config, frontend: GenerateFrontend,
        executor: Executor | None, cancelled: Callable[[], bool] | None, *, shared: bool,
    ) -> None:
        self.__cancelled = cancelled
        self.__checked = checked
        self.__chosen: dict[Path, str] = {}
        self.__config = config
        self.__containers: frozenset[str] = frozenset()
        self.__executor = executor
        self.__frontend = frontend
        self.__max_pending = max(1, (1 if shared else 4) * config.concurrency.worker_processes)
        self.__options = options
        self.__root = scan_root(options.source)
        self.warnings: list[str] = []

    def warn(self: Self, message: str) -> None:
        self.warnings.append(message)
        self.__frontend.warn(message)

    @property
    def __excluded_containers(self: Self) -> tuple[str, ...]:
        return (*self.__options.exclude_container_formats, *sorted(self.__containers))

    def __scan(self: Self) -> DetectedROMs:
        '''Scan the source without the container formats that are excluded so far. Raw fallback is on if any were excluded by the run.'''
        options = self.__options
        scan_options = ScanOptions(
            root=self.__root,
            autopatch=options.autopatch,
            skip_formats=options.exclude_rom_formats,
            skip_patch_formats=options.exclude_patch_formats,
            skip_container_formats=self.__excluded_containers,
            patch_limits=self.__config.limits.patch.to_patch_limits(),
            last_resort=options.raw_fallback or bool(self.__containers),
            cache=self.__config.cache,
        )

        with self.__frontend.scanning() as (choose_format, observer):
            def choose(path: Path, formats: tuple[str, ...], /) -> str:
                # The user is only asked once if there are two scans.
                if self.__chosen.get(path) not in formats:
                    self.__chosen[path] = choose_format(path, formats)

                return self.__chosen[path]

            return detect_roms(
                options=scan_options, choose_format=choose, executor=self.__executor, observer=observer,
                max_pending=self.__max_pending, cancelled=self.__cancelled, aux_filter=AuxiliaryFilter(include_non_patch=False),
                tie_key=partial(_tie_key, split=options.split_by_platform),
                containers=options.archives is ArchiveMode.FILES and not self.__containers,
            )

    def __select(self: Self) -> _Selection:
        '''Scan the source, and choose what is listed.'''
        found = self.__scan()
        selection = _Selector(found, self.__options).select()
        self.__containers = frozenset[str]().union(*(rom.container_formats for rom in found.roms))

        # Without any archives or compressed files, everything is already listed as it is on disk.
        return _list_containers(selection, found, self.__scan(), self.__options.exclude_container_formats) if self.__containers else selection

    def __hash(self: Self, roms: tuple[FoundROM, ...]) -> dict[Path, _HashedROM | str]:
        settings = _HashSettings(
            hashes=self.__checked.hashes,
            form=self.__options.form,
            skip_patch_formats=self.__options.exclude_patch_formats,
            skip_container_formats=self.__excluded_containers,
            patch_limits=self.__config.limits.patch.to_patch_limits(),
            cache=self.__config.cache,
        )

        with self.__frontend.hashing(len(roms)) as observer:
            return _hash_roms(
                roms, settings, GenerateObserver() if observer is None else observer, self.__executor, self.__max_pending, self.__cancelled,
            )

    def __name(self: Self, roms: Iterable[FoundROM], hashed: Mapping[Path, _HashedROM | str]) -> dict[str, tuple[NamedEntry, ...]]:
        '''Name the ROMs that could be hashed, by platform. If the DAT is not split, they are all under an empty platform.'''
        folders = _folder_names(self.__root, self.__options.exclude_container_formats)
        games: dict[str, list[NamedGame]] = {}

        for rom in roms:
            if isinstance(result := hashed[rom.source], _HashedROM):
                games.setdefault(rom.group if self.__options.split_by_platform else '', []).append(NamedGame(
                    name=rom.name, file_name=rom.file_name, folders=folders(rom), path=str(rom.source), items=result.items,
                    whole_set=rom.kind is GameKind.SET,
                ))

        return {platform: name_entries(games[platform]) for platform in sorted(games)}

    def __write(self: Self, named: Mapping[str, Sequence[NamedEntry]]) -> tuple[WriteReport, ...]:
        '''Write the DATs, whose entries are sorted by name, and described by it, as some tools do not load DATs without descriptions.'''
        checked, options = self.__checked, self.__options
        databases = tuple(
            MemoryDatabase(
                (
                    DatabaseEntry(name=entry.name, description=entry.name, items=entry.items)
                    for entry in sorted(entries, key=lambda entry: (entry.name.lower(), entry.name))
                ),
                metadata=_split_header(checked.header, platform) if options.split_by_platform else checked.header,
            )
            for platform, entries in named.items()
        )

        with self.__frontend.writing(len(databases)) as observer:
            _check_cancelled(self.__cancelled)

            if options.split_by_platform:
                reports = convert_collection(databases, checked.format, checked.output, options.flags, strict=options.strict)
            else:
                reports = (convert_database(databases[0], checked.format, checked.output, options.flags, strict=options.strict),)

            if observer is not None:
                for _ in reports:
                    observer.advance()

        return reports

    def run(self: Self) -> GenerateSummary:
        for message in self.__checked.warnings:
            self.warn(message)

        _check_cancelled(self.__cancelled)
        selection = self.__select()
        settings, match_options = _settings(self.__options, self.__checked, self.__containers)
        skipped = group_skipped(selection.skipped)

        for skip_reason, paths in skipped.items():
            for path in paths:
                _LOGGER.info(f'Skipped {path}: {skip_reason.value}')

        if self.__options.split_by_platform:
            _check_split_outputs(sorted({rom.group for rom in selection.roms}), self.__checked)

        hashed = self.__hash(selection.roms)
        _check_cancelled(self.__cancelled)
        named = self.__name(selection.roms, hashed)
        entries = tuple(entry for group in named.values() for entry in group)
        found = {str(rom.source): rom for rom in selection.roms}
        refused = tuple((entry.name, reason) for entry in entries if (reason := _refusal(entry)) is not None)

        if refused:
            self.warn(f'{len(refused)} games have a file whose name some systems cannot store, so `manage` may skip them there')

        left_out = [*selection.left_out]
        decoded: list[tuple[str, str]] = []

        for rom in selection.roms:
            if isinstance(result := hashed[rom.source], str):
                left_out.append(LeftOutGame(name=rom.name, path=rom.source, phase='hash', reason=result))

        for entry in entries:
            if isinstance(result := hashed[found[entry.game.path].source], _HashedROM):
                decoded.extend((entry.name, name) for name in result.decoded_names)

        return GenerateSummary(
            entries=len(entries),
            reports=self.__write(named) if entries else (),
            errors=selection.errors,
            left_out=tuple(left_out),
            skipped=skipped,
            duplicates=frozendict((Path(game.path), Path(entry.game.path)) for entry in entries for game in entry.duplicates),
            renamed=tuple((Path(entry.game.path), entry.game.name, entry.name) for entry in entries if entry.renamed),
            stored_instead=tuple(
                entry.name for entry in entries if self.__options.form is ROMForm.CANONICAL and _is_converted(found[entry.game.path])
            ),
            without_data=tuple(entry.name for entry in entries if any(item.size is None for item in entry.items)),
            patched=tuple(entry.name for entry in entries if found[entry.game.path].reference.patches),
            decoded_names=tuple(decoded),
            refused_names=refused,
            settings=settings,
            match_options=match_options,
            warnings=tuple(self.warnings),
        )


def run_generate(
    options: GenerateOptions,
    /,
    *,
    config: Config,
    frontend: GenerateFrontend | None = None,
    executor: Executor | None = None,
    cancelled: Callable[[], bool] | None = None,
    shared: bool = False,
) -> GenerateSummary:
    '''Write a DAT that lists the ROMs found in `options.source`, and return what was done.

       `config` gives the settings of the ROM cache and the limits. If
       `executor` is given, the ROMs are scanned and hashed in its worker
       processes. `shared` says that they also do other work, so that only as
       many tasks as there are worker processes are submitted at once.

       `cancelled` is called before each task, and between ROMs if there is
       no executor. When it returns True, or if a worker process stops
       unexpectedly, the run ends without writing anything, and
       GenerateSummary.stopped gives the reason. Nothing is written either
       if there is nothing to list. Errors with single ROMs are listed in the
       summary.

       Raises GenerateUsageError for options that cannot be used, and if an
       output exists, frit.core.dat.write.DATWriteLossError if
       `options.strict` is True and data would be lost, and OSError if the
       DAT cannot be written. No DAT is left behind then.'''
    if frontend is None:
        frontend = GenerateFrontend()

    checked = check_options(options, started=_start_time())
    generator = _Generator(options, checked, config, frontend, executor, cancelled, shared=shared)

    try:
        return generator.run()
    except (CancelledError, RunCancelled) as error:
        # The executor may have cancelled a task before the run noticed that it was cancelled.
        failures = error.errors if isinstance(error, RunCancelled) else ()
        stopped = StopReason.CANCELLED
    except BrokenExecutor:
        failures = ()
        stopped = StopReason.WORKER_LOST
        generator.warn('The run was stopped because a worker process stopped unexpectedly')

    return GenerateSummary(
        errors=tuple(GenerateFailure(path=failure.path, phase='scan', error=failure.error) for failure in failures),
        warnings=tuple(generator.warnings),
        stopped=stopped,
    )


__all__: Final = (
    'ArchiveMode',
    'CheckedOptions',
    'GenerateFailure',
    'GenerateFrontend',
    'GenerateObserver',
    'GenerateOptions',
    'GenerateSummary',
    'GenerateUsageError',
    'LeftOutGame',
    'check_options',
    'run_generate',
)
