# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared implementation of managed databases fetched from a directory of a GitHub repository.

   The files are found with the GitHub contents API listing of the
   directory, which gives the Git blob ID of each file, so that unchanged
   files are not downloaded again and downloaded files can be verified.'''

import re

from typing import TYPE_CHECKING
lazy import hashlib
lazy import json
lazy import os
lazy import uuid

lazy from contextlib import nullcontext
lazy from urllib.parse import urlsplit

lazy from niquests import ConnectionError, RequestException, Session, Timeout
lazy from niquests.exceptions import ChunkedEncodingError

from frit.core.version import VERSION
lazy from frit.core.dat import REMOTE_AVAILABLE
lazy from frit.core.dat.plugin import DatabaseConfigError, DatabaseError, ProgressUnit

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final, Self

    from frit.core.dat.plugin import FetchOptions, FetchProgress

LISTING_ACCEPT: Final = 'application/vnd.github+json'
'''The media type requested for GitHub contents API listings.'''

_GIT_SHA: Final = re.compile(r'[0-9a-f]{40}')
_TIMEOUT: Final = 60.0
_MAX_REDIRECTS: Final = 5
_USER_AGENT: Final = f'frit/{VERSION}'


def git_blob_sha(data: bytes, /) -> str:
    '''Return the Git blob ID of `data`, as given for files by the GitHub contents API.'''
    return hashlib.sha1(b'blob %d\0' % len(data) + data, usedforsecurity=False).hexdigest()


def local_blob_sha(path: Path, /) -> str | None:
    '''Return the Git blob ID of the file at `path`, or None if it cannot be read.'''
    try:
        return git_blob_sha(path.read_bytes())
    except OSError:
        return None


def write_atomic(path: Path, data: bytes, /) -> None:
    '''Write `data` to `path` under a temporary name and move it into place.'''
    tmp = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')

    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def validate_url(url: str, what: str, /) -> None:
    '''Raise DatabaseConfigError unless `url` is an HTTP or HTTPS URL; `what` names the URL in the message.'''
    parsed = urlsplit(url)

    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        raise DatabaseConfigError(f'Invalid {what}: {url!r}')


def parse_listing(data: bytes, label: str, wanted: Callable[[str], bool], /) -> dict[str, tuple[str, str]]:
    '''Return the files in a GitHub contents API listing whose names `wanted` accepts, mapping them to their Git blob IDs and URLs.

       `label` names the database in error messages. Entries that are not
       files, or whose names are not wanted, are ignored. Raises
       DatabaseError if the listing is invalid, if a wanted entry has no
       valid blob ID or download URL, or if two wanted names differ only
       in case.'''
    try:
        items = json.loads(data)
    except ValueError as exc:
        raise DatabaseError(f'Invalid {label} listing: {exc}') from exc

    if not isinstance(items, list):
        raise DatabaseError(f'Invalid {label} listing: not a directory listing')

    files: dict[str, tuple[str, str]] = {}
    folded: set[str] = set()

    for item in items:
        if not isinstance(item, dict) or item.get('type') != 'file':
            continue

        name, sha, url = item.get('name'), item.get('sha'), item.get('download_url')

        if not isinstance(name, str) or not wanted(name):
            continue

        if not isinstance(sha, str) or _GIT_SHA.fullmatch(sha) is None or not isinstance(url, str):
            raise DatabaseError(f'Invalid {label} listing entry for {name!r}')

        validate_url(url, f'{label} download URL')

        if name.casefold() in folded:
            raise DatabaseError(f'Duplicate {label} file {name!r} in listing')

        folded.add(name.casefold())
        files[name] = (sha, url)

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


def fetch_directory(
    source: str, target: Path, label: str, download_label: str, wanted: Callable[[str], bool],
    progress: FetchProgress | None, options: FetchOptions, /, *,
    check: Callable[[dict[str, tuple[str, str]]], None] | None = None,
) -> dict[str, tuple[str, str]]:
    '''Download the files of the GitHub contents API listing at `source` that `wanted` accepts into `target`.

       The listing is parsed with parse_listing(), and passed to `check`,
       if given, which MAY raise DatabaseError to reject it. Files whose
       blob ID in `target` matches the listing are not downloaded again
       unless `options.force` is set. Each downloaded file is verified
       against its blob ID and written with write_atomic(), and its
       download is reported as one item of a `download_label` step. Files
       already in `target` are not removed. The parsed listing is
       returned.

       Raises DatabaseError if niquests is unavailable, and as described
       for parse_listing(), and DatabaseConfigError if `source` is not an
       HTTP or HTTPS URL.'''
    if not REMOTE_AVAILABLE:
        raise DatabaseError(f'Fetching the {label} requires the niquests package from the `remote` extra.')

    validate_url(source, f'{label} source URL')

    with Session(headers={'User-Agent': _USER_AGENT}, allow_incoming_cookies=False) as session:
        session.max_redirects = _MAX_REDIRECTS
        client = _Client(session, options.connection_retries)
        files = parse_listing(client.get(source, accept=LISTING_ACCEPT), label, wanted)

        if check is not None:
            check(files)

        pending = {
            name: (sha, url) for name, (sha, url) in files.items() if options.force or local_blob_sha(target / name) != sha
        }

        with progress(download_label, len(pending), ProgressUnit.ITEMS) if progress is not None else nullcontext() as step:
            for name, (sha, url) in pending.items():
                data = client.get(url)

                if git_blob_sha(data) != sha:
                    raise DatabaseError(f'Downloaded {label} file {name} does not match the listing')

                write_atomic(target / name, data)

                if step is not None:
                    step.advance()

    return files


__all__: Final = (
    'LISTING_ACCEPT',
    'fetch_directory',
    'git_blob_sha',
    'local_blob_sha',
    'parse_listing',
    'validate_url',
    'write_atomic',
)
