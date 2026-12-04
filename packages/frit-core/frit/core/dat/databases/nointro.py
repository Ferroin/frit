# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Database plugin for No-Intro Regular and Parent/Clone XML DATs.'''

from dataclasses import dataclass, field
from typing import TYPE_CHECKING
lazy import os

lazy from pathlib import Path, PurePath

from frit.core.dat.plugin import FetchOptions
from frit.core.plugin import PATH_OPTION

from ._logiqx import DATPackConfig, LogiqxDatabasePlugin
lazy from ._datomatic import DAILY_URL, download_daily_pack

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final, Self

    from frit.core.dat.plugin import FetchProgress


_CATEGORIES: Final = frozenset({'Source Code', 'Unofficial', 'Non-Redump', 'Non-Game'})


@dataclass(kw_only=True, frozen=True, slots=True)
class NoIntroFetchOptions(FetchOptions):
    '''Interaction callback for accepting DAT-o-MATIC's terms.'''
    accept_terms: Callable[[str], bool] | None = None
    '''Called with the terms URL for explicit consent when no matching acceptance is stored.'''


@dataclass(kw_only=True, frozen=True, slots=True)
class NoIntroDatabaseConfig(DATPackConfig):
    '''Configuration for the No-Intro database plugin.'''
    parent_clone: bool = field(default=True, doc='Select Parent/Clone XML DATs instead of Regular XML DATs.')
    include_source_code: bool = field(default=False, doc='Include Source Code DATs.')
    include_unofficial: bool = field(default=True, doc='Include Unofficial DATs.')
    include_non_redump: bool = field(default=True, doc='Include Non-Redump DATs.')
    include_non_game: bool = field(default=False, doc='Include Non-Game DATs.')
    source_path: Path | None = field(default=None, metadata=PATH_OPTION, doc='Local ZIP to import in place of downloading a DAT pack.')

    def __post_init__(self: Self) -> None:
        DATPackConfig.__post_init__(self)
        for name in ('parent_clone', 'include_source_code', 'include_unofficial', 'include_non_redump', 'include_non_game'):
            if not isinstance(getattr(self, name), bool):
                raise TypeError(f'{name} must be a boolean')

        if self.source_path is not None:
            if not isinstance(self.source_path, (str, os.PathLike)):
                raise TypeError('source_path must be a path')
            if self.source_url is not None:
                raise ValueError('Specify only one of source_path and source_url')
            object.__setattr__(self, 'source_path', Path(self.source_path))


class NoIntroDatabasePlugin(
    LogiqxDatabasePlugin[NoIntroDatabaseConfig],
    name='No-Intro database',
    config=NoIntroDatabaseConfig,
    db_id='nointro',
    description='The No-Intro game database',
    dat_format='logiqx-xml',
    homepage='https://datomatic.no-intro.org/',
):
    '''Manage No-Intro DATs from DAT-o-MATIC, another ZIP, or loose local DATs.'''
    __slots__ = ()

    def _pack_source(self: Self) -> str | Path:
        return self.config.source_path or self.source_url or DAILY_URL

    def _download_pack(self: Self, source: str, progress: FetchProgress | None, options: FetchOptions, /) -> bytes:
        if self.source_url is not None:
            return super()._download_pack(source, progress, options)

        return download_daily_pack(
            self.config, self.state_path / 'terms.sha256', progress, options.connection_retries,
            options.accept_terms if isinstance(options, NoIntroFetchOptions) else None,
        )

    def _matches(self: Self, path: PurePath, /) -> bool:
        name = path.name
        if not super()._matches(path) or (' (Parent-Clone)' in name) != self.config.parent_clone:
            return False

        # Some packs carry the category only in the directory, and flattened packs can prefix the filename.
        category = next((part for part in reversed(path.parent.parts) if part in _CATEGORIES), name.partition(' - ')[0])
        match category:
            case 'Source Code':
                return self.config.include_source_code
            case 'Unofficial':
                return self.config.include_unofficial
            case 'Non-Redump':
                return self.config.include_non_redump
            case 'Non-Game':
                return self.config.include_non_game
            case _:
                return True
