# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the use of the ROM cache by every command that hashes ROMs, other than `rom info`.'''

import os

from typing import TYPE_CHECKING, Any, cast
lazy import json
lazy import sqlite3

lazy from contextlib import closing

import pytest

lazy from click.testing import CliRunner

lazy from frit.core.dat.libretro import load_database
lazy from frit.core.rom import hash as hash_module
lazy from frit.core.rom.hash import Hashes
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.lr import lookup as lr_lookup
lazy from tests.frontend.report_library import make_report_library
lazy from tests.helpers import require_permissions, wait_for_new_timestamp

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final, Self


# The command, with the names of attributes of the library in braces, and whether it writes a report.
COMMANDS: Final = {
    'dat-match': (('dat', 'match', '{dat}', '{rom}'), False),
    'lr-crc': (('lr', 'crc', '{rom}'), False),
    'lr-lookup': (('lr', 'lookup', '{rom}'), False),
    'ra-hash': (('ra', 'hash', '{rom}'), False),
    'ra-lookup': (('ra', 'lookup', '{rom}'), False),
    'ra-lookup-playlist': (('ra', 'lookup', '{playlist}'), False),
    'dat-report': (('dat', 'report', '--report-format', 'json', '{dat}', '{roms}'), True),
    'lr-report': (('lr', 'report', '--report-format', 'json', '--database-path', '{rdbs}', '{roms}'), True),
    'ra-report': (('ra', 'report', '--report-format', 'json', '{roms}'), True),
    'rom-report': (('rom', 'report', '--report-format', 'json', '{roms}'), True),
}


