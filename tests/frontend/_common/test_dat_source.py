# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for parsing and expanding DAT arguments.'''

from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Self

import pytest

from frit.core.dat.plugin import DatabaseError
from frit.frontend._common.dat_source import DatabaseID, DatSelection
lazy from frit.frontend._common import dat_source

if TYPE_CHECKING:
    from frit.frontend._common.dat_source import DatSource


@pytest.mark.parametrize(('value', 'expected'), (
    ('example.dat', Path('example.dat')),
    ('default', DatSelection.DEFAULT),
    ('db:all', DatSelection.ALL),
    ('db:redump', DatabaseID(id='redump')),
    ('none', DatSelection.NONE),
    ('./default', Path('default')),
    ('./none', Path('none')),
    ('./db:redump', Path('db:redump')),
))
def test_parse_dat_source(value: str, expected: DatSource) -> None:
    '''Only bare special arguments represent selections.'''
    assert dat_source.parse_dat_source(value, allow_none=True) == expected


@pytest.mark.parametrize(('value', 'message'), (('none', "'none' is not accepted"), ('db:', 'Expected a database ID')))
def test_invalid_argument(value: str, message: str) -> None:
    '''A caller can reject none, and a database argument requires an ID.'''
    with pytest.raises(ValueError, match=message):
        dat_source.parse_dat_source(value)


def test_resolve_dat_sources(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    '''Expand at the given position, sort db:all by ID and keep the first occurrence of each database.'''
    monkeypatch.setattr(dat_source, 'database_plugins', lambda: {
        'z': SimpleNamespace(fetched=True),
        'missing': SimpleNamespace(fetched=False, populated=False),
        'm': SimpleNamespace(fetched=False, populated=True),
        'a': SimpleNamespace(fetched=True),
    })
    z = DatabaseID(id='z')
    path = Path('dat')
    default = Path('configured')
    caplog.set_level('INFO', logger=dat_source.__name__)
    assert dat_source.resolve_dat_sources(
        (z, path, DatSelection.ALL, DatabaseID(id='m'), DatSelection.DEFAULT, DatSelection.ALL, path), default=default,
    ) == (z, path, DatabaseID(id='a'), DatabaseID(id='m'), default, path)
    assert caplog.text.count('Skipping the missing database') == 1


@pytest.mark.parametrize('error', (DatabaseError, OSError))
def test_database_availability_error(
    error: type[DatabaseError] | type[OSError], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    '''Skip and log a plugin whose availability cannot be checked.'''

    class UnreadableDatabase:
        __slots__ = ()

        @property
        def fetched(self: Self) -> bool:
            raise error('cannot read sources')

    monkeypatch.setattr(dat_source, 'database_plugins', lambda: {
        'unreadable': UnreadableDatabase(),
        'available': SimpleNamespace(fetched=True),
    })
    caplog.set_level('INFO', logger=dat_source.__name__)
    assert dat_source.resolve_dat_sources((DatSelection.ALL,)) == (DatabaseID(id='available'),)
    assert 'Skipping the unreadable database: cannot read sources' in caplog.text


def test_unavailable_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Missing defaults and empty database selections fail, while standalone none selects no DATs.'''
    monkeypatch.setattr(dat_source, 'database_plugins', lambda: {})
    assert dat_source.resolve_dat_sources((DatSelection.NONE,)) == ()

    with pytest.raises(ValueError, match='only DAT source'):
        dat_source.resolve_dat_sources((DatSelection.NONE, Path('dat')))
    with pytest.raises(ValueError, match='No default DAT path'):
        dat_source.resolve_dat_sources((DatSelection.DEFAULT,))
    with pytest.raises(DatabaseError, match='No databases with local source files or parsed data'):
        dat_source.resolve_dat_sources((DatSelection.ALL,))
