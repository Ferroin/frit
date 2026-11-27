# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared libretro database fetching and lookup for frontends.'''

from typing import TYPE_CHECKING
lazy import io
lazy import os
lazy import tempfile
lazy import zipfile

lazy from contextlib import nullcontext
lazy from pathlib import Path
lazy from urllib.parse import urlsplit

lazy from niquests import ConnectionError, RequestException, Session, Timeout, TooManyRedirects
lazy from niquests.exceptions import ChunkedEncodingError

from frit.core.types.exceptions import FRITException
from frit.core.version import VERSION
lazy from frit.core.util import copy_file_data

lazy from . import REMOTE_AVAILABLE
lazy from .collection import DatabaseCollection

if TYPE_CHECKING:
    from collections.abc import Callable, Collection
    from concurrent.futures import Executor
    from contextlib import AbstractContextManager
    from typing import Final, Literal

    from frit.core.rom.base import ROM

    from .collection import ScanError
    from .diskcache import DiskCache
    from .match import DatabaseMatch

type FetchStage = Literal['download', 'extract']
type FetchProgress = Callable[[FetchStage, int | None], AbstractContextManager[Callable[[int], None]]]

_DOWNLOAD_CHUNK_SIZE: Final = 256 * 1024
_MAX_REDIRECTS: Final = 5
_USER_AGENT: Final = f'frit/{VERSION}'
DEFAULT_TIMEOUT: Final = 60.0


class LibretroFetchError(FRITException):
    '''Raised when downloading or extracting libretro database files fails.'''
    __slots__ = ()


def _validate_url(url: str) -> None:
    '''Check that `url` is an HTTP or HTTPS URL with a host.'''
    parsed = urlsplit(url)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        raise ValueError(f'Invalid libretro database source URL: {url!r}')


def _download_archive(source_url: str, *, timeout: float, progress: FetchProgress | None) -> bytes:
    '''Download a libretro database archive from an HTTP or HTTPS URL with niquests, following redirects.'''
    # Content encodings are refused so that Content-Length gives the number of bytes the progress callback receives.
    headers = {'User-Agent': _USER_AGENT, 'Accept-Encoding': 'identity'}
    try:
        with Session(headers=headers, allow_incoming_cookies=False) as session:
            session.max_redirects = _MAX_REDIRECTS
            with session.get(source_url, timeout=timeout, stream=True) as response:
                if response.status_code != 200:
                    raise LibretroFetchError(f'Failed to download {response.url}: HTTP {response.status_code} {response.reason}')
                # niquests rejects responses with an invalid Content-Length.
                length = response.headers.get('Content-Length')
                total = None if length is None else int(length)
                with progress('download', total) if progress is not None else nullcontext() as advance:
                    data = io.BytesIO()
                    # niquests raises an error if the body ends before the length given by Content-Length.
                    for chunk in response.iter_content(_DOWNLOAD_CHUNK_SIZE):
                        data.write(chunk)
                        if advance is not None:
                            advance(len(chunk))
                    return data.getvalue()
    except TooManyRedirects as exc:
        raise LibretroFetchError(f'Too many redirects while downloading {source_url}') from exc
    except RequestException as exc:
        raise LibretroFetchError(f'Failed to download {source_url}: {exc}') from exc


