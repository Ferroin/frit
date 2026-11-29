# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the Redump database plugin.'''

import io
import zipfile

from pathlib import Path
from typing import cast

import pytest

from frit.core.dat.databases import redump
from frit.core.dat.databases.redump import DOWNLOADS_URL, RedumpDatabaseConfig, RedumpDatabasePlugin
from frit.core.dat.plugin import DatabaseConfigError, DatabaseError, FetchOptions


def _dat(name: str) -> bytes:
    return f'''<?xml version="1.0"?>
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


_PAGE = b'''<html><body><table>
<tr><td><a href="/datfile/AAA">Datfile</a></td><td><a href="/cues/AAA">Cues</a></td></tr>
<tr><td><a href="https://redump.info/datfile/bbb">Datfile</a></td><td><a>No link</a></td></tr>
<tr><td><a href="/datfile/AAA">Duplicate</a></td><td><a href="/datfile/bad/path">Bad</a></td></tr>
</table></body></html>'''


def _transport(pages: dict[str, bytes], calls: list[tuple[str, int]]) -> object:
    def download(url: str, **options: object) -> bytes:
        retries = options['connection_retries']
        assert isinstance(retries, int)
        calls.append((url, retries))
        return pages[url]
    return download


def _pages(page: bytes = _PAGE) -> dict[str, bytes]:
    return {
        DOWNLOADS_URL: page,
        'https://redump.info/datfile/AAA': _zip({'System A - Datfile (1).dat': _dat('A'), 'folder/': b''}),
        'https://redump.info/datfile/bbb': _zip({'System B - Datfile (1).dat': _dat('B')}),
    }


def test_default_fetch_all_systems(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Without a source URL, the DAT of every system linked from the downloads page MUST be fetched.'''
    calls: list[tuple[str, int]] = []
    monkeypatch.setattr(redump, '_download_zip', _transport(_pages(), calls))
    plugin = RedumpDatabasePlugin(RedumpDatabaseConfig(state_dir=tmp_path))
    plugin.fetch(options=FetchOptions(connection_retries=3))
    assert calls == [
        (DOWNLOADS_URL, 3), ('https://redump.info/datfile/AAA', 3), ('https://redump.info/datfile/bbb', 3),
    ]
    assert plugin.populate().databases == 2


def test_selected_systems(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Configured systems MUST be matched case-insensitively and limit the downloaded DATs.'''
    calls: list[tuple[str, int]] = []
    monkeypatch.setattr(redump, '_download_zip', _transport(_pages(), calls))
    plugin = RedumpDatabasePlugin(RedumpDatabaseConfig(state_dir=tmp_path, systems=cast('tuple[str, ...]', ['Bbb', 'BBB'])))
    assert plugin.config.systems == ('BBB',)
    plugin.fetch()
    assert [url for url, _ in calls] == [DOWNLOADS_URL, 'https://redump.info/datfile/bbb']
    plugin.populate()
    collection = plugin.collection
    assert collection is not None
    assert [db.name for db in collection] == ['B']


def test_fetch_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Unknown systems and a downloads page without DAT links MUST be reported.'''
    monkeypatch.setattr(redump, '_download_zip', _transport(_pages(), []))
    with pytest.raises(DatabaseError, match='Unknown Redump systems: ZZZ'):
        RedumpDatabasePlugin(RedumpDatabaseConfig(state_dir=tmp_path, systems=('aaa', 'zzz'))).fetch()

    monkeypatch.setattr(redump, '_download_zip', _transport(_pages(b'<a href="/cues/AAA">x</a>'), []))
    with pytest.raises(DatabaseError, match='No system DATs'):
        RedumpDatabasePlugin(RedumpDatabaseConfig(state_dir=tmp_path)).fetch()


def test_local_only_stays_offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Discovery paths without selected systems MUST NOT download, while selected systems MUST download.'''
    calls: list[tuple[str, int]] = []
    monkeypatch.setattr(redump, '_download_zip', _transport(_pages(), calls))
    local = tmp_path / 'local'
    local.mkdir()
    (local / 'Local.dat').write_bytes(_dat('Local'))

    plugin = RedumpDatabasePlugin(RedumpDatabaseConfig(state_dir=tmp_path / 'a', discover_paths=(local,)))
    plugin.fetch()
    assert not calls
    assert plugin.populate().databases == 1

    selected = RedumpDatabasePlugin(RedumpDatabaseConfig(state_dir=tmp_path / 'b', discover_paths=(local,), systems=('AAA',)))
    selected.fetch()
    assert [url for url, _ in calls] == [DOWNLOADS_URL, 'https://redump.info/datfile/AAA']


def test_source_url_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A configured source URL MUST be downloaded as a single ZIP instead of the downloads page.'''
    source = 'https://example.org/redump.zip'
    calls: list[str] = []

    def download(url: str, **options: object) -> bytes:
        calls.append(url)
        return _zip({'Pack.dat': _dat('Pack')})

    monkeypatch.setattr('frit.core.dat.databases._logiqx._download_zip', download)
    plugin = RedumpDatabasePlugin(RedumpDatabaseConfig(state_dir=tmp_path, source_url=source))
    plugin.fetch()
    assert calls == [source]
    assert plugin.populate().databases == 1


@pytest.mark.parametrize('systems', ('PSX', ('PSX', ''), ('PSX', 5), 5))
def test_invalid_systems(tmp_path: Path, systems: object) -> None:
    '''Systems MUST be a list or tuple of non-empty strings.'''
    with pytest.raises(TypeError, match='systems must be'):
        RedumpDatabaseConfig(state_dir=tmp_path, systems=cast('tuple[str, ...]', systems))


def test_systems_with_source_url(tmp_path: Path) -> None:
    '''Systems MUST NOT be combined with a source URL.'''
    with pytest.raises(ValueError, match='only one of systems and source_url'):
        RedumpDatabaseConfig(state_dir=tmp_path, systems=('PSX',), source_url='https://example.org/redump.zip')


def test_match_options() -> None:
    '''Match values with glob characters MUST select the filename pattern, and other values the systems.'''
    assert RedumpDatabasePlugin.match_options(()) == {}
    assert RedumpDatabasePlugin.match_options(('PSX', 'Sony*', 'ps2')) == {'pattern': 'Sony*', 'systems': ('PSX', 'ps2')}
    assert RedumpDatabasePlugin.match_options(('[A-Z]*',)) == {'pattern': '[A-Z]*'}
    assert RedumpDatabasePlugin.match_options(('dc?',)) == {'pattern': 'dc?'}
    assert RedumpDatabasePlugin.match_options(('DC',)) == {'systems': ('DC',)}

    with pytest.raises(DatabaseConfigError, match='only one shell glob'):
        RedumpDatabasePlugin.match_options(('A*', 'B*'))
