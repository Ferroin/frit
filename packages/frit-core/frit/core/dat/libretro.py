# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared libretro database fetching and lookup for frontends.'''

from typing import TYPE_CHECKING
lazy import io
lazy import os
lazy import tempfile
lazy import zipfile
lazy import zlib

lazy from contextlib import nullcontext
lazy from fnmatch import fnmatchcase
lazy from pathlib import Path, PurePosixPath
lazy from urllib.parse import urlsplit

lazy from niquests import ConnectionError, RequestException, Session, Timeout, TooManyRedirects
lazy from niquests.exceptions import ChunkedEncodingError

from frit.core.types.exceptions import FRITException
from frit.core.version import VERSION
lazy from frit.core.util import copy_file_data

lazy from . import REMOTE_AVAILABLE
lazy from .collection import DatabaseCollection
lazy from .plugin import ProgressUnit
lazy from ..util import open_shared, replace_file

if TYPE_CHECKING:
    from collections.abc import Callable, Collection
    from concurrent.futures import Executor
    from typing import Final

    from frit.core.rom.base import ROM

    from .collection import ScanError
    from .diskcache import DiskCache
    from .match import DatabaseMatch
    from .plugin import FetchProgress

_DOWNLOAD_CHUNK_SIZE: Final = 256 * 1024
_MAX_REDIRECTS: Final = 5
_USER_AGENT: Final = f'frit/{VERSION}'
DEFAULT_TIMEOUT: Final = 60.0
DOWNLOAD_LABEL: Final = 'Downloading database archive'
'''The label of the download step reported by fetch_database().'''
EXTRACT_LABEL: Final = 'Extracting database archive'
'''The label of the extraction step reported by fetch_database().'''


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
                with progress(DOWNLOAD_LABEL, total, ProgressUnit.BYTES) if progress is not None else nullcontext() as step:
                    data = io.BytesIO()
                    # niquests raises an error if the body ends before the length given by Content-Length.
                    for chunk in response.iter_content(_DOWNLOAD_CHUNK_SIZE):
                        data.write(chunk)
                        if step is not None:
                            step.advance(len(chunk))
                    return data.getvalue()
    except TooManyRedirects as exc:
        raise LibretroFetchError(f'Too many redirects while downloading {source_url}') from exc
    except RequestException as exc:
        raise LibretroFetchError(f'Failed to download {source_url}: {exc}') from exc


def _download_zip(
    source_url: str, *, timeout: float = DEFAULT_TIMEOUT, connection_retries: int = 0, progress: FetchProgress | None = None,
) -> bytes:
    '''Download a database ZIP archive, retrying transient failures.'''
    if not REMOTE_AVAILABLE:
        raise LibretroFetchError('Downloading database archives requires the niquests package from the `remote` extra.')
    while True:
        try:
            return _download_archive(source_url, timeout=timeout, progress=progress)
        except LibretroFetchError as exc:
            if connection_retries <= 0 or not isinstance(exc.__cause__, (ConnectionError, Timeout, ChunkedEncodingError)):
                raise
            connection_retries -= 1


def _unchanged(dest: Path, info: zipfile.ZipInfo) -> bool:
    '''Return True if `dest` is a file with the size and CRC32 of an archive member.'''
    try:
        if not dest.is_file() or dest.stat().st_size != info.file_size:
            return False

        crc = 0
        with open_shared(dest) as file:
            while chunk := file.read(_DOWNLOAD_CHUNK_SIZE):
                crc = zlib.crc32(chunk, crc)
    except OSError:
        return False

    return crc == info.CRC


def fetch_database(
    source_url: str,
    target_dir: Path,
    /,
    *,
    pattern: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    connection_retries: int = 0,
    transport: Callable[[str], bytes] | None = None,
    progress: FetchProgress | None = None,
    skip_unchanged: bool = False,
) -> tuple[Path, ...]:
    '''Download and extract a libretro database archive into `target_dir`.

       If given, `pattern` is a case-sensitive shell glob matched against
       the basename of each archive member. Only matching files are extracted.

       If given, `progress` is called for a download step, counting bytes
       downloaded, labeled DOWNLOAD_LABEL, and an extraction step,
       counting files extracted, labeled EXTRACT_LABEL, as described for
       frit.core.dat.plugin.FetchProgress.

       If `skip_unchanged` is True, files that already exist with the
       size and CRC32 recorded in the archive are left as they are, so
       that their modification times do not change.

       `connection_retries` sets how many times the HTTP download can
       restart after a failed connection or interrupted read. Without
       `transport`, the archive is downloaded with niquests, and
       LibretroFetchError is raised if it is not installed.

       Returns the paths of the extracted files.'''
    if target_dir.exists() and not target_dir.is_dir():
        raise NotADirectoryError(f'Target path is not a directory: {target_dir}')

    _validate_url(source_url)
    if transport is None:
        data = _download_zip(source_url, timeout=timeout, connection_retries=connection_retries, progress=progress)
    else:
        with progress(DOWNLOAD_LABEL, None, ProgressUnit.BYTES) if progress is not None else nullcontext() as step:
            data = transport(source_url)
            if step is not None:
                step.advance(len(data))

    root = target_dir.resolve()
    try:
        with zipfile.ZipFile(io.BytesIO(data), 'r') as archive:
            members: list[tuple[zipfile.ZipInfo, Path]] = []
            for info in archive.infolist():
                if info.is_dir():
                    continue
                if pattern is not None and not fnmatchcase(PurePosixPath(info.filename).name, pattern):
                    continue
                # The member's name is checked as text, and only the directories holding it are resolved: on Windows,
                # resolving a file that another fetch is replacing can fail and give a path in another form.
                member = PurePosixPath(info.filename)
                if (
                    member.is_absolute() or not member.parts or any(part in ('', '.', '..') for part in member.parts)
                    or any(c in info.filename for c in ('\\', ':'))
                ):
                    raise LibretroFetchError(f'Unsafe archive member path: {info.filename!r}')
                dest = root.joinpath(*member.parts)
                if len(member.parts) > 1 and not dest.parent.resolve().is_relative_to(root):
                    raise LibretroFetchError(f'Unsafe archive member path: {info.filename!r}')
                members.append((info, dest))

            target_dir.mkdir(parents=True, exist_ok=True)
            extracted: list[Path] = []
            with progress(EXTRACT_LABEL, len(members), ProgressUnit.ITEMS) if progress is not None else nullcontext() as step:
                for info, dest in members:
                    if skip_unchanged and _unchanged(dest, info):
                        extracted.append(dest)
                        if step is not None:
                            step.advance(1)
                        continue

                    dest.parent.mkdir(parents=True, exist_ok=True)
                    fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=f'.{dest.name}.', suffix='.tmp')
                    tmp = Path(tmp_name)
                    try:
                        with os.fdopen(fd, 'wb') as dst, archive.open(info, 'r') as src:
                            copy_file_data(src, dst)
                        replace_file(tmp, dest)
                    except BaseException:
                        tmp.unlink(missing_ok=True)
                        raise
                    extracted.append(dest)
                    if step is not None:
                        step.advance(1)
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
       frit.core.dat.collection.DatabaseCollection.scan(). The caller is
       responsible for shutting down the executor, including one created by
       `executor_factory`.'''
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


__all__: Final = (
    'DEFAULT_TIMEOUT',
    'DOWNLOAD_LABEL',
    'EXTRACT_LABEL',
    'LibretroFetchError',
    'fetch_database',
    'load_database',
    'lookup_database',
)
