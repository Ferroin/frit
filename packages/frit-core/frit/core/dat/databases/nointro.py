# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Database plugin for No-Intro Regular and Parent/Clone XML DATs.'''

from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import TYPE_CHECKING
lazy import hashlib
lazy import io
lazy import os

lazy from contextlib import nullcontext
lazy from pathlib import Path, PurePath
lazy from urllib.parse import urlsplit

lazy from niquests import ConnectionError, RequestException, Session, Timeout
lazy from niquests.exceptions import ChunkedEncodingError

from frit.core.dat.plugin import FetchOptions
from frit.core.plugin import PATH_OPTION
from frit.core.version import VERSION
lazy from frit.core.dat import REMOTE_AVAILABLE
lazy from frit.core.dat.libretro import DOWNLOAD_LABEL
lazy from frit.core.dat.plugin import DatabaseConfigError, DatabaseError, ProgressUnit, _write_atomic

from ._logiqx import DATPackConfig, LogiqxDatabasePlugin
lazy from ...util import read_shared_bytes

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final, Self

    from niquests import Response

    from frit.core.dat.plugin import FetchProgress


# DAT-o-MATIC's daily DAT pack download and terms acceptance.

DAILY_URL: Final = 'https://datomatic.no-intro.org/index.php?page=download&op=daily&s=64'
TERMS_URL: Final = 'https://datomatic.no-intro.org/terms.html'
_TIMEOUT: Final = 120


class _Page(HTMLParser):
    '''Collect hidden and submit inputs by form and visible text for fingerprinting terms.'''
    __slots__ = ('forms', 'words', '_form', '_ignore')

    def __init__(self: Self, html: str, /) -> None:
        super().__init__()
        self.forms: list[dict[str, str]] = []
        self.words: list[str] = []
        self._form: dict[str, str] | None = None
        self._ignore: str | None = None
        self.feed(html)
        self.close()

    def handle_starttag(self: Self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ('head', 'script', 'style') and self._ignore is None:
            self._ignore = tag
        if tag == 'form':
            self._form = {}
            self.forms.append(self._form)
        elif tag == 'input' and self._form is not None:
            attributes = dict(attrs)
            name = attributes.get('name')
            if name and attributes.get('type') in ('hidden', 'submit'):
                self._form[name] = attributes.get('value') or ''

    def handle_endtag(self: Self, tag: str) -> None:
        if tag == self._ignore:
            self._ignore = None
        if tag == 'form':
            self._form = None

    def handle_data(self: Self, data: str) -> None:
        if self._ignore is None:
            self.words.extend(data.split())

    def form(self: Self, submit: str, /) -> dict[str, str] | None:
        return next((form for form in self.forms if submit in form and form.get('csrf_token')), None)


def _page(response: Response, /) -> _Page:
    response.raise_for_status()
    return _Page(response.text or '')


def _accept_terms(session: Session, receipt: Path, confirm: Callable[[str], bool] | None, /) -> None:
    with session.get(TERMS_URL, timeout=_TIMEOUT) as response:
        terms = _page(response)
    if not terms.words:
        raise DatabaseError('DAT-o-MATIC returned an empty terms page.')
    fingerprint = hashlib.sha256(' '.join(terms.words).encode()).hexdigest().encode()

    try:
        if read_shared_bytes(receipt) == fingerprint:
            return
    except FileNotFoundError:
        pass

    if confirm is None:
        raise DatabaseConfigError(f'DAT-o-MATIC terms require acceptance. Review {TERMS_URL} and run frit db update nointro interactively.')
    if not confirm(TERMS_URL):
        raise DatabaseConfigError('DAT-o-MATIC terms were declined.')
    _write_atomic(receipt, fingerprint)


def _request_data(config: NoIntroDatabaseConfig, /) -> dict[str, str]:
    form = {'dat_type': 'pc' if config.parent_clone else 'dat', 'set[1]': 'Ok', 'include_standard': 'Ok'}
    for index, enabled in enumerate((
        config.include_source_code, config.include_unofficial, config.include_non_redump, config.include_non_game,
    ), start=2):
        if enabled:
            form[f'set[{index}]'] = 'Ok'
    return form


def _daily_pack(
    config: NoIntroDatabaseConfig, receipt: Path, progress: FetchProgress | None, confirm: Callable[[str], bool] | None, /,
) -> bytes:
    headers = {'User-Agent': f'frit/{VERSION}', 'Accept-Encoding': 'identity'}
    with Session(headers=headers) as session:
        session.max_redirects = 5
        _accept_terms(session, receipt, confirm)
        with session.get(DAILY_URL, timeout=_TIMEOUT) as response:
            page = _page(response)
        if (gate := page.form('terms_accept')) is not None:
            with session.post(DAILY_URL, data=gate, timeout=_TIMEOUT) as response:
                page = _page(response)

        request = page.form('download_request')
        if request is None:
            raise DatabaseError('DAT-o-MATIC did not show the daily pack request form.')
        request.update(_request_data(config))
        with session.post(DAILY_URL, data=request, timeout=_TIMEOUT) as response:
            download = _page(response).form('download_file')
            download_url = response.url
        if download is None:
            raise DatabaseError('DAT-o-MATIC did not prepare the requested daily pack.')

        if urlsplit(download_url)[:2] != urlsplit(DAILY_URL)[:2]:
            raise DatabaseError('DAT-o-MATIC redirected the download form to an unexpected host.')

        with session.post(download_url, data=download, timeout=_TIMEOUT, stream=True) as response:
            response.raise_for_status()
            length = response.headers.get('Content-Length')
            total = None if length is None else int(length)
            with progress(DOWNLOAD_LABEL, total, ProgressUnit.BYTES) if progress is not None else nullcontext() as step:
                data = io.BytesIO()
                for chunk in response.iter_content(256 * 1024):
                    data.write(chunk)
                    if step is not None:
                        step.advance(len(chunk))
                return data.getvalue()


def download_daily_pack(
    config: NoIntroDatabaseConfig, receipt: Path, progress: FetchProgress | None, retries: int,
    confirm: Callable[[str], bool] | None, /,
) -> bytes:
    '''Download the official pack, requiring a fresh opt-in only when the published terms change.'''
    if not REMOTE_AVAILABLE:
        raise DatabaseConfigError('Downloading from DAT-o-MATIC requires the niquests package from the remote extra.')

    while True:
        try:
            return _daily_pack(config, receipt, progress, confirm)
        except RequestException as exc:
            if retries <= 0 or not isinstance(exc, (ConnectionError, Timeout, ChunkedEncodingError)):
                raise DatabaseError(f'Could not download the DAT-o-MATIC daily pack: {exc}') from exc
            retries -= 1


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
