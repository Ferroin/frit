# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the filters parameter of the MCP tools matching ROMs against databases.'''

import zlib

from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
lazy import base64
lazy import json

import pytest

lazy from mcp.server.mcpserver.exceptions import ToolError
lazy from pydantic import TypeAdapter, ValidationError

lazy import frit.core.dat.retroachievements.lookup as ra_lookup_module
lazy import frit.frontend.mcp.tools.lookup as lookup_module
lazy import frit.frontend.mcp.tools.report as report_module

lazy from frit.config import Config
lazy from frit.core.dat.collection import FilteredMatches
lazy from frit.core.dat.formats.logiqx import LogiqxDAT
lazy from frit.frontend.mcp.tools import create_tools
lazy from frit.frontend.mcp.tools._filter import DatFilters, LibretroFilters, NameFilters, entry_filter

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Any, Final, Self

    type Tools = dict[str, Callable[..., dict[str, Any]]]

NES: Final = b'NES\x1a' + bytes((1, 1)) + bytes(10 + 24 * 1024)
NES_ROM: Final = f'<rom name="test.nes" size="{len(NES)}" crc="{zlib.crc32(NES):08x}"/>'


def _dat(*games: tuple[str, str]) -> str:
    '''Return the Base64 data of a Logiqx XML DAT holding the games given as pairs of names and the XML of their contents.'''
    body = ''.join(f'<game name="{name}"><description>{name}</description>{content}</game>' for name, content in games)
    xml = f'<?xml version="1.0"?><datafile><header><name>Test</name></header>{body}</datafile>'
    return base64.b64encode(xml.encode()).decode('ascii')


@pytest.fixture
def tools(tmp_path: Path) -> Tools:
    return create_tools(Config.model_validate({
        'version': 1, 'concurrency': {'workers': 0}, 'cache': {'path': str(tmp_path / 'cache')},
    }))


@pytest.fixture
def roms(tmp_path: Path) -> Path:
    '''Directory with one NES ROM.'''
    path = tmp_path / 'roms'
    path.mkdir()
    (path / 'test.nes').write_bytes(NES)
    return path


def test_entry_filter() -> None:
    '''Filters MUST be built from the keys of the accepted kind, and rejected with ToolError when invalid.'''
    assert entry_filter(None) is None
    assert entry_filter({}) is None
    assert entry_filter({'no_bios': False, 'filter_regex': []}) is None

    selected = entry_filter({'filter_region': ['usa,eur'], 'no_beta': True})
    assert selected is not None
    assert selected(cast('Any', SimpleNamespace(name='Game (USA)', category=None, extra={})))
    assert not selected(cast('Any', SimpleNamespace(name='Game (USA) (Beta)', category=None, extra={})))

    # Each value is one regular expression, so a verbose one may span several lines.
    verbose = entry_filter({'filter_regex': ['/Japan  # a comment\n | Europe/x']})
    assert verbose is not None
    assert verbose(cast('Any', SimpleNamespace(name='Game (Europe)', category=None, extra={})))
    assert not verbose(cast('Any', SimpleNamespace(name='Game (USA)', category=None, extra={})))

    for filters, kind, message in (
        ({'no_device': True}, LibretroFilters, 'Unknown filters: no_device; supported: filter_language'),
        ({'filter_region': ['USA']}, NameFilters, 'Unknown filters: filter_region; supported: filter_regex, filter_regex_exclude$'),
        ({'filter_regex': 'x'}, DatFilters, 'The filter_regex filter must be a list of strings'),
        ({'filter_regex': [1]}, DatFilters, 'The filter_regex filter must be a list of strings'),
        ({'only_retail': 'yes'}, DatFilters, 'The only_retail filter must be true or false'),
        ({'no_bios': True, 'only_bios': True}, DatFilters, 'Invalid filters: Releases cannot be both excluded and required: bios'),
        ({'filter_language': ['XX']}, DatFilters, 'Invalid filters: Unknown language code XX'),
        ({'filter_regex': ['/x/q']}, DatFilters, 'Invalid filters: Unknown regular expression flag'),
    ):
        with pytest.raises(ToolError, match=message):
            entry_filter(filters, kind)


