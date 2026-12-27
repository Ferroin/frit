# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Access to the databases managed by database plugins, with terminal progress.'''

import logging

from contextlib import contextmanager, nullcontext
from typing import TYPE_CHECKING
lazy import sys

lazy from dataclasses import replace
lazy from functools import partial

import rich_click as click

lazy from rich.progress import DownloadColumn, MofNCompleteColumn

from frit.core.types.exceptions import FRITException
lazy from frit.core.dat.plugin import DatabaseError, FetchOptions, ProgressUnit, database_plugin
lazy from frit.core.threads import map_parallel
lazy from frit.frontend._common import dat_load

lazy from ._progress import UnitCountColumn
lazy from .util import emit_output, make_progress, processing_status, show_progress

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from typing import Any, Final, Self, TextIO

    from rich.progress import Progress, ProgressColumn, TaskID

    from frit.core.dat.collection import DatabaseCollection
    from frit.core.dat.plugin import DatabaseParseError, DatabasePlugin, FetchProgress, PopulateResult, ProgressStep

_LOGGER: Final = logging.getLogger(__name__)

CONNECTION_RETRIES: Final = 3
'''How many times the CLI retries failed connections and interrupted downloads while fetching a database.'''


def split_database_ids(ctx: click.Context, param: click.Parameter, value: Sequence[str]) -> tuple[str, ...]:
    '''Split each comma-separated value of a parameter into database IDs, dropping repeated IDs.

       This is a Click callback for parameters taking several values.'''
    ids: dict[str, None] = {}

    for item in value:
        for db_id in item.split(','):
            db_id = db_id.strip()

            if not db_id:
                raise click.BadParameter(f'Expected a comma-separated list of database IDs, got {item!r}', ctx=ctx, param=param)

            ids[db_id] = None

    return tuple(ids)


#: Decorator adding the `DB_IDS` argument to a command, which takes one or more database IDs, each value a comma-separated list.
DATABASE_IDS_ARGUMENT: Final = click.argument('DB_IDS', nargs=-1, required=True, callback=split_database_ids)


class DatabaseFailure(FRITException):
    '''An operation on one database failed, with a message to log and the exit status of the command.'''
    __slots__ = ('message', 'status')

    def __init__(self: Self, message: str, status: int) -> None:
        super().__init__(message)
        self.message = message
        self.status = status

    def __reduce__(self: Self) -> tuple[type[Self], tuple[str, int], dict[str, object] | None]:
        return type(self), (self.message, self.status), self.__dict__ or None


def run_for_databases(ctx: click.Context, db_ids: Sequence[str], function: Callable[[str], object], /) -> None:
    '''Call `function` with each of `db_ids` in parallel, then emit the output and exit with the status of the first failure.

       `function` returns the output for a database, or raises
       DatabaseFailure, whose message is logged when it is raised. The
       context `ctx` is current while it runs. For one database, its
       output is emitted as it is; for several, the outputs of those that
       did not fail are emitted keyed by database ID.'''
    def call(db_id: str) -> tuple[object, DatabaseFailure | None]:
        with ctx.scope(cleanup=False):
            try:
                return function(db_id), None
            except DatabaseFailure as failure:
                _LOGGER.error(failure.message)
                return None, failure

    outcomes = map_parallel(call, db_ids, name='frit-db')
    failures = tuple(failure for _, failure in outcomes if failure is not None)

    if len(db_ids) == 1:
        if failures:
            ctx.exit(failures[0].status)

        emit_output(outcomes[0][0])
        return

    outputs = {db_id: output for db_id, (output, failure) in zip(db_ids, outcomes, strict=True) if failure is None}

    if outputs:
        emit_output(outputs)

    if failures:
        ctx.exit(failures[0].status)


@contextmanager
def _logs_above(display: Progress) -> Iterator[None]:
    '''Print the records of the Rich log handlers that write to stderr with the console of `display` while it is shown.

       Rich prints them above the display then, instead of in the middle
       of it, which would leave copies of its rows behind. This is only
       done when stderr is the terminal that the display is shown on.'''
    from rich.logging import RichHandler

    handlers = tuple(
        handler for handler in logging.getLogger().handlers if isinstance(handler, RichHandler) and handler.console.stderr
    )
    consoles = tuple(handler.console for handler in handlers)

    for handler in handlers:
        handler.console = display.console

    try:
        yield
    finally:
        for handler, console in zip(handlers, consoles, strict=True):
            handler.console = console


