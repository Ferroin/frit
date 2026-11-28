# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Database plugin for the libretro game database, as used by RetroArch.'''

import sys

from dataclasses import dataclass
from typing import TYPE_CHECKING
lazy import os

lazy from pathlib import Path

from frit.core.dat.plugin import DatabasePlugin, FetchOptions
lazy from frit.core.dat.libretro import fetch_database

if TYPE_CHECKING:
    from typing import Final, Self

    from frit.core.dat.plugin import FetchProgress

DEFAULT_SOURCE_URL: Final = 'https://buildbot.libretro.com/assets/frontend/database-rdb.zip'
'''The URL the libretro database is fetched from by default, which is the one RetroArch uses.'''


@dataclass(kw_only=True, frozen=True, slots=True)
class LibretroFetchOptions(FetchOptions):
    '''Options for fetching the libretro database.'''
    pattern: str | None = None
    '''A case-sensitive shell glob matched against the basename of each archive member; only matching files are extracted.'''


def _xdg_dir(var: str, default: Path, /) -> Path:
    value = os.environ.get(var)
    return Path(value) if value and Path(value).is_absolute() else default


def retroarch_database_paths() -> tuple[Path, ...]:
    '''Return the directories RetroArch keeps its copy of the libretro database in by default on the current platform.'''
    home = Path.home()

    if sys.platform == 'win32':
        appdata = os.environ.get('APPDATA')
        roaming = Path(appdata) if appdata else home / 'AppData' / 'Roaming'
        program_files_x86 = os.environ.get('ProgramFiles(x86)') or os.environ.get('ProgramFiles')
        steam = Path(program_files_x86) if program_files_x86 else Path('C:/Program Files (x86)')
        return (
            roaming / 'RetroArch' / 'database' / 'rdb',
            Path('C:/RetroArch-Win64/database/rdb'),
            Path('C:/RetroArch-Win32/database/rdb'),
            steam / 'Steam' / 'steamapps' / 'common' / 'RetroArch' / 'database' / 'rdb',
        )

    if sys.platform == 'darwin':
        app_support = home / 'Library' / 'Application Support'
        return (
            app_support / 'RetroArch' / 'database' / 'rdb',
            Path('/Applications/RetroArch.app/Contents/Resources/database/rdb'),
            app_support / 'Steam' / 'steamapps' / 'common' / 'RetroArch' / 'RetroArch.app' / 'Contents' / 'Resources' / 'database' / 'rdb',
            app_support / 'Steam' / 'steamapps' / 'common' / 'RetroArch' / 'database' / 'rdb',
        )

    config = _xdg_dir('XDG_CONFIG_HOME', home / '.config')
    data = _xdg_dir('XDG_DATA_HOME', home / '.local' / 'share')
    return (
        config / 'retroarch' / 'database' / 'rdb',
        home / '.var' / 'app' / 'org.libretro.RetroArch' / 'config' / 'retroarch' / 'database' / 'rdb',
        home / 'snap' / 'retroarch' / 'current' / '.config' / 'retroarch' / 'database' / 'rdb',
        data / 'Steam' / 'steamapps' / 'common' / 'RetroArch' / 'database' / 'rdb',
        home / '.var' / 'app' / 'com.valvesoftware.Steam' / '.local' / 'share' / 'Steam' / 'steamapps' / 'common' / 'RetroArch' / 'database' / 'rdb',
        home / 'snap' / 'steam' / 'common' / '.local' / 'share' / 'Steam' / 'steamapps' / 'common' / 'RetroArch' / 'database' / 'rdb',
    )


def _has_rdb(path: Path) -> bool:
    return path.is_dir() and any(p.is_file() for p in path.rglob('*.rdb', case_sensitive=False))


class LibretroDatabasePlugin(
    DatabasePlugin,
    name='libretro database',
    db_id='libretro',
    description='The libretro game database, as used by RetroArch',
    dat_format='libretro-rdb',
    homepage='https://github.com/libretro/libretro-database',
):
    '''The libretro game database, fetched as an archive of RDB files.

       A copy kept by RetroArch is used if nothing has been fetched: the
       first of `discover_paths` that holds RDB files. By default, these
       are the directories returned by retroarch_database_paths().

       Fetching extracts the archive from `source_url`, or from
       DEFAULT_SOURCE_URL, leaving the files that are unchanged as they are
       unless `force` is set. With LibretroFetchOptions, only the archive
       members matching its `pattern` are extracted.'''
    __slots__ = ()

    def _default_discover_paths(self: Self) -> tuple[Path, ...]:
        return retroarch_database_paths()

    def _discover(self: Self) -> tuple[Path, ...]:
        return next(((path,) for path in self.discover_paths if _has_rdb(path)), ())

    def _fetch(self: Self, target: Path, progress: FetchProgress | None, options: FetchOptions, /) -> None:
        source = self.source_url or DEFAULT_SOURCE_URL
        pattern = options.pattern if isinstance(options, LibretroFetchOptions) else None
        fetch_database(
            source, target, pattern=pattern, connection_retries=options.connection_retries, progress=progress,
            skip_unchanged=not options.force,
        )


__all__: Final = (
    'DEFAULT_SOURCE_URL',
    'LibretroDatabasePlugin',
    'LibretroFetchOptions',
    'retroarch_database_paths',
)
