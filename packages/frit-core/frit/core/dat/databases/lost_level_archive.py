# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Database plugin for the Lost Level Archive DAT repository.'''

from dataclasses import dataclass, field
from typing import TYPE_CHECKING
lazy import io
lazy import os
lazy import shutil
lazy import subprocess  # nosec B404
lazy import tempfile
lazy import zipfile

lazy from contextlib import nullcontext
lazy from pathlib import Path

lazy from frit.core.dat.plugin import DatabaseError, ProgressUnit

from ._logiqx import DATPackConfig, LogiqxDatabasePlugin

if TYPE_CHECKING:
    from pathlib import PurePath
    from typing import Final, Self

    from frit.core.dat.plugin import FetchOptions, FetchProgress

_REPOSITORY: Final = 'https://github.com/televandalist/lost-level-archive'
_ARCHIVE_ROOT: Final = 'lost-level-archive-main'
_CURRENT: Final = 'DATs'
_LEGACY: Final = 'Legacy DATs'
_REPOSITORY_ENV: Final = frozenset({
    'GIT_ALTERNATE_OBJECT_DIRECTORIES', 'GIT_COMMON_DIR', 'GIT_DIR', 'GIT_INDEX_FILE', 'GIT_OBJECT_DIRECTORY', 'GIT_WORK_TREE',
})


@dataclass(kw_only=True, frozen=True, slots=True)
class LostLevelArchiveDatabaseConfig(DATPackConfig):
    '''Configuration for the Lost Level Archive database plugin.'''
    include_legacy: bool = field(default=False, doc='Include DAT files from the Legacy DATs directory.')
    force_zip: bool = field(default=False, doc='Download the repository ZIP even if Git is available.')

    def __post_init__(self: Self) -> None:
        DATPackConfig.__post_init__(self)
        for name in ('include_legacy', 'force_zip'):
            if not isinstance(getattr(self, name), bool):
                raise TypeError(f'{name} must be a boolean')


def _git(executable: str, directory: Path, /, *args: str) -> None:
    # Avoid inheriting repository paths when invoked from a Git hook.
    env = {name: value for name, value in os.environ.items() if name not in _REPOSITORY_ENV}
    env['GIT_TERMINAL_PROMPT'] = '0'
    # The executable comes from PATH and only fixed Git arguments are passed, without a shell.
    try:
        subprocess.run(  # nosec B603
            (executable, *args), cwd=directory, env=env,
            capture_output=True, check=True,
        )
    except subprocess.CalledProcessError as exc:
        message = exc.stderr.decode(errors='replace').strip()
        raise DatabaseError(f'Git failed while fetching Lost Level Archive: {message}') from exc


class LostLevelArchiveDatabasePlugin(
    LogiqxDatabasePlugin[LostLevelArchiveDatabaseConfig],
    name='Lost Level Archive database',
    config=LostLevelArchiveDatabaseConfig,
    db_id='lost_level_archive',
    description='The Lost Level Archive game database',
    dat_format='logiqx-xml',
    homepage=_REPOSITORY,
):
    '''Fetch the current DATs, optionally including legacy DATs.'''
    __slots__ = ()

    DEFAULT_SOURCE_URL = 'https://codeload.github.com/televandalist/lost-level-archive/zip/refs/heads/main'
    DAT_EXTENSIONS = ('.dat', '.xml')

    def _matches(self: Self, path: PurePath, /) -> bool:
        return super()._matches(path) and (self.config.include_legacy or _LEGACY not in path.parent.parts)

    def _matches_pack(self: Self, path: PurePath, /) -> bool:
        # A repository archive can have a top-level wrapper directory.
        parents = path.parent.parts
        if parents and parents[0].startswith('lost-level-archive-'):
            parents = parents[1:]
        return bool(parents) and parents[0] in self._dat_directories() and self._matches(path)

    def _dat_directories(self: Self) -> tuple[str, ...]:
        return (_CURRENT, _LEGACY) if self.config.include_legacy else (_CURRENT,)

    def _download_pack(self: Self, source: str, progress: FetchProgress | None, options: FetchOptions, /) -> bytes:
        if self.config.force_zip or self.source_url is not None or (executable := shutil.which('git')) is None:
            return super()._download_pack(source, progress, options)

        directories = self._dat_directories()
        data = io.BytesIO()
        with tempfile.TemporaryDirectory(prefix='frit-lost-level-archive-') as temporary:
            workspace = Path(temporary)
            checkout = workspace / _ARCHIVE_ROOT
            step_context = progress('Fetching Lost Level Archive with Git', 1, ProgressUnit.ITEMS) if progress else nullcontext()
            with step_context as step:
                _git(executable, workspace, 'clone', '--quiet', '--depth=1', '--filter=blob:none', '--no-checkout',
                     '--branch', 'main', '--', f'{_REPOSITORY}.git', checkout.name)
                _git(executable, checkout, 'sparse-checkout', 'set', '--no-cone', *(f'/{name}/' for name in directories))
                _git(executable, checkout, 'checkout', '--quiet')
                if step is not None:
                    step.advance()

            with zipfile.ZipFile(data, 'w') as archive:
                for name in directories:
                    root = checkout / name
                    if root.is_symlink():
                        continue
                    for path in sorted(root.rglob('*')):
                        member = path.relative_to(workspace)
                        if not path.is_symlink() and self._matches(member) and path.is_file():
                            archive.write(path, member.as_posix())
        return data.getvalue()
