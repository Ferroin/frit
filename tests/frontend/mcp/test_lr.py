# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for libretro MCP tools.'''

from typing import TYPE_CHECKING, Protocol, cast
lazy import base64
lazy import json
lazy import os
lazy import zlib

lazy from annotationlib import Format
lazy from importlib import import_module
lazy from inspect import signature

import pytest

lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from frit.config import Config, load_plugin_modules
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.dat.match import DEFAULT_MIN_MATCH
lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.frontend.mcp._worker import database_match
lazy from frit.frontend.mcp.tools import ToolState, create_tools
lazy from tests.dolphin_images import build_gamecube_image

from .helpers import IN_PROCESS

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Self


class _Packer(Protocol):
    __slots__ = ()

    def packb(self: Self, value: object, /) -> bytes: ...


def _write_rdb(directory: Path, crc: str, mtime: int = 1, *, name: str = 'Sega - Master System', **fields: object) -> None:
    '''Write a libretro database with the modification time `2 * mtime` seconds after a fixed one, which every file system can tell apart.'''
    packer = cast('_Packer', import_module('msgpack'))
    body = packer.packb({'name': 'Synthetic Game', 'crc': bytes.fromhex(crc), **fields}) + packer.packb(None)
    offset = 0x10 + len(body)
    path = directory / f'{name}.rdb'
    path.write_bytes(b'RARCHDB\0' + offset.to_bytes(8, 'big') + body + packer.packb({'count': 1}))
    timestamp = 1_000_000_000 + 2 * mtime
    os.utime(path, (timestamp, timestamp))


def _config(tmp_path: Path, local_db: Path, **options: object) -> Config:
    '''Return a configuration using `local_db` as the libretro database kept by RetroArch, and load its plugin modules.'''
    config = Config.model_validate({
        'version': 1,
        'cache': {'path': str(tmp_path / 'cache')},
        'state-dir': str(tmp_path / 'state'),
        'plugins': {'frit.core.dat.databases': {'libretro': {'discover_paths': [str(local_db)]}}},
        **options,
    })
    load_plugin_modules(config)
    return config


@pytest.fixture(autouse=True)
def _databases(database_manager: object) -> None:
    '''Configure the database plugins for each test separately.'''


