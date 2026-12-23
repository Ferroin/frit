# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''DAT cache pre-population command for frit CLI.'''

import logging

from typing import TYPE_CHECKING

import rich_click as click

lazy from frit.core.dat.collection import CachePopulateResult, populate_cache
lazy from frit.core.types.exceptions import FRITException
lazy from frit.frontend._common.dat_source import DatabaseID, DatSelection

from .util import DAT_ID_TYPE, DATPATH_TYPE, EXCLUDE_DAT_FORMATS, dat_disk_cache, resolve_dat_path
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..util import ExitStatus, emit_output, get_config, get_executor, log_message, progress_option
lazy from .util import dat_load_progress
lazy from .._databases import get_database

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final

    from frit.frontend._common.dat_source import DatSource

_LOGGER: Final = logging.getLogger(__name__)


@click.command()
@progress_option()
@click.option(
    '--format', 'formats', multiple=True, default=(),
    type=DAT_ID_TYPE, metavar='FORMAT',
    help='Only check for the specified DAT format when scanning. If listed multiple times, all requested formats will be checked.',
)
@EXCLUDE_DAT_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.option(
    '--recursive/--no-recursive',
    default=True,
    help='Recursively scan directories for DAT files.',
)
@click.option(
    '--strict', is_flag=True, default=False,
    help='Fail if any detected DAT file cannot be loaded.',
)
@click.option(
    '--force', is_flag=True, default=False,
    help='Re-parse and update entries that are already up to date in the cache.',
)
@click.argument('DATPATH', required=False, type=DATPATH_TYPE)
@click.pass_context
def cache(
    ctx: click.Context,
    datpath: DatSource | None = None,
    formats: Sequence[str] = (),
    exclude_dat_formats: Sequence[str] = (),
    exclude_container_formats: Sequence[str] = (),
    recursive: bool = True,
    strict: bool = False,
    force: bool = False,
) -> None:
    '''Pre-populate the DAT cache with a DAT file or directory of DAT files.

       If DATPATH is omitted or is `default`, the configured `dats` path
       is used. `db:ID` and `db:all` succeed without adding any entries.
       Use a path such as `./default` to select a file with a reserved name.

       Reports the number of cache entries added, updated, and evicted, as
       well as any broken or missing entries removed during the operation,
       and any DAT files that could not be loaded.

       For a list of supported DAT formats, run `frit dat format list`.'''
    if isinstance(datpath, DatabaseID) or datpath is DatSelection.ALL:
        if isinstance(datpath, DatabaseID):
            try:
                get_database(datpath.id)
            except FRITException as exc:
                log_message(_LOGGER, logging.ERROR, str(exc))
                ctx.exit(ExitStatus.BAD_DAT)

        result = CachePopulateResult(added=0, updated=0, evicted=0, broken=0, missing=0, errors=())
    else:
        target = resolve_dat_path(ctx, datpath)
        config = get_config()

        try:
            with dat_load_progress('Checking files for DATs') as progress:
                result = populate_cache(
                    target,
                    dat_disk_cache(),
                    recursive=recursive,
                    formats=formats,
                    skip_formats=exclude_dat_formats,
                    skip_container_formats=exclude_container_formats,
                    strict=strict,
                    force=force,
                    mem_entries=config.cache.dat.mem_entries,
                    executor=get_executor() if target.is_dir() else None,
                    progress=progress,
                )
        except (FRITException, OSError, ValueError) as exc:
            log_message(_LOGGER, logging.ERROR, f'Failed to cache DATs from {target}: {exc}')
            ctx.exit(ExitStatus.BAD_DAT)

    output = {
        'added': result.added,
        'updated': result.updated,
        'evicted': result.evicted,
        'broken': result.broken,
        'missing': result.missing,
        'errors': [e.serializable_info for e in result.errors],
    }
    emit_output(output)
