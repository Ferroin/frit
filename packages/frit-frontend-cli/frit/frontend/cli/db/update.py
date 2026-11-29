# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fetch and parse the databases managed by database plugins.'''

import logging

from typing import TYPE_CHECKING
lazy import sys

import rich_click as click

lazy from frit.core.dat.databases.nointro import NoIntroFetchOptions
lazy from frit.core.dat.plugin import DatabaseConfigError, database_plugin
lazy from frit.core.types.exceptions import FRITException

from ..util import progress_option
lazy from .._databases import get_database, update_database
lazy from ..util import ExitStatus, emit_output, log_message

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any, Final

    from frit.core.dat.plugin import FetchOptions

_LOGGER: Final = logging.getLogger(__name__)


def run_update(
    ctx: click.Context, db_id: str, /, *, force: bool = False, shared_progress: bool = False,
    options: type[FetchOptions] | None = None, fetch_options: dict[str, Any] | None = None,
    match_options: Mapping[str, object] | None = None, **overrides: object,
) -> None:
    '''Fetch and parse a database, with plugin options in `overrides` that are not None replacing its configuration.

       `match_options` are the plugin options returned by
       DatabasePlugin.match_options(), which replace its configuration as
       well. `options` and `fetch_options` are passed on to
       update_database().'''
    try:
        plugin = get_database(db_id, **(match_options or {}), **overrides)
        result = update_database(plugin, force=force, shared_progress=shared_progress, options=options, **(fetch_options or {}))
    except (FRITException, OSError, ValueError) as exc:
        log_message(_LOGGER, logging.ERROR, f'Updating the {db_id} database failed: {exc}')
        ctx.exit(ExitStatus.BAD_DAT)

    emit_output({
        'database': db_id,
        'updated': result.updated,
        'databases': result.databases,
        'errors': [error.serializable_info for error in result.errors],
    })


def _confirm_dat_o_matic_terms(url: str) -> bool:
    return click.confirm(f'Review the DAT-o-MATIC terms at {url}. Accept these terms?', default=False, err=True)


@click.command()
@progress_option()
@click.option('--force', is_flag=True, default=False, help='Fetch every file again, and parse the files even if they did not change.')
@click.option('--match', 'match', metavar='VALUE', multiple=True,
              help='Select what to include; what it matches depends on the database (see below). May be repeated for redump and '
                   'retroachievements.')
@click.option('--parent-clone/--regular', default=None, help='Select Parent/Clone or Regular No-Intro DATs.')
@click.option('--include-source-code/--exclude-source-code', default=None, help='Include or exclude No-Intro Source Code DATs.')
@click.option('--include-unofficial/--exclude-unofficial', default=None, help='Include or exclude No-Intro Unofficial DATs.')
@click.option('--include-non-redump/--exclude-non-redump', default=None, help='Include or exclude No-Intro Non-Redump DATs.')
@click.option('--include-non-game/--exclude-non-game', default=None, help='Include or exclude No-Intro Non-Game DATs.')
@click.option('--include-legacy/--exclude-legacy', default=None, help='Include or exclude Lost Level Archive legacy DATs.')
@click.option('--force-zip/--auto-fetch', default=None, help='Use the Lost Level Archive ZIP or prefer Git when available.')
@click.argument('DB_ID')
@click.pass_context
def update(
    ctx: click.Context, db_id: str, force: bool = False, match: tuple[str, ...] = (),
    include_legacy: bool | None = None, force_zip: bool | None = None, **nointro_options: bool | None,
) -> None:
    '''Fetch the database DB_ID and parse it for matching.

       Files that are up to date are not fetched again where the database
       supports it, and the files are only parsed again if they changed.
       `frit db list` lists the databases. The command prints whether the
       parsed data was updated, how many databases it holds, and the files
       that could not be parsed.

       `--match` replaces the configured selection of the database for
       this update, and what it matches depends on the database:

       - fbneo, lost_level_archive, nointro, and tosec: one shell glob
         matched against DAT filenames.
       - redump: Redump system codes, such as PSX, whose DATs are
         downloaded, and at most one shell glob matched against DAT
         filenames; values holding `*`, `?`, or `[` are globs.
       - mame: one MAME shell glob matched against short machine names.
       - retroachievements: the IDs of the consoles whose games are
         fetched, as comma-separated IDs or inclusive X-Y ranges, such as
         4,10-12.

       Other databases do not accept it.'''
    try:
        match_options = dict(type(database_plugin(db_id)).match_options(match))
    except DatabaseConfigError as exc:
        raise click.BadParameter(str(exc), ctx=ctx, param_hint='--match') from exc
    except FRITException:
        # An unknown database is reported when the update runs.
        match_options = {}
    if db_id != 'lost_level_archive' and (include_legacy is not None or force_zip is not None):
        raise click.UsageError('Legacy DAT and ZIP fetch flags are only supported for lost_level_archive.', ctx=ctx)
    if db_id != 'nointro' and any(value is not None for value in nointro_options.values()):
        raise click.UsageError('DAT variant and category flags are only supported for nointro.', ctx=ctx)
    if db_id == 'nointro':
        accept_terms = _confirm_dat_o_matic_terms if sys.stdin is not None and sys.stdin.isatty() else None
        run_update(
            ctx, db_id, force=force, options=NoIntroFetchOptions, fetch_options={'accept_terms': accept_terms},
            match_options=match_options, parent_clone=nointro_options.get('parent_clone'),
            include_source_code=nointro_options.get('include_source_code'), include_unofficial=nointro_options.get('include_unofficial'),
            include_non_redump=nointro_options.get('include_non_redump'), include_non_game=nointro_options.get('include_non_game'),
        )
    elif db_id == 'lost_level_archive':
        run_update(ctx, db_id, force=force, match_options=match_options, include_legacy=include_legacy, force_zip=force_zip)
    else:
        run_update(ctx, db_id, force=force, shared_progress=db_id == 'retroachievements', match_options=match_options)