@pytest.mark.parametrize('workers', (0, pytest.param(1, marks=pytest.mark.sandbox_unsafe)))
def test_lr_tools(workers: int, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Libretro tools MUST return the ROM identifier and use a usable local database to match it.'''
    path = get_test_data('synthetic.sms')
    data = base64.b64encode(path.read_bytes()).decode('ascii')
    hashes = SMSModern(path, autopatch=False).hashes
    args = {'data': data, 'filename': 'game.sms', 'format': 'sega-master-system-modern'}
    local_db = tmp_path / 'lr_db'
    config = _config(tmp_path, local_db, concurrency={'workers': workers})
    state = ToolState(config)
    tools = create_tools(config, state=state)
    try:
        assert tools['lr_crc'](**args) == {'result': hashes['libretro_crc']}
        assert tools['lr_crc'](**args, derived=True) == {'result': hashes['libretro_crc']}

        with pytest.raises(ToolError, match='libretro database has not been fetched.*db_update'):
            tools['lr_lookup'](**args)
        local_db.mkdir()
        with pytest.raises(ToolError, match='libretro database has not been fetched.*db_update'):
            tools['lr_lookup'](**args)

        crc = hashes['crc32']
        assert crc is not None
        _write_rdb(local_db, crc)
        result = tools['lr_lookup'](**args)['result']
        assert result['matched'] is True
        assert result['errors'] == []
        assert [match['entry'] for match in result['matches']] == ['Synthetic Game']
        excluded = tools['lr_lookup'](**args, filters={'filter_regex_exclude': ['/^synthetic/i']})
        assert excluded == {'result': {'matched': False, 'matches': [], 'filtered': 1, 'errors': []}}
        with pytest.raises(ToolError, match='Unknown filters: no_device'):
            tools['lr_lookup'](**args, filters={'no_device': True})

        _write_rdb(local_db, f'{int(crc, 16) ^ 1:08x}', 2)
        assert tools['lr_lookup'](**args) == {'result': {'matched': False, 'matches': [], 'filtered': 0, 'errors': []}}
    finally:
        state.close()


@pytest.mark.parametrize('workers', (0, pytest.param(1, marks=pytest.mark.sandbox_unsafe)))
def test_derived_identifier(workers: int, tmp_path: Path) -> None:
    '''Images RetroArch identifies by the CRC32 of the file MUST match the entry for the serial number of the disc by default.'''
    roms = tmp_path / 'roms'
    roms.mkdir()
    path = roms / 'game.gcm'
    path.write_bytes(build_gamecube_image())
    (local_db := tmp_path / 'lr_db').mkdir()
    _write_rdb(local_db, '00000001', name='Nintendo - GameCube', serial=b'DL-DOL-GTSE-USA')
    database = str(local_db / 'Nintendo - GameCube.rdb')
    config = _config(tmp_path, local_db, concurrency={'workers': workers})
    state = ToolState(config)
    tools = create_tools(config, state=state)
    try:
        identifier = f'{zlib.crc32(path.read_bytes()):08X}|crc'
        assert tools['lr_crc'](file_path=str(path)) == {'result': identifier}
        assert tools['lr_crc'](file_path=str(path), derived=True) == {'result': 'DL-DOL-GTSE-USA|serial'}

        expected = [('Synthetic Game', 'DERIVED_IDENTIFIER')]
        for name, options, matches in (
            ('lr_lookup', {}, expected),
            ('dat_match', {'dat_path': database}, expected),
            ('dat_match', {'dat_path': database, 'min_match': 'IDENTIFIER'}, []),
        ):
            result = tools[name](file_path=str(path), **options)['result']
            assert [(match['entry'], match['kind']) for match in result['matches']] == matches

        row, = json.loads(tools['lr_report'](str(roms))['result']['report'])['rows']
        assert (row['libretro_id'], row['libretro_derived_id']) == (identifier, 'DL-DOL-GTSE-USA|serial')
        assert [(match['entry'], match['kind']) for match in row['matches']] == expected
        for min_match, reported in (('DERIVED_IDENTIFIER', 1), ('IDENTIFIER', 0)):
            assert tools['dat_report'](str(roms), dat_path=database, min_match=min_match)['result']['reported'] == reported
        assert tools['dat_report'](str(roms), dat_path=database)['result']['reported'] == 1
    finally:
        state.close()


def test_default_min_match(tmp_path: Path) -> None:
    '''The tools MUST match as weakly by default as the matching engine does.'''
    tools = create_tools(_config(tmp_path, tmp_path / 'lr_db', concurrency=IN_PROCESS))
    for tool in (tools['dat_match'], tools['dat_report'], database_match):
        assert signature(tool, annotation_format=Format.STRING).parameters['min_match'].default == DEFAULT_MIN_MATCH.name


def test_lr_processing_errors(get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Failures computing the CRC or matching a ROM MUST become tool errors.'''
    def fail(*args: object, **kwargs: object) -> None:
        raise OSError('synthetic processing failure')

    monkeypatch.setattr(SMSModern, 'hashes', property(fail))
    monkeypatch.setattr(DatabaseCollection, 'match', fail)
    (local_db := tmp_path / 'lr_db').mkdir()
    _write_rdb(local_db, '12345678')
    tools = create_tools(_config(tmp_path, local_db, concurrency=IN_PROCESS))
    data = base64.b64encode(get_test_data('synthetic.sms').read_bytes()).decode('ascii')
    for name in ('lr_crc', 'lr_lookup'):
        with pytest.raises(ToolError, match='synthetic processing failure'):
            tools[name](data=data, filename='game.sms')
