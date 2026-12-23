# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Interpret DAT arguments and expand them into ordered paths and database IDs.'''

import logging

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING
lazy from pathlib import Path

lazy from frit.core.dat.plugin import DatabaseError, database_plugins

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final

_LOGGER: Final = logging.getLogger(__name__)


class DatSelection(Enum):
    '''DAT selections that do not directly name a path or database.'''

    DEFAULT = 'default'
    ALL = 'db:all'
    NONE = 'none'


@dataclass(frozen=True, slots=True, kw_only=True)
class DatabaseID:
    '''The ID of one managed database.'''

    id: str


type ResolvedDatSource = Path | DatabaseID
type DatSource = ResolvedDatSource | DatSelection


def parse_dat_source(value: str, *, allow_none: bool = False) -> DatSource:
    '''Parse an argument, recognizing reserved values before normalizing paths.'''
    if value == 'default':
        return DatSelection.DEFAULT
    if value == 'db:all':
        return DatSelection.ALL
    if value == 'none':
        if not allow_none:
            raise ValueError("The value 'none' is not accepted here. Use './none' to select a path with that name.")
        return DatSelection.NONE
    if value.startswith('db:'):
        if not value[3:]:
            raise ValueError('Expected a database ID after db:.')
        return DatabaseID(id=value[3:])
    return Path(value)


def _available_databases() -> tuple[DatabaseID, ...]:
    '''Return loaded databases with source files or retained parsed data.'''
    plugins = database_plugins()
    available = []

    for db_id in sorted(plugins):
        try:
            plugin = plugins[db_id]
            if plugin.fetched or plugin.populated:
                available.append(DatabaseID(id=db_id))
            else:
                _LOGGER.info(f'Skipping the {db_id} database because no local copy is available.')
        except (DatabaseError, OSError) as exc:
            _LOGGER.info(f'Skipping the {db_id} database: {exc}')

    if not available:
        raise DatabaseError('No databases with local source files or parsed data are available for db:all.')

    return tuple(available)


def resolve_dat_sources(sources: Sequence[DatSource], *, default: Path | None = None) -> tuple[ResolvedDatSource, ...]:
    '''Expand configured DATs and db:all in place, keeping each database at its first position.

       A single none selects no DATs. An explicit database ID is checked
       when the database is loaded, so that load errors can include
       instructions specific to the frontend.
    '''
    if len(sources) != 1 and DatSelection.NONE in sources:
        raise ValueError('none must be the only DAT source.')

    resolved: list[ResolvedDatSource] = []
    seen: set[DatabaseID] = set()
    available = None

    for source in sources:
        if source is DatSelection.DEFAULT:
            if default is None:
                raise ValueError('No default DAT path is configured.')
            resolved.append(default)
        elif source is DatSelection.ALL:
            if available is None:
                available = _available_databases()
            resolved.extend(database for database in available if database not in seen)
            seen.update(available)
        elif isinstance(source, DatabaseID):
            if source not in seen:
                resolved.append(source)
                seen.add(source)
        elif source is DatSelection.NONE:
            return ()
        else:
            resolved.append(source)

    return tuple(resolved)
