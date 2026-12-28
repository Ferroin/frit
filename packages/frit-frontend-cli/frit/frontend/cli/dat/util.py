# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Utility functions for DAT commands for the frit CLI.'''

import functools
import logging

from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, cast
lazy import os
lazy import sys

import rich_click as click

lazy from rich.progress import MofNCompleteColumn

from frit.core.dat.intl import LANGUAGE_CODES, REGION_CODES
from frit.core.dat.registry import DATABASE_REGISTRY
from frit.frontend._common.dat_filter import KINDS
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.dat.diskcache import DiskCache
lazy from frit.core.dat.plugin import DatabaseError
lazy from frit.core.dat.write import DATConversionError, writable_format
lazy from frit.core.types.exceptions import FRITException
lazy from frit.core.util import read_shared_text
lazy from frit.frontend._common.dat_filter import build_filter, dat_only_filters
lazy from frit.frontend._common.dat_load import load_dat_sources
lazy from frit.frontend._common.dat_source import DatabaseID, DatSelection, parse_dat_source, resolve_dat_sources

from .._databases import split_database_ids
from .._paths import ArchivePath
from ..format_id import FormatIDType
from ..util import ExitStatus, exclude_formats_option, get_config
lazy from .._databases import database_collection, databases_progress, get_database
lazy from .._status import awaiting_input
lazy from ..util import make_progress, parse_flags, show_progress

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from typing import Any, Final, Literal, Self, TypeVar

    from frit.core.dat.base import FileDatabase
    from frit.core.dat.write import WritableDatabase, WriteReport
    from frit.core.file.node import CreateFlagValue
    from frit.frontend._common.dat_source import DatSource

    _F = TypeVar('_F', bound=Callable[..., Any])

_LOGGER: Final = logging.getLogger(__name__)

DAT_ID_TYPE: Final = FormatIDType(lambda: DATABASE_REGISTRY, 'dat')

#: Decorator adding the `--exclude-dat-formats` option to a command.
EXCLUDE_DAT_FORMATS: Final = exclude_formats_option(
    lambda: DATABASE_REGISTRY, 'dat', lambda config: config.exclude_formats.dat,
)


#: Decorator adding the `--flags` option for the write flags of a DAT format to a command, as for write_options().
WRITE_FLAGS_OPTION: Final = click.option(
    '--flags', '--flag', 'flags', multiple=True, metavar='NAME[=VALUE]',
    help='Set a format-specific write flag. May be given multiple times. Run `frit dat format info FORMAT` to list supported flags.',
)

#: Decorator adding the `--strict` option to a command that writes DATs.
STRICT_OPTION: Final = click.option(
    '--strict', is_flag=True, default=False,
    help='Fail without writing anything if any data would be lost or changed in the conversion.',
)


def write_options(
    fmt: str, values: Sequence[str], /, *, param_hint: str,
) -> tuple[type[WritableDatabase], frozendict[str, CreateFlagValue]]:
    '''Get the writable DAT format with the given ID, and parse the flags it declares.

       `param_hint` names the parameter that `fmt` was given with, for the
       usage error if the format cannot be written.'''
    try:
        cls = writable_format(fmt)
    except DATConversionError as error:
        raise click.BadParameter(str(error), param_hint=param_hint) from error

    flags = parse_flags(cls._meta().write_flags, values, f'{fmt} DAT files')

    try:
        return cls, cls.check_flags(flags)
    except ValueError as error:
        raise click.BadParameter(str(error), param_hint='--flags') from error


def log_losses(reports: Sequence[WriteReport], /) -> None:
    '''Log a warning for all data that the DATs written could not hold.'''
    for report in reports:
        for loss in report.losses:
            _LOGGER.warning(f'{report.name}: {loss}')


_DAT_ARCHIVE_PATH: Final = ArchivePath(exists=True, file_okay=True, dir_okay=True, readable=True, allow_dash=False, path_type=Path)


class DatPathType(click.ParamType):
    '''Accept DAT selections and validate other arguments as archive-aware paths. `none` is only accepted if `allow_none` is True.'''
    __slots__ = ('__allow_none',)
    name = 'DAT path'

    def __init__(self: Self, *, allow_none: bool = False) -> None:
        self.__allow_none = allow_none

    def convert(self: Self, value: str | DatSource, param: click.Parameter | None, ctx: click.Context | None) -> DatSource:
        if isinstance(value, (Path, DatabaseID, DatSelection)):
            return value

        try:
            source = parse_dat_source(value, allow_none=self.__allow_none)
        except ValueError as exc:
            self.fail(str(exc), param, ctx)

        # ArchivePath needs the original spelling to distinguish archive roots and members.
        return _DAT_ARCHIVE_PATH.convert(value, param, ctx) if isinstance(source, Path) else source


DATPATH_TYPE: Final = DatPathType()