@contextmanager
def databases_progress(db_ids: Sequence[str], label: str) -> Iterator[Progress | None]:
    '''Provide one progress display shared by the operations on the databases `db_ids` run at once, or None.

       There is no display for a single database, whose operation shows
       its own progress. For several, there is one when show_progress()
       allows it, and a status showing `label` is shown otherwise. The
       rows of each database are kept together in the order of `db_ids`,
       steps are counted in their own units, and when stderr is a terminal,
       log records written to it are printed above the display instead of
       through it.'''
    stderr = sys.stderr

    if len(db_ids) < 2:
        yield None
    elif show_progress(stderr):
        redirect = stderr is not None and stderr.isatty()

        with make_progress(stderr, UnitCountColumn(), groups=db_ids, redirect_stderr=redirect) as display:
            with _logs_above(display) if redirect else nullcontext():
                yield display
    else:
        with processing_status(label):
            yield None


def get_database(db_id: str, /, **overrides: Any) -> DatabasePlugin[Any]:
    '''Return the loaded plugin of a database, with the options in `overrides` that are not None replacing its configuration.

       Overrides give a copy of the plugin, which is not managed by the plugin manager.
       Raises DatabaseError if no loaded plugin manages the database.'''
    plugin = database_plugin(db_id)
    changes = {name: value for name, value in overrides.items() if value is not None}
    return type(plugin)(replace(plugin.config, **changes)) if changes else plugin


class _Step:
    '''A progress step shown as a task of a progress display.'''
    __slots__ = ('__display', '__task')

    def __init__(self: Self, display: Progress, task: TaskID) -> None:
        self.__display = display
        self.__task = task

    def advance(self: Self, count: int = 1, /) -> None:
        self.__display.update(self.__task, advance=count, refresh=True)

    def update(self: Self, completed: int, total: int | None, /) -> None:
        self.__display.update(self.__task, completed=completed, total=total, refresh=True)


@contextmanager
def _step(display: Progress, label: str, total: int | None, unit: ProgressUnit, *, group: str | None = None) -> Iterator[ProgressStep]:
    printable = ''.join(character if character.isprintable() else ' ' for character in label)
    task = display.add_task(printable, total=total, unit=unit.value, group=group)

    try:
        yield _Step(display, task)
    finally:
        display.remove_task(task)


@contextmanager
def _separate_step(stderr: TextIO, label: str, total: int | None, unit: ProgressUnit) -> Iterator[ProgressStep]:
    counter: ProgressColumn = DownloadColumn() if unit is ProgressUnit.BYTES else MofNCompleteColumn()

    with make_progress(stderr, counter) as display:
        yield _Step(display, display.add_task(label, total=total))


@contextmanager
def _prefixed_step(display: Progress, prefix: str, label: str, total: int | None, unit: ProgressUnit) -> Iterator[ProgressStep]:
    with _step(display, f'{prefix}: {label}', total, unit, group=prefix) as step:
        yield step


@contextmanager
def fetch_progress(*, shared: bool = False, display: Progress | None = None, prefix: str = '') -> Iterator[FetchProgress | None]:
    '''Provide a FetchProgress callback showing steps as progress bars when show_progress() allows it, or None.

       Each step gets its own display unless `shared` is True, in which
       case all steps are tasks of one display counting items, which suits
       fetches with steps that overlap. With `display`, the steps are
       tasks of that display instead, labelled with `prefix`.'''
    stderr = sys.stderr

    if display is not None:
        yield partial(_prefixed_step, display, prefix)
        return

    if not show_progress(stderr):
        yield None
        return

    if not shared:
        yield partial(_separate_step, stderr)
        return

    with make_progress(stderr, MofNCompleteColumn()) as display:
        yield partial(_step, display)


