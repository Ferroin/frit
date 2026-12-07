# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared state and helpers of the MCP tool families.'''

import logging

from typing import TYPE_CHECKING, Any
lazy import ntpath
lazy import os

lazy from pathlib import Path

lazy from frit.core.file.container import REGISTRY as CONTAINER_REGISTRY
lazy from frit.core.file.node import WritableContainer
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.threads import map_parallel
lazy from frit.core.types.exceptions import FRITException
lazy from frit.core.util import copy_file_data
lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from .. import _worker
lazy from .._io import ToolInputs, ToolOutputs, excluded

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final, Self

    from frit.core.dat.collection import DatabaseCollection
    from frit.core.dat.diskcache import DiskCache
    from frit.core.dat.plugin import DatabasePlugin
    from frit.frontend._common.container import Entry as ContainerEntry

    from .._dispatch import ToolState
    from .._worker import ROMOptions

#: A tool function, which returns its result as a dictionary.
type ToolFunction = Callable[..., dict[str, Any]]

# Messages keep the logger of the tools module, which logging configurations may name.
_LOGGER: Final = logging.getLogger('frit.frontend.mcp.tools')


def _database(db_id: str) -> DatabasePlugin[Any]:
    '''Return the loaded plugin of a database, raising ToolError if there is none.'''
    from frit.core.dat.plugin import database_plugin

    try:
        return database_plugin(db_id)
    except FRITException as error:
        raise ToolError(str(error)) from error


def _database_collection(db_id: str) -> DatabaseCollection:
    '''Return the parsed collection of a database, parsing its files first if they changed, or raise ToolError.

    If none of the changed files can be parsed, the previously parsed data is used, and a warning is logged, as it is when
    some files could not be parsed and the parsed data is incomplete.
    '''
    from frit.core.dat.plugin import DatabaseParseError

    plugin = _database(db_id)

    try:
        if not plugin.fetched and not plugin.populated:
            if not plugin.DB_INFO.fetchable:
                raise ToolError(f'No local copy of the {db_id} database was found on the server; it cannot be fetched.')

            raise ToolError(f'The {db_id} database has not been fetched. Fetch it with the db_update tool.')

        failure: DatabaseParseError | None = None

        if plugin.needs_update:
            try:
                plugin.populate()
            except DatabaseParseError as error:
                failure = error

        collection = plugin.collection
        incomplete = plugin.incomplete
        failed = len(plugin.parse_errors)
    except (FRITException, OSError, ValueError) as error:
        raise ToolError(f'Could not load the {db_id} database: {error}') from error

    if collection is None:
        detail = '' if failure is None else f' ({failure})'
        raise ToolError(f'The {db_id} database could not be parsed{detail}. Update it with the db_update tool.')

    if failure is not None:
        _LOGGER.warning(f'None of the changed files of the {db_id} database could be parsed, so the previously parsed data is used: {failure}')

    if incomplete:
        _LOGGER.warning(
            f'The parsed data of the {db_id} database is incomplete, as {failed} of its files could not be parsed; '
            'update it with the db_update tool to parse them again.',
        )

    return collection


def _for_databases(db_id: str | list[str], function: Callable[[str], dict[str, Any]]) -> dict[str, Any]:
    '''Return the result of `function` for one database ID, or the results for a list of IDs, run in parallel.

    The results for a list are keyed by database ID, and each database that fails has an error message instead.
    '''
    if isinstance(db_id, str):
        return function(db_id)

    ids = tuple(dict.fromkeys(db_id))

    if not ids:
        raise ToolError('db_id must hold at least one database ID')

    def call(each: str) -> object:
        try:
            return function(each)['result']
        except (ToolError, FRITException, OSError, ValueError) as error:
            return {'error': str(error)}

    return {'result': dict(zip(ids, map_parallel(call, ids, name='frit-db'), strict=True))}


