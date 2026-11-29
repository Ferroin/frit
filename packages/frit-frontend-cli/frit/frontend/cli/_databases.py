# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Access to the databases managed by database plugins, with terminal progress.'''

from contextlib import contextmanager
from typing import TYPE_CHECKING
lazy import sys

lazy from dataclasses import replace
lazy from functools import partial

lazy from rich.progress import DownloadColumn, MofNCompleteColumn

lazy from frit.core.dat.plugin import DatabaseError, FetchOptions, ProgressUnit, database_plugin

lazy from .util import make_progress, processing_status, show_progress

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from typing import Any, Final, Self, TextIO

    from rich.progress import Progress, ProgressColumn, TaskID

    from frit.core.dat.collection import DatabaseCollection
    from frit.core.dat.plugin import DatabasePlugin, FetchProgress, PopulateResult, ProgressStep

CONNECTION_RETRIES: Final = 3
'''How many times the CLI retries failed connections and interrupted downloads while fetching a database.'''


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
def _step(display: Progress, label: str, total: int | None, unit: ProgressUnit) -> Iterator[ProgressStep]:
    printable = ''.join(character if character.isprintable() else ' ' for character in label)
    task = display.add_task(printable, total=total, unit=unit.value)

    try:
        yield _Step(display, task)
    finally:
        display.remove_task(task)


@contextmanager
def _separate_step(stdout: TextIO, label: str, total: int | None, unit: ProgressUnit) -> Iterator[ProgressStep]:
    counter: ProgressColumn = DownloadColumn() if unit is ProgressUnit.BYTES else MofNCompleteColumn()

    with make_progress(stdout, counter) as display:
        yield _Step(display, display.add_task(label, total=total))


@contextmanager
def fetch_progress(*, shared: bool = False) -> Iterator[FetchProgress | None]:
    '''Provide a FetchProgress callback showing steps as progress bars when show_progress() allows it, or None.

       Each step gets its own display unless `shared` is True, in which
       case all steps are tasks of one display counting items, which suits
       fetches with steps that overlap.'''
    stdout = sys.stdout

    if not show_progress(stdout):
        yield None
        return

    if not shared:
        yield partial(_separate_step, stdout)
        return

    with make_progress(stdout, MofNCompleteColumn()) as display:
        yield partial(_step, display)


@contextmanager
def populate_progress(label: str) -> Iterator[Callable[[int, int], None] | None]:
    '''Provide a PopulateProgress callback showing a progress bar when show_progress() allows it, or a status otherwise.'''
    stdout = sys.stdout

    if not show_progress(stdout):
        with processing_status(label):
            yield None
        return

    with make_progress(stdout, MofNCompleteColumn()) as display:
        task = display.add_task(label, total=None)
        display.refresh()

        def update(completed: int, total: int) -> None:
            display.update(task, completed=completed, total=total, refresh=True)

        yield update


def update_database(
    plugin: DatabasePlugin[Any], /, *, force: bool = False, shared_progress: bool = False,
    options: type[FetchOptions] | None = None, **extra: Any,
) -> PopulateResult:
    '''Fetch a database and parse what was fetched, showing progress on the terminal.

       Databases that cannot be fetched, as given by `DB_INFO.fetchable`,
       are only parsed from the local copy found on the system. With `force`, every file is fetched again and parsed even if it did
       not change. `options` is the FetchOptions subclass to fetch with,
       given the fields in `extra` in addition to the common ones.'''
    options_type = FetchOptions if options is None else options

    if plugin.DB_INFO.fetchable:
        with fetch_progress(shared=shared_progress) as progress:
            plugin.fetch(progress, options_type(force=force, connection_retries=CONNECTION_RETRIES, **extra))

    with populate_progress('Parsing database files') as progress:
        return plugin.populate(progress, force=force)


def database_collection(plugin: DatabasePlugin[Any], /, *, label: str) -> DatabaseCollection:
    '''Return the parsed collection of a database, parsing its files first if they changed.

       `label` describes the parsing for its progress display. Raises
       DatabaseError if the database has neither been fetched nor found.'''
    db_id = plugin.DB_INFO.db_id

    if not plugin.fetched and not plugin.populated:
        if not plugin.DB_INFO.fetchable:
            raise DatabaseError(f'No local copy of the {db_id} database was found; set the discover_paths option of its plugin.')

        raise DatabaseError(f'The {db_id} database has not been fetched; run `frit db update {db_id}` first.')

    if plugin.needs_update:
        with populate_progress(label) as progress:
            plugin.populate(progress)

    collection = plugin.collection

    if collection is None:
        raise DatabaseError(f'The {db_id} database could not be parsed; run `frit db update {db_id}` first.')

    return collection
