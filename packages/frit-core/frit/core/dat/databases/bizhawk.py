# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Database plugin for the game database of the BizHawk emulator.'''

import re

from contextlib import contextmanager
from typing import TYPE_CHECKING
lazy import os
lazy import shutil
lazy import sys

lazy from contextlib import ExitStack
lazy from pathlib import Path
lazy from tempfile import TemporaryDirectory

from frit.core.dat.plugin import DatabasePlugin
lazy from frit.core.dat.plugin import DatabaseError

lazy from ._github import fetch_directory

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from typing import Final, Self

    from frit.core.dat.plugin import FetchOptions, FetchProgress

DEFAULT_SOURCE_URL: Final = 'https://api.github.com/repos/TASEmulators/BizHawk/contents/Assets/gamedb?ref=master'
'''The GitHub contents API URL listing the game database files in the BizHawk repository, which they are fetched from by default.'''

ENTRY_FILE: Final = 'gamedb.txt'
'''The name of the game database file that BizHawk loads, which includes the other files of the database.'''

DOWNLOAD_LABEL: Final = 'Downloading BizHawk game database files'
'''The label of the download step reported while fetching.'''

_FILE_NAME: Final = re.compile(r'gamedb[A-Za-z0-9_.-]*\.txt', re.IGNORECASE)
_LABEL: Final = 'BizHawk game database'
_WINGET_PACKAGE: Final = 'TASEmulators.BizHawk_Microsoft.Winget.Source_8wekyb3d8bbwe'


def bizhawk_gamedb_paths() -> tuple[Path, ...]:
    '''Return the directories holding the game database of BizHawk in its usual install locations on the current platform.

       BizHawk is distributed as a portable archive, so these are the
       directories that package managers install it to, followed by the
       `BizHawk` directory in the home directory, and on Windows, in the
       root of drive C.'''
    home = Path.home()

    if sys.platform == 'win32':
        local_appdata = os.environ.get('LOCALAPPDATA')
        local = Path(local_appdata) if local_appdata else home / 'AppData' / 'Local'
        program_files = os.environ.get('ProgramFiles')
        scoop = os.environ.get('SCOOP')
        return (
            local / 'Microsoft' / 'WinGet' / 'Packages' / _WINGET_PACKAGE / 'gamedb',
            (Path(program_files) if program_files else Path('C:/Program Files')) / 'WinGet' / 'Packages' / _WINGET_PACKAGE / 'gamedb',
            (Path(scoop) if scoop else home / 'scoop') / 'apps' / 'bizhawk' / 'current' / 'gamedb',
            home / 'BizHawk' / 'gamedb',
            Path('C:/BizHawk/gamedb'),
        )

    return (
        Path('/opt/bizhawk/gamedb'),
        home / 'BizHawk' / 'gamedb',
    )


def _entry_file(path: Path, /) -> Path:
    '''Return the entry file of the database in a source, which is the source itself if it is a file.'''
    return path / ENTRY_FILE if path.is_dir() else path


@contextmanager
def _with_includes(entry: Path, /) -> Iterator[Path]:
    '''Yield a temporary directory holding the game database file `entry` and the files it includes, at their relative paths.

       Included files are found as the parser finds them, below the
       directory holding `entry`. An included file read from an archive is
       given as the archive, and included files that are missing are left
       out. Files are hard linked where possible, and copied otherwise.'''
    from frit.core.dat.formats.bizhawk_gamedb import BizHawkGameDB

    root = entry.parent.absolute()
    files = {Path(entry.name): entry}

    for _, fingerprint in BizHawkGameDB(entry).dependencies:
        # A missing file is given with the fingerprint of the nearest directory that exists, which is not exported.
        if fingerprint is None or not fingerprint[0].is_file():
            continue

        found = fingerprint[0].absolute()

        if found.is_relative_to(root):
            files[found.relative_to(root)] = found

    with TemporaryDirectory(prefix='.frit-bizhawk-') as directory:
        for relative, source in files.items():
            target = Path(directory) / relative
            target.parent.mkdir(parents=True, exist_ok=True)

            try:
                os.link(source, target)
            except OSError:
                shutil.copy2(source, target)

        yield Path(directory)


def _check_listing(files: dict[str, tuple[str, str]], /) -> None:
    if ENTRY_FILE not in files:
        raise DatabaseError(f'The BizHawk game database listing does not include {ENTRY_FILE}')


def _wanted(name: str, /) -> bool:
    return _FILE_NAME.fullmatch(name) is not None


class BizHawkDatabasePlugin(
    DatabasePlugin,
    name='BizHawk game database',
    db_id='bizhawk',
    description='The game database of the BizHawk emulator',
    dat_format='bizhawk-gamedb',
    homepage='https://github.com/TASEmulators/BizHawk',
    staged_fetch=True,
):
    '''The game database of BizHawk, fetched from the BizHawk repository on GitHub.

       A copy installed with BizHawk is used if nothing has been fetched:
       the first of `discover_paths` that is a game database file or a
       directory holding ENTRY_FILE. By default, these are the directories
       returned by bizhawk_gamedb_paths().

       Fetching reads the GitHub contents API listing at `source_url`, or
       at DEFAULT_SOURCE_URL, and downloads every file in it whose name
       matches `gamedb*.txt`. Files whose Git blob ID matches the listing
       are left as they are unless `force` is set, and fetched files that
       are no longer listed are removed. No files are filtered out, as the
       entry file includes the files of every system.

       Fetches are staged, so that the fetched files are only replaced if
       every file is downloaded, and the entry file is never used with
       included files from a different revision.

       Only the entry file is parsed, as BizHawk does, and the files it
       includes are read through it. When the database is a game database
       file found by `discover_paths`, the files it includes are tracked
       for changes, and are exported with it at their paths relative to
       it.'''
    __slots__ = ()

    def _default_discover_paths(self: Self) -> tuple[Path, ...]:
        return bizhawk_gamedb_paths()

    def _discover(self: Self) -> tuple[Path, ...]:
        return next(((path,) for path in self.discover_paths if _entry_file(path).is_file()), ())

    def _parse_paths(self: Self, sources: Sequence[Path], /) -> tuple[Path, ...]:
        return tuple(_entry_file(source) for source in sources)

    @contextmanager
    def _export_sources(self: Self, sources: Sequence[Path], /) -> Iterator[tuple[Path, ...]]:
        # A game database file is exported with the files it includes, which the directory holding it is not limited to.
        with ExitStack() as stack:
            yield tuple(source if source.is_dir() else stack.enter_context(_with_includes(source)) for source in sources)

    def _fetch(self: Self, target: Path, progress: FetchProgress | None, options: FetchOptions, /) -> None:
        files = fetch_directory(
            self.source_url or DEFAULT_SOURCE_URL, target, _LABEL, DOWNLOAD_LABEL, _wanted, progress, options, check=_check_listing,
        )

        for path in target.iterdir():
            if path.name not in files and _FILE_NAME.fullmatch(path.name) is not None and path.is_file():
                path.unlink()


__all__: Final = (
    'DEFAULT_SOURCE_URL',
    'DOWNLOAD_LABEL',
    'ENTRY_FILE',
    'BizHawkDatabasePlugin',
    'bizhawk_gamedb_paths',
)
