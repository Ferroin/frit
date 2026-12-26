# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fetch and parse the databases managed by database plugins.'''


from threading import Lock
from typing import TYPE_CHECKING, cast
lazy import sys

import rich_click as click

lazy from frit.core.dat.databases.nointro import NoIntroFetchOptions
lazy from frit.core.dat.databases.retroachievements import RetroAchievementsFetchOptions
lazy from frit.core.dat.plugin import DatabaseConfigError, database_plugin
lazy from frit.core.types.exceptions import FRITException

from .._databases import DATABASE_IDS_ARGUMENT
from ..util import progress_option
lazy from .._databases import DatabaseFailure, databases_progress, get_database, run_for_databases, update_database
lazy from .._status import awaiting_input
lazy from ..util import ExitStatus

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from typing import Any, Final

    from rich.progress import Progress

    from frit.core.dat.plugin import FetchOptions

_PROMPT_LOCK: Final = Lock()
'''Serializes the prompts of databases updated at once.'''


def update_one(
    db_id: str, /, *, force: bool = False, shared_progress: bool = False, options: type[FetchOptions] | None = None,
    fetch_options: dict[str, Any] | None = None, match_options: Mapping[str, object] | None = None,
    display: Progress | None = None, quiet: bool = False, **overrides: object,
) -> dict[str, object]:
    '''Fetch and parse a database, with plugin options in `overrides` that are not None replacing its configuration.

       `match_options` are the plugin options returned by
       DatabasePlugin.match_options(), which replace its configuration as
       well. `options`, `fetch_options`, `display`, and `quiet` are passed
       on to update_database(). Returns the output for the database, or
       raises DatabaseFailure.'''
    try:
        plugin = get_database(db_id, **(match_options or {}), **overrides)
        result = update_database(
            plugin, force=force, shared_progress=shared_progress, options=options, display=display, quiet=quiet,
            **(fetch_options or {}),
        )
    except (FRITException, OSError, ValueError) as exc:
        raise DatabaseFailure(f'Updating the {db_id} database failed: {exc}', ExitStatus.BAD_DAT) from exc

    return {
        'database': db_id,
        'updated': result.updated,
        'databases': result.databases,
        'incomplete': result.incomplete,
        'errors': [error.serializable_info for error in result.errors],
    }


def _confirm_dat_o_matic_terms(url: str) -> bool:
    return click.confirm(f'Review the DAT-o-MATIC terms at {url}. Accept these terms?', default=False, err=True)


def _terms_prompt(display: Progress | None) -> Callable[[str], bool]:
    '''Return a prompt for the DAT-o-MATIC terms that pauses `display`, if any, while it waits for an answer.'''
    def confirm(url: str) -> bool:
        with _PROMPT_LOCK:
            if display is not None:
                display.stop()

            try:
                with awaiting_input():
                    return _confirm_dat_o_matic_terms(url)
            finally:
                if display is not None:
                    display.start()

    return confirm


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
@DATABASE_IDS_ARGUMENT
@click.pass_context
def update(
    ctx: click.Context, db_ids: Sequence[str], force: bool = False, match: tuple[str, ...] = (),
    include_legacy: bool | None = None, force_zip: bool | None = None, **nointro_options: bool | None,
) -> None:
    '''Fetch the databases DB_IDS and parse them for matching.

       DB_IDS are one or more database IDs, each of which may be a
       comma-separated list, and several databases are updated in
       parallel. Files that are up to date are not fetched again where the
       database supports it, and the files are only parsed again if they
       changed, or if an older version of FRIT that recorded less about
       them parsed them. `frit db list` lists the databases. The command prints
       whether the parsed data was updated, how many databases it holds,
       and the files that could not be parsed, keyed by database ID for
       several databases.

       `--match` replaces the configured selection of each database for
       this update, and what it matches depends on the database:

       - fbneo, lost_level_archive, nointro, and tosec: one shell glob
         matched against DAT filenames.
       - libretro: one case-sensitive shell glob matched against archive member basenames.
       - redump: Redump system codes, such as PSX, whose DATs are
         downloaded, and at most one shell glob matched against DAT
         filenames; values holding `*`, `?`, or `[` are globs.
       - mame: one MAME shell glob matched against short machine names.
       - retroachievements: the IDs of the consoles whose games are
         fetched, as comma-separated IDs or inclusive X-Y ranges, such as
         4,10-12.

       Other databases do not accept it. The No-Intro and Lost Level
       Archive flags only apply to nointro and lost_level_archive, one of
       which must then be given.'''
    match_options: dict[str, dict[str, object]] = {}

    for db_id in db_ids:
        try:
            match_options[db_id] = dict(type(database_plugin(db_id)).match_options(match))
        except DatabaseConfigError as exc:
            raise click.BadParameter(str(exc), ctx=ctx, param_hint='--match') from exc
        except FRITException:
            # An unknown database is reported when the update runs.
            match_options[db_id] = {}

    if 'lost_level_archive' not in db_ids and (include_legacy is not None or force_zip is not None):
        raise click.UsageError('Legacy DAT and ZIP fetch flags are only supported for lost_level_archive.', ctx=ctx)
    if 'nointro' not in db_ids and any(value is not None for value in nointro_options.values()):
        raise click.UsageError('DAT variant and category flags are only supported for nointro.', ctx=ctx)

    parallel = len(db_ids) > 1

    with databases_progress(db_ids, f'Updating {len(db_ids)} databases') as display:
        def run(db_id: str) -> dict[str, object]:
            common: dict[str, Any] = {'force': force, 'match_options': match_options[db_id], 'display': display, 'quiet': parallel}

            if db_id == 'nointro':
                accept_terms = _terms_prompt(display) if sys.stdin is not None and sys.stdin.isatty() else None
                return update_one(
                    db_id, options=NoIntroFetchOptions, fetch_options={'accept_terms': accept_terms}, **common,
                    parent_clone=nointro_options.get('parent_clone'), include_source_code=nointro_options.get('include_source_code'),
                    include_unofficial=nointro_options.get('include_unofficial'),
                    include_non_redump=nointro_options.get('include_non_redump'), include_non_game=nointro_options.get('include_non_game'),
                )
            if db_id == 'lost_level_archive':
                return update_one(db_id, include_legacy=include_legacy, force_zip=force_zip, **common)
            if db_id == 'retroachievements' and match:
                consoles = cast('tuple[int, ...]', match_options[db_id]['consoles'])
                common['match_options'] = {}
                return update_one(
                    db_id, shared_progress=True, options=RetroAchievementsFetchOptions,
                    fetch_options={'console_ranges': tuple(range(console, console + 1) for console in consoles)}, **common,
                )
            return update_one(db_id, shared_progress=db_id == 'retroachievements', **common)

        run_for_databases(ctx, db_ids, run)
