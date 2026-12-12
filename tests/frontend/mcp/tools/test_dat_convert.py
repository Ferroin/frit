# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the dat_convert MCP tool.'''

from importlib import import_module
from typing import TYPE_CHECKING, Protocol, cast
lazy import base64

import pytest

lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from frit.config import Config, load_plugin_modules
lazy from frit.core.dat.formats.clrmamepro import ClrMameProDAT
lazy from frit.core.dat.formats.frit_cache import write_cache
lazy from frit.core.dat.formats.logiqx import LogiqxDAT
lazy from frit.frontend.mcp.tools import create_tools

from ..helpers import IN_PROCESS

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Any, Final, Self

    type _Tool = Callable[..., dict[str, Any]]


class _Packer(Protocol):
    __slots__ = ()

    def packb(self: Self, value: object, /) -> bytes: ...


_MSGPACK: Final = cast('_Packer', import_module('msgpack'))

_DAT: Final = b'''<?xml version="1.0"?>
<datafile>
  <header><name>Test System</name><description>Test DAT</description></header>
  <game name="Game"><description>Game (Test)</description><rom name="game.bin" size="4" crc="01234567"/></game>
  <game name="Empty"><description>Nothing</description></game>
</datafile>
'''


def _make_rdb(*names: str) -> bytes:
    body = b''.join(_MSGPACK.packb({'name': name, 'crc': bytes(4)}) for name in names) + _MSGPACK.packb(None)
    return b'RARCHDB\0' + (0x10 + len(body)).to_bytes(8, 'big') + body + _MSGPACK.packb({'count': len(names)})


@pytest.fixture
def convert(tmp_path: Path, database_manager: object) -> _Tool:
    '''Provide dat_convert, with the libretro database found in local RDB files named A, and B twice.'''
    local = tmp_path / 'lr_db'
    (local / 'sub').mkdir(parents=True)
    (local / 'A.rdb').write_bytes(_make_rdb('Game A'))
    (local / 'B.rdb').write_bytes(_make_rdb('Game B'))
    (local / 'sub' / 'B.rdb').write_bytes(_make_rdb('Game C'))
    config = Config.model_validate({
        'version': 1,
        'concurrency': IN_PROCESS,
        'state-dir': str(tmp_path / 'state'),
        'plugins': {'frit.core.dat.databases': {'libretro': {'discover_paths': [str(local)]}}},
    })
    load_plugin_modules(config)
    return create_tools(config)['dat_convert']


def _data(content: bytes = _DAT) -> str:
    return base64.b64encode(content).decode('ascii')


def test_dat_convert_base64(convert: _Tool, tmp_path: Path) -> None:
    '''A submitted DAT file MUST be returned converted as Base64 data, with its report and losses.'''
    result = convert('clrmamepro', _data(), 'test.xml')['result']

    assert result['format'] == 'clrmamepro-txt'
    assert result['name'] == 'Test System'
    assert result['path'] is None
    assert result['entries'] == 1
    assert [(loss['kind'], loss['entry']) for loss in result['losses']] == [('omitted-entry', 'Empty')]
    output = tmp_path / 'out.dat'
    output.write_bytes(base64.b64decode(result['data']))
    assert [entry.name for entry in ClrMameProDAT(output)] == ['Game']


def test_dat_convert_file(convert: _Tool, tmp_path: Path) -> None:
    '''A local DAT file MUST be written to a new output_path, or inside it if it is a directory, named after the DAT.'''
    source = tmp_path / 'test.xml'
    source.write_bytes(_DAT)
    output = tmp_path / 'out.xml'
    result = convert('logiqx', file_path=str(source), format='logiqx', flags={'doctype': False}, output_path=str(output))['result']

    assert result['path'] == str(output)
    assert result['size'] == output.stat().st_size
    assert b'DOCTYPE' not in output.read_bytes()
    assert LogiqxDAT(output).metadata.name == 'Test System'

    directory = tmp_path / 'dir'
    directory.mkdir()
    result = convert('clrmamepro', file_path=str(source), output_path=str(directory))['result']

    assert result['path'] == str(directory / 'Test System.dat')
    assert (directory / 'Test System.dat').is_file()

    with pytest.raises(ToolError, match='already exists'):
        convert('clrmamepro', file_path=str(source), output_path=str(output))