@contextmanager
def populate_progress(
    label: str, *, display: Progress | None = None, quiet: bool = False, group: str | None = None,
) -> Iterator[Callable[[int, int], None] | None]:
    '''Provide a PopulateProgress callback showing a progress bar when show_progress() allows it, or a status otherwise.

       With `display`, the progress bar is a task of that display instead,
       in the group `group`. Otherwise, `quiet` shows nothing and provides
       None.'''
    stderr = sys.stderr

    if display is not None:
        shared = display
        task = shared.add_task(label, total=None, unit='items', group=group)

        def update_task(completed: int, total: int) -> None:
            shared.update(task, completed=completed, total=total, refresh=True)

        try:
            yield update_task
        finally:
            shared.remove_task(task)
        return

    if quiet:
        yield None
        return

    if not show_progress(stderr):
        with processing_status(label):
            yield None
        return

    with make_progress(stderr, MofNCompleteColumn()) as display:
        task = display.add_task(label, total=None)
        display.refresh()

        def update(completed: int, total: int) -> None:
            display.update(task, completed=completed, total=total, refresh=True)

        yield update


def update_database(
    plugin: DatabasePlugin[Any], /, *, force: bool = False, shared_progress: bool = False,
    options: type[FetchOptions] | None = None, display: Progress | None = None, quiet: bool = False, **extra: Any,
) -> PopulateResult:
    '''Fetch a database and parse what was fetched, showing progress on the terminal.

       Databases that cannot be fetched, as given by `DB_INFO.fetchable`,
       are only parsed from the local copy found on the system. With `force`, every file is fetched again and parsed even if it did
       not change. `options` is the FetchOptions subclass to fetch with,
       given the fields in `extra` in addition to the common ones. With
       `display`, from databases_progress(), the progress is shown as
       tasks of that display labelled with the database ID; otherwise,
       `quiet` shows no progress.'''
    options_type = FetchOptions if options is None else options
    db_id = plugin.DB_INFO.db_id

    from frit.core.dat.databases.retroachievements import RetroAchievementsDatabasePlugin

    fetch_options = options_type(force=force, connection_retries=CONNECTION_RETRIES, **extra)
    if plugin.DB_INFO.fetchable:
        with nullcontext(None) if quiet and display is None else fetch_progress(
            shared=shared_progress, display=display, prefix=db_id,
        ) as progress:
            plugin.fetch(progress, fetch_options)

    label = 'Parsing database files' if display is None else f'{db_id}: Parsing database files'

    with populate_progress(label, display=display, quiet=quiet, group=db_id) as progress:
        if isinstance(plugin, RetroAchievementsDatabasePlugin):
            return plugin.finish_update(progress, fetch_options)
        return plugin.populate(progress, force=force)


def database_collection(
    plugin: DatabasePlugin[Any], /, *, label: str, display: Progress | None = None, quiet: bool = False,
) -> DatabaseCollection:
    '''Return the parsed collection of a database, parsing its files first if needed.

       `label` describes the parsing for its progress display, and
       `display` and `quiet` are passed on to populate_progress(). If none
       of the changed files can be parsed, a warning is logged and the
       previously parsed data is used, and if some could not be parsed, a
       warning is logged that the parsed data is incomplete. Raises
       DatabaseError if the database has neither been fetched nor found,
       or if there is no parsed data to use.'''
    db_id = plugin.DB_INFO.db_id

    def outdated(failure: DatabaseParseError) -> None:
        _LOGGER.warning((
            f'None of the changed files of the {db_id} database could be parsed, so the previously parsed data is used: {failure}'
        ))

    def incomplete(failed: int) -> None:
        _LOGGER.warning((
            f'The parsed data of the {db_id} database is incomplete, as {failed} of its files could not be parsed; '
            f'run `frit db update {db_id}` to parse them again.'
        ))

    try:
        return dat_load.database_collection(
            plugin, outdated=outdated, incomplete=incomplete,
            progress=partial(populate_progress, label, display=display, quiet=quiet, group=db_id),
        )
    except dat_load.DatabaseUnavailable as exc:
        match exc.problem:
            case dat_load.DatabaseProblem.NOT_FOUND:
                message = f'No local copy of the {db_id} database was found; set the discover_paths option of its plugin.'
            case dat_load.DatabaseProblem.NOT_FETCHED:
                message = f'The {db_id} database has not been fetched; run `frit db update {db_id}` first.'
            case _:
                detail = '' if exc.failure is None else f' ({exc.failure})'
                message = f'The {db_id} database could not be parsed{detail}; run `frit db update {db_id}` first.'

        raise DatabaseError(message) from exc
