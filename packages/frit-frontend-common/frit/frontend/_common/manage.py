# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Copying of ROMs from a directory into an organized one, shared by the frontends.

   run_manage() loads the DATs, scans the source, plans the files to write,
   and writes them. A ManageOptions holds the options of the command, and
   frontends subclass ManageFrontend for the functions that differ between
   them: how to load managed databases, how to choose between formats that
   match equally well, and how to show progress and warnings.'''

import logging

from concurrent.futures import BrokenExecutor, CancelledError
from contextlib import nullcontext
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, cast
lazy from functools import partial
lazy from pathlib import Path

from frit.core.dat.types import FILE_HASHES
from frit.core.types.exceptions import FRITException
lazy from frit.core.dat.base import SourceChanged
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.dat.filter import parse_regex
lazy from frit.core.dat.plugin import database_plugin
lazy from frit.core.file.node import join_archive_member
lazy from frit.core.plugin import conversion_defaults
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.cartridge.rom_weaver import trimmed_format, untrimmed_format
lazy from frit.core.types.format import CompoundFormat

from .output_path import GameSubdir
from .selection import HeaderStripMode
from .write import Overwrite, Reflink, WriteObserver
lazy from .archive_output import CopyContainers, Packer, archive_format, glob_pattern
lazy from .auxiliary import parse_auxiliary_files
lazy from .dat_load import DatLoadError, database_collection, load_dats
lazy from .dat_source import DatSelection, resolve_dat_sources
lazy from .manage_cache import CachePreload, preload_written_roms
lazy from .match_hashes import match_hash_warnings
lazy from .output_path import PathLayout, UnsafePath, member_paths, name_characters, portable_rules, probe_target
lazy from .path_template import DAT_TOKENS, PathTemplate, PathToken
lazy from .plan import make_plan
lazy from .scan import RunCancelled, ScanOptions, describe_error, scan_root
lazy from .selection import DatChanged, select_by_detection, select_with_dats
lazy from .write import ManageSummary, StopReason, WriteError, WriteOptions, _run_plan, check_directories, hash_source

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping, Sequence
    from concurrent.futures import Executor
    from contextlib import AbstractContextManager
    from typing import Final, Self

    from frit.config import Config
    from frit.core.dat.filter import EntryFilter
    from frit.core.file.node import CreateFlagValue
    from frit.core.rom.base import ROM
    from frit.core.rom.convert import ConversionOptionInput, ROMConverter

    from .auxiliary import AuxiliaryFilter
    from .dat_load import LoadedDats
    from .dat_source import DatSource, ResolvedDatSource
    from .output_path import TargetRules
    from .scan import ChooseFormat, ScanFailure, ScanObserver
    from .selection import FindArchive, SelectedGame, SelectionResult, SourceRef

_LOGGER: Final = logging.getLogger(__name__)

#: The largest number of letters in the name of a letter folder, as no supported filesystem has longer names.
MAX_LETTER_COUNT: Final = 255


class ManageUsageError(FRITException):
    '''Raised when the options of a run cannot be used, before anything is scanned.'''


class ManageDatError(FRITException):
    '''Raised when a DAT cannot be loaded, changes during the scan, or was selected but does not exist.'''


@dataclass(frozen=True, slots=True, kw_only=True)
class ManageOptions:
    '''The options of a run.

       `dats` holds the DATs in the order they were given. If it is empty,
       the DATs at the configured path are used, or none if there is no
       such path. `raw_fallback` is None if the option was not given, so
       that the configuration applies if there are DATs, and unrecognized
       files are left out if there are none. The options that start with
       `dir` select the folders of the games, as described for PathLayout.
       `dir_template` is the text of a PathTemplate. `dir_dat_name` is None
       if it was not given, which stands for True unless there is a
       template.
       `dir_letter_count` is None if it was not given, which stands for 1
       if `dir_letter` is True.

       `container` is the name of the format of the archives to write, as
       for archive_format(), or None to write loose files. The other options
       that start with `container`, and `copy_containers`, can only be given
       with it. `container_flags` holds creation flags.
       `copy_containers` is None if it was not given, which stands for
       CopyContainers.VALID. Games with a file whose name matches one of the
       globs in `container_exclude`, or of the regular expressions in
       `container_exclude_regex`, as for frit.core.dat.filter.parse_regex(),
       are written as loose files.

       `convert` maps IDs or aliases of ROM formats to those of the formats
       that ROMs in them are converted to. `convert_options` maps IDs or
       aliases of the formats converted to, and `convert_rule_options` pairs
       of those converted from and to, to conversion options. Options for a
       pair take precedence over those for a format, which take precedence
       over the configuration of its plugin. `reflink` applies to files that
       are copied without any change, including archives, and to all further
       copies of a game that the template gives several folders.

       `untrim` selects whether trimmed ROMs that match a DAT are written as
       full dumps, or copied as they are, as described for
       select_with_dats(). It also applies to ROMs that end with the footer
       of Rom Weaver, whether they match a DAT or not, as described for
       select_by_detection().

       `auxiliary_files` selects the auxiliary files to copy with the ROMs,
       as described for parse_auxiliary_files(). It is None if it was not
       given, which selects those that are not patches.

       `entry_filter` selects the games, and
       `dat_only_filters` names those of its options that need data from a
       DAT, as given by dat_only_filters(), in the spelling of the
       frontend. `option_name` returns the spelling of the frontend for the
       name of a field, which is used in the messages of usage errors.'''
    source: Path
    target: Path
    dats: tuple[DatSource, ...] = ()
    match_hashes: tuple[str, ...] = FILE_HASHES
    overwrite: Overwrite = Overwrite.NEVER
    dir_template: str | None = None
    dir_mirror: bool = False
    dir_dat_mirror: bool = False
    dir_dat_name: bool | None = None
    dir_dat_description: bool = False
    dir_letter: bool = False
    dir_letter_count: int | None = None
    dir_game_subdir: GameSubdir = GameSubdir.MULTIPLE
    container: str | None = None
    container_flags: Mapping[str, CreateFlagValue] = frozendict()
    copy_containers: CopyContainers | None = None
    container_exclude: tuple[str, ...] = ()
    container_exclude_regex: tuple[str, ...] = ()
    convert: Mapping[str, str] = frozendict()
    convert_options: Mapping[str, Mapping[str, ConversionOptionInput]] = frozendict()
    convert_rule_options: Mapping[tuple[str, str], Mapping[str, ConversionOptionInput]] = frozendict()
    untrim: bool = True
    match_headered: bool = True
    strip_headers: HeaderStripMode = HeaderStripMode.SAFE
    auxiliary_files: tuple[str, ...] | None = None
    raw_fallback: bool | None = None
    cache_preload: CachePreload | None = None
    autopatch: bool = True
    portable_names: bool = False
    reflink: Reflink = Reflink.AUTO
    space_check: bool = True
    entry_filter: EntryFilter | None = None
    dat_only_filters: tuple[str, ...] = ()
    option_name: Callable[[str], str] = str
    exclude_rom_formats: tuple[str, ...] = ()
    exclude_patch_formats: tuple[str, ...] = ()
    exclude_container_formats: tuple[str, ...] = ()
    exclude_dat_formats: tuple[str, ...] = ()


def _path_layout(options: ManageOptions, /) -> PathLayout:
    '''Return the layout that the options select. Raises ManageUsageError if they cannot be combined.'''
    if options.dir_mirror and options.dir_dat_mirror:
        raise ManageUsageError(f'{options.option_name("dir_mirror")} and {options.option_name("dir_dat_mirror")} cannot be used together')

    count, count_name = options.dir_letter_count, options.option_name('dir_letter_count')

    if count is not None and not options.dir_letter:
        raise ManageUsageError(f'{count_name} cannot be used without {options.option_name("dir_letter")}')
    if count is not None and not 1 <= count <= MAX_LETTER_COUNT:
        raise ManageUsageError(f'{count_name} has to be between 1 and {MAX_LETTER_COUNT}')

    try:
        template = None if options.dir_template is None else PathTemplate.parse(options.dir_template)
    except ValueError as error:
        raise ManageUsageError(f'{options.option_name("dir_template")}: {error}') from error

    return PathLayout(
        template=template,
        mirror=options.dir_mirror,
        dat_mirror=options.dir_dat_mirror,
        dat_name=template is None if options.dir_dat_name is None else options.dir_dat_name,
        dat_description=options.dir_dat_description,
        letter_count=(1 if count is None else count) if options.dir_letter else 0,
        game_subdir=options.dir_game_subdir,
    )


def _packer(options: ManageOptions, /, cancelled: Callable[[], bool] | None = None) -> Packer | None:
    '''Return what packs games, or None if they are written as loose files. Raises ManageUsageError for options that cannot be used.'''
    if options.container is None:
        dependent = {
            'container_flags': options.container_flags, 'copy_containers': options.copy_containers,
            'container_exclude': options.container_exclude, 'container_exclude_regex': options.container_exclude_regex,
        }

        if given := tuple(options.option_name(name) for name, value in dependent.items() if value):
            raise ManageUsageError(f'{", ".join(given)} cannot be used without {options.option_name("container")}')

        return None

    try:
        fmt = archive_format(options.container, options.container_flags)
        exclude = (*map(glob_pattern, options.container_exclude), *map(parse_regex, options.container_exclude_regex))
    except ValueError as error:
        raise ManageUsageError(str(error)) from error

    return Packer(
        fmt, copy=options.copy_containers or CopyContainers.VALID, exclude=exclude, skip_container_formats=options.exclude_container_formats,
        check=lambda: _check_cancelled(cancelled),
    )


def _collect_options[T](
    given: Mapping[T, Mapping[str, ConversionOptionInput]], resolve: Callable[[T], T], rules: Collection[T], describe: Callable[[T], str], /,
) -> dict[T, dict[str, ConversionOptionInput]]:
    '''Return conversion options by what they apply to, resolved to IDs.

       Raises ManageUsageError if that is not in `rules`, or for repeated options.'''
    collected: dict[T, dict[str, ConversionOptionInput]] = {}

    for key, values in given.items():
        resolved = resolve(key)

        if resolved not in rules:
            raise ManageUsageError(f'Conversion options are given for {describe(resolved)}, which no conversion uses')

        known = collected.setdefault(resolved, {})

        if repeated := next((name for name in values if name in known), None):
            raise ManageUsageError(f'The conversion option {repeated!r} is given more than once for {describe(resolved)}')

        known.update(values)

    return collected


def _checked_options(target: str, given: Mapping[str, ConversionOptionInput], /) -> frozendict[str, ConversionOptionInput]:
    '''Return the options to convert ROMs to a format with. Raises ManageUsageError if they are not valid along with the configured ones.

       The configured options are not included, as some depend on the ROM.'''
    fmt = cast('type[ROM]', FORMAT_REGISTRY[target])
    try:
        checked = cast('ROMConverter', fmt.META.converter).check_options({**conversion_defaults(fmt, None, given), **given})
    except (TypeError, ValueError) as error:
        raise ManageUsageError(f'Invalid options for the conversion to {target}: {error}') from error

    # Options that are None stay in place, as they select the default of the format instead of the configured one.
    return frozendict((name, None if value is None else checked[name]) for name, value in given.items())


def _resolve_format(name: str, /) -> str:
    '''Return the ID of the ROM format with an ID or alias, in any case. Raises ManageUsageError if there is none.'''
    known = {each.lower(): each for each in (*FORMAT_REGISTRY, *FORMAT_REGISTRY.aliases)}

    if name.lower() not in known:
        raise ManageUsageError(f'Unknown ROM format: {name!r}')

    return FORMAT_REGISTRY.resolve(known[name.lower()])


def _conversion_rules(options: ManageOptions, /) -> frozendict[tuple[str, str], frozendict[str, ConversionOptionInput]]:
    '''Return the options to convert ROMs with by the formats to convert from and to, all by ID.

       Raises ManageUsageError for conversions that FRIT does not support and for options that cannot be used.

       A conversion also applies to the ROMs of the same format that Rom
       Weaver trimmed, with the same options, unless another is given for
       them or they already have the target format. If trimmed ROMs are
       kept, these are only converted if they can keep their footer.'''
    conversions: dict[str, str] = {}

    for pair in options.convert.items():
        source, target = map(_resolve_format, pair)
        fmt = FORMAT_REGISTRY[target]

        if isinstance(fmt, CompoundFormat) or fmt.META.converter is None or source not in fmt.META.converter.formats:
            raise ManageUsageError(f'Conversion from {source} to {target} is not supported')
        if conversions.setdefault(source, target) != target:
            raise ManageUsageError(f'ROMs in the format {source} can only be converted to one format')

    by_target = _collect_options(options.convert_options, _resolve_format, frozenset(conversions.values()), str)
    by_rule = _collect_options(
        options.convert_rule_options, lambda rule: (_resolve_format(rule[0]), _resolve_format(rule[1])), conversions.items(),
        lambda rule: f'{rule[0]} to {rule[1]}',
    )
    rules = {
        (source, target): _checked_options(target, {**by_target.get(target, {}), **by_rule.get((source, target), {})})
        for source, target in conversions.items()
    }

    for source, target in tuple(conversions.items()):
        if (trimmed := trimmed_format(source)) is None or trimmed == target:
            continue
        if options.untrim:
            if conversions.setdefault(trimmed, target) == target:
                rules.setdefault((trimmed, target), rules[source, target])
        elif (kept := target if untrimmed_format(target) != target else trimmed_format(target)) is not None:
            converter = cast('type[ROM]', FORMAT_REGISTRY[kept]).META.converter

            if converter is not None and trimmed in converter.formats and conversions.setdefault(trimmed, kept) == kept:
                inherited = {name: value for name, value in rules[source, target].items() if name in converter.options}
                rules.setdefault((trimmed, kept), _checked_options(kept, inherited))

    return frozendict(rules)


def _conversions(options: ManageOptions, /) -> frozendict[str, str]:
    '''Return the formats to convert ROMs to by the formats to convert, as for _conversion_rules().'''
    return frozendict(_conversion_rules(options).keys())


def _auxiliary_filter(options: ManageOptions, /) -> AuxiliaryFilter:
    '''Return which auxiliary files are copied. Raises ManageUsageError if the selection is not valid.'''
    try:
        return parse_auxiliary_files(options.auxiliary_files, skip_patch_formats=options.exclude_patch_formats)
    except ValueError as error:
        raise ManageUsageError(f'{options.option_name("auxiliary_files")}: {error}') from error


class _Observer(WriteObserver):
    '''Passes everything on to the observer of a frontend, if it has one, and warnings to the frontend as well.'''
    __slots__ = ('__frontend', '__observer')

    def __init__(self: Self, frontend: ManageFrontend, observer: WriteObserver | None) -> None:
        self.__frontend = frontend
        self.__observer = WriteObserver() if observer is None else observer

    def advance(self: Self) -> None:
        self.__observer.advance()

    def error(self: Self, path: Path, error: str, /) -> None:
        self.__observer.error(path, error)

    def warn(self: Self, message: str, /) -> None:
        self.__observer.warn(message)
        self.__frontend.warn(message)


def first_format(_path: Path, formats: tuple[str, ...], /) -> str:
    '''Choose the format whose ID sorts first, for frontends that cannot ask the user.'''
    return min(formats)


class ManageFrontend:
    '''The parts of a run that depend on the frontend.

       The defaults show nothing, and use the format whose ID sorts first
       when several match a file equally well. The methods are called from
       the thread that called run_manage().'''
    __slots__ = ()

    def load_database(self: Self, db_id: str, /) -> DatabaseCollection:
        '''Return the collection of a managed database, or raise FRITException if it is not available.'''
        return database_collection(
            database_plugin(db_id),
            outdated=lambda error: self.warn(f'The previously parsed data of the {db_id} database is used: {error}'),
            incomplete=lambda failed: self.warn(f'{failed} files of the {db_id} database could not be parsed'),
        )

    def loading(self: Self) -> AbstractContextManager[Callable[[int, int], None] | None]:
        '''Return a context manager for loading the DATs at one path, yielding a progress callback for DatabaseCollection.scan().'''
        return nullcontext()

    def scanning(self: Self) -> AbstractContextManager[tuple[ChooseFormat, ScanObserver | None]]:
        '''Return a context manager for the scan, yielding the function that chooses formats and the observer of the scan.'''
        return nullcontext((first_format, None))

    def writing(self: Self, total: int, /) -> AbstractContextManager[WriteObserver | None]:
        '''Return a context manager for writing up to `total` files, including auxiliary files, yielding the observer.

           Warnings are also given to warn(), so the observer does not have to show them.'''
        return nullcontext()

    def preloading(self: Self, total: int, /) -> AbstractContextManager[Callable[[], None] | None]:
        '''Return the progress callback for scanning written outputs.'''
        return nullcontext()

    def warn(self: Self, message: str, /) -> None:
        '''Show a warning that the user has to see, such as a clash between two games.'''
        _LOGGER.warning(message)


def _resolve_dats(options: ManageOptions, default: Path | None) -> tuple[ResolvedDatSource, ...]:
    '''Return the paths and databases to load DATs from, which are none if ROMs are to be identified by their formats.'''
    dats: Sequence[DatSource] = options.dats or (DatSelection.NONE if default is None else DatSelection.DEFAULT,)

    if len(dats) > 1 and DatSelection.NONE in dats:
        raise ManageUsageError('none cannot be combined with other DATs')

    try:
        return resolve_dat_sources(dats, default=default)
    except (FRITException, ValueError) as error:
        raise ManageDatError(str(error)) from error


def check_options(options: ManageOptions, /, *, config: Config) -> tuple[ResolvedDatSource, ...]:
    '''Check what can be checked of the options before a run, returning the paths and databases to load DATs from, if any.

       Raises ManageUsageError and ManageDatError as run_manage() does,
       which calls this itself. Nothing is loaded or written.'''
    try:
        check_directories(options.source, options.target)
    except ValueError as error:
        raise ManageUsageError(str(error)) from error

    template = _path_layout(options).template
    _packer(options)
    _conversion_rules(options)
    _auxiliary_filter(options)
    resolved = _resolve_dats(options, config.dats)

    if not resolved:
        folders = {'dir_dat_mirror': options.dir_dat_mirror, 'dir_dat_description': options.dir_dat_description}

        tokens = () if template is None else tuple(
            f'{token.placeholder} in {options.option_name("dir_template")}' for token in template.tokens if token in DAT_TOKENS
        )

        if needs_dat := (*(options.option_name(name) for name, given in folders.items() if given), *tokens, *options.dat_only_filters):
            raise ManageUsageError(f'{", ".join(needs_dat)} cannot be used without a DAT')

    return resolved


def _check_cancelled(cancelled: Callable[[], bool] | None, errors: tuple[ScanFailure, ...] = ()) -> None:
    '''Raise RunCancelled, with the errors found so far, if the run was cancelled.'''
    if cancelled is not None and cancelled():
        raise RunCancelled(errors)


def _select(
    dats: LoadedDats | None, options: ManageOptions, config: Config, frontend: ManageFrontend,
    executor: Executor | None, max_pending: int, cancelled: Callable[[], bool] | None,
    archive_finder: Callable[[Sequence[SelectedGame]], FindArchive] | None, tokens: Collection[PathToken],
) -> SelectionResult:
    '''Scan the source for the games to copy, with the values for `tokens`.'''
    convert = _conversions(options)
    aux_filter = _auxiliary_filter(options)
    # Without DATs, unrecognized files are only copied on request, whatever priority their format is configured to have.
    last_resort = bool(options.raw_fallback) if dats is None or options.raw_fallback is not None else config.raw_fallback
    scan_options = ScanOptions(
        root=scan_root(options.source),
        autopatch=options.autopatch,
        skip_formats=options.exclude_rom_formats,
        skip_patch_formats=options.exclude_patch_formats,
        skip_container_formats=options.exclude_container_formats,
        patch_limits=config.limits.patch.to_patch_limits(),
        last_resort=last_resort,
        excluded=options.target,
        cache=config.cache,
    )

    with frontend.scanning() as (choose_format, observer):
        if dats is None:
            return select_by_detection(
                options=scan_options, choose_format=choose_format, entry_filter=options.entry_filter, executor=executor, observer=observer,
                max_pending=max_pending, cancelled=cancelled, convert=convert, tokens=tokens, aux_filter=aux_filter,
                untrim=options.untrim,
            )

        try:
            return select_with_dats(
                dats.collection, options=scan_options, sources=dats.sources, choose_format=choose_format, dat_folders=dats.folders,
                hashes=options.match_hashes, executor=executor, observer=observer, max_pending=max_pending, cancelled=cancelled,
                archive_finder=archive_finder, convert=convert, tokens=tokens, dat_file_names=dats.file_names,
                aux_filter=aux_filter, untrim=options.untrim, match_headered=options.match_headered, strip_headers=options.strip_headers,
            )
        except (DatChanged, SourceChanged) as error:
            raise ManageDatError(str(error)) from error


def _prepare_target(options: ManageOptions, characters: Collection[str] = ()) -> TargetRules:
    '''Create the target if it does not exist, and return the rules for the names in it, also testing the given characters.'''
    try:
        options.target.mkdir(parents=True, exist_ok=True)
        return portable_rules(options.target) if options.portable_names else probe_target(options.target, characters)
    except OSError as error:
        raise ManageUsageError(f'Cannot write to the target {options.target}: {error.strerror or error}') from error


class _TargetNames:
    '''The rules for the names in the target, which is tested for the characters outside of ASCII once they are known to be needed.'''
    __slots__ = ('__characters', '__layout', '__options', 'rules')

    def __init__(self: Self, options: ManageOptions, layout: PathLayout) -> None:
        self.__characters: frozenset[str] = frozenset()
        self.__layout = layout
        self.__options = options
        self.rules = _prepare_target(options)

    def cover(self: Self, games: Sequence[SelectedGame], /) -> None:
        '''Make sure that the rules are right for the names of `games`.

           Some filesystems only store the characters of one language, which
           cannot be tested before the names are known.'''
        if self.__options.portable_names:
            return

        characters = self.__characters.union(name_characters(games, self.__layout))

        if characters != self.__characters:
            self.rules = _prepare_target(self.__options, characters)
            self.__characters = characters


def _archive_finder(games: Sequence[SelectedGame], /, *, packer: Packer, names: _TargetNames) -> FindArchive:
    '''Return the function that finds archives to copy for `games`, using the names that their files will have.'''
    names.cover(games)

    def find(game: SelectedGame, /) -> tuple[Path | None, ...] | None:
        if not packer.packs(game):
            return None

        try:
            members = member_paths(game, names.rules)
        except UnsafePath:
            # The game is skipped later, unless it has another form.
            return None

        source = packer.find_copy(game.files, members)

        if source is None:
            return None

        return tuple(None if member is None else join_archive_member(source.path, str(member)) for member in members)

    return find


def _hash_task(source: SourceRef, options: WriteOptions, /) -> Mapping[str, str] | str:
    '''Return the hashes of the data of a source, or the description of an error, as not every exception can be sent between processes.'''
    try:
        return hash_source(source, options)
    except Exception as error:
        return describe_error(source.path, error)


def _hash_in_worker(
    source: SourceRef, /, *, options: WriteOptions, executor: Executor, cancelled: Callable[[], bool] | None,
) -> Mapping[str, str]:
    '''Return the hashes of the data of a source, computed by a task of an executor.'''
    _check_cancelled(cancelled)
    result = executor.submit(_hash_task, source, options).result()

    if isinstance(result, str):
        raise WriteError(result)

    return result


def _run(
    options: ManageOptions, resolved: tuple[ResolvedDatSource, ...], config: Config, frontend: ManageFrontend, executor: Executor | None,
    cancelled: Callable[[], bool] | None, *, shared: bool,
) -> ManageSummary:
    '''Do the work of run_manage(), raising RunCancelled or CancelledError if the run is cancelled before anything is written.'''
    dats = None
    layout = _path_layout(options)
    packer = _packer(options, cancelled)
    tokens = () if layout.template is None else layout.template.tokens

    if resolved:
        try:
            dats = load_dats(
                resolved, config=config, loading=frontend.loading, load_database=frontend.load_database,
                check_cancelled=lambda: _check_cancelled(cancelled), executor=executor, entry_filter=options.entry_filter,
                exclude_dat_formats=options.exclude_dat_formats, exclude_container_formats=options.exclude_container_formats,
                named=PathToken.DAT_FILE_NAME in tokens,
            )
        except DatLoadError as error:
            raise ManageDatError(str(error)) from error

        for message in match_hash_warnings(dats.collection, options.match_hashes):
            frontend.warn(message)

    _check_cancelled(cancelled)
    names = _TargetNames(options, layout)
    selection = _select(
        dats, options, config, frontend, executor, max(1, (1 if shared else 4) * config.concurrency.worker_processes), cancelled,
        None if packer is None else partial(_archive_finder, packer=packer, names=names), tokens,
    )
    _check_cancelled(cancelled, selection.errors)

    names.cover(selection.games)
    write_options = WriteOptions(
        source=options.source,
        target=options.target,
        overwrite=options.overwrite,
        reflink=options.reflink,
        space_check=options.space_check,
        skip_patch_formats=options.exclude_patch_formats,
        skip_container_formats=options.exclude_container_formats,
        patch_limits=config.limits.patch.to_patch_limits(),
        archive_format=None if packer is None else packer.format,
        convert_options=_conversion_rules(options),
        cache=config.cache,
    )
    writers = executor if shared else None
    hash_function = (
        partial(hash_source, options=write_options)
        if writers is None
        else partial(_hash_in_worker, options=write_options, executor=writers, cancelled=cancelled)
    )
    plan = make_plan(selection, names.rules, hash_source=hash_function, warn=frontend.warn, layout=layout, packer=packer)

    for message in plan.auxiliary_warnings:
        frontend.warn(message)

    for reason, paths in plan.skipped.items():
        for path in paths:
            _LOGGER.info(f'Skipped {path}: {reason.value}')

    with frontend.writing(len(plan.outputs) + len(plan.auxiliary_outputs)) as observer:
        summary, written = _run_plan(plan, write_options, _Observer(frontend, observer), cancelled, writers)

    last_resort = bool(options.raw_fallback) if dats is None or options.raw_fallback is not None else config.raw_fallback
    preload = preload_written_roms(
        options.cache_preload or CachePreload(config.cache.rom.preload), written, plan.copies,
        ScanOptions(
            root=scan_root(options.target), autopatch=options.autopatch, skip_formats=options.exclude_rom_formats,
            skip_patch_formats=options.exclude_patch_formats, skip_container_formats=options.exclude_container_formats,
            patch_limits=write_options.patch_limits, last_resort=last_resort, cache=config.cache,
        ),
        config.hashes, options.match_hashes, summary.stopped, frontend, executor,
        max(1, (1 if shared else 4) * config.concurrency.worker_processes), cancelled,
    )
    return replace(summary, cache_preloaded=preload.preloaded, cache_reused=preload.reused, stopped=summary.stopped or preload.stopped)


def run_manage(
    options: ManageOptions,
    /,
    *,
    config: Config,
    frontend: ManageFrontend | None = None,
    executor: Executor | None = None,
    cancelled: Callable[[], bool] | None = None,
    shared: bool = False,
) -> ManageSummary:
    '''Copy the games found in `options.source` to `options.target`, and return what was done.

       `config` gives the default DATs, whether unrecognized files are
       matched, and the settings of the caches and limits. If `executor` is
       given, the source is scanned in its worker processes. `shared` says
       that they also do other work. Files are then read and written by
       them as well, and only as many tasks as there are worker processes
       are submitted at once, so that other work can start between them.

       `cancelled` is called before each task, and while files are copied,
       as described for run_scan() and run_plan(). When it returns True,
       the run stops. If a worker process stops unexpectedly, so does the
       run. ManageSummary.stopped gives the reason in both cases.

       Raises ManageUsageError for options that cannot be combined, a
       source and target that overlap, and a target that cannot be written
       to, and ManageDatError for problems with the DATs. No files are
       written then. Errors with single files are listed in the summary
       instead.'''
    if frontend is None:
        frontend = ManageFrontend()

    resolved = check_options(options, config=config)

    try:
        summary = _run(options, resolved, config, frontend, executor, cancelled, shared=shared)
    except (CancelledError, RunCancelled) as error:
        # The executor may have cancelled a task before the run noticed that it was cancelled.
        summary = ManageSummary.unwritten(StopReason.CANCELLED, error.errors if isinstance(error, RunCancelled) else ())
    except BrokenExecutor:
        summary = ManageSummary.unwritten(StopReason.WORKER_LOST)

    if summary.stopped is StopReason.WORKER_LOST:
        frontend.warn('The run was stopped because a worker process stopped unexpectedly')

    return summary


__all__: Final = (
    'MAX_LETTER_COUNT',
    'ManageDatError',
    'ManageFrontend',
    'ManageOptions',
    'ManageUsageError',
    'check_options',
    'first_format',
    'run_manage',
)
