# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the Lost Level Archive database source.'''

import io
import zipfile

from pathlib import Path
from subprocess import CalledProcessError  # nosec B404

import pytest

from frit.core.dat.databases import _logiqx, lost_level_archive
from frit.core.dat.databases.lost_level_archive import LostLevelArchiveDatabaseConfig, LostLevelArchiveDatabasePlugin
from frit.core.dat.plugin import DatabaseError, FetchOptions


def _dat(name: str) -> bytes:
    return f'''<datafile><header><name>{name}</name><description>{name}</description></header>
<game name="Sample"><description>Sample</description><rom name="sample.bin" size="1" crc="d202ef8d"/></game>
</datafile>'''.encode()


@pytest.mark.parametrize(('executable', 'force_zip'), ((None, False), ('/test/git', True)))
def test_zip_fetch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, executable: str | None, force_zip: bool,
) -> None:
    '''ZIP fallback and explicit ZIP selection MUST use the same glob and legacy filters.'''
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w') as pack:
        for directory, name in (
            ('DATs', 'Selected'), ('DATs', 'Other'), ('Legacy DATs', 'Selected Legacy'), ('Extra/DATs', 'Selected Extra'),
        ):
            pack.writestr(f'lost-level-archive-main/{directory}/{name}.xml', _dat(name))

    def download(source: str, **options: object) -> bytes:
        assert source == LostLevelArchiveDatabasePlugin.DEFAULT_SOURCE_URL
        assert options['connection_retries'] == 2
        return archive.getvalue()

    monkeypatch.setattr(lost_level_archive.shutil, 'which', lambda name: executable)
    monkeypatch.setattr(_logiqx, '_download_zip', download)

    for include_legacy, expected in ((True, {'Selected', 'Selected Legacy'}), (False, {'Selected'})):
        plugin = LostLevelArchiveDatabasePlugin(LostLevelArchiveDatabaseConfig(
            state_dir=tmp_path, pattern='Selected*.xml', include_legacy=include_legacy, force_zip=force_zip,
        ))
        plugin.fetch(options=FetchOptions(connection_retries=2))
        assert plugin.populate().databases == len(expected)
        collection = plugin.collection
        assert collection is not None and {db.name for db in collection} == expected


@pytest.mark.parametrize('include_legacy', (False, True))
def test_git_fetch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, include_legacy: bool) -> None:
    '''Git fetching MUST use a shallow partial clone and select only the requested DAT directories.'''
    commands: list[tuple[str, ...]] = []

    def git(executable: str, cwd: Path, /, *args: str) -> None:
        assert executable == '/test/git'
        commands.append(args)
        if args[0] == 'clone':
            (cwd / args[-1]).mkdir()
        if args[0] == 'checkout':
            for directory in ('DATs', 'Legacy DATs', 'Extra'):
                root = cwd / directory
                root.mkdir()
                (root / f'{directory}.dat').write_bytes(_dat(directory))

    monkeypatch.setattr(lost_level_archive.shutil, 'which', lambda name: '/test/git')
    monkeypatch.setattr(lost_level_archive, '_git', git)
    plugin = LostLevelArchiveDatabasePlugin(LostLevelArchiveDatabaseConfig(state_dir=tmp_path, include_legacy=include_legacy))
    plugin.fetch()
    assert '--no-checkout' in commands[0] and '--filter=blob:none' in commands[0] and '--depth=1' in commands[0]
    assert commands[1] == ('sparse-checkout', 'set', '--no-cone', '/DATs/', *(('/Legacy DATs/',) if include_legacy else ()))
    assert commands[2] == ('checkout', '--quiet')
    assert plugin.populate().databases == (2 if include_legacy else 1)


@pytest.mark.parametrize('fails', (False, True))
def test_git_subprocess(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fails: bool) -> None:
    monkeypatch.setenv('GIT_DIR', str(tmp_path / 'unrelated'))
    monkeypatch.setenv('GIT_INDEX_FILE', str(tmp_path / 'unrelated-index'))

    def run(
        args: tuple[str, ...], *, cwd: Path, env: dict[str, str], capture_output: bool, check: bool,
    ) -> None:
        assert args == ('git', 'checkout', '--quiet')
        assert cwd == tmp_path and capture_output and check
        assert 'GIT_DIR' not in env and 'GIT_INDEX_FILE' not in env
        assert env['GIT_TERMINAL_PROMPT'] == '0'
        if fails:
            raise CalledProcessError(1, args, stderr=b' checkout failed \n')

    monkeypatch.setattr(lost_level_archive.subprocess, 'run', run)
    if fails:
        with pytest.raises(DatabaseError, match='Git failed while fetching Lost Level Archive: checkout failed$'):
            lost_level_archive._git('git', tmp_path, 'checkout', '--quiet')
    else:
        lost_level_archive._git('git', tmp_path, 'checkout', '--quiet')
