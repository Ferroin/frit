# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Database plugin for the machine list of a locally installed copy of MAME.'''

import logging
import sys

from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
lazy import json
lazy import os
lazy import shutil
lazy import subprocess  # nosec B404
lazy import uuid

lazy from pathlib import Path

from frit.core.dat.plugin import DatabasePlugin, DatabasePluginConfig
lazy from frit.core.dat.plugin import DatabaseConfigError, DatabaseError

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from typing import Final, Self

FLATPAK_APP_ID: Final = 'org.mamedev.MAME'
'''The ID of the Flatpak application of MAME, which is also the name of the command that Flatpak exports for it.'''

EXECUTABLE_NAMES: Final = ('mame.exe', 'mame64.exe') if sys.platform == 'win32' else ('mame', FLATPAK_APP_ID)
'''The names of the MAME executable that are searched for in directories, in order of preference.'''

EXPORT_NAME: Final = 'mame.xml'
'''The name of the file that the machine list is exported as.'''

_LOGGER: Final = logging.getLogger(__name__)
_STDERR_LIMIT: Final = 0x400
_FLATPAK_TIMEOUT: Final = 60.0


@dataclass(kw_only=True, frozen=True, slots=True)
class MAMEDatabaseConfig(DatabasePluginConfig):
    '''Configuration for the MAME database plugin.'''
    pattern: str | None = field(default=None, doc=(
        'MAME shell glob matched against short machine names, such as `pacman*`, passed to `mame -listxml` to select the '
        'machines that are listed, or `null` for every machine.'
    ))

    def __post_init__(self: Self) -> None:
        DatabasePluginConfig.__post_init__(self)

        if self.pattern is not None and (not isinstance(self.pattern, str) or not self.pattern or self.pattern.startswith('-')):
            raise TypeError(f'pattern must be a non-empty string that does not start with -, not {self.pattern!r}')

        if self.source_url is not None:
            raise ValueError('The MAME database cannot be fetched, so it does not accept source_url')


def _user_flatpak() -> Path:
    '''Return the per-user Flatpak installation.'''
    data = os.environ.get('XDG_DATA_HOME')
    return (Path(data) if data and Path(data).is_absolute() else Path.home() / '.local' / 'share') / 'flatpak'


def mame_search_paths() -> tuple[Path, ...]:
    '''Return the directories searched for the MAME executable by default on the current platform.

       These are the directories in the `PATH` environment variable,
       followed by the usual install locations of MAME that are not
       normally on it.'''
    home = Path.home()
    path = tuple(Path(entry) for entry in os.get_exec_path() if entry)

    if sys.platform == 'win32':
        scoop = os.environ.get('SCOOP')
        return (
            *path,
            (Path(scoop) if scoop else home / 'scoop') / 'apps' / 'mame' / 'current',
            home / 'mame',
            Path('C:/mame'),
        )

    if sys.platform == 'darwin':
        return (*path, Path('/opt/homebrew/bin'), Path('/usr/local/bin'), Path('/Applications/mame'), home / 'mame')

    return (
        *path,
        Path('/usr/games'),
        Path('/usr/games/bin'),
        Path('/usr/local/games'),
        Path('/opt/mame'),
        home / 'mame',
        _user_flatpak() / 'exports' / 'bin',
        Path('/var/lib/flatpak/exports/bin'),
    )


def _executable(path: Path, /) -> Path | None:
    '''Return the MAME executable that `path` is, or that a directory at `path` holds, or None.'''
    candidates = tuple(path / name for name in EXECUTABLE_NAMES) if path.is_dir() else (path,)
    return next((candidate for candidate in candidates if candidate.is_file() and os.access(candidate, os.X_OK)), None)


