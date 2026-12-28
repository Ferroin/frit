# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the DAT generation command.'''

import errno
import json

from typing import TYPE_CHECKING

import pytest

lazy from click.testing import CliRunner

from frit.frontend.cli.util import ExitStatus
lazy from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.frontend._common import generate as common
lazy from frit.frontend._common.write import StopReason
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.dat import generate as command
lazy from tests.frontend.cli.helpers import log_messages
lazy from tests.frontend.rom_library import Library
lazy from tests.helpers import synthetic_gb_rom, synthetic_sms_rom

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any

    from click.testing import Result

    from frit.core.dat.base import FileDatabase


@pytest.fixture
def library(tmp_path: Path, config_home: Path) -> Library:
    '''A library with one ROM, `game.gb`.'''
    library = Library(tmp_path)
    (config_home / 'config.yaml').write_text('version: 1\nconcurrency:\n  workers: 0\n', encoding='utf-8')
    library.write('game.gb', synthetic_gb_rom(0))
    return library


@pytest.fixture
def output(tmp_path: Path) -> Path:
    return tmp_path / 'out.dat'


def _invoke(library: Library, *args: object, status: ExitStatus = ExitStatus.SUCCESS, output_format: str = 'json') -> Result:
    '''Run the command, checking its exit status.'''
    result = CliRunner().invoke(CLI, ('--output-format', output_format, 'dat', 'generate', str(library.roms), *map(str, args)))
    assert result.exit_code == status, result.output
    return result


def _log(stderr: str) -> str:
    '''Return the texts of all log messages in one string.'''
    return '\n'.join(text for _, text in log_messages(stderr))


def _load(path: Path) -> FileDatabase:
    (fmt, _), *_ = DATABASE_REGISTRY.detect_format(path)
    return fmt(path)


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)))
def test_generate(workers: int, library: Library, output: Path, config_home: Path) -> None:
    '''CUJ 1: a DAT MUST be written that `dat match` matches the ROMs of the source with.'''
    (config_home / 'config.yaml').write_text(f'version: 1\nconcurrency:\n  workers: {workers}\n', encoding='utf-8')
    library.zip('pack.zip', {'other.sms': synthetic_sms_rom()})
    data = json.loads(_invoke(library, output, '--name', 'Mine', '--author', 'Me').stdout)

    assert (data['entries'], data['reports'][0]['name'], data['reports'][0]['format']) == (2, 'Mine', 'fdat')
    assert list(data)[:3] == ['errors', 'left_out', 'entries']
    database = _load(output)
    assert (database.metadata.description, database.metadata.author) == ('Mine', 'Me')
    assert [entry.name for entry in database] == ['game', 'other']

    for path in ('game.gb', 'pack.zip/other.sms'):
        result = CliRunner().invoke(CLI, ('--output-format', 'json', 'dat', 'match', str(output), str(library.roms / path)))
        assert json.loads(result.stdout)['matches'][0]['kind'] == 'EXACT'


@pytest.mark.parametrize('output_format', ('human', 'yaml'))
def test_output_formats(output_format: str, library: Library, output: Path) -> None:
    '''The summary MUST be written in the selected format.'''
    assert 'entries: 1' in _invoke(library, output, output_format=output_format).stdout