@contextmanager
def dat_load_progress(
    description: str = 'Loading DAT files',
    *,
    total: int | None = None,
    quiet: bool = False,
) -> Iterator[Callable[[int, int], None] | None]:
    '''Show progress on stderr when show_progress() allows it.'''
    stderr = sys.stderr
    if quiet or not show_progress(stderr):
        yield None
        return

    with make_progress(stderr, MofNCompleteColumn()) as display:
        task = display.add_task(description, total=total)
        display.refresh()

        def update(completed: int, total: int) -> None:
            display.update(task, completed=completed, total=total, refresh=True)

        yield update


def dat_disk_cache() -> DiskCache:
    '''Return the DAT disk cache configured for the current invocation.'''
    config = get_config()
    return DiskCache(config.cache.dat_path, max_entries=config.cache.dat.disk_entries)


def resolve_dat_path(ctx: click.Context, datpath: Path | DatSelection | None) -> Path:
    '''Return `datpath` if given, or the configured `dats` path after verifying it exists and is readable.'''
    if isinstance(datpath, Path):
        return datpath

    configured_dats = get_config().dats

    if configured_dats is None:
        _LOGGER.error('No DAT path specified and no default `dats` path configured')
        ctx.exit(ExitStatus.BAD_ARGUMENTS)

    if not configured_dats.exists():
        _LOGGER.error(f'Configured DAT path {configured_dats} does not exist')
        ctx.exit(ExitStatus.BAD_CONFIGURATION)

    if not os.access(configured_dats, os.R_OK):
        _LOGGER.error(f'Configured DAT path {configured_dats} is not readable')
        ctx.exit(ExitStatus.BAD_CONFIGURATION)

    return configured_dats


#: Name of the panel of the help output listing the ROM filtering options.
DAT_FILTER_PANEL: Final = 'ROM Filtering'

_REGEX_HELP: Final = (
    'Patterns use Python regular expression syntax, and may be written as /PATTERN/FLAGS with the flags i, m, s, and x. '
    'If the value names an existing file, each line of the file is a pattern. May be given more than once.'
)


def _name_options(subject: str) -> tuple[Callable[[_F], _F], ...]:
    return (
        click.option(
            '-x', '--filter-regex', 'filter_regex', multiple=True, metavar='PATTERN|FILE', panel=DAT_FILTER_PANEL,
            help=f'Only use {subject} whose names match any of these regular expressions. {_REGEX_HELP}',
        ),
        click.option(
            '-X', '--filter-regex-exclude', 'filter_regex_exclude', multiple=True, metavar='PATTERN|FILE', panel=DAT_FILTER_PANEL,
            help=f'Leave out {subject} whose names match any of these regular expressions. {_REGEX_HELP}',
        ),
    )


def _other_options(category: bool, kinds: Sequence[str], subject: str) -> tuple[Callable[[_F], _F], ...]:
    options = [
        click.option(
            '-L', '--filter-language', 'filter_language', multiple=True, metavar='LANGUAGES', panel=DAT_FILTER_PANEL,
            help=f'Only use {subject} in any of these comma-separated languages, compared without regard to case. Languages '
                 'are found from a group of language codes in the entry name, such as `(En,Fr)` or `(Eng-Fre)`, or else from its '
                 'releases, or else from the main languages of its regions, which are found as for `--filter-region`. '
                 f'Supported: {", ".join(LANGUAGE_CODES)}. May be given more than once.',
        ),
        click.option(
            '-R', '--filter-region', 'filter_region', multiple=True, metavar='REGIONS', panel=DAT_FILTER_PANEL,
            help=f'Only use {subject} for any of these comma-separated regions, compared without regard to case. Regions are '
                 'found from a group of region names in the entry name, such as `(USA, Europe)`, in which unknown names are ignored, '
                 'or else from a region tag in it, such as `(U)`, or else from its releases. '
                 f'Supported: {", ".join(REGION_CODES)}. May be given more than once.',
        ),
        click.option(
            '--only-retail', 'only_retail', is_flag=True, default=False, panel=DAT_FILTER_PANEL,
            help=f'Only use {subject} for retail releases, leaving out debug, demo, beta, sample, prototype, program, '
                 'aftermarket, homebrew, and bad releases, and alphas, bootlegs, cracked, fixed, missing, overdumped, '
                 'pending, pirated, translated, hacked, and trained releases, as igir does.',
        ),
    ]
    descriptions = {
        'bios': 'BIOS files', 'device': 'MAME devices', 'unlicensed': 'unlicensed releases', 'debug': 'debug releases',
        'demo': 'demos', 'beta': 'betas', 'sample': 'samples', 'prototype': 'prototypes', 'program': 'program and application ROMs',
        'aftermarket': 'aftermarket releases', 'homebrew': 'homebrew releases', 'unverified': 'dumps not verified with [!]',
        'bad': 'bad dumps',
    }

    if category:
        options.insert(2, click.option(
            '--filter-category-regex', 'filter_category_regex', multiple=True, metavar='PATTERN|FILE', panel=DAT_FILTER_PANEL,
            help=f'Only use {subject} with a category matching any of these regular expressions. {_REGEX_HELP}',
        ))

    for kind in kinds:
        options.append(click.option(
            f'--no-{kind}', f'no_{kind}', is_flag=True, default=False, panel=DAT_FILTER_PANEL,
            help=f'Leave out {subject} for {descriptions[kind]}.',
        ))
        options.append(click.option(
            f'--only-{kind}', f'only_{kind}', is_flag=True, default=False, panel=DAT_FILTER_PANEL,
            help=f'Only use {subject} for {descriptions[kind]}.',
        ))

    return tuple(options)


