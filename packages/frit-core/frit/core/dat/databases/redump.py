# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Database plugin for Redump disc DATs.'''

from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import TYPE_CHECKING
lazy import io
lazy import re
lazy import zipfile

lazy from urllib.parse import urljoin, urlsplit

lazy from frit.core.dat.plugin import DatabaseConfigError, DatabaseError

from ._logiqx import DATPackConfig, LogiqxDatabasePlugin
lazy from ._logiqx import _download_zip

if TYPE_CHECKING:
    from typing import Final, Self

    from frit.core.dat.plugin import FetchOptions, FetchProgress


_GLOB_CHARACTERS: Final = frozenset('*?[')

DOWNLOADS_URL: Final = 'https://redump.info/downloads'
'''The Redump downloads page that links the DAT of each system.'''
_DATFILE_PATH: Final = '/datfile/'


@dataclass(kw_only=True, frozen=True, slots=True)
class RedumpDatabaseConfig(DATPackConfig):
    '''Configuration for the Redump database plugin.'''
    systems: tuple[str, ...] | None = field(
        default=None, doc='Redump system codes, such as PSX, whose DATs are downloaded; all systems when unset.',
    )

    def __post_init__(self: Self) -> None:
        DATPackConfig.__post_init__(self)
        systems: object = self.systems
        if systems is not None:
            # Configuration files supply lists, which are normalized to an upper-case tuple without duplicates.
            if not isinstance(systems, (list, tuple)) or not all(isinstance(system, str) and system for system in systems):
                raise TypeError('systems must be a sequence of non-empty strings')
            if self.source_url is not None:
                raise ValueError('Specify only one of systems and source_url')
            object.__setattr__(self, 'systems', tuple(dict.fromkeys(str(system).upper() for system in systems)))


class _DatfileLinks(HTMLParser):
    '''Collect the system codes of the DAT links on the Redump downloads page.

    Instances are not meant to be shared between threads.
    '''
    __slots__ = ('_pattern', 'base', 'systems')

    def __init__(self: Self, base: str, /) -> None:
        super().__init__()
        self.base = base
        self.systems: dict[str, str] = {}
        self._pattern = re.compile(r'[A-Za-z0-9_-]+')

    def handle_starttag(self: Self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        href = dict(attrs).get('href') if tag == 'a' else None
        if href is None:
            return
        url = urljoin(self.base, href)
        path = urlsplit(url).path
        code = path.removeprefix(_DATFILE_PATH)
        if path.startswith(_DATFILE_PATH) and self._pattern.fullmatch(code):
            self.systems.setdefault(code.upper(), url)


class RedumpDatabasePlugin(
    LogiqxDatabasePlugin[RedumpDatabaseConfig],
    name='Redump database',
    config=RedumpDatabaseConfig,
    db_id='redump',
    description='The Redump optical disc database',
    dat_format='logiqx-xml',
    homepage='https://redump.info/',
):
    '''Manage Redump DATs from redump.info, another ZIP, or loose local DATs.'''
    __slots__ = ()

    @classmethod
    def _match_options(cls: type[Self], values: tuple[str, ...], /) -> frozendict[str, object]:
        '''Use values holding shell glob characters as the `pattern` matched against DAT filenames, and others as `systems`.'''
        globs = tuple(value for value in values if _GLOB_CHARACTERS & set(value))
        systems = tuple(value for value in values if value not in globs)

        if len(globs) > 1:
            raise DatabaseConfigError(f'The redump database accepts only one shell glob as a match value, not {len(globs)}.')

        return frozendict({'pattern': globs[0]} if globs else {}) | frozendict({'systems': systems} if systems else {})

    def _pack_source(self: Self) -> str | None:
        # Configurations that only discover local DATs keep working offline unless systems are selected for download.
        if self.source_url is not None:
            return self.source_url
        return DOWNLOADS_URL if self.config.systems is not None or not self.discover_paths else None

    def _download_pack(self: Self, source: str, progress: FetchProgress | None, options: FetchOptions, /) -> bytes:
        if self.source_url is not None:
            return super()._download_pack(source, progress, options)

        retries = options.connection_retries
        page = _download_zip(source, connection_retries=retries)
        parser = _DatfileLinks(source)
        parser.feed(page.decode('utf-8', 'replace'))
        parser.close()
        if not parser.systems:
            raise DatabaseError(f'No system DATs are linked from {source}.')

        wanted = self.config.systems or tuple(parser.systems)
        if unknown := [system for system in wanted if system not in parser.systems]:
            raise DatabaseError(f'Unknown Redump systems: {", ".join(unknown)}')

        # Each system's DAT is published as its own ZIP; merge them into one pack for the shared snapshot logic.
        merged = io.BytesIO()
        with zipfile.ZipFile(merged, 'w', compression=zipfile.ZIP_DEFLATED) as output:
            for system in wanted:
                data = _download_zip(parser.systems[system], connection_retries=retries, progress=progress)
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    for info in archive.infolist():
                        if not info.is_dir():
                            output.writestr(info, archive.read(info))
        return merged.getvalue()