def test_dat_convert_strict(convert: _Tool) -> None:
    '''With strict, a conversion that would lose data MUST fail, naming the losses.'''
    with pytest.raises(ToolError, match="would lose data: entry 'Empty': items"):
        convert('logiqx', _data(), 'test.xml', strict=True)


@pytest.mark.parametrize(('kwargs', 'message'), (
    ({'output_format': 'openmsx-xml'}, 'cannot be written'),
    ({'output_format': 'bogus'}, 'not a recognized DAT format'),
    ({'output_format': 'logiqx', 'flags': {'doctype': 'no'}}, 'must be of type bool'),
    ({'output_format': 'logiqx', 'flags': {'other': True}}, 'Unknown flag'),
    ({'output_format': 'logiqx', 'dat_name': 'A'}, 'dat_name requires db_id'),
    ({'output_format': 'logiqx', 'db_id': 'libretro'}, 'cannot be given together'),
))
def test_dat_convert_bad_arguments(convert: _Tool, kwargs: dict[str, Any], message: str) -> None:
    '''Invalid output formats, flags, and combinations of arguments MUST be rejected.'''
    with pytest.raises(ToolError, match=message):
        convert(data=_data(), filename='test.xml', **kwargs)


def test_dat_convert_internal(convert: _Tool, tmp_path: Path) -> None:
    '''DAT files internal to FRIT MUST NOT be converted.'''
    source = tmp_path / 'test.xml'
    source.write_bytes(_DAT)
    cache = write_cache(LogiqxDAT(source), tmp_path / 'cache')

    with pytest.raises(ToolError, match='internal to FRIT'):
        convert('logiqx', file_path=str(cache), format='frit-dat-cache-v0')


def test_dat_convert_managed(convert: _Tool, tmp_path: Path) -> None:
    '''Every DAT of a managed database MUST be written to its own file in output_path, named after the DAT.'''
    output = tmp_path / 'out'
    result = convert('clrmamepro', db_id='libretro', output_path=str(output))['result']

    assert sorted((report['name'], report['path']) for report in result) == [
        ('A', str(output / 'A.dat')), ('B', str(output / 'B-1.dat')), ('B', str(output / 'B.dat')),
    ]
    assert [entry.name for entry in ClrMameProDAT(output / 'A.dat')] == ['Game A']

    with pytest.raises(ToolError, match='Specify output_path'):
        convert('clrmamepro', db_id='libretro')


def test_dat_convert_managed_one(convert: _Tool, tmp_path: Path) -> None:
    '''With dat_name, only the DAT of a managed database with that name MUST be converted, as one file.'''
    result = convert('logiqx', db_id='libretro', dat_name='A')['result']

    assert result['name'] == 'A'
    output = tmp_path / 'a.xml'
    output.write_bytes(base64.b64decode(result['data']))
    assert [entry.name for entry in LogiqxDAT(output)] == ['Game A']

    with pytest.raises(ToolError, match="no DAT named 'missing'"):
        convert('logiqx', db_id='libretro', dat_name='missing')

    with pytest.raises(ToolError, match="more than one DAT named 'B'"):
        convert('logiqx', db_id='libretro', dat_name='B')


@pytest.mark.parametrize(('db_id', 'message'), (
    ('retroachievements', 'cannot be converted'),
    ('missing', 'missing'),
))
def test_dat_convert_managed_errors(convert: _Tool, db_id: str, message: str, tmp_path: Path) -> None:
    '''Managed databases in internal formats, and unknown databases, MUST be rejected.'''
    with pytest.raises(ToolError, match=message):
        convert('logiqx', db_id=db_id, output_path=str(tmp_path / 'out'))

    assert not (tmp_path / 'out').exists()
