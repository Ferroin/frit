# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared implementation of managed databases distributed as Logiqx DAT packs.'''

from dataclasses import dataclass, field
from typing import TYPE_CHECKING
lazy import io
lazy import os
lazy import tempfile
lazy import zipfile

lazy from contextlib import nullcontext
lazy from fnmatch import fnmatchcase
lazy from pathlib import Path, PurePosixPath
lazy from urllib.parse import urlsplit

from frit.core.dat.plugin import DatabasePlugin, DatabasePluginConfig
lazy from frit.core.dat.libretro import EXTRACT_LABEL, LibretroFetchError, _download_zip
lazy from frit.core.dat.plugin import DatabaseConfigError, DatabaseError, ProgressUnit
lazy from frit.core.util import copy_file_data

lazy from ...util import open_shared, replace_file

if TYPE_CHECKING:
    from pathlib import PurePath
    from typing import ClassVar, Self

    from frit.core.dat.plugin import FetchOptions, FetchProgress


@dataclass(kw_only=True, frozen=True, slots=True)
class DATPackConfig(DatabasePluginConfig):
    '''Configuration for a database distributed as Logiqx DATs.'''
    pattern: str = field(default='*', doc='Case-sensitive shell glob matched against DAT filenames.')

    def __post_init__(self: Self) -> None:
        DatabasePluginConfig.__post_init__(self)
        if not isinstance(self.pattern, str):
            raise TypeError(f'pattern must be a string, not {self.pattern!r}')


def _single(db_id: str, values: tuple[str, ...], /) -> str:
    '''Return the only value of `values`, raising DatabaseConfigError if there is more than one.'''
    if len(values) != 1:
        raise DatabaseConfigError(f'The {db_id} database accepts only one match value, a shell glob, not {len(values)}.')

    return values[0]


def _zip_members(archive: zipfile.ZipFile, /) -> dict[str, tuple[int, int]]:
    return {info.filename: (info.file_size, info.CRC) for info in archive.infolist()}


def _same_members(snapshot: Path, members: tuple[zipfile.ZipInfo, ...], /) -> bool:
    try:
        with open_shared(snapshot) as file, zipfile.ZipFile(file) as archive:
            return _zip_members(archive) == {info.filename: (info.file_size, info.CRC) for info in members}
    except (FileNotFoundError, zipfile.BadZipFile):
        return False


class LogiqxDatabasePlugin[ConfigT: DATPackConfig = DATPackConfig](DatabasePlugin[ConfigT]):
    '''Fetch a ZIP of Logiqx DATs or discover loose DATs in configured paths.'''
    __slots__ = ()

    DEFAULT_SOURCE_URL: ClassVar[str | None] = None
    DAT_EXTENSIONS: ClassVar[tuple[str, ...]] = ('.dat',)

    @classmethod
    def _match_options(cls: type[Self], values: tuple[str, ...], /) -> frozendict[str, object]:
        '''Use a single value as the `pattern` matched against DAT filenames.'''
        return frozendict({'pattern': _single(cls.DB_INFO.db_id, values)})

    def _matches(self: Self, path: PurePath, /) -> bool:
        name = path.name
        return not name.startswith('.') and name.lower().endswith(self.DAT_EXTENSIONS) and fnmatchcase(name, self.config.pattern)

    def _matches_pack(self: Self, path: PurePath, /) -> bool:
        '''Return whether an archive member should be included in the snapshot.'''
        return self._matches(path)

    def _discover(self: Self) -> tuple[Path, ...]:
        files: dict[Path, None] = {}
        for root in self.discover_paths:
            candidates = sorted(root.rglob('*')) if root.is_dir() else (root,)
            for path in candidates:
                if self._matches(path) and path.is_file():
                    files[path.resolve()] = None
        return tuple(files)

    def _pack_source(self: Self) -> str | Path | None:
        '''Return the URL or path of the DAT pack to import.'''
        return self.source_url or self.DEFAULT_SOURCE_URL

    def _download_pack(self: Self, source: str, progress: FetchProgress | None, options: FetchOptions, /) -> bytes:
        return _download_zip(source, connection_retries=options.connection_retries, progress=progress)

    def _fetch(self: Self, target: Path, progress: FetchProgress | None, options: FetchOptions, /) -> None:
        source = self._pack_source()
        if source is None:
            if self._discover():
                return
            raise DatabaseConfigError(f'Set source_url or discover_paths for the {self.DB_INFO.db_id} database.')

        snapshot = target / 'catalog.zip'
        try:
            pack: io.BytesIO | io.BufferedReader
            if isinstance(source, str):
                url = urlsplit(source)
                if url.scheme not in ('http', 'https') or not url.netloc:
                    raise DatabaseConfigError(f'Invalid {self.DB_INFO.db_id} database source URL: {source!r}')

                pack = io.BytesIO(self._download_pack(source, progress, options))
            else:
                pack = open_shared(source)

            with pack, zipfile.ZipFile(pack) as archive:
                members = tuple(
                    info for info in archive.infolist()
                    if not info.is_dir() and self._matches_pack(PurePosixPath(info.filename))
                )
                if not members:
                    raise DatabaseError(f'No DATs in the {self.DB_INFO.db_id} archive match {self.config.pattern!r}.')
                for info in members:
                    member = PurePosixPath(info.filename)
                    if member.is_absolute() or '..' in member.parts or any(c in info.filename for c in ('\\', ':')):
                        raise DatabaseError(f'Unsafe DAT archive member path: {info.filename!r}')
                if len({info.filename for info in members}) != len(members):
                    raise DatabaseError(f'Duplicate DAT filenames in the {self.DB_INFO.db_id} archive.')
                if not options.force and _same_members(snapshot, members):
                    return
                self._write_snapshot(snapshot, archive, members, progress)
        except (LibretroFetchError, zipfile.BadZipFile, NotImplementedError, RuntimeError) as exc:
            raise DatabaseError(f'Could not read the {self.DB_INFO.db_id} DAT archive: {exc}') from exc

    def _write_snapshot(
        self: Self, snapshot: Path, archive: zipfile.ZipFile, members: tuple[zipfile.ZipInfo, ...], progress: FetchProgress | None, /,
    ) -> None:
        # Publish all selected DATs together so a later fetch can remove obsolete members atomically.
        fd, name = tempfile.mkstemp(dir=snapshot.parent, prefix='.catalog-', suffix='.tmp')
        tmp = Path(name)
        try:
            with (
                os.fdopen(fd, 'w+b') as file,
                zipfile.ZipFile(file, 'w', compression=zipfile.ZIP_DEFLATED) as output,
                progress(EXTRACT_LABEL, len(members), ProgressUnit.ITEMS) if progress is not None else nullcontext() as step,
            ):
                for info in members:
                    with archive.open(info) as src, output.open(info.filename, 'w') as dst:
                        copy_file_data(src, dst)
                    if step is not None:
                        step.advance()
            replace_file(tmp, snapshot)
        finally:
            tmp.unlink(missing_ok=True)