def test_schema() -> None:
    '''The schemas of filters MUST describe each key, document the regular expression syntax, and forbid other keys.'''
    schema = TypeAdapter(DatFilters).json_schema()
    assert schema['additionalProperties'] is False
    assert 'Python syntax' in schema['description']
    assert all(value.get('description') for value in schema['properties'].values())
    assert len(schema['properties']) == 32
    assert set(TypeAdapter(LibretroFilters).json_schema()['properties']) == set(schema['properties']) - {
        'filter_category_regex', 'no_device', 'only_device',
    }
    assert set(TypeAdapter(NameFilters).json_schema()['properties']) == {'filter_regex', 'filter_regex_exclude'}

    with pytest.raises(ValidationError):
        TypeAdapter(NameFilters).validate_python({'no_bios': True})


def test_dat_match(tools: Tools, tmp_path: Path) -> None:
    '''dat_match MUST only list matches of entries passing the filters, and count the others.'''
    dat = _dat(('Game (USA)', NES_ROM), ('Game (Japan) (Beta)', NES_ROM))
    args = {'data': base64.b64encode(NES).decode('ascii'), 'filename': 'test.nes', 'dat_data': dat, 'dat_filename': 't.dat'}

    result = tools['dat_match'](**args, filters={'no_beta': True})['result']
    assert ([match['entry'] for match in result['matches']], result['filtered']) == (['Game (USA)'], 1)

    result = tools['dat_match'](**args, filters={'filter_language': ['ja']})['result']
    assert ([match['entry'] for match in result['matches']], result['filtered']) == (['Game (Japan) (Beta)'], 1)

    with pytest.raises(ToolError, match='Invalid filters'):
        tools['dat_match'](**args, filters={'filter_regex': ['(']})


def test_dat_match_db_ids(tools: Tools, monkeypatch: pytest.MonkeyPatch) -> None:
    '''dat_match MUST pass the filters on when matching against managed databases.'''
    import frit.frontend.mcp._worker as worker_module
    import frit.frontend.mcp.tools.dat as dat_module

    calls: list[object] = []

    def database_match(*args: object, raw_fallback: bool, cache: object, match_headered: bool) -> dict[str, Any]:
        assert not match_headered
        assert raw_fallback
        assert cache is None
        calls.append(args[-1])
        return {'result': {}}

    monkeypatch.setattr(dat_module, '_database_collections', lambda db_ids: ((),))
    monkeypatch.setattr(worker_module, 'database_match', database_match)
    tools['dat_match'](
        data=base64.b64encode(NES).decode('ascii'), filename='test.nes', db_ids=['redump'], filters={'no_bad': True},
        match_headered=False,
    )
    assert len(calls) == 1
    assert calls[0] is not None


def test_dat_report(tools: Tools, roms: Path) -> None:
    '''dat_report MUST only match and list as missing the entries passing the filters, and count what was left out.'''
    (roms / 'other.nes').write_bytes(NES[:-1] + b'\x01')
    other = f'<rom name="other.nes" size="{len(NES)}" crc="{zlib.crc32(NES[:-1] + b"\x01"):08x}"/>'
    dat = _dat(
        ('Game (USA)', NES_ROM), ('Game (Japan) (Beta)', NES_ROM), ('Other (Beta)', other),
        ('Lost (USA)', '<rom name="lost.nes" size="4" crc="01234567"/>'), ('Lost (Beta)', '<rom name="lost2.nes" size="4" crc="76543210"/>'),
    )
    result = tools['dat_report'](str(roms), dat_data=dat, dat_filename='t.dat', min_match='MISSING', filters={'no_beta': True})['result']

    assert (result['reported'], result['ignored'], result['filtered'], result['filtered_entries']) == (2, 0, 1, 3)
    assert sorted((row['path'], row.get('kind'), row.get('entry')) for row in json.loads(result['report'])['rows']) == [
        ('', 'MISSING', 'Lost (USA)'), ('test.nes', None, None),
    ]

    result = tools['dat_report'](str(roms), dat_data=dat, dat_filename='t.dat')['result']
    assert (result['reported'], result['ignored'], result['filtered'], result['filtered_entries']) == (2, 0, 0, 0)

    with pytest.raises(ToolError, match='Unknown filters'):
        tools['dat_report'](str(roms), dat_data=dat, dat_filename='t.dat', filters={'other': True})


class FakeCollection:
    '''Database collection whose only match is left out by its filter.'''

    __slots__ = ('filters',)

    def __init__(self: Self) -> None:
        self.filters: list[object] = []

    def with_filter(self: Self, entry_filter: object) -> Self:
        self.filters.append(entry_filter)
        return self

    def match_subject_filtered(self: Self, subject: object) -> FilteredMatches:
        return FilteredMatches(matches=(), filtered=(cast('Any', SimpleNamespace()),))