def dat_filter_options(
    *, name_only: bool = False, category: bool = True, kinds: Sequence[str] = KINDS, report_dat_only: bool = False,
    subject: str = 'DAT entries',
) -> Callable[[_F], _F]:
    '''Return a decorator adding the ROM filtering options of igir to a command.

       The options are those described at https://igir.io/roms/filtering/,
       using Python regular expression syntax. With `name_only`, only the
       options filtering on the names of entries are added. Otherwise,
       `--filter-category-regex` is only added if `category` is True, and
       the `--no-<kind>` and `--only-<kind>` options only for the kinds of
       releases in `kinds`, for databases that do not record the data the
       others need. The command is passed the filter they build as the
       `entry_filter` parameter, which is None if no option selects any
       entries. With `report_dat_only`, it is also passed the names of the
       given options that need data from a DAT, as for dat_only_filters(),
       as the `dat_only_filters` parameter. `subject` is what the help
       calls the things that are filtered. Invalid values are usage errors.'''
    options = _name_options(subject) if name_only else (*_name_options(subject), *_other_options(category, kinds, subject))

    def decorator(function: _F) -> _F:
        @functools.wraps(function)
        def wrapper(*args: object, **kwargs: object) -> object:
            def values(name: str) -> tuple[str, ...]:
                return cast('tuple[str, ...]', kwargs.pop(name, ()))

            def regexes(name: str) -> tuple[str, ...]:
                # A value naming a file holds one regular expression on each line, as for igir; any other value is one.
                # Path.is_file() is False for paths that cannot be checked, so such values are regular expressions.
                patterns: list[str] = []

                for value in values(name):
                    if Path(value).is_file():
                        patterns.extend(line for line in read_shared_text(value).splitlines() if line)
                    else:
                        patterns.append(value)

                return tuple(patterns)

            no = [kind for kind in KINDS if kwargs.pop(f'no_{kind}', False)]
            only = [kind for kind in KINDS if kwargs.pop(f'only_{kind}', False)]

            if conflicting := [kind for kind in no if kind in only]:
                raise click.UsageError(f'--no-{conflicting[0]} and --only-{conflicting[0]} cannot be used together')

            if report_dat_only:
                category_regex = cast('tuple[str, ...]', kwargs.get('filter_category_regex', ()))
                names = dat_only_filters(filter_category_regex=category_regex, no=no, only=only)
                kwargs['dat_only_filters'] = tuple(f'--{name.replace("_", "-")}' for name in names)

            try:
                entry_filter = build_filter(
                    filter_regex=regexes('filter_regex'),
                    filter_regex_exclude=regexes('filter_regex_exclude'),
                    filter_language=values('filter_language'),
                    filter_region=values('filter_region'),
                    filter_category_regex=regexes('filter_category_regex'),
                    no=no,
                    only=only,
                    only_retail=bool(kwargs.pop('only_retail', False)),
                )
            except OSError as exc:
                raise click.UsageError(f'Could not read regular expressions from {exc.filename}: {exc.strerror}') from exc
            except ValueError as exc:
                raise click.UsageError(str(exc)) from exc

            return function(*args, **kwargs, entry_filter=entry_filter if entry_filter else None)

        decorated = cast('_F', wrapper)

        for option in reversed(options):
            decorated = option(decorated)

        return decorated

    return decorator


#: Decorator adding the `--db` option to a command, which selects databases managed by database plugins to match against.
DATABASE_OPTION: Final = click.option(
    '--db', 'db_ids', multiple=True, default=(), metavar='DB_IDS', callback=lambda ctx, param, value: tuple(
        DatabaseID(id=db_id) for db_id in split_database_ids(ctx, param, value)
    ),
    help='Match against the databases with these comma-separated IDs that FRIT manages, as listed by `frit db list`, instead '
         'of DAT files. May be given more than once.',
)


