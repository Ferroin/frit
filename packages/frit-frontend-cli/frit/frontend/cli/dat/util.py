# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Utility functions for DAT commands for the frit CLI.'''

import logging

from contextlib import contextmanager
from typing import TYPE_CHECKING
lazy import os
lazy import sys

import rich_click as click

lazy from rich.progress import MofNCompleteColumn

from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.dat.diskcache import DiskCache
lazy from frit.core.threads import map_parallel
lazy from frit.core.types.exceptions import FRITException

from .._databases import split_database_ids
from ..format_id import FormatIDType
from ..util import ExitStatus, exclude_formats_option, get_config, log_message
lazy from .._databases import database_collection, databases_progress, get_database
lazy from .._status import awaiting_input
lazy from ..util import make_progress, show_progress

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from pathlib import Path
    from typing import Final

    from frit.core.dat.base import FileDatabase

_LOGGER: Final = logging.getLogger(__name__)

DAT_ID_TYPE: Final = FormatIDType(lambda: DATABASE_REGISTRY, 'dat')

#: Decorator adding the `--exclude-dat-formats` option to a command.
EXCLUDE_DAT_FORMATS: Final = exclude_formats_option(
    lambda: DATABASE_REGISTRY, 'dat', lambda config: config.exclude_formats.dat,
)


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


def resolve_dat_path(ctx: click.Context, datpath: Path | None) -> Path:
    '''Return `datpath` if given, or the configured `dats` path after verifying it exists and is readable.'''
    if datpath is not None:
        return datpath

    configured_dats = get_config().dats

    if configured_dats is None:
        log_message(_LOGGER, logging.ERROR, 'No DAT path specified and no default `dats` path configured')
        ctx.exit(ExitStatus.BAD_ARGUMENTS)

    if not configured_dats.exists():
        log_message(_LOGGER, logging.ERROR, f'Configured DAT path {configured_dats} does not exist')
        ctx.exit(ExitStatus.BAD_CONFIGURATION)

    if not os.access(configured_dats, os.R_OK):
        log_message(_LOGGER, logging.ERROR, f'Configured DAT path {configured_dats} is not readable')
        ctx.exit(ExitStatus.BAD_CONFIGURATION)

    return configured_dats


#: Decorator adding the `--db` option to a command, which selects databases managed by database plugins to match against.
DATABASE_OPTION: Final = click.option(
    '--db', 'db_ids', multiple=True, default=(), metavar='DB_IDS', callback=split_database_ids,
    help='Match against the databases with these comma-separated IDs that FRIT manages, as listed by `frit db list`, instead '
         'of DAT files. May be given more than once.',
)


def database_collections(ctx: click.Context, db_ids: Sequence[str]) -> DatabaseCollection:
    '''Return the parsed collections of the databases with the given IDs, parsing them first if their files changed.

       Several databases are loaded in parallel. Exit if a database is
       unknown or has not been fetched.'''
    ids = tuple(dict.fromkeys(db_ids))

    with databases_progress(ids, f'Loading {len(ids)} databases') as display:
        def load(db_id: str) -> DatabaseCollection | None:
            with ctx.scope(cleanup=False):
                try:
                    return database_collection(get_database(db_id), label=f'Parsing {db_id} database', display=display, quiet=len(ids) > 1)
                except (FRITException, OSError, ValueError) as exc:
                    log_message(_LOGGER, logging.ERROR, f'Failed to load the {db_id} database: {exc}')
                    return None

        loaded = map_parallel(load, ids, name='frit-db')

    collection = DatabaseCollection()

    for source in loaded:
        if source is None:
            ctx.exit(ExitStatus.BAD_DAT)

        collection += source

    return collection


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

        try:
            cache.flush()
        except OSError as exc:
            _LOGGER.warning(f'Could not update the DAT cache in {cache.directory}: {exc}')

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
                log_message(_LOGGER, logging.ERROR, f'Failed to open file {path}')
                ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)
            except (FRITException, ValueError, IndexError):
                log_message(_LOGGER, logging.ERROR, f'Parsing {path} as {fmt} DAT failed')
                ctx.exit(ExitStatus.BAD_DAT)
        else:
            log_message(_LOGGER, logging.ERROR, f'{fmt} is not a recognized DAT format')
            ctx.exit(ExitStatus.INVALID_FORMAT)

    try:
        match DATABASE_REGISTRY.detect_format(path, skip_formats=skip_formats, skip_container_formats=skip_container_formats):
            case []:
                log_message(_LOGGER, logging.ERROR, f'Could not determine format of {path}')
                ctx.exit(ExitStatus.AUTODETECTION_FAILED)
            case [(matched_fmt, _)]:
                f = matched_fmt
            case formats:
                log_message(_LOGGER, logging.ERROR, f'Multiple DAT formats detected: {" ".join(tuple(map(lambda x: x[0].META.id, formats)))}')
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
            log_message(_LOGGER, logging.ERROR, f'Parsing {path} as {f.META.id} DAT failed')
            ctx.exit(ExitStatus.BAD_DAT)
    except (OSError, IOError):
        log_message(_LOGGER, logging.ERROR, f'Failed to open file {path}')
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)