def test_lr_report(tools: Tools, roms: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''lr_report MUST match against the filtered collection and count ROMs whose only matches were left out.'''
    collection = FakeCollection()
    monkeypatch.setattr(report_module, '_database_collection', lambda db_id: collection)
    result = tools['lr_report'](str(roms), filters={'only_retail': True})['result']

    assert (result['reported'], result['ignored'], result['filtered']) == (1, 0, 1)
    assert json.loads(result['report'])['rows'][0]['matches'] == []
    assert collection.filters[0] is not None

    with pytest.raises(ToolError, match='Unknown filters: filter_category_regex'):
        tools['lr_report'](str(roms), filters={'filter_category_regex': ['x']})


class FakeRAPlugin:
    '''RetroAchievements plugin with a configured API key and no snapshots.'''

    __slots__ = ()
    config = SimpleNamespace(consoles=None)

    def cache(self: Self, *, api_key: str | None = None) -> str:
        return 'configured'


def _ra_lookup(_rom: object, **_kwargs: Any) -> list[object]:
    return [
        SimpleNamespace(entry=SimpleNamespace(name=title, category=None, extra={}), serializable_info={'title': title})
        for title in ('Kept Game', 'Other Game')
    ]


def test_ra_report(tools: Tools, roms: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''ra_report MUST only list matches of games whose titles pass the name filters, and count ROMs with no others.'''
    monkeypatch.setattr(report_module, '_database', lambda _db_id: FakeRAPlugin())
    monkeypatch.setattr(ra_lookup_module, 'lookup', _ra_lookup)

    result = tools['ra_report'](str(roms), filters={'filter_regex': ['^Kept']})['result']
    assert json.loads(result['report'])['rows'][0]['matches'] == [{'title': 'Kept Game'}]
    assert result['filtered'] == 0

    result = tools['ra_report'](str(roms), filters={'filter_regex_exclude': ['Game']})['result']
    assert json.loads(result['report'])['rows'][0]['matches'] == []
    assert result['filtered'] == 1

    with pytest.raises(ToolError, match='Unknown filters: no_bios'):
        tools['ra_report'](str(roms), filters={'no_bios': True})


def test_ra_lookup(tools: Tools, monkeypatch: pytest.MonkeyPatch) -> None:
    '''ra_lookup MUST only list matches of games whose titles pass the name filters, and count the others.'''
    monkeypatch.setattr(lookup_module, '_database', lambda _db_id: FakeRAPlugin())
    monkeypatch.setattr(ra_lookup_module, 'lookup', _ra_lookup)
    args = {'data': base64.b64encode(NES).decode('ascii'), 'filename': 'test.nes'}

    result = tools['ra_lookup'](**args, filters={'filter_regex_exclude': ['^Other']})['result']
    assert result == {'matched': True, 'matches': [{'title': 'Kept Game'}], 'filtered': 1, 'errors': []}


def test_dat_convert(tools: Tools, tmp_path: Path) -> None:
    '''dat_convert MUST only write the entries passing the filters, and report how many were left out.'''
    dat = _dat(('Game (USA)', NES_ROM), ('Game (Beta)', NES_ROM))
    result = tools['dat_convert']('logiqx-xml', dat, 't.dat', filters={'only_beta': True})['result']

    assert (result['entries'], result['filtered']) == (1, 1)
    output = tmp_path / 'out.xml'
    output.write_bytes(base64.b64decode(result['data']))
    assert [entry.name for entry in LogiqxDAT(output)] == ['Game (Beta)']

    with pytest.raises(ToolError, match='Invalid filters'):
        tools['dat_convert']('logiqx-xml', dat, 't.dat', filters={'filter_region': ['nowhere']})


@pytest.mark.parametrize('match_headered', (True, False))
def test_dat_match_headered(tools: Tools, match_headered: bool) -> None:
    '''The MCP DAT matcher MUST honor the header fallback setting for uploaded files.'''
    bare = NES[16:]
    item = f'<rom name="bare.bin" size="{len(bare)}" crc="{zlib.crc32(bare):08x}"/>'
    result = tools['dat_match'](
        data=base64.b64encode(NES).decode('ascii'), filename='test.nes',
        dat_data=_dat(('Game', item)), dat_filename='headerless.dat', match_headered=match_headered,
    )['result']
    assert [match['kind'] for match in result['matches']] == (['DERIVED'] if match_headered else [])