class Commands:
    '''Runs commands for a report library, and counts what is hashed.'''
    __slots__ = ('__config', '__directory', '__reports', 'hashed', 'library')

    def __init__(self: Self, directory: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.library = make_report_library(directory / 'library')
        self.library.seed_retroachievements(directory / 'state')
        self.__directory = directory
        self.__config = directory / 'config.json'
        self.__reports = 0
        # The names of the hashes computed since this was last cleared.
        self.hashed: list[str] = []
        self.configure()
        rdbs = self.library.rdbs
        monkeypatch.setattr(lr_lookup, 'get_database', lambda _db_id: None)
        monkeypatch.setattr(lr_lookup, 'database_collection', lambda _database, *, label: load_database(local_db=rdbs))
        self.__count(monkeypatch)

    def __count(self: Self, monkeypatch: pytest.MonkeyPatch) -> None:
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

    def configure(self: Self, workers: int = 0, **rom: Any) -> None:
        self.__config.write_text(json.dumps({
            'version': 1, 'concurrency': {'workers': workers}, 'state-dir': str(self.__directory / 'state'),
            'cache': {'path': str(self.__directory / 'cache'), 'rom': {'min-hash-size': 0, **rom}},
        }), encoding='utf-8')

    def invoke(self: Self, *arguments: str) -> str:
        result = CliRunner().invoke(CLI, ('-c', str(self.__config), '--output-format', 'json', *arguments))
        assert result.exit_code == 0, result.output
        return result.stdout

    def run(self: Self, name: str) -> object:
        '''Run one of the COMMANDS, and return its output with the rows of its report.'''
        library = self.library
        command, report = COMMANDS[name]
        roms = library.roms
        paths = {'dat': library.dat, 'rdbs': library.rdbs, 'rom': roms / 'patched.sms', 'playlist': roms / 'list.m3u', 'roms': roms}
        arguments = [argument.format_map(paths) for argument in command]
        if not report:
            return json.loads(self.invoke(*arguments))
        self.__reports += 1
        output = self.__directory / f'report-{self.__reports}.json'
        summary = json.loads(self.invoke(*arguments, str(output)))
        return summary, json.loads(output.read_text(encoding='utf-8'))

    def entries(self: Self) -> int:
        return int(json.loads(self.invoke('cache', 'stat'))['rom']['content'])


@pytest.fixture
def commands(database_manager: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Commands:
    return Commands(tmp_path, monkeypatch)


@pytest.mark.parametrize('name', COMMANDS)
def test_second_run(name: str, commands: Commands) -> None:
    '''The second run MUST NOT hash anything, and its output MUST be the same as that of the first run, and without the cache.'''
    first = commands.run(name)
    assert commands.hashed
    commands.hashed.clear()
    assert commands.run(name) == first
    assert commands.hashed == []

    commands.configure(**{'max-size': 0})
    assert commands.run(name) == first
    assert commands.hashed


def test_shared_hashes(commands: Commands) -> None:
    '''Commands MUST share hashes, so that only those that no command has computed are missing.'''
    commands.run('rom-report')
    commands.hashed.clear()
    commands.run('lr-crc')
    commands.run('ra-hash')
    assert commands.hashed == []

    path, dat = str(commands.library.roms / 'patched.sms'), str(commands.library.dat)
    commands.invoke('dat', 'match', '--match-hashes', 'sha1,sha512', dat, path)
    assert commands.hashed == ['sha512']


@pytest.mark.parametrize(('file', 'hashed'), (('patched.sms', True), ('patched.ips', True), ('loose.nes', False)))
def test_changed_file(file: str, hashed: bool, commands: Commands) -> None:
    '''A ROM MUST be hashed again if it or its patch has changed, but not if another file has.'''
    first = commands.run('dat-match')
    path = commands.library.roms / file
    data = path.read_bytes()
    wait_for_new_timestamp(path)
    path.write_bytes(data)
    commands.hashed.clear()
    assert commands.run('dat-match') == first
    assert bool(commands.hashed) is hashed


def test_changed_track(commands: Commands) -> None:
    '''A ROM MUST be hashed again if one of its other files has changed.'''
    disc = commands.library.roms / 'disc'
    dat = str(commands.library.dat)

    def match() -> bool:
        return bool(json.loads(commands.invoke('dat', 'match', dat, str(disc / 'game.cue')))['matches'][0]['kind'] == 'EXACT')

    assert match()
    wait_for_new_timestamp(disc / 'game.bin')
    (disc / 'game.bin').write_bytes(bytes(2351) + b'\1')
    assert not match()


def test_small_files(commands: Commands) -> None:
    '''Files below the cutoff MUST be hashed each time, and nothing MUST be stored for their hashes.'''
    commands.configure(**{'min-hash-size': 1 << 20})
    first = commands.run('dat-report')
    commands.hashed.clear()
    assert commands.run('dat-report') == first
    assert commands.hashed


@pytest.mark.parametrize('damage', ('damaged', pytest.param('read-only', marks=pytest.mark.skipif(
    hasattr(os, 'geteuid') and os.geteuid() == 0, reason='Requires permissions that apply to the user',
))))
def test_unusable_cache(damage: str, commands: Commands, tmp_path: Path) -> None:
    '''A cache that cannot be read or written MUST NOT change the output.'''
    directory = tmp_path / 'cache' / 'rom'
    directory.mkdir(parents=True)
    if damage == 'damaged':
        (directory / 'cache-v1.sqlite3').write_bytes(b'not a database' * 1000)
    else:
        require_permissions(directory)
        directory.chmod(0o500)
    try:
        cached = commands.run('dat-report')
    finally:
        directory.chmod(0o700)
    commands.configure(**{'max-size': 0})
    assert commands.run('dat-report') == cached


@pytest.mark.sandbox_unsafe
def test_worker_processes(commands: Commands, tmp_path: Path) -> None:
    '''Worker processes MUST store what they find out, and use what another one has stored.'''
    commands.configure(workers=2)
    first = commands.run('rom-report')
    entries = commands.entries()
    assert entries > 0
    assert commands.run('rom-report') == first
    assert commands.entries() == entries
    # The workers hash the files themselves, so only what they report shows where a hash is from.
    assert commands.hashed == []

    with closing(sqlite3.connect(tmp_path / 'cache' / 'rom' / 'cache-v1.sqlite3')) as db, db:
        db.execute("UPDATE hash SET value = zeroblob(4) WHERE view = 'rom' AND algorithm = 'crc32'")
    _, rows = cast('tuple[object, list[dict[str, object]]]', commands.run('rom-report'))
    assert {row['crc32'] for row in rows} == {'00000000'}
