# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Database plugin for the game database of the BizHawk emulator.'''

import re
import sys

from typing import TYPE_CHECKING
lazy import hashlib
lazy import json
lazy import os
lazy import uuid

lazy from contextlib import nullcontext
lazy from pathlib import Path
lazy from urllib.parse import urlsplit

lazy from niquests import ConnectionError, RequestException, Session, Timeout
lazy from niquests.exceptions import ChunkedEncodingError

from frit.core.dat.plugin import DatabasePlugin
from frit.core.version import VERSION
lazy from frit.core.dat import REMOTE_AVAILABLE
lazy from frit.core.dat.plugin import DatabaseConfigError, DatabaseError, ProgressUnit

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final, Self

    from frit.core.dat.plugin import FetchOptions, FetchProgress

DEFAULT_SOURCE_URL: Final = 'https://api.github.com/repos/TASEmulators/BizHawk/contents/Assets/gamedb?ref=master'
'''The GitHub contents API URL listing the game database files in the BizHawk repository, which they are fetched from by default.'''

ENTRY_FILE: Final = 'gamedb.txt'
'''The name of the game database file that BizHawk loads, which includes the other files of the database.'''

DOWNLOAD_LABEL: Final = 'Downloading BizHawk game database files'
'''The label of the download step reported while fetching.'''

_FILE_NAME: Final = re.compile(r'gamedb[A-Za-z0-9_.-]*\.txt', re.IGNORECASE)
_GIT_SHA: Final = re.compile(r'[0-9a-f]{40}')
_TIMEOUT: Final = 60.0
_MAX_REDIRECTS: Final = 5
_USER_AGENT: Final = f'frit/{VERSION}'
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


def _git_blob_sha(data: bytes, /) -> str:
    '''Return the Git blob ID of `data`, as given for files by the GitHub contents API.'''
    return hashlib.sha1(b'blob %d\0' % len(data) + data, usedforsecurity=False).hexdigest()


def _local_sha(path: Path, /) -> str | None:
    try:
        return _git_blob_sha(path.read_bytes())
    except OSError:
        return None


def _write_atomic(path: Path, data: bytes, /) -> None:
    tmp = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')

    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _validate_url(url: str, what: str, /) -> None:
    parsed = urlsplit(url)

    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        raise DatabaseConfigError(f'Invalid BizHawk game database {what}: {url!r}')


def _listing(data: bytes, /) -> dict[str, tuple[str, str]]:
    '''Return the game database files in a GitHub contents API listing, mapping their names to their Git blob IDs and URLs.'''
    try:
        items = json.loads(data)
    except ValueError as exc:
        raise DatabaseError(f'Invalid BizHawk game database listing: {exc}') from exc

    if not isinstance(items, list):
        raise DatabaseError('Invalid BizHawk game database listing: not a directory listing')

    files: dict[str, tuple[str, str]] = {}

    for item in items:
        if not isinstance(item, dict) or item.get('type') != 'file':
            continue

        name, sha, url = item.get('name'), item.get('sha'), item.get('download_url')

        if not isinstance(name, str) or _FILE_NAME.fullmatch(name) is None:
            continue

        if not isinstance(sha, str) or _GIT_SHA.fullmatch(sha) is None or not isinstance(url, str):
            raise DatabaseError(f'Invalid BizHawk game database listing entry for {name!r}')

        _validate_url(url, 'download URL')

        if name.lower() in (other.lower() for other in files):
            raise DatabaseError(f'Duplicate BizHawk game database file {name!r} in listing')

        files[name] = (sha, url)

    if ENTRY_FILE not in files:
        raise DatabaseError(f'The BizHawk game database listing does not include {ENTRY_FILE}')

    return files


class _Client:
    '''Downloads files over one niquests session, retrying failed connections. Instances are not meant to be shared between threads.'''
    __slots__ = ('retries', 'session')

    def __init__(self: Self, session: Session, retries: int, /) -> None:
        self.session = session
        self.retries = retries

    def get(self: Self, url: str, /, *, accept: str = '*/*') -> bytes:
        retries = self.retries

        while True:
            try:
                response = self.session.get(url, timeout=_TIMEOUT, headers={'Accept': accept})
            except (ConnectionError, Timeout, ChunkedEncodingError) as exc:
                if retries <= 0:
                    raise DatabaseError(f'Failed to download {url}: {exc}') from exc

                retries -= 1
                continue
            except RequestException as exc:
                raise DatabaseError(f'Failed to download {url}: {exc}') from exc

            if response.status_code != 200:
                raise DatabaseError(f'Failed to download {response.url}: HTTP {response.status_code} {response.reason}')

            return response.content or b''


class BizHawkDatabasePlugin(
    DatabasePlugin,
    name='BizHawk game database',
    db_id='bizhawk',
    description='The game database of the BizHawk emulator',
    dat_format='bizhawk-gamedb',
    homepage='https://github.com/TASEmulators/BizHawk',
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

       Only the entry file is parsed, as BizHawk does, and the files it
       includes are read through it.'''
    __slots__ = ()

    def _default_discover_paths(self: Self) -> tuple[Path, ...]:
        return bizhawk_gamedb_paths()

    def _discover(self: Self) -> tuple[Path, ...]:
        return next(((path,) for path in self.discover_paths if _entry_file(path).is_file()), ())

    def _parse_paths(self: Self, sources: Sequence[Path], /) -> tuple[Path, ...]:
        return tuple(_entry_file(source) for source in sources)

    def _fetch(self: Self, target: Path, progress: FetchProgress | None, options: FetchOptions, /) -> None:
        if not REMOTE_AVAILABLE:
            raise DatabaseError('Fetching the BizHawk game database requires the niquests package from the `remote` extra.')

        source = self.source_url or DEFAULT_SOURCE_URL
        _validate_url(source, 'source URL')

        with Session(headers={'User-Agent': _USER_AGENT}, allow_incoming_cookies=False) as session:
            session.max_redirects = _MAX_REDIRECTS
            client = _Client(session, options.connection_retries)
            files = _listing(client.get(source, accept='application/vnd.github+json'))
            wanted = {
                name: (sha, url) for name, (sha, url) in files.items() if options.force or _local_sha(target / name) != sha
            }

            with progress(DOWNLOAD_LABEL, len(wanted), ProgressUnit.ITEMS) if progress is not None else nullcontext() as step:
                for name, (sha, url) in wanted.items():
                    data = client.get(url)

                    if _git_blob_sha(data) != sha:
                        raise DatabaseError(f'Downloaded BizHawk game database file {name} does not match the listing')

                    _write_atomic(target / name, data)

                    if step is not None:
                        step.advance()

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
