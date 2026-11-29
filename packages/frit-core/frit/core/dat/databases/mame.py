# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Database plugin for the machine list of a locally installed copy of MAME.'''

import sys

from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
lazy import os
lazy import subprocess  # nosec B404
lazy import uuid

lazy from pathlib import Path

from frit.core.dat.plugin import DatabasePlugin, DatabasePluginConfig
lazy from frit.core.dat.plugin import DatabaseError

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from typing import Final, Self

EXECUTABLE_NAMES: Final = ('mame.exe', 'mame64.exe') if sys.platform == 'win32' else ('mame',)
'''The names of the MAME executable that are searched for in directories.'''

_STDERR_LIMIT: Final = 0x400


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

    return (*path, Path('/usr/games'), Path('/usr/games/bin'), Path('/usr/local/games'), Path('/opt/mame'), home / 'mame')


def _executable(path: Path, /) -> Path | None:
    '''Return the MAME executable that `path` is, or that a directory at `path` holds, or None.'''
    candidates = tuple(path / name for name in EXECUTABLE_NAMES) if path.is_dir() else (path,)
    return next((candidate for candidate in candidates if candidate.is_file() and os.access(candidate, os.X_OK)), None)


class MAMEDatabasePlugin(
    DatabasePlugin[MAMEDatabaseConfig],
    name='MAME database',
    config=MAMEDatabaseConfig,
    db_id='mame',
    description='The machine list of a locally installed copy of MAME',
    dat_format='mame-listxml',
    homepage='https://www.mamedev.org/',
    exportable=False,
    fetchable=False,
):
    '''The machine list of MAME, read from the output of `mame -listxml` of a local copy of MAME.

       The database cannot be fetched. Its source is the first MAME
       executable found in `discover_paths`, which MAY be executables or
       directories holding one named as in EXECUTABLE_NAMES. By default,
       these are the directories returned by mame_search_paths().

       When the database is parsed, `mame -listxml` is run with the
       configured `pattern`, if any, and its output is written to a
       temporary file in the state directory, which is removed once it has
       been parsed. The database needs to be parsed again whenever the
       executable changes, such as when MAME is upgraded, but not when only
       the pattern changes, so a forced update is needed to apply a new
       pattern. The files of the database cannot be exported, as its source
       is the executable itself.'''
    __slots__ = ()

    def _default_discover_paths(self: Self) -> tuple[Path, ...]:
        return mame_search_paths()

    def _discover(self: Self) -> tuple[Path, ...]:
        return next(((executable,) for path in self.discover_paths if (executable := _executable(path)) is not None), ())

    @contextmanager
    def _parse_sources(self: Self, sources: Sequence[Path], /) -> Iterator[tuple[Path, ...]]:
        executable, = sources
        state = self.state_path
        output = state / f'.listxml-{uuid.uuid4().hex}.xml'
        pattern = self.config.pattern
        # Configuration files are not read, so that they cannot change the list, and MAME runs in the state directory, so that
        # nothing it writes ends up in the working directory of frit.
        command = (str(executable), '-noreadconfig', '-listxml', *(() if pattern is None else (pattern,)))

        try:
            with output.open('wb') as file:
                try:
                    result = subprocess.run(  # nosec B603
                        command, stdin=subprocess.DEVNULL, stdout=file, stderr=subprocess.PIPE, cwd=state, check=False,
                    )
                except OSError as exc:
                    raise DatabaseError(f'Could not run {executable}: {exc}') from exc

            if result.returncode != 0:
                message = result.stderr[:_STDERR_LIMIT].decode('utf-8', 'replace').strip()
                raise DatabaseError(f'`{executable} -listxml` failed with exit status {result.returncode}: {message or "no output"}')

            yield (output,)
        finally:
            output.unlink(missing_ok=True)


__all__: Final = (
    'EXECUTABLE_NAMES',
    'MAMEDatabaseConfig',
    'MAMEDatabasePlugin',
    'mame_search_paths',
)
