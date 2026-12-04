# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Database plugin for the DAT files of FinalBurn Neo, as used by its libretro core in RetroArch.'''

from typing import TYPE_CHECKING
lazy from pathlib import PurePosixPath

lazy from frit.core.dat.plugin import DatabaseError

from ._logiqx import DATPackConfig, LogiqxDatabasePlugin
lazy from ._github import fetch_directory

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final, Self

    from frit.core.dat.plugin import FetchOptions, FetchProgress

DEFAULT_SOURCE_URL: Final = 'https://api.github.com/repos/libretro/FBNeo/contents/dats?ref=master'
'''The GitHub contents API URL listing the DAT files in the libretro FinalBurn Neo repository, which they are fetched from by default.'''

DOWNLOAD_LABEL: Final = 'Downloading FinalBurn Neo DAT files'
'''The label of the download step reported while fetching.'''

_LABEL: Final = 'FinalBurn Neo database'
_UNSAFE: Final = ('/', '\\', ':', '\0')


class FBNeoDatabasePlugin(
    LogiqxDatabasePlugin,
    name='FinalBurn Neo database',
    config=DATPackConfig,
    db_id='fbneo',
    description='The DAT files of the FinalBurn Neo emulator, as used by its libretro core',
    dat_format='logiqx-xml',
    homepage='https://github.com/libretro/FBNeo',
    staged_fetch=True,
):
    '''The DAT files of FinalBurn Neo, fetched from the libretro FinalBurn Neo repository on GitHub.

       Fetching reads the GitHub contents API listing at `source_url`, or
       at DEFAULT_SOURCE_URL, and downloads every DAT file in it whose
       name matches `pattern`. Files whose Git blob ID matches the listing
       are left as they are unless `force` is set, and fetched DAT files
       that are no longer listed or no longer match `pattern` are removed. Fetches are
       staged, so that the fetched DATs are only replaced if every DAT is
       downloaded.

       If nothing has been fetched, the DAT files matching `pattern` in
       `discover_paths` are used, as described for LogiqxDatabasePlugin;
       there are none by default.'''
    __slots__ = ()

    DEFAULT_SOURCE_URL = DEFAULT_SOURCE_URL

    def _wanted(self: Self, name: str, /) -> bool:
        return not any(c in name for c in _UNSAFE) and self._matches(PurePosixPath(name))

    def _check_listing(self: Self, files: dict[str, tuple[str, str]], /) -> None:
        if not files:
            raise DatabaseError(f'No DATs in the {_LABEL} listing match {self.config.pattern!r}.')

    def _fetch(self: Self, target: Path, progress: FetchProgress | None, options: FetchOptions, /) -> None:
        files = fetch_directory(
            self.source_url or DEFAULT_SOURCE_URL, target, _LABEL, DOWNLOAD_LABEL, self._wanted, progress, options,
            check=self._check_listing,
        )

        for path in target.iterdir():
            name = path.name

            # DATs excluded by a changed pattern are removed as well as those no longer listed.
            if name not in files and not name.startswith('.') and name.lower().endswith(self.DAT_EXTENSIONS) and path.is_file():
                path.unlink()


__all__: Final = (
    'DEFAULT_SOURCE_URL',
    'DOWNLOAD_LABEL',
    'FBNeoDatabasePlugin',
)