def _flatpak_history(installation: Path, /) -> str | None:
    '''Return the last entry for MAME in the output of `flatpak history` for an installation, or None if there is none.'''
    flatpak = shutil.which('flatpak')

    if flatpak is None:
        return None

    scope = '--user' if installation == _user_flatpak() else '--system'

    try:
        result = subprocess.run(  # nosec B603
            (flatpak, 'history', scope, '--columns=time,change,application,branch,commit'),
            stdin=subprocess.DEVNULL, capture_output=True, timeout=_FLATPAK_TIMEOUT, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        _LOGGER.debug(f'Could not run flatpak history: {exc}')
        return None

    if result.returncode != 0:
        _LOGGER.debug(f'flatpak history failed: {result.stderr[:_STDERR_LIMIT].decode("utf-8", "replace").strip()}')
        return None

    # Columns are separated by tabs when the output is not a terminal.
    rows = [line for line in result.stdout.decode('utf-8', 'replace').splitlines() if FLATPAK_APP_ID in line.split('\t')]
    return rows[-1] if rows else None


def flatpak_version(executable: Path, /) -> str | None:
    '''Return a key identifying the installed version of MAME if `executable` is the command Flatpak exports for it, or None.

       Flatpak installs every version under new paths without changing the
       exported command, so the version is identified by the last entry
       for MAME in `flatpak history`. If the history is unavailable, such
       as on systems without the systemd journal, it is identified by the
       commit of the active deployment of MAME instead.'''
    if executable.name != FLATPAK_APP_ID or executable.parent.name != 'bin' or executable.parent.parent.name != 'exports':
        return None

    installation = executable.parent.parent.parent

    if (history := _flatpak_history(installation)) is not None:
        return f'history:{history}'

    try:
        return f'deployment:{(installation / "app" / FLATPAK_APP_ID / "current" / "active").readlink().name}'
    except OSError:
        return None


class MAMEDatabasePlugin(
    DatabasePlugin[MAMEDatabaseConfig],
    name='MAME database',
    config=MAMEDatabaseConfig,
    db_id='mame',
    description='The machine list of a locally installed copy of MAME',
    dat_format='mame-listxml',
    homepage='https://www.mamedev.org/',
    fetchable=False,
):
    '''The machine list of MAME, read from the output of `mame -listxml` of a local copy of MAME.

       The database cannot be fetched. Its source is the first MAME
       executable found in `discover_paths`, which MAY be executables or
       directories holding one named as in EXECUTABLE_NAMES. By default,
       these are the directories returned by mame_search_paths().

       When the database is parsed or exported, `mame -listxml` is run
       with the configured `pattern`, if any, and its output is written to
       a temporary file in the state directory, which is removed once it
       has been parsed or exported. It is exported as EXPORT_NAME. The
       database needs to be parsed again whenever the executable or the
       pattern changes, or, for the command that Flatpak exports for MAME,
       whenever the key returned by flatpak_version() changes.'''
    __slots__ = ()

    @classmethod
    def _match_options(cls: type[Self], values: tuple[str, ...], /) -> frozendict[str, object]:
        '''Use a single value as the `pattern` matched against short machine names.'''
        if len(values) != 1:
            raise DatabaseConfigError(f'The mame database accepts only one match value, a machine name glob, not {len(values)}.')

        return frozendict({'pattern': values[0]})

    def _default_discover_paths(self: Self) -> tuple[Path, ...]:
        return mame_search_paths()

    def _discover(self: Self) -> tuple[Path, ...]:
        return next(((executable,) for path in self.discover_paths if (executable := _executable(path)) is not None), ())

    def _source_key(self: Self, sources: Sequence[Path], /) -> str:
        executable, = sources
        return json.dumps({'flatpak': flatpak_version(executable), 'pattern': self.config.pattern}, sort_keys=True)

    @contextmanager
    def _list(self: Self, executable: Path, /) -> Iterator[Path]:
        '''Yield a new directory in the state directory holding the output of `mame -listxml` as EXPORT_NAME, and remove it on exit.'''
        state = self.state_path
        directory = state / f'.listxml-{uuid.uuid4().hex}'
        pattern = self.config.pattern
        # Configuration files are not read, so that they cannot change the list, and MAME runs in the state directory, so that
        # nothing it writes ends up in the working directory of frit.
        command = (str(executable), '-noreadconfig', '-listxml', *(() if pattern is None else (pattern,)))
        directory.mkdir()

        try:
            with (directory / EXPORT_NAME).open('wb') as file:
                try:
                    result = subprocess.run(  # nosec B603
                        command, stdin=subprocess.DEVNULL, stdout=file, stderr=subprocess.PIPE, cwd=state, check=False,
                    )
                except OSError as exc:
                    raise DatabaseError(f'Could not run {executable}: {exc}') from exc

            if result.returncode != 0:
                message = result.stderr[:_STDERR_LIMIT].decode('utf-8', 'replace').strip()
                raise DatabaseError(f'`{executable} -listxml` failed with exit status {result.returncode}: {message or "no output"}')

            yield directory
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    @contextmanager
    def _parse_sources(self: Self, sources: Sequence[Path], /) -> Iterator[tuple[Path, ...]]:
        with self._list(*sources) as directory:
            yield (directory / EXPORT_NAME,)

    @contextmanager
    def _export_sources(self: Self, sources: Sequence[Path], /) -> Iterator[tuple[Path, ...]]:
        # The machine list is exported as it is parsed.
        with self._parse_sources(sources) as paths:
            yield paths


__all__: Final = (
    'EXECUTABLE_NAMES',
    'EXPORT_NAME',
    'FLATPAK_APP_ID',
    'MAMEDatabaseConfig',
    'MAMEDatabasePlugin',
    'flatpak_version',
    'mame_search_paths',
)
