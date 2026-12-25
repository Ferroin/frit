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
from frit.core.dat.databases.mame import (
    EXECUTABLE_NAMES,
    EXPORT_NAME,
    FLATPAK_APP_ID,
    MAMEDatabaseConfig,
    MAMEDatabasePlugin,
    flatpak_version,
    mame_search_paths,
)
from frit.core.dat.plugin import DatabaseConfigError, DatabaseError
lazy from tests.helpers import require_executables, require_symlinks

if TYPE_CHECKING:
    from typing import Any, Final, Self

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
        self.calls.append((command, cwd, output.parent.parent == cwd and output.parent.name.startswith('.') and output.name == EXPORT_NAME))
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
    assert (info.db_id, info.dat_format, info.remote, info.exportable, info.fetchable) == ('mame', 'mame-listxml', False, True, False)


#: Directories for the XDG variables, which are absolute on every platform, unlike '/data' on Windows. The code under test
#: ignores XDG variables that are not absolute paths.
_XDG_DATA: Final = os.path.join(os.path.abspath(os.sep), 'data')


@pytest.mark.parametrize('platform, env, extra', [
    ('linux', {}, (
        '/usr/games', '/usr/games/bin', '/usr/local/games', '/opt/mame', '/home/u/mame', '/home/u/.local/share/flatpak/exports/bin',
        '/var/lib/flatpak/exports/bin',
    )),
    ('linux', {'XDG_DATA_HOME': _XDG_DATA}, (
        '/usr/games', '/usr/games/bin', '/usr/local/games', '/opt/mame', '/home/u/mame', os.path.join(_XDG_DATA, 'flatpak/exports/bin'),
        '/var/lib/flatpak/exports/bin',
    )),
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
    monkeypatch.delenv('XDG_DATA_HOME', raising=False)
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
    require_executables(tmp_path)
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
    require_executables(tmp_path)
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
    assert [p.name for p in plugin.state_path.iterdir() if p.name.startswith('.listxml')] == []
    assert plugin.status()['needs_update'] is False
    assert plugin.populate().updated is False

    pattern = _plugin(tmp_path, discover_paths=(executable,), pattern='test*')
    assert pattern.needs_update
    assert pattern.populate().updated
    assert runner.calls[-1][0] == (str(executable), '-noreadconfig', '-listxml', 'test*')

    executable.write_bytes(b'#!/bin/sh\n# upgraded\n')
    assert plugin.needs_update


def test_populate_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A failing MAME, or one that cannot be run, MUST raise DatabaseError and leave no output behind.'''
    require_executables(tmp_path)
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

    assert [p.name for p in plugin.state_path.iterdir() if p.name.startswith('.listxml')] == []
    assert not plugin.populated


def test_export(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Exporting MUST write the output of `mame -listxml` as EXPORT_NAME, and remove the generated file afterwards.'''
    require_executables(tmp_path)
    executable = _install(tmp_path / 'bin')
    monkeypatch.setattr(dbmame.subprocess, 'run', _Runner())
    plugin = _plugin(tmp_path, discover_paths=(executable,))
    assert plugin.export(tmp_path / 'out') == 1
    assert (tmp_path / 'out' / EXPORT_NAME).read_bytes() == _LIST
    assert [p.name for p in plugin.state_path.iterdir() if p.name.startswith('.listxml')] == []


class _History:
    '''Stands in for subprocess.run for `flatpak history`, recording each call.'''
    __slots__ = ('calls', 'result')

    def __init__(self: Self, result: subprocess.CompletedProcess[bytes] | Exception) -> None:
        self.result = result
        self.calls: list[tuple[str, ...]] = []

    def __call__(self: Self, command: tuple[str, ...], /, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        self.calls.append(command)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _flatpak(root: Path) -> Path:
    '''Create a Flatpak installation of MAME at `root`, returning its exported command.'''
    deploy = root / 'app' / FLATPAK_APP_ID / 'x86_64' / 'stable' / ('ab' * 32)
    deploy.mkdir(parents=True)
    require_symlinks(deploy)
    (root / 'app' / FLATPAK_APP_ID / 'current').symlink_to('x86_64/stable')
    (root / 'app' / FLATPAK_APP_ID / 'x86_64' / 'stable' / 'active').symlink_to('ab' * 32)
    return _install(root / 'exports' / 'bin', FLATPAK_APP_ID)


_ROWS: Final = (
    'Nov 01 10:00:00\tdeploy install\torg.example.Other\tstable\t1111\n'
    f'Nov 02 10:00:00\tdeploy install\t{FLATPAK_APP_ID}\tstable\t2222\n'
    f'Nov 03 10:00:00\tdeploy update\t{FLATPAK_APP_ID}\tstable\t3333\n'
).encode()


@pytest.mark.skipif(sys.platform == 'win32', reason='Flatpak is only available on Linux')
def test_flatpak_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Flatpak installs MUST be identified by their last history entry, or by their active deployment without one.'''
    monkeypatch.setenv('XDG_DATA_HOME', str(tmp_path / 'data'))
    user = _flatpak(tmp_path / 'data' / 'flatpak')
    system = _flatpak(tmp_path / 'system')
    monkeypatch.setattr(dbmame.shutil, 'which', lambda name: '/usr/bin/flatpak')

    history = _History(subprocess.CompletedProcess((), 0, _ROWS, b''))
    monkeypatch.setattr(dbmame.subprocess, 'run', history)
    assert flatpak_version(user) == f'history:Nov 03 10:00:00\tdeploy update\t{FLATPAK_APP_ID}\tstable\t3333'
    assert flatpak_version(system) is not None
    assert [call[2] for call in history.calls] == ['--user', '--system']

    deployment = f'deployment:{"ab" * 32}'
    for result in (subprocess.CompletedProcess((), 0, b'', b''), subprocess.CompletedProcess((), 1, b'', b'no journal'),
                   OSError('missing'), subprocess.TimeoutExpired('flatpak', 1)):
        monkeypatch.setattr(dbmame.subprocess, 'run', _History(result))
        assert flatpak_version(user) == deployment

    monkeypatch.setattr(dbmame.shutil, 'which', lambda name: None)
    assert flatpak_version(user) == deployment
    (tmp_path / 'data' / 'flatpak' / 'app' / FLATPAK_APP_ID / 'current').unlink()
    assert flatpak_version(user) is None

    assert flatpak_version(_install(tmp_path / 'bin')) is None
    assert flatpak_version(_install(tmp_path / 'other' / 'bin', FLATPAK_APP_ID)) is None
    assert flatpak_version(_install(tmp_path / 'exports' / 'other', FLATPAK_APP_ID)) is None


@pytest.mark.skipif(sys.platform == 'win32', reason='Flatpak is only available on Linux')
def test_flatpak_discover_and_update(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The command Flatpak exports MUST be discovered, and a new history entry MUST make the parsed data out of date.'''
    exported = _flatpak(tmp_path / 'flatpak')
    plugin = _plugin(tmp_path, discover_paths=(exported.parent,))
    assert plugin.sources() == (exported,)

    rows = _ROWS
    runner = _Runner()

    def run(command: tuple[str, ...], /, **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        if command[0] == '/usr/bin/flatpak':
            return subprocess.CompletedProcess(command, 0, rows, b'')
        return runner(command, **kwargs)

    monkeypatch.setattr(dbmame.shutil, 'which', lambda name: '/usr/bin/flatpak')
    monkeypatch.setattr(dbmame.subprocess, 'run', run)
    assert plugin.populate().updated
    assert plugin.status()['needs_update'] is False

    rows += f'Nov 04 10:00:00\tdeploy update\t{FLATPAK_APP_ID}\tstable\t4444\n'.encode()
    assert plugin.needs_update


def test_match_options() -> None:
    '''One match value MUST select the machine name pattern, and more than one MUST be rejected.'''
    assert MAMEDatabasePlugin.match_options(('pacman*',)) == {'pattern': 'pacman*'}

    with pytest.raises(DatabaseConfigError, match='only one match value'):
        MAMEDatabasePlugin.match_options(('a*', 'b*'))
