# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared libretro database fetching and lookup for frontends.'''

from typing import TYPE_CHECKING
lazy import io
lazy import os
lazy import tempfile
lazy import zipfile

lazy from contextlib import nullcontext
lazy from http.client import HTTPConnection, HTTPException, HTTPSConnection, IncompleteRead
lazy from pathlib import Path
lazy from urllib.parse import urljoin, urlsplit

from frit.core.types.exceptions import FRITException
from frit.core.version import VERSION
lazy from frit.core.util import copy_file_data

lazy from .collection import DatabaseCollection
lazy from .formats import LIBRETRO_RDB_AVAILABLE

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
_REDIRECT_STATUSES: Final = frozenset({301, 302, 303, 307, 308})
_MAX_REDIRECTS: Final = 5
_USER_AGENT: Final = f'frit/{VERSION}'
DEFAULT_TIMEOUT: Final = 60.0


class LibretroFetchError(FRITException):
    '''Raised when downloading or extracting libretro database files fails.'''
    __slots__ = ()


def _validate_url(url: str) -> tuple[str, str, str]:
    '''Validate an HTTP or HTTPS URL and return `(scheme, netloc, request_target)`.'''
    parsed = urlsplit(url)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        raise ValueError(f'Invalid libretro database source URL: {url!r}')
    target = parsed.path or '/'
    if parsed.query:
        target = f'{target}?{parsed.query}'
    return parsed.scheme, parsed.netloc, target


def _download_archive(source_url: str, *, timeout: float, progress: FetchProgress | None) -> bytes:
    '''Download a libretro database archive from an HTTP or HTTPS URL, following redirects.'''
    current = source_url
    for _ in range(_MAX_REDIRECTS + 1):
        scheme, netloc, target = _validate_url(current)
        conn_cls = HTTPSConnection if scheme == 'https' else HTTPConnection
        conn = conn_cls(netloc, timeout=timeout)
        try:
            conn.request('GET', target, headers={'User-Agent': _USER_AGENT})
            response = conn.getresponse()
            if response.status in _REDIRECT_STATUSES:
                location = response.getheader('Location')
                if not location:
                    raise LibretroFetchError(f'Redirect response from {current} is missing a Location header')
                current = urljoin(current, location)
                continue
            if response.status != 200:
                raise LibretroFetchError(f'Failed to download {current}: HTTP {response.status} {response.reason}')
            if progress is None:
                return response.read()
            total = response.length
            with progress('download', total) as advance:
                data = io.BytesIO()
                while chunk := response.read(_DOWNLOAD_CHUNK_SIZE):
                    data.write(chunk)
                    advance(len(chunk))
                # Bounded reads can return EOF early without raising IncompleteRead.
                if total is not None and data.tell() < total:
                    raise IncompleteRead(data.getvalue(), total - data.tell())
                return data.getvalue()
        except (OSError, HTTPException) as exc:
            raise LibretroFetchError(f'Failed to download {current}: {exc}') from exc
        finally:
            conn.close()
    raise LibretroFetchError(f'Too many redirects while downloading {source_url}')


def fetch_database(
    source_url: str,
    target_dir: Path,
    /,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    transport: Callable[[str], bytes] | None = None,
    progress: FetchProgress | None = None,
) -> tuple[Path, ...]:
    '''Download and extract a libretro database archive into `target_dir`.

       If given, `progress` opens a context for each stage with the total
       bytes to download (None when unknown) or the number of files to
       extract. The context supplies a callback accepting increments.

       Returns the paths of the extracted files.'''
    if target_dir.exists() and not target_dir.is_dir():
        raise NotADirectoryError(f'Target path is not a directory: {target_dir}')

    _validate_url(source_url)
    if transport is None:
        data = _download_archive(source_url, timeout=timeout, progress=progress)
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
) -> DatabaseCollection:
    '''Load a collection of RDB files from the local libretro database directory.

       `mem_entries`, `disk_cache`, and `executor` are passed on to
       frit.dat.collection.DatabaseCollection.scan(), so with a disk cache,
       the databases that are not cached yet are parsed and cached in
       parallel as tasks of `executor`.'''
    if not LIBRETRO_RDB_AVAILABLE:
        raise LibretroFetchError('The libretro RDB format requires the msgpack package from the `libretro` extra.')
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
) -> tuple[tuple[DatabaseMatch, ...], tuple[ScanError, ...]]:
    '''Match a ROM against the local libretro RDB collection loaded by load_database().'''
    collection = load_database(
        local_db=local_db,
        skip_container_formats=skip_container_formats,
        mem_entries=mem_entries,
        disk_cache=disk_cache,
        executor=executor,
    )
    return collection.match(rom), collection.errors


__all__: Final = ('DEFAULT_TIMEOUT', 'FetchProgress', 'FetchStage', 'LibretroFetchError', 'fetch_database', 'load_database', 'lookup_database')
