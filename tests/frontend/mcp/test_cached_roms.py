# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the use of the ROM cache by every MCP tool that hashes ROMs, other than `rom_info`.'''

from typing import TYPE_CHECKING, Any
lazy import base64
lazy import json

import pytest

lazy from frit.config import Config, load_plugin_modules
lazy from frit.core.dat.libretro import load_database
lazy from frit.core.rom import hash as hash_module
lazy from frit.core.rom.hash import Hashes
lazy from frit.frontend._common.rom_cache import close_rom_caches, rom_cache_stats
lazy from frit.frontend.mcp.tools import create_tools, dat as dat_module, lookup as lookup_module
lazy from tests.frontend.report_library import make_report_library
lazy from tests.helpers import wait_for_new_timestamp

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path
    from typing import Final, Self

# The name of the tool, and its arguments other than that for the ROM, with the names of attributes of the library in braces.
LOOKUPS: Final[dict[str, tuple[str, dict[str, Any]]]] = {
    'dat_match': ('dat_match', {'dat_data': '{dat}', 'dat_filename': 'library.dat'}),
    'dat_match_db': ('dat_match', {'db_ids': ['test']}),
    'lr_crc': ('lr_crc', {}),
    'lr_lookup': ('lr_lookup', {}),
    'ra_hash': ('ra_hash', {}),
    'ra_lookup': ('ra_lookup', {}),
}
REPORTS: Final[dict[str, dict[str, Any]]] = {
    'dat_report': {'dat_path': '{dat_path}', 'raw_fallback': False}, 'lr_report': {'database_path': '{rdbs}'}, 'ra_report': {},
    'rom_report': {},
}


class Server:
    '''Calls tools for a report library, and counts what is hashed.'''
    __slots__ = ('__directory', '__tools', 'config', 'hashed', 'library')

    def __init__(self: Self, directory: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.library = make_report_library(directory / 'library')
        self.library.seed_retroachievements(directory / 'state')
        self.__directory = directory
        # The names of the hashes computed since this was last cleared.
        self.hashed: list[str] = []
        rdbs = self.library.rdbs
        monkeypatch.setattr(lookup_module, '_database_collection', lambda _db_id: load_database(local_db=rdbs))
        monkeypatch.setattr(dat_module, '_database_collections', lambda _db_ids: (load_database(local_db=rdbs),))
        compute = getattr(Hashes, '_Hashes__compute')
        hash_data = hash_module.hash_data

        def count_key(hashes: Hashes, key: str) -> None:
            self.hashed.append(key)
            compute(hashes, key)

        def count_data(stream: Any, names: tuple[str, ...]) -> frozendict[str, str]:
            self.hashed.extend(names)
            return hash_data(stream, names)

        monkeypatch.setattr(Hashes, '_Hashes__compute', count_key)
        monkeypatch.setattr(hash_module, 'hash_data', count_data)
        self.restart()

    def restart(self: Self, **rom: Any) -> None:
        '''Forget everything that is only kept in memory, and change settings of the ROM cache.'''
        close_rom_caches()
        self.config = Config.model_validate({
            'version': 1, 'concurrency': {'workers': 0}, 'state-dir': str(self.__directory / 'state'), 'mcp': {'local-files': True},
            'cache': {'path': str(self.__directory / 'cache'), 'rom': {'min-hash-size': 0, **rom}},
        })
        load_plugin_modules(self.config)
        self.__tools = create_tools(self.config)
        self.hashed.clear()

    def call(self: Self, tool: str, arguments: dict[str, Any], **rom: Any) -> object:
        library = self.library
        values = {'dat': base64.b64encode(library.dat.read_bytes()).decode(), 'dat_path': str(library.dat), 'rdbs': str(library.rdbs)}
        options = {key: value.format_map(values) if isinstance(value, str) else value for key, value in arguments.items()}
        return self.__tools[tool](**options, **rom)

    def stored(self: Self) -> int:
        return int(rom_cache_stats(self.config.cache)['content'])


@pytest.fixture
def server(database_manager: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    yield Server(tmp_path, monkeypatch)
    close_rom_caches()


@pytest.mark.parametrize('name', LOOKUPS)
def test_local_file(name: str, server: Server) -> None:
    '''The hashes of a local file MUST be known after the server is started again, with the same result as without the cache.'''
    tool, arguments = LOOKUPS[name]
    path = str(server.library.roms / 'patched.sms')
    first = server.call(tool, arguments, file_path=path)
    assert server.hashed
    server.restart()
    assert server.call(tool, arguments, file_path=path) == first
    assert server.hashed == []

    server.restart(**{'max-size': 0})
    assert server.call(tool, arguments, file_path=path) == first
    assert server.hashed


@pytest.mark.parametrize('name', LOOKUPS)
def test_submitted_file(name: str, server: Server) -> None:
    '''Nothing about a file that a client submits MUST be stored.'''
    tool, arguments = LOOKUPS[name]
    data = (server.library.roms / 'patched.sms').read_bytes()
    server.call(tool, arguments, data=base64.b64encode(data).decode(), filename='patched.sms')
    assert server.hashed
    assert server.stored() == 0


@pytest.mark.parametrize('tool', ('ra_hash', 'ra_lookup'))
def test_playlist(tool: str, server: Server) -> None:
    '''The hash of the first entry of a playlist MUST be known, and be computed again if the entry changes.'''
    roms = server.library.roms
    first = server.call(tool, {}, file_path=str(roms / 'list.m3u'))
    server.restart()
    assert server.call(tool, {}, file_path=str(roms / 'list.m3u')) == first
    assert server.hashed == []

    server.restart()
    entry = roms / 'nested' / 'inner.sms'
    wait_for_new_timestamp(entry)
    entry.write_bytes(entry.read_bytes()[:-1] + b'\x01')
    assert server.call(tool, {}, file_path=str(roms / 'list.m3u')) != first


@pytest.mark.parametrize('tool', REPORTS)
def test_report(tool: str, server: Server) -> None:
    '''A repeated report MUST NOT hash anything, and MUST be the same as the first one, and as without the cache.'''
    def report() -> tuple[object, list[object]]:
        result = server.call(tool, REPORTS[tool], directory=str(server.library.roms))
        assert isinstance(result, dict)
        # The names of what matched are in the arbitrary order of a set.
        normalized = server.library.normalize(result['result'] | {'report': json.loads(result['result']['report'])})
        return normalized, list(server.hashed)

    first, hashed = report()
    assert hashed
    server.restart()
    assert report() == (first, [])
    server.restart(**{'max-size': 0})
    again, hashed = report()
    assert (again, bool(hashed)) == (first, True)


def test_loaded_rom_is_stored_with_its_files(server: Server) -> None:
    '''What is found out about a ROM that is still loaded MUST depend on the files that were used to load it.'''
    disc = server.library.roms / 'disc'
    path = str(disc / 'game.cue')
    server.call('lr_crc', {}, file_path=path)
    first = server.call('dat_match', LOOKUPS['dat_match'][1], file_path=path)
    server.restart()
    wait_for_new_timestamp(disc / 'game.bin')
    (disc / 'game.bin').write_bytes(bytes(2351) + b'\x01')
    assert server.call('dat_match', LOOKUPS['dat_match'][1], file_path=path) != first