def fetch_database(
    source_url: str,
    target_dir: Path,
    /,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    connection_retries: int = 0,
    transport: Callable[[str], bytes] | None = None,
    progress: FetchProgress | None = None,
) -> tuple[Path, ...]:
    '''Download and extract a libretro database archive into `target_dir`.

       If given, `progress` opens a context for each stage with the total
       bytes to download (None when unknown) or the number of files to
       extract. The context supplies a callback accepting increments.

       `connection_retries` sets how many times the HTTP download can
       restart after a failed connection or interrupted read. Without
       `transport`, the archive is downloaded with niquests, and
       LibretroFetchError is raised if it is not installed.

       Returns the paths of the extracted files.'''
    if target_dir.exists() and not target_dir.is_dir():
        raise NotADirectoryError(f'Target path is not a directory: {target_dir}')

    _validate_url(source_url)
    if transport is None:
        if not REMOTE_AVAILABLE:
            raise LibretroFetchError('Downloading libretro databases requires the niquests package from the `remote` extra.')
        while True:
            try:
                data = _download_archive(source_url, timeout=timeout, progress=progress)
                break
            except LibretroFetchError as exc:
                if connection_retries <= 0 or not isinstance(exc.__cause__, (ConnectionError, Timeout, ChunkedEncodingError)):
                    raise
                connection_retries -= 1
    else:
        with progress('download', None) if progress is not None else nullcontext() as advance:
            data = transport(source_url)
            if advance is not None:
                advance(len(data))

    root = target_dir.resolve()
    try:
        with zipfile.ZipFile(io.BytesIO(data), 'r') as archive:
            members: list[tuple[zipfile.ZipInfo, Path]] = []
            for info in archive.infolist():
                if info.is_dir():
                    continue
                member = Path(info.filename)
                if member.is_absolute() or '..' in member.parts:
                    raise LibretroFetchError(f'Unsafe archive member path: {info.filename!r}')
                dest = (root / member).resolve()
                if not dest.is_relative_to(root):
                    raise LibretroFetchError(f'Unsafe archive member path: {info.filename!r}')
                members.append((info, dest))

            target_dir.mkdir(parents=True, exist_ok=True)
            extracted: list[Path] = []
            with progress('extract', len(members)) if progress is not None else nullcontext() as advance:
                for info, dest in members:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=f'.{dest.name}.', suffix='.tmp')
                    tmp = Path(tmp_name)
                    try:
                        with os.fdopen(fd, 'wb') as dst, archive.open(info, 'r') as src:
                            copy_file_data(src, dst)
                        os.replace(tmp, dest)
                    except BaseException:
                        tmp.unlink(missing_ok=True)
                        raise
                    extracted.append(dest)
                    if advance is not None:
                        advance(1)
            return tuple(extracted)
    except zipfile.BadZipFile as exc:
        raise LibretroFetchError(f'Invalid zip archive from {source_url}: {exc}') from exc


def load_database(
    *,
    local_db: Path,
    skip_container_formats: Collection[str] = (),
    mem_entries: int | None = None,
    disk_cache: DiskCache | None = None,
    executor: Executor | None = None,
    executor_factory: Callable[[], Executor | None] | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> DatabaseCollection:
    '''Load a collection of RDB files from the local libretro database directory.

       The cache, executor, and progress options are passed on to
       frit.core.dat.collection.DatabaseCollection.scan().'''
    if not local_db.is_dir():
        raise ValueError(f'Local libretro database directory does not exist: {local_db}')
    return DatabaseCollection.scan(
        local_db,
        recursive=True,
        formats=('libretro-rdb',),
        skip_container_formats=skip_container_formats,
        mem_entries=mem_entries,
        disk_cache=disk_cache,
        executor=executor,
        executor_factory=executor_factory,
        progress=progress,
    )


def lookup_database(
    rom: ROM,
    /,
    *,
    local_db: Path,
    skip_container_formats: Collection[str] = (),
    mem_entries: int | None = None,
    disk_cache: DiskCache | None = None,
    executor: Executor | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> tuple[tuple[DatabaseMatch, ...], tuple[ScanError, ...]]:
    '''Match a ROM against the local libretro RDB collection loaded by load_database().'''
    collection = load_database(
        local_db=local_db,
        skip_container_formats=skip_container_formats,
        mem_entries=mem_entries,
        disk_cache=disk_cache,
        executor=executor,
        progress=progress,
    )
    return collection.match(rom), collection.errors


__all__: Final = ('DEFAULT_TIMEOUT', 'FetchProgress', 'FetchStage', 'LibretroFetchError', 'fetch_database', 'load_database', 'lookup_database')
