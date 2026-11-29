# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.databases.mame.'''

import os
import subprocess
import sys

from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from frit.core.dat.databases import FRIT_PLUGINS, mame as dbmame
from frit.core.dat.databases.mame import EXECUTABLE_NAMES, MAMEDatabaseConfig, MAMEDatabasePlugin, mame_search_paths
from frit.core.dat.plugin import DatabaseError

if TYPE_CHECKING:
    from typing import Any, Self

_LIST = (
    b'<?xml version="1.0"?>\n<!DOCTYPE mame [\n<!ELEMENT mame (machine+)>\n]>\n<mame build="0.999 (mame0999)" mameconfig="10">\n'
    b'\t<machine name="testgame"><description>Test Game</description>'
    b'<rom name="game.bin" size="4" crc="12345678" region="maincpu" offset="0"/></machine>\n'
    b'\t<machine name="other"><description>Other</description><rom name="o.bin" size="4" crc="87654321"/></machine>\n'
    b'</mame>\n'
)


class _Runner:
    '''Stands in for subprocess.run, writing `output` to the standard output of the command and recording each call.'''
    __slots__ = ('calls', 'output', 'returncode', 'stderr')

    def __init__(self: Self, output: bytes = _LIST, returncode: int = 0, stderr: bytes = b'') -> None:
        self.output = output
        self.returncode = returncode
        self.stderr = stderr
        self.calls: list[tuple[tuple[str, ...], Path, bool]] = []

    def __call__(self: Self, command: tuple[str, ...], /, *, stdout: Any, cwd: Path, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        output = Path(stdout.name)
        self.calls.append((command, cwd, output.parent == cwd and output.name.startswith('.')))
        stdout.write(self.output)
        return subprocess.CompletedProcess(command, self.returncode, None, self.stderr)


def _install(directory: Path, name: str = EXECUTABLE_NAMES[0]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    executable = directory / name
    executable.write_bytes(b'#!/bin/sh\n')
    executable.chmod(0o755)
    return executable


def _plugin(tmp_path: Path, **options: object) -> MAMEDatabasePlugin:
    return MAMEDatabasePlugin(MAMEDatabaseConfig(state_dir=tmp_path / 'state', **cast('dict[str, Any]', options)))


def test_registered() -> None:
    '''The plugin MUST be provided by the built-in database module, and MUST only use local copies.'''
    assert FRIT_PLUGINS['mame'] is MAMEDatabasePlugin
    info = MAMEDatabasePlugin.DB_INFO
    assert (info.db_id, info.dat_format, info.remote, info.exportable, info.fetchable) == ('mame', 'mame-listxml', False, False, False)


@pytest.mark.parametrize('platform, env, extra', [
    ('linux', {}, ('/usr/games', '/usr/games/bin', '/usr/local/games', '/opt/mame', '/home/u/mame')),
    ('darwin', {}, ('/opt/homebrew/bin', '/usr/local/bin', '/Applications/mame', '/home/u/mame')),
    ('win32', {'SCOOP': '/scoop'}, ('/scoop/apps/mame/current', '/home/u/mame', 'C:/mame')),
    ('win32', {}, ('/home/u/scoop/apps/mame/current', '/home/u/mame', 'C:/mame')),
])
def test_mame_search_paths(monkeypatch: pytest.MonkeyPatch, platform: str, env: dict[str, str], extra: tuple[str, ...]) -> None:
    '''The default locations MUST be the directories on PATH followed by the usual MAME install locations.'''
    monkeypatch.setattr(sys, 'platform', platform)
    monkeypatch.setattr(Path, 'home', classmethod(lambda cls: Path('/home/u')))
    monkeypatch.setattr(os, 'get_exec_path', lambda: ['/bin', '', '/usr/bin'])
    monkeypatch.delenv('SCOOP', raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    assert mame_search_paths() == (Path('/bin'), Path('/usr/bin'), *map(Path, extra))


def test_config_validation() -> None:
    '''Invalid patterns and a source URL MUST be rejected.'''
    for pattern in ('', '-listxml', 1):
        with pytest.raises(TypeError, match='pattern'):
            MAMEDatabaseConfig(pattern=cast('str', pattern))

    with pytest.raises(ValueError, match='source_url'):
        MAMEDatabaseConfig(source_url='https://example.invalid/')


def test_discover(tmp_path: Path) -> None:
    '''The first discover path that is, or is a directory holding, an executable MAME MUST be used.'''
    executable = _install(tmp_path / 'bin')
    plain = tmp_path / 'plain' / EXECUTABLE_NAMES[0]
    plain.parent.mkdir()
    plain.write_bytes(b'')
    plain.chmod(0o644)
    direct = _install(tmp_path / 'direct', 'mame-custom')

    # Every existing file counts as executable on Windows.
    skipped = (tmp_path / 'missing', tmp_path / 'empty', *(() if sys.platform == 'win32' else (plain.parent,)))
    plugin = _plugin(tmp_path, discover_paths=(*skipped, tmp_path / 'bin'))
    assert plugin.sources() == (executable,)
    assert _plugin(tmp_path, discover_paths=(direct,)).sources() == (direct,)
    assert _plugin(tmp_path, discover_paths=(tmp_path / 'missing',)).sources() == ()
    assert _plugin(tmp_path).discover_paths == mame_search_paths()


def test_populate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Parsing MUST run `mame -listxml` in the state directory, parse its output, and remove the output afterwards.'''
    executable = _install(tmp_path / 'bin')
    runner = _Runner()
    monkeypatch.setattr(dbmame.subprocess, 'run', runner)
    plugin = _plugin(tmp_path, discover_paths=(executable,))

    with pytest.raises(DatabaseError, match='cannot be fetched'):
        plugin.fetch()

    assert plugin.needs_update
    result = plugin.populate()
    assert (result.updated, result.databases, result.errors) == (True, 1, ())
    database, = list(plugin.collection or ())
    assert database.metadata.version == '0.999 (mame0999)'
    assert sorted(entry.name for entry in database) == ['other', 'testgame']
    assert runner.calls == [((str(executable), '-noreadconfig', '-listxml'), plugin.state_path, True)]
    assert [p.name for p in plugin.state_path.iterdir() if p.name.endswith('.xml')] == []
    assert plugin.status()['needs_update'] is False
    assert plugin.populate().updated is False

    pattern = _plugin(tmp_path, discover_paths=(executable,), pattern='test*')
    pattern.populate(force=True)
    assert runner.calls[-1][0] == (str(executable), '-noreadconfig', '-listxml', 'test*')

    executable.write_bytes(b'#!/bin/sh\n# upgraded\n')
    assert plugin.needs_update


def test_populate_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A failing MAME, or one that cannot be run, MUST raise DatabaseError and leave no output behind.'''
    executable = _install(tmp_path / 'bin')
    plugin = _plugin(tmp_path, discover_paths=(executable,))

    monkeypatch.setattr(dbmame.subprocess, 'run', _Runner(b'', 6, b'No machines matched\n'))
    with pytest.raises(DatabaseError, match='exit status 6: No machines matched'):
        plugin.populate()

    monkeypatch.setattr(dbmame.subprocess, 'run', _Runner(b'', 1))
    with pytest.raises(DatabaseError, match='no output'):
        plugin.populate()

    def fail(*args: object, **kwargs: object) -> None:
        raise PermissionError('denied')

    monkeypatch.setattr(dbmame.subprocess, 'run', fail)
    with pytest.raises(DatabaseError, match='Could not run .*denied'):
        plugin.populate()

    assert [p.name for p in plugin.state_path.iterdir() if p.name.endswith('.xml')] == []
    assert not plugin.populated
