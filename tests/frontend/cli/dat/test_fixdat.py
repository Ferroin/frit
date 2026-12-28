# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the fixdat command.'''

import errno
import json

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

lazy from click.testing import CliRunner

from frit.frontend.cli.util import ExitStatus
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.frontend._common.write import StopReason
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.dat import fixdat as command
lazy from tests.frontend.cli.helpers import log_messages
lazy from tests.frontend.rom_library import Library
lazy from tests.helpers import require_permissions, synthetic_gb_rom

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any

    from click.testing import Result

    from frit.frontend._common.fixdat import FixdatSummary


@pytest.fixture
def library(tmp_path: Path, config_home: Path) -> Library:
    '''A library with the first of the two games in the DAT `dat`, which is the default DAT.'''
    library = Library(tmp_path)
    (config_home / 'config.yaml').write_text(
        json.dumps({'version': 1, 'concurrency': {'workers': 0}, 'dats': str(library.dats)}), encoding='utf-8',
    )
    library.write('game.gb', synthetic_gb_rom(0))
    library.dat('dat', {'Game': {'game.gb': synthetic_gb_rom(0)}, 'Other': {'other.gb': synthetic_gb_rom(0x80)}})
    return library


@pytest.fixture
def output(tmp_path: Path) -> Path:
    return tmp_path / 'fixdats'


def _run(library: Library, output: Path, *args: object, status: ExitStatus = ExitStatus.SUCCESS, output_format: str = 'json') -> Result:
    '''Run the command with an output directory, checking its exit status.'''
    result = CliRunner().invoke(
        CLI, ('--output-format', output_format, 'dat', 'fixdat', *map(str, args), str(library.roms), str(output)),
    )
    assert result.exit_code == status, result.output
    return result


def _log(result: Result) -> str:
    '''Return the texts of all log messages in one string.'''
    return ' '.join(' '.join(text for _, text in log_messages(result.stderr)).split())


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)))
def test_fixdat(workers: int, library: Library, output: Path, config_home: Path) -> None:
    '''CUJ 1 and 2: a fixdat MUST be written that `dat match` matches a found file with, and none once the file is in place.'''
    (config_home / 'config.yaml').write_text(f'version: 1\nconcurrency:\n  workers: {workers}\n', encoding='utf-8')
    data = json.loads(_run(library, output, '--dat', library.dats).stdout)
    path, = output.iterdir()

    assert list(data) == ['errors', 'dats', 'matched', 'warnings', 'settings', 'stopped']
    assert [(dat['name'], dat['status'], dat['path'], dat['files_missing']) for dat in data['dats']] == [('dat', 'written', str(path), 1)]

    found = library.write('new/found.gb', synthetic_gb_rom(0x80))
    matched = CliRunner().invoke(CLI, ('--output-format', 'json', 'dat', 'match', str(path), str(found)))
    assert [(match['entry'], match['kind']) for match in json.loads(matched.stdout)['matches']] == [('Other', 'EXACT')]
    path.unlink()

    data = json.loads(_run(library, output, '--dat', library.dats).stdout)
    assert [dat['status'] for dat in data['dats']] == ['complete']
    assert list(output.iterdir()) == []


@pytest.mark.parametrize('output_format', ('human', 'yaml'))
def test_output_formats(output_format: str, library: Library, output: Path) -> None:
    '''The summary MUST be written in the selected format, using the configured DATs without an option.'''
    assert 'status: written' in _run(library, output, output_format=output_format).stdout


