# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Database plugin for the libretro game database, as used by RetroArch.'''

from dataclasses import dataclass, field, fields
from typing import TYPE_CHECKING
lazy import os
lazy import sys

lazy from pathlib import Path

from frit.core.dat.plugin import DatabaseConfigError, DatabasePlugin, DatabasePluginConfig, FetchOptions
lazy from frit.core.dat.libretro import fetch_database

if TYPE_CHECKING:
    from typing import Final, Self

    from frit.core.dat.plugin import FetchProgress

DEFAULT_SOURCE_URL: Final = 'https://buildbot.libretro.com/assets/frontend/database-rdb.zip'
'''The URL the libretro database is fetched from by default, which is the one RetroArch uses.'''


@dataclass(kw_only=True, frozen=True, slots=True)
class LibretroDatabaseConfig(DatabasePluginConfig):
    '''Configuration of the libretro database plugin.'''
    pattern: str | None = field(default=None, doc=(
        'Case-sensitive shell glob matched against archive member basenames when fetching, or `null` to extract all members.'
    ))

    def __post_init__(self: Self) -> None:
        DatabasePluginConfig.__post_init__(self)
        if self.pattern is not None and not isinstance(self.pattern, str):
            raise TypeError('pattern must be a string or None')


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
    DatabasePlugin[LibretroDatabaseConfig],
    config=LibretroDatabaseConfig,
    name='libretro database',
    db_id='libretro',
    description='The libretro game database, as used by RetroArch',
    dat_format='libretro-rdb',
    homepage='https://github.com/libretro/libretro-database',
    staged_fetch=True,
):
    '''The libretro game database, fetched as an archive of RDB files.

       A copy kept by RetroArch is used if nothing has been fetched: the
       first of `discover_paths` that holds RDB files. By default, these
       are the directories returned by retroarch_database_paths().

       Fetching extracts the archive from `source_url`, or from
       DEFAULT_SOURCE_URL, leaving the files that are unchanged as they are
       unless `force` is set. A fetch extracts the archive members matching
       the configured `pattern`, which a non-None LibretroFetchOptions
       pattern overrides for that fetch. Fetches are staged, so that the
       fetched files are only replaced if every member is extracted.'''
    __slots__ = ()

    def __init__(self: Self, config: DatabasePluginConfig) -> None:
        # Keep accepting the base configuration used by existing Python callers.
        if not isinstance(config, LibretroDatabaseConfig):
            config = LibretroDatabaseConfig(**{option.name: getattr(config, option.name) for option in fields(DatabasePluginConfig)})
        super().__init__(config)

    @classmethod
    def _match_options(cls: type[Self], values: tuple[str, ...], /) -> frozendict[str, object]:
        '''Use a single value as the basename glob for archive extraction.'''
        if len(values) != 1:
            raise DatabaseConfigError('The libretro database accepts only one match value, a shell glob.')

        return frozendict({'pattern': values[0]})

    def _default_discover_paths(self: Self) -> tuple[Path, ...]:
        return retroarch_database_paths()

    def _discover(self: Self) -> tuple[Path, ...]:
        return next(((path,) for path in self.discover_paths if _has_rdb(path)), ())

    def _fetch(self: Self, target: Path, progress: FetchProgress | None, options: FetchOptions, /) -> None:
        source = self.source_url or DEFAULT_SOURCE_URL
        pattern = options.pattern if isinstance(options, LibretroFetchOptions) else None
        extracted = {path.resolve() for path in fetch_database(
            source, target, pattern=self.config.pattern if pattern is None else pattern,
            connection_retries=options.connection_retries, progress=progress, skip_unchanged=not options.force,
        )}

        # The fetch starts from the previous files, so RDB files no longer in the archive or excluded by a changed pattern
        # are removed.
        for path in tuple(target.rglob('*')):
            if path.suffix.lower() == '.rdb' and not path.name.startswith('.') and path.is_file() and path.resolve() not in extracted:
                path.unlink()


__all__: Final = (
    'DEFAULT_SOURCE_URL',
    'LibretroDatabaseConfig',
    'LibretroDatabasePlugin',
    'LibretroFetchOptions',
    'retroarch_database_paths',
)