def test_progress(library: Library, output: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The progress of each phase MUST be shown on stderr.'''
    monkeypatch.setattr(command, 'show_progress', lambda _: True)
    result = _invoke(library, output)
    assert all(text in result.stderr for text in ('Hashing ROMs', 'Writing DATs'))
    assert json.loads(result.stdout)['entries'] == 1


def test_options(library: Library, output: Path) -> None:
    '''The options MUST be passed on, with lists of extensions divided at commas.'''
    library.write('other.sms', synthetic_sms_rom())
    library.write('raw.xyz', b'?')
    data = json.loads(_invoke(
        library, output, '--dat-format', 'logiqx-xml', '--hashes', 'crc32,sha1', '--include-extensions', '.gb, SMS', '--include-extensions',
        'xyz', '--exclude-extensions', 'sms', '--filter-regex', 'game|raw', '--raw-fallback', '--no-autopatch', '--exclude-rom-formats',
        'unknown-cue', '--version', '1', '--date', '2026', '--homepage', 'h', '--url', 'u', '--comment', 'c', '--category', 'k', '--strict',
    ).stdout)
    assert data['settings'] == {
        'dat_format': 'logiqx-xml', 'hashes': ['sha1', 'crc32'], 'archives': 'contents', 'form': 'stored', 'split_by_platform': False,
        'include_extensions': ['.gb', '.sms', '.xyz'], 'exclude_extensions': ['.sms'], 'autopatch': False, 'raw_fallback': True,
        'exclude_rom_formats': ['unknown-cue'], 'exclude_patch_formats': [], 'exclude_container_formats': [],
    }
    assert data['match_options'] == {'autopatch': False, 'raw_fallback': True, 'exclude_rom_formats': ['unknown-cue']}
    assert (data['skipped'], [entry.name for entry in _load(output)]) == ({'filtered': 1}, ['game', 'raw'])


def test_split(library: Library, tmp_path: Path) -> None:
    '''With `--split-by-platform`, the DATs MUST be written to a new directory.'''
    library.write('other.sms', synthetic_sms_rom())
    data = json.loads(_invoke(library, tmp_path / 'dats', '--split-by-platform', '--name', 'N').stdout)
    assert len(data['reports']) == len(list((tmp_path / 'dats').glob('N - *.fdat'))) == 2


def test_canonical_form(library: Library, output: Path) -> None:
    '''With `--form canonical`, headers MUST be left out, which MUST NOT be combined with `--archives files`.'''
    body = bytes(0x6000)
    library.write('nes.nes', b'NES\x1a\1\1' + bytes(10) + body)
    data = json.loads(_invoke(library, output, '--form', 'canonical', '--include-extensions', 'nes').stdout)
    assert (data['settings']['form'], data['stored_instead']) == ('canonical', [])
    assert [(item.name, item.size) for entry in _load(output) for item in entry.items] == [('nes.nes', len(body))]

    result = CliRunner().invoke(CLI, ('dat', 'generate', '--form', 'canonical', '--archives', 'files', str(library.roms), str(output) + '2'))
    assert result.exit_code == 1
    assert '--archives and --form' in ' '.join(result.stderr.split())


def test_archives(library: Library, output: Path) -> None:
    '''With `--archives files`, archives MUST be listed as files, and MUST match with the options in the summary.'''
    pack = library.zip('pack.zip', {'other.sms': synthetic_sms_rom()})
    data = json.loads(_invoke(library, output, '--archives', 'files').stdout)
    assert (data['entries'], data['settings']['archives']) == (2, 'files')
    assert data['match_options'] == {'exclude_container_formats': ['zip'], 'raw_fallback': True}
    assert [[item.name for item in entry.items] for entry in _load(output)] == [['game.gb'], ['pack.zip']]

    result = CliRunner().invoke(CLI, (
        '--output-format', 'json', 'dat', 'match', '--exclude-container-formats', 'zip', '--raw-fallback', str(output), str(pack),
    ))
    assert json.loads(result.stdout)['matches'][0]['kind'] == 'EXACT'


def test_partial_failure(library: Library, output: Path) -> None:
    '''The exit status MUST tell that something is missing from the DAT, and the log what it is.'''
    library.write('disc.cue', b'FILE "gone.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n')
    result = _invoke(library, output, status=ExitStatus.PARTIAL_FAILURE)
    assert [game['name'] for game in json.loads(result.stdout)['left_out']] == ['disc']
    log = _log(result.stderr)
    assert 'Left out disc' in log and 'gone.bin' in log
    assert output.exists()


def test_failed_hash(library: Library, output: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A ROM that cannot be hashed MUST be logged at once.'''
    monkeypatch.setattr(common, 'describe_views', lambda *_: ())
    assert 'Failed to process' in _log(_invoke(library, output, status=ExitStatus.AUTODETECTION_FAILED).stderr)


def test_nothing_to_list(library: Library, output: Path) -> None:
    '''Without anything to list, there MUST be a summary, but no DAT.'''
    data = json.loads(_invoke(library, output, '--include-extensions', 'xyz', status=ExitStatus.AUTODETECTION_FAILED).stdout)
    assert (data['entries'], data['skipped'], output.exists()) == (0, {'filtered': 1}, False)


@pytest.mark.parametrize(('args', 'message'), (
    (('--dat-format', 'openmsx-xml'), 'cannot be written'),
    (('--flags', 'gone'), 'gone'),
    (('--hashes', 'gone'), 'gone'),
    (('--no-device',), 'No such option'),
    (('--filter-category', 'x'), 'No such option'),
))
def test_usage_errors(args: tuple[str, ...], message: str, library: Library, output: Path) -> None:
    '''Invalid options MUST be usage errors.'''
    result = CliRunner().invoke(CLI, ('dat', 'generate', *args, str(library.roms), str(output)))
    assert result.exit_code == 2
    assert message in result.stderr
    assert not output.exists()


def test_existing_output(library: Library, output: Path) -> None:
    '''An existing file MUST NOT be replaced.'''
    output.write_bytes(b'')
    assert 'already exists' in _log(_invoke(library, output, status=ExitStatus.BAD_ARGUMENTS).stderr)
    assert output.read_bytes() == b''


def test_format_that_cannot_hold_hashes(library: Library, output: Path) -> None:
    '''The message MUST name the option.'''
    result = _invoke(library, output, '--dat-format', 'logiqx-xml', '--hashes', 'sha512', status=ExitStatus.BAD_ARGUMENTS)
    assert '--hashes: logiqx-xml' in _log(result.stderr)


def test_strict(library: Library, output: Path) -> None:
    '''With `--strict`, the data that would be lost MUST be logged, and nothing written.'''
    options = ('--dat-format', 'logiqx-xml', '--name', 'Bad \x01')
    assert 'no DAT was written' in _log(_invoke(library, output, *options, '--strict', status=ExitStatus.NOT_SUPPORTED).stderr)
    assert not output.exists()
    _invoke(library, output, *options)


@pytest.mark.parametrize(('error', 'message'), (
    (FileExistsError(errno.EEXIST, 'File exists', 'out.dat'), 'Output already exists: out.dat'),
    (OSError(errno.ENOSPC, 'No space left on device'), 'Could not generate the DAT'),
))
def test_write_errors(
    error: OSError, message: str, library: Library, output: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Errors while writing MUST be reported without a traceback.'''
    def fail(*_: Any, **__: Any) -> None:
        raise error

    monkeypatch.setattr(common, 'convert_database', fail)
    assert message in _log(_invoke(library, output, status=ExitStatus.BAD_ARGUMENTS).stderr)


def test_stopped(library: Library, output: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A run that is stopped MUST be an error with a summary.'''
    monkeypatch.setattr(command, 'run_generate', lambda *_, **__: common.GenerateSummary(stopped=StopReason.WORKER_LOST))
    assert json.loads(_invoke(library, output, status=ExitStatus.BAD_ARGUMENTS).stdout)['stopped'] == 'worker-lost'