def test_progress(library: Library, output: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The progress of writing MUST be shown on stderr.'''
    monkeypatch.setattr(command, 'show_progress', lambda _: True)
    result = _run(library, output)
    assert 'Writing fixdats' in result.stderr
    assert json.loads(result.stdout)['dats'][0]['status'] == 'written'


def test_options(library: Library, output: Path) -> None:
    '''The options MUST be passed on.'''
    library.dat('absent', {'Game': {'x': b'x'}, 'Left out': {'y': b'y'}})
    data = json.loads(_run(
        library, output, '--dat', 'default', '--dat-format', 'logiqx-xml', '--skip-absent-dats', '--match-hashes', 'sha1,md5',
        '--no-autopatch', '--raw-fallback', '--exclude-rom-formats', 'unknown-cue', '--exclude-patch-formats', 'ips',
        '--exclude-container-formats', 'rar', '--exclude-dat-formats', 'fdat', '--filter-regex-exclude', 'Left',
    ).stdout)

    assert [(dat['name'], dat['status'], dat['filtered']) for dat in data['dats']] == [('absent', 'skipped', 1), ('dat', 'written', 0)]
    assert [path.suffix for path in output.iterdir()] == ['.dat']
    settings = data['settings']
    assert (settings['dat_format'], settings['skip_absent_dats'], settings['autopatch'], settings['raw_fallback']) == (
        'logiqx-xml', True, False, True,
    )
    assert sorted(settings['match_hashes']) == ['md5', 'sha1']
    assert [settings[f'exclude_{kind}_formats'] for kind in ('rom', 'patch', 'container', 'dat')] == [['unknown-cue'], ['ips'], ['rar'], ['fdat']]


def test_managed_database(library: Library, output: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The DATs of a managed database MUST be used with `--db`, as with `--dat db:ID`.'''
    monkeypatch.setattr(command, 'get_database', lambda db_id: db_id)
    monkeypatch.setattr(command, 'database_collection', lambda database, label: DatabaseCollection.scan(library.dats))
    for args in (('--db', 'test'), ('--dat', 'db:test')):
        data = json.loads(_run(library, output, *args).stdout)
        assert [dat['name'] for dat in data['dats']] == ['dat']
        for path in output.iterdir():
            path.unlink()


def test_statuses(library: Library, output: Path) -> None:
    '''The status MUST be 15 if a file cannot be read, and 10 if no DAT can be checked, with a summary in both cases.'''
    require_permissions(library.roms)
    library.write('locked.gb', b'').chmod(0)
    data = json.loads(_run(library, output, status=ExitStatus.PARTIAL_FAILURE).stdout)
    assert [error['path'] for error in data['errors']] == [str(library.roms / 'locked.gb')]
    assert data['dats'][0]['status'] == 'written'

    (library.dats / 'dat.dat').write_text(
        '<?xml version="1.0"?><datafile><header><name>dat</name></header><game name="Game"><rom name="a" size="1"/></game></datafile>',
        encoding='utf-8',
    )
    result = _run(library, output, status=ExitStatus.NOT_SUPPORTED)
    assert json.loads(result.stdout)['dats'][0]['status'] == 'unchecked'
    assert 'None of the DATs can be checked' in _log(result)


def test_usage_errors(library: Library, output: Path) -> None:
    '''Options that cannot be used MUST be named as they are given.'''
    both = _run(library, output, '--dat', library.dats, '--db', 'test', status=ExitStatus.BAD_ARGUMENTS)
    assert '--dat and --db cannot be used together' in _log(both)
    assert 'OUTPUT: ' in _log(_run(library, library.roms, status=ExitStatus.BAD_ARGUMENTS))
    assert '--match-hashes: ' in _log(_run(
        library, output, '--dat-format', 'logiqx-xml', '--match-hashes', 'blake2b', status=ExitStatus.BAD_ARGUMENTS,
    ))
    assert not output.exists()


def test_damaged_dat(library: Library, output: Path) -> None:
    '''A DAT that cannot be loaded MUST stop the command with status 12.'''
    (library.dats / 'dat.dat').write_text('<?xml version="1.0"?><datafile><game name="cut">', encoding='utf-8')
    assert 'dat.dat' in _log(_run(library, output, status=ExitStatus.BAD_DAT))
    assert not output.exists()


@pytest.mark.parametrize(('error', 'message'), (
    (FileExistsError(errno.EEXIST, 'File exists', 'x.fdat'), 'Output already exists: x.fdat'),
    (OSError(errno.ENOSPC, 'No space left on device'), 'Could not make the fixdats: [Errno 28]'),
))
def test_failures(error: OSError, message: str, library: Library, output: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Errors from reading the source or writing MUST be reported without a traceback.'''
    def fail(*_: object, **__: object) -> None:
        raise error

    monkeypatch.setattr(command, 'run_fixdat', fail)
    result = _run(library, output, status=ExitStatus.BAD_ARGUMENTS)
    assert message in ' '.join(result.stderr.split())
    assert 'Traceback' not in result.stderr


def test_stopped(library: Library, output: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A run that stopped early MUST have the status 1, with a summary that says why.'''
    run = command.run_fixdat

    def stopped(*args: Any, **kwargs: Any) -> FixdatSummary:
        return replace(run(*args, **kwargs), stopped=StopReason.WORKER_LOST)

    monkeypatch.setattr(command, 'run_fixdat', stopped)
    assert json.loads(_run(library, output, status=ExitStatus.BAD_ARGUMENTS).stdout)['stopped'] == 'worker-lost'