def _database_collections(db_ids: list[str]) -> tuple[DatabaseCollection, ...]:
    '''Return the parsed collections of the databases with the given IDs, loaded in parallel, or raise ToolError.'''
    return map_parallel(_database_collection, dict.fromkeys(db_ids), name='frit-db')


class ToolContext:
    '''The tool state, input and output handling, and helpers shared by the tool families.'''
    __slots__ = ('inputs', 'outputs', 'state')

    def __init__(self: Self, state: ToolState, /) -> None:
        self.state = state
        self.inputs = ToolInputs(state)
        self.outputs = ToolOutputs(state, self.inputs)

    def rom_options(
        self: Self, format: str | None, exclude_rom_formats: list[str] | None, exclude_container_formats: list[str] | None,
    ) -> ROMOptions:
        '''Return the options to load a ROM with, normalizing the excluded format IDs.'''
        snap = self.state.snapshot
        skip_rom = excluded(FORMAT_REGISTRY, exclude_rom_formats, snap.default_exclude_rom)
        skip_container = excluded(CONTAINER_REGISTRY, exclude_container_formats, snap.default_exclude_container)
        return (None if format is None else _worker.format_id(FORMAT_REGISTRY, format), skip_rom, skip_container)

    def dat_disk_cache(self: Self) -> DiskCache:
        '''Return the configured on-disk DAT cache.'''
        from frit.core.dat.diskcache import DiskCache

        cache = self.state.snapshot.config.cache
        return DiskCache(cache.dat_path, max_entries=cache.dat.disk_entries)

    def container_writer(self: Self, format: str, flags: dict[str, str | int | bool] | None) -> type[WritableContainer]:
        '''Return the writable container class for `format`, after checking that it accepts `flags`.'''
        format = _worker.format_id(CONTAINER_REGISTRY, format)
        if format not in CONTAINER_REGISTRY:
            raise ToolError(f'{format} is not a recognized container format ID')
        cls = CONTAINER_REGISTRY[format]
        if not issubclass(cls, WritableContainer):
            raise ToolError(f'{format} is not writable')
        cls.check_flags(flags or {})
        return cls

    def copy_name(self: Self, name: str) -> str:
        '''Return the container entry name `name`, if it is safe to use as a file name.'''
        if name in ('', '.', '..') or Path(name).name != name or '\0' in name or (os.name == 'nt' and ntpath.isreserved(name)):
            raise ToolError(f'Unsafe entry name: {name!r}')
        return name

    def copy_destination(self: Self, destination: str, name: str) -> Path:
        '''Return the local path to copy an entry named `name` to, given the destination of a copy tool.'''
        target = self.inputs.local_path(destination)
        if target.is_symlink() or target.is_junction():
            raise ToolError(f'Output is a link: {target}')
        return target / self.copy_name(name) if target.is_dir() and name != '/' else target

    def copy_tree(self: Self, target: Path, tree: ContainerEntry) -> None:
        '''Copy the container entry `tree` to the local path `target`, after checking every path it writes.'''
        plan: dict[Path, ContainerEntry] = {}

        def visit(target: Path, tree: ContainerEntry) -> None:
            if target.is_symlink() or target.is_junction() or target in plan:
                raise ToolError(f'Unsafe output path: {target}')
            if target.exists() and (not isinstance(tree, dict) or not target.is_dir()):
                raise FileExistsError(f'Output already exists: {target}')
            plan[target] = tree
            if isinstance(tree, dict):
                for name, child in tree.items():
                    visit(target / self.copy_name(name), child)

        visit(target, tree)
        target.parent.mkdir(parents=True, exist_ok=True)
        for path, entry in plan.items():
            if isinstance(entry, dict):
                path.mkdir(exist_ok=True)
            else:
                with self.outputs.file(str(path)) as temporary, entry.opener() as source, temporary.open('wb') as output:
                    copy_file_data(source, output)


__all__ = ('ToolContext', 'ToolFunction')
