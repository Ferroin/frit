# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for managed Logiqx DAT packs.'''

import io
import zipfile

from pathlib import Path

import pytest

from frit.core.dat.databases import _logiqx
from frit.core.dat.databases._logiqx import DATPackConfig, LogiqxDatabasePlugin
from frit.core.dat.databases.fbneo import FBNeoDatabasePlugin
from frit.core.dat.databases.lost_level_archive import LostLevelArchiveDatabasePlugin
from frit.core.dat.databases.nointro import NoIntroDatabasePlugin
from frit.core.dat.databases.redump import RedumpDatabaseConfig, RedumpDatabasePlugin
from frit.core.dat.databases.tosec import TOSECDatabasePlugin
from frit.core.dat.plugin import DatabaseConfigError, DatabaseError, FetchOptions


def _dat(name: str) -> bytes:
    return f'''<?xml version="1.0"?>
<!DOCTYPE datafile PUBLIC "-//Logiqx//DTD ROM Management Datafile//EN" "http://www.logiqx.com/Dats/datafile.dtd">
<datafile>
<header><name>{name}</name><description>{name}</description></header>
<game name="Example"><description>Example</description><rom name="example.bin" size="1" crc="d202ef8d"/></game>
</datafile>'''.encode()


def _zip(files: dict[str, bytes]) -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return data.getvalue()


@pytest.mark.parametrize('plugin_type', (RedumpDatabasePlugin, TOSECDatabasePlugin))
def test_fetch_and_populate(
    plugin_type: type[LogiqxDatabasePlugin], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A narrowed update MUST drop previously selected DATs and retain the old snapshot on failure.'''
    source = 'https://example.org/dats.zip'
    pack = _zip({'nested/Alpha.dat': _dat('Alpha'), 'Beta.DAT': _dat('Beta'), 'Gamma.txt': _dat('Gamma')})

    def download(url: str, **options: object) -> bytes:
        assert url == source
        assert options['connection_retries'] == 2
        return pack

    monkeypatch.setattr(_logiqx, '_download_zip', download)
    opts = FetchOptions(connection_retries=2)
    all_dats = plugin_type(DATPackConfig(state_dir=tmp_path, source_url=source))
    all_dats.fetch(options=opts)
    assert all_dats.populate().databases == 2
    all_dats.fetch(options=opts)
    assert not all_dats.needs_update

    selected = plugin_type(DATPackConfig(state_dir=tmp_path, source_url=source, pattern='B?ta.[D]AT'))
    selected.fetch(options=opts)
    assert selected.populate().databases == 1
    collection = selected.collection
    assert collection is not None
    assert [db.name for db in collection] == ['Beta']

    missing = plugin_type(DATPackConfig(state_dir=tmp_path, source_url=source, pattern='beta*'))
    with pytest.raises(DatabaseError, match='No DATs'):
        missing.fetch(options=opts)
    assert not selected.needs_update


def test_local_selection(tmp_path: Path) -> None:
    '''Local discovery MUST match filenames recursively and deduplicate overlapping discovery paths.'''
    root = tmp_path / 'local'
    nested = root / 'nested'
    nested.mkdir(parents=True)
    selected = nested / 'Alpha.dat'
    selected.write_bytes(_dat('Alpha'))
    (root / 'Beta.dat').write_bytes(_dat('Beta'))
    (root / 'Alpha.txt').write_bytes(_dat('Other'))

    plugin = RedumpDatabasePlugin(RedumpDatabaseConfig(
        state_dir=tmp_path, discover_paths=(root, selected, tmp_path / 'missing'), pattern='Alpha*',
    ))
    assert plugin.sources() == (selected,)
    plugin.fetch()
    assert plugin.populate().databases == 1

    with pytest.raises(DatabaseConfigError, match='Set source_url or discover_paths'):
        RedumpDatabasePlugin(RedumpDatabaseConfig(state_dir=tmp_path, discover_paths=(tmp_path / 'missing',))).fetch()


@pytest.mark.parametrize('data', (b'not a zip', _zip({'../Invalid.dat': _dat('Invalid')})))
def test_invalid_tosec_archive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, data: bytes) -> None:
    def download(url: str, **options: object) -> bytes:
        assert url == TOSECDatabasePlugin.DEFAULT_SOURCE_URL
        return data

    monkeypatch.setattr(_logiqx, '_download_zip', download)
    plugin = TOSECDatabasePlugin(DATPackConfig(state_dir=tmp_path))
    with pytest.raises(DatabaseError):
        plugin.fetch()
    assert not plugin.fetched


@pytest.mark.parametrize('plugin', [FBNeoDatabasePlugin, LostLevelArchiveDatabasePlugin, NoIntroDatabasePlugin, TOSECDatabasePlugin])
def test_match_options(plugin: type[LogiqxDatabasePlugin]) -> None:
    '''One match value MUST select the filename pattern of a DAT pack, and more than one MUST be rejected.'''
    assert plugin.match_options(('Nintendo*',)) == {'pattern': 'Nintendo*'}
    assert plugin.match_options([]) == {}

    with pytest.raises(DatabaseConfigError, match='only one match value'):
        plugin.match_options(('A*', 'B*'))