def database_collections(ctx: click.Context, sources: Sequence[DatabaseID | Literal[DatSelection.ALL]]) -> DatabaseCollection:
    '''Load the selected managed databases in parallel, in selection order.'''
    try:
        resolved = resolve_dat_sources(sources)
    except DatabaseError as exc:
        _LOGGER.error(str(exc))
        ctx.exit(ExitStatus.BAD_DAT)

    databases = tuple(source for source in resolved if isinstance(source, DatabaseID))
    ids = tuple(source.id for source in databases)

    with databases_progress(ids, f'Loading {len(ids)} databases') as display:
        def load(source: DatabaseID) -> DatabaseCollection:
            db_id = source.id
            with ctx.scope(cleanup=False):
                try:
                    return database_collection(get_database(db_id), label=f'Parsing {db_id} database', display=display, quiet=len(ids) > 1)
                except (FRITException, OSError, ValueError) as exc:
                    _LOGGER.error(f'Failed to load the {db_id} database: {exc}')
                    raise DatabaseError(str(exc)) from exc

        try:
            return load_dat_sources(databases, load, parallel=True)
        except DatabaseError:
            ctx.exit(ExitStatus.BAD_DAT)


def load_dat(fmt: type[FileDatabase], path: Path, skip_container_formats: Sequence[str] = (), *, cached: bool = True) -> FileDatabase:
    '''Load a DAT as the given format through the configured DAT disk cache.

       Failures to use the cache are logged, and the DAT is then loaded
       directly. Exceptions raised by loading the DAT itself are passed on.
       If `cached` is False, the DAT is loaded directly as `fmt` without
       using the cache, so that the database returned is always of that
       format rather than a cached copy.'''
    if not cached:
        return fmt(path, skip_container_formats=skip_container_formats)

    with dat_load_progress(total=1) as progress:
        cache = dat_disk_cache()
        database = cache.load(path, fmt, skip_container_formats=skip_container_formats, mem_entries=get_config().cache.dat.mem_entries)

        if progress is not None:
            progress(1, 1)

    return database


def get_dat(
    ctx: click.Context,
    path: Path,
    fmt: str | None = None,
    skip_formats: Sequence[str] = (),
    skip_container_formats: Sequence[str] = (),
    *,
    cached: bool = True,
) -> FileDatabase:
    '''Get a FileDatabase instance for the given path.

       fmt should be a format ID for the format to try to use for the
       DAT. If fmt is None (the default) then format autodetection will
       be done. If autodetection returns exactly _one_ format, then that
       format will be used, otherwise the user will be prompted to choose
       from the detected formats. Formats listed in skip_formats are
       not checked during autodetection, and container formats listed in
       skip_container_formats are never used when detecting or loading
       the DAT.

       DATs on the filesystem are loaded through the configured DAT disk
       cache, as described for load_dat(), unless `cached` is False.

       If autodetection fails or the DAT cannot be parsed as a given
       format, exit.'''
    if fmt is not None:
        if fmt in DATABASE_REGISTRY:
            try:
                _LOGGER.info(f'Parsing {path} as a {fmt} DAT')
                return load_dat(DATABASE_REGISTRY[fmt], path, skip_container_formats, cached=cached)
            except (OSError, IOError):
                _LOGGER.error(f'Failed to open file {path}')
                ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)
            except (FRITException, ValueError, IndexError):
                _LOGGER.error(f'Parsing {path} as {fmt} DAT failed')
                ctx.exit(ExitStatus.BAD_DAT)
        else:
            _LOGGER.error(f'{fmt} is not a recognized DAT format')
            ctx.exit(ExitStatus.INVALID_FORMAT)

    try:
        match DATABASE_REGISTRY.detect_format(path, skip_formats=skip_formats, skip_container_formats=skip_container_formats):
            case []:
                _LOGGER.error(f'Could not determine format of {path}')
                ctx.exit(ExitStatus.AUTODETECTION_FAILED)
            case [(matched_fmt, _)]:
                f = matched_fmt
            case formats:
                _LOGGER.error(f'Multiple DAT formats detected: {" ".join(tuple(map(lambda x: x[0].META.id, formats)))}')
                with awaiting_input():
                    choice = click.prompt(
                        'Select format to use',
                        type=click.Choice(sorted(tuple(map(lambda x: x[0].META.id, formats))), case_sensitive=False),
                        show_choices=True,
                        err=True,
                    )
                f = DATABASE_REGISTRY[choice]

        try:
            _LOGGER.info(f'Parsing {path} as a {f.META.id} DAT')
            return load_dat(f, path, skip_container_formats, cached=cached)
        except (FRITException, ValueError, IndexError):
            _LOGGER.error(f'Parsing {path} as {f.META.id} DAT failed')
            ctx.exit(ExitStatus.BAD_DAT)
    except (OSError, IOError):
        _LOGGER.error(f'Failed to open file {path}')
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)
