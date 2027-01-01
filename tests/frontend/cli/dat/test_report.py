# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the DAT report command.'''

import csv
import json
import os

from pathlib import Path
from typing import TYPE_CHECKING, cast
lazy import hashlib
lazy import shutil
lazy import zlib

lazy from io import BytesIO
lazy from zipfile import ZipFile

import pytest
import yaml

from click.testing import CliRunner

import frit.frontend.cli._report as shared_module
import frit.frontend.cli.dat.report as report_module

from frit.core.types.exceptions import FRITException
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.frontend._common.scan import ScanOptions
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.util import ExitStatus
lazy from tests.frontend.cli.helpers import log_messages
lazy from tests.frontend.report_library import make_report_library
lazy from tests.helpers import synthetic_gba_rom

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from typing import Any, Final

    from frit.core.dat.collection import FilteredMatches
    from frit.core.dat.match import MatchKind, MatchSubject

FLAGS: Final = ('bios', 'retail', 'unlicensed', 'debug', 'demo', 'beta', 'sample', 'prototype', 'program', 'aftermarket', 'homebrew', 'bad')
NO_FLAGS: Final = dict.fromkeys(FLAGS, 'False')
RETAIL: Final = NO_FLAGS | {'retail': 'True'}
TRIM_COLUMNS: Final = ('stored_size', 'full_size', 'padding_byte')
NOT_TRIMMED: Final = dict.fromkeys(TRIM_COLUMNS, '')


@pytest.fixture
def nes_data(get_test_data: Callable[[str], Path]) -> bytes:
    '''The data of a homebrew NES ROM.'''
    return get_test_data('240pee.nes').read_bytes()


@pytest.fixture
def workers(request: pytest.FixtureRequest, config_home: Path) -> int:
    '''Configure the number of worker processes, which defaults to none.'''
    count = cast('int', getattr(request, 'param', 0))
    (config_home / 'config.yaml').write_text(f'version: 1\nconcurrency:\n  workers: {count}\n', encoding='utf-8')
    return count


def _rom_xml(name: str, data: bytes) -> str:
    '''Return the Logiqx XML element recording a file with the given name and data.'''
    crc = f'{zlib.crc32(data) & 0xFFFF_FFFF:08x}'
    sha1 = hashlib.sha1(data).hexdigest()  # nosec B324
    return f'<rom name="{name}" size="{len(data)}" crc="{crc}" sha1="{sha1}"/>'


def _write_dat(path: Path, name: str, games: tuple[tuple[str, str], ...]) -> Path:
    '''Write a Logiqx XML DAT with the given name and games, given as pairs of names and the XML of their contents.'''
    body = ''.join(f'  <game name="{game}">\n    <description>{game}</description>\n    {content}\n  </game>\n' for game, content in games)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'<?xml version="1.0"?>\n<datafile>\n  <header><name>{name}</name></header>\n{body}</datafile>\n', encoding='utf-8')
    return path


def _invoke(*args: str) -> Any:
    '''Invoke the report command through the top-level group with JSON output, returning the result.'''
    return CliRunner().invoke(CLI, ('--output-format', 'json', 'dat', 'report', *args))


def _summary(result: Any) -> tuple[int, int, int, int]:
    '''Return the matched, ignored, missing, and error counts printed by a successful invocation.'''
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    data = json.loads(result.stdout)
    assert tuple(data) == ('matched', 'ignored', 'filtered', 'filtered_entries', 'missing', 'errors')
    assert (data['filtered'], data['filtered_entries']) == (0, 0)
    return data['matched'], data['ignored'], data['missing'], data['errors']


def _read_csv(path: Path) -> list[dict[str, str]]:
    '''Read a CSV report, checking that it uses the Excel dialect and has the expected header.'''
    assert path.read_bytes().startswith(f'dat,game,status,path,{",".join(FLAGS + TRIM_COLUMNS)}\r\n'.encode())

    with open(path, encoding='utf-8', newline='') as file:
        return list(csv.DictReader(file, dialect='excel'))


@pytest.fixture
def library(nes_data: bytes, tmp_path: Path) -> tuple[Path, Path]:
    '''Create a directory of DATs and a directory of ROMs, returning their paths.

       The `Homebrew` DAT records the NES ROM as `Test Game (World)` and
       holds a prototype that no ROM matches. The `Other` DAT records the
       ROM as `Test Game (World) [BIOS]`. `game.nes` and `sub/copy.nes`
       hold the ROM, and `readme.txt` is not a ROM.'''
    dats = tmp_path / 'dats'
    rom = _rom_xml('game.nes', nes_data)
    _write_dat(dats / 'homebrew.dat', 'Homebrew', (
        ('Test Game (World)', rom),
        ('Lost Game (World) (Proto)', _rom_xml('lost.nes', b'LOST')),
    ))
    _write_dat(dats / 'sub' / 'other.dat', 'Other', (('Test Game (World) [BIOS]', rom),))
    roms = tmp_path / 'roms'
    (roms / 'sub').mkdir(parents=True)
    (roms / 'game.nes').write_bytes(nes_data)
    (roms / 'sub' / 'copy.nes').write_bytes(nes_data)
    (roms / 'readme.txt').write_text('not a ROM', encoding='utf-8')
    return dats, roms


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)), indirect=True)
def test_csv_report(workers: int, library: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The default report MUST be a CSV file in the current directory listing every DAT entry matched by a ROM, collated.'''
    dats, roms = library
    cwd = tmp_path / 'cwd'
    cwd.mkdir()
    monkeypatch.chdir(cwd)

    assert _summary(_invoke(str(dats), str(roms))) == (2, 1, 0, 0)

    copy = os.path.join('sub', 'copy.nes')
    assert _read_csv(cwd / 'frit-dat-report.csv') == [
        {'dat': 'Homebrew', 'game': 'Test Game (World)', 'status': 'EXACT', 'path': 'game.nes'} | RETAIL | NOT_TRIMMED,
        {'dat': 'Homebrew', 'game': 'Test Game (World)', 'status': 'EXACT', 'path': copy} | RETAIL | NOT_TRIMMED,
        {'dat': 'Other', 'game': 'Test Game (World) [BIOS]', 'status': 'EXACT', 'path': 'game.nes'} | RETAIL | NOT_TRIMMED | {'bios': 'True'},
        {'dat': 'Other', 'game': 'Test Game (World) [BIOS]', 'status': 'EXACT', 'path': copy} | RETAIL | NOT_TRIMMED | {'bios': 'True'},
    ]


@pytest.mark.parametrize('report_format', ('yaml', 'json', 'JSON'))
def test_structured_report(report_format: str, workers: int, library: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''YAML and JSON reports MUST hold a top-level array with an object per row keyed by the CSV column names.'''
    dats, roms = library
    (roms / 'sub' / 'copy.nes').unlink()
    monkeypatch.chdir(tmp_path)

    assert _summary(_invoke('--report-format', report_format, str(dats / 'homebrew.dat'), str(roms))) == (1, 1, 0, 0)

    text = (tmp_path / f'frit-dat-report.{report_format.lower()}').read_text(encoding='utf-8')
    data = json.loads(text) if report_format.lower() == 'json' else yaml.safe_load(text)
    assert data == [
        {'dat': 'Homebrew', 'game': 'Test Game (World)', 'status': 'EXACT', 'path': 'game.nes'}
        | {k: v == 'True' for k, v in RETAIL.items()} | dict.fromkeys(TRIM_COLUMNS),
    ]
    assert tuple(data[0]) == report_module.COLUMNS


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)), indirect=True)
def test_missing(workers: int, library: tuple[Path, Path], tmp_path: Path) -> None:
    '''A minimum of MISSING MUST also list, without a path, the entries no ROM matched, collated with the other rows.'''
    dats, roms = library
    output = tmp_path / 'report.csv'

    assert _summary(_invoke('--min-match', 'missing', str(dats), str(roms), str(output))) == (2, 1, 1, 0)

    assert [(row['dat'], row['game'], row['status'], row['path'], row['prototype']) for row in _read_csv(output)] == [
        ('Homebrew', 'Lost Game (World) (Proto)', 'MISSING', '', 'True'),
        ('Homebrew', 'Test Game (World)', 'EXACT', 'game.nes', 'False'),
        ('Homebrew', 'Test Game (World)', 'EXACT', os.path.join('sub', 'copy.nes'), 'False'),
        ('Other', 'Test Game (World) [BIOS]', 'EXACT', 'game.nes', 'False'),
        ('Other', 'Test Game (World) [BIOS]', 'EXACT', os.path.join('sub', 'copy.nes'), 'False'),
    ]


def test_min_match(workers: int, nes_data: bytes, tmp_path: Path) -> None:
    '''ROMs MUST be listed only if they match at least as strongly as the minimum, which is matched ignoring case.'''
    dat = _write_dat(tmp_path / 'test.dat', 'Test', (('Named', _rom_xml('named.nes', b'other data')),))
    roms = tmp_path / 'roms'
    roms.mkdir()
    (roms / 'Named.nes').write_bytes(nes_data)

    assert _summary(_invoke(str(dat), str(roms), str(tmp_path / 'default.csv'))) == (0, 1, 0, 0)
    assert _read_csv(tmp_path / 'default.csv') == []

    assert _summary(_invoke('--min-match', 'name', str(dat), str(roms), str(tmp_path / 'name.csv'))) == (1, 0, 0, 0)
    assert [(row['game'], row['status'], row['path']) for row in _read_csv(tmp_path / 'name.csv')] == [('Named', 'NAME', 'Named.nes')]


def test_strongest_matches(workers: int, nes_data: bytes, tmp_path: Path) -> None:
    '''Only the entries a ROM matches most strongly MUST be listed, and the others MUST be listed as missing.'''
    dat = _write_dat(tmp_path / 'test.dat', 'Test', (
        ('Exact', _rom_xml('exact.nes', nes_data)),
        ('game', _rom_xml('game.nes', b'other data')),
    ))
    roms = tmp_path / 'roms'
    roms.mkdir()
    (roms / 'game.nes').write_bytes(nes_data)
    output = tmp_path / 'report.csv'

    assert _summary(_invoke('--min-match', 'MISSING', str(dat), str(roms), str(output))) == (1, 0, 1, 0)
    assert [(row['game'], row['status'], row['path']) for row in _read_csv(output)] == [('Exact', 'EXACT', 'game.nes'), ('game', 'MISSING', '')]


def test_invalid_min_match(tmp_path: Path) -> None:
    '''Match strengths other than those of DAT matching and MISSING MUST NOT be accepted.'''
    result = _invoke('--min-match', 'FULL_MATCH', str(tmp_path), str(tmp_path), str(tmp_path / 'report.csv'))
    assert result.exit_code == 2
    assert not (tmp_path / 'report.csv').exists()


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)), indirect=True)
def test_archives_and_rom_directories(workers: int, nes_data: bytes, tmp_path: Path) -> None:
    '''Members of archives MUST be matched on their own, and directories that match as ROMs MUST NOT have their contents scanned.'''
    dat = _write_dat(tmp_path / 'test.dat', 'Test', (('Game', _rom_xml('game.nes', nes_data)),))
    roms = tmp_path / 'roms'
    board = roms / 'boards' / 'board'
    board.mkdir(parents=True)
    (roms / 'zips').mkdir()

    for name in ('861m01.k18', '861m02.k16', '861d01.d9'):
        (board / name).write_bytes(name.encode())

    (board / 'game.nes').write_bytes(nes_data)

    with ZipFile(roms / 'zips' / 'games.zip', 'w') as archive:
        archive.writestr('game.nes', nes_data)
        archive.writestr('readme.txt', 'readme')

    output = tmp_path / 'report.csv'

    assert _summary(_invoke(str(dat), str(roms), str(output))) == (2, 1, 0, 0)
    assert [row['path'] for row in _read_csv(output)] == ['boards', os.path.join('zips', 'games.zip', 'game.nes')]


@pytest.mark.parametrize('include_patched', (False, True))
def test_autopatch(workers: int, tmp_path: Path, include_patched: bool) -> None:
    '''A DAT report MUST use only the patched contents unless autopatching is disabled.'''
    original = b'NES\x1a' + bytes((1, 1)) + bytes(10 + 24 * 1024)
    patched = original[:0x20] + b'\xff' + original[0x21:]
    games: tuple[tuple[str, str], ...] = (('Original', _rom_xml('original.nes', original)),)
    if include_patched:
        games += (('Patched', _rom_xml('patched.nes', patched)),)
    dat = _write_dat(tmp_path / 'test.dat', 'Test', games)
    roms = tmp_path / 'roms'
    roms.mkdir()
    (roms / 'game.nes').write_bytes(original)
    (roms / 'game.ips').write_bytes(IPSPatch.generate(BytesIO(original), BytesIO(patched)))

    assert _summary(_invoke(str(dat), str(roms), str(tmp_path / 'on.csv'))) == (int(include_patched), 2 - int(include_patched), 0, 0)
    assert [(row['game'], row['path']) for row in _read_csv(tmp_path / 'on.csv')] == ([('Patched', 'game.nes')] if include_patched else [])

    assert _summary(_invoke('--no-autopatch', str(dat), str(roms), str(tmp_path / 'off.csv'))) == (1, 1, 0, 0)
    assert [(row['game'], row['path']) for row in _read_csv(tmp_path / 'off.csv')] == [('Original', 'game.nes')]


def test_exclude_formats(workers: int, library: tuple[Path, Path], tmp_path: Path) -> None:
    '''Selected DAT formats MUST be the only ones used, and excluded ROM and DAT formats MUST NOT be used.'''
    dats, roms = library

    result = _invoke('--exclude-dat-formats', 'logiqx-xml', str(dats), str(roms), str(tmp_path / 'no-dats.csv'))
    assert _summary(result) == (0, 3, 0, 0)

    result = _invoke('--dat-format', 'clrmamepro-txt', str(dats), str(roms), str(tmp_path / 'other-format.csv'))
    assert _summary(result) == (0, 3, 0, 0)

    result = _invoke('--dat-format', 'logiqx-xml', str(dats), str(roms), str(tmp_path / 'selected.csv'))
    assert _summary(result) == (2, 1, 0, 0)

    with ZipFile(roms / 'games.zip', 'w') as archive:
        archive.writestr('zipped.nes', (roms / 'game.nes').read_bytes())

    result = _invoke('--exclude-container-formats', 'zip', str(dats), str(roms), str(tmp_path / 'no-zip.csv'))
    assert _summary(result) == (2, 2, 0, 0)

    result = _invoke('--exclude-rom-formats', 'nintendo-entertainment-system-nes2.0', str(dats), str(roms), str(tmp_path / 'no-nes2.csv'))
    assert _summary(result) == (3, 1, 0, 0)


def test_no_dats(workers: int, library: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A DAT path without DATs MUST be reported, and every file ignored.'''
    _, roms = library
    empty = tmp_path / 'empty'
    empty.mkdir()
    messages: list[str] = []
    monkeypatch.setattr(report_module._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))

    assert _summary(_invoke(str(empty), str(roms), str(tmp_path / 'report.csv'))) == (0, 3, 0, 0)
    assert messages == [f'No DATs found in {empty}']


def test_bad_dats(workers: int, library: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''DATs that cannot be loaded MUST make the command fail before anything is scanned.'''
    dats, roms = library

    def fail(*args: Any, **kwargs: Any) -> DatabaseCollection:
        raise FRITException('broken')

    messages: list[str] = []
    monkeypatch.setattr(DatabaseCollection, 'scan', fail)
    monkeypatch.setattr(report_module, 'run_scan', lambda *args: pytest.fail('The directory was scanned'))
    monkeypatch.setattr(report_module._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))
    result = _invoke(str(dats), str(roms), str(tmp_path / 'report.csv'))

    assert result.exit_code == ExitStatus.BAD_DAT
    assert messages == [f'Failed to load DATs from {dats}: broken']
    assert not (tmp_path / 'report.csv').exists()


def test_damaged_dat(workers: int, library: tuple[Path, Path], tmp_path: Path) -> None:
    '''A DAT of which only the header can be read MUST be left out with a warning, and MUST NOT cause errors for the ROMs.'''
    dats, roms = library
    other = dats / 'sub' / 'other.dat'
    other.write_text(other.read_text(encoding='utf-8').replace('</datafile>', '<game name="cut">'), encoding='utf-8')
    output = tmp_path / 'report.csv'

    result = _invoke(str(dats), str(roms), str(output))
    assert _summary(result) == (2, 1, 0, 0)
    assert {row['dat'] for row in _read_csv(output)} == {'Homebrew'}
    assert f'Could not load {other} as a ' in result.stderr


def test_errors(workers: int, library: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''ROMs that cannot be processed MUST be counted as errors, reported, and left out of the report.'''
    dats, roms = library
    load_rom = report_module.load_rom

    def fail(path: Path, *args: Any, **kwargs: Any) -> Any:
        if path.name == 'copy.nes':
            raise FRITException('broken')
        return load_rom(path, *args, **kwargs)

    messages: list[str] = []
    monkeypatch.setattr(report_module, 'load_rom', fail)
    monkeypatch.setattr(shared_module._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))
    output = tmp_path / 'report.csv'

    assert _summary(_invoke(str(dats), str(roms), str(output))) == (1, 1, 0, 1)
    assert [row['path'] for row in _read_csv(output)] == ['game.nes', 'game.nes']
    assert messages == [f'Failed to process {roms / "sub" / "copy.nes"}: broken']


def test_error_during_batch_match(
    workers: int, library: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A failure during batch matching MUST be reported for its ROM without losing its siblings.'''
    dats, roms = library
    broken = roms / 'broken.nes'
    broken.write_bytes((roms / 'game.nes').read_bytes())
    original = DatabaseCollection.match_subject_filtered
    sizes: list[int] = []

    def match(self: DatabaseCollection, subject: MatchSubject, /, *, minimum: MatchKind) -> FilteredMatches:
        if subject.rom.path == broken:
            raise FRITException('broken hash')
        return original(self, subject, minimum=minimum)

    original_batch = DatabaseCollection.match_subjects_filtered

    def batch(self: DatabaseCollection, subjects: Sequence[MatchSubject], /, *, minimum: MatchKind) -> tuple[FilteredMatches, ...]:
        sizes.append(len(subjects))
        if any(subject.rom.path == broken for subject in subjects):
            raise FRITException('broken hash')
        return original_batch(self, subjects, minimum=minimum)

    messages: list[str] = []
    monkeypatch.setattr(DatabaseCollection, 'match_subject_filtered', match)
    monkeypatch.setattr(DatabaseCollection, 'match_subjects_filtered', batch)
    monkeypatch.setattr(shared_module._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))
    output = tmp_path / 'report.csv'

    assert _summary(_invoke('--no-raw-fallback', str(dats), str(roms), str(output))) == (2, 1, 0, 1)
    assert 2 in sizes
    assert {row['path'] for row in _read_csv(output)} == {'game.nes', str(Path('sub') / 'copy.nes')}
    assert messages == [f'Failed to process {broken}: broken hash']


def test_scan_batch_worker_collection_and_row_errors(library: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Worker collection failures and row-formatting errors MUST be recorded as per-ROM errors.'''
    from typing import cast

    from frit.core.dat.match import MatchKind as RuntimeMatchKind

    dats, roms = library
    game = roms / 'game.nes'
    options = ScanOptions(
        root=roms, autopatch=False, skip_formats=(), skip_patch_formats=(), skip_container_formats=(),
        patch_limits=cast('Any', None),
    )
    sources = cast('Any', ((dats, None, (), False), ()))

    def fail_collection(*_args: Any, **_kwargs: Any) -> DatabaseCollection:
        raise FRITException('worker dat failure')

    monkeypatch.setattr(report_module, 'worker_collection', fail_collection)
    results = report_module._scan_batch(
        ((game, None),), options=options, sources=sources, minimum=RuntimeMatchKind.EXACT, match_hashes=('sha1',),
        match_headered=True, collection=None,
    )
    assert len(results) == 1
    assert results[0].error is not None and 'worker dat failure' in results[0].error

    monkeypatch.undo()
    collection = DatabaseCollection.scan(dats)
    monkeypatch.setattr(report_module, '_row', lambda *_args: (_ for _ in ()).throw(ValueError('bad row')))
    results = report_module._scan_batch(
        ((game, None),), options=options, sources=sources, minimum=RuntimeMatchKind.EXACT, match_hashes=('sha1',),
        match_headered=True, collection=collection,
    )
    assert len(results) == 1
    assert results[0].error is not None and 'bad row' in results[0].error


def test_existing_output(workers: int, library: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''An existing report MUST NOT be replaced, and a missing output directory MUST be an error, before any DAT is loaded.'''
    dats, roms = library
    existing = tmp_path / 'frit-dat-report.json'
    existing.write_text('keep', encoding='utf-8')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(DatabaseCollection, 'scan', lambda *args, **kwargs: pytest.fail('The DATs were loaded'))

    result = _invoke('--report-format', 'json', str(dats), str(roms))
    assert result.exit_code == ExitStatus.BAD_ARGUMENTS
    assert 'Output already exists' in result.output
    assert existing.read_text(encoding='utf-8') == 'keep'

    result = _invoke(str(dats), str(roms), str(tmp_path / 'missing' / 'report.csv'))
    assert result.exit_code == ExitStatus.BAD_ARGUMENTS
    assert 'Output directory does not exist' in result.output


@pytest.mark.sandbox_unsafe
def test_default_dats(library: tuple[Path, Path], config_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The configured `dats` MUST be used with `default` or when DIRECTORY is the only argument.'''
    dats, roms = library
    (config_home / 'config.yaml').write_text(f'version: 1\ndats: {json.dumps(str(dats))}\n', encoding='utf-8')
    default_roms = tmp_path / 'default'
    escaped = tmp_path / 'escaped'
    shutil.copytree(roms, default_roms)
    shutil.copytree(dats, escaped / 'default')
    monkeypatch.chdir(tmp_path)

    assert _summary(_invoke('default')) == (2, 1, 0, 0)
    assert (tmp_path / 'frit-dat-report.csv').is_file()
    output = tmp_path / 'explicit.csv'
    assert _summary(_invoke('default', 'default', str(output))) == (2, 1, 0, 0)
    assert output.is_file()

    monkeypatch.chdir(escaped)
    assert _summary(_invoke('./default', str(default_roms), 'escaped.csv')) == (2, 1, 0, 0)

    result = _invoke('--default-dats', str(default_roms))
    assert result.exit_code == 2
    assert 'No such option' in result.output


def test_report_unknown_database(library: tuple[Path, Path], tmp_path: Path, database_manager: object) -> None:
    '''A database ID in DATPATH must be known.'''
    _, roms = library
    result = _invoke('db:missing', str(roms), str(tmp_path / 'report.csv'))
    assert result.exit_code == ExitStatus.BAD_DAT
    assert "Unknown database 'missing'" in result.stderr


def test_default_dats_unconfigured(library: tuple[Path, Path], config_home: Path) -> None:
    '''Without a configured `dats` path, the configured DATs MUST NOT be used.'''
    _dats, roms = library
    (config_home / 'config.yaml').write_text('version: 1\n', encoding='utf-8')
    result = _invoke(str(roms))
    assert result.exit_code == ExitStatus.BAD_ARGUMENTS


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)), indirect=True)
def test_filtered(workers: int, library: tuple[Path, Path], tmp_path: Path) -> None:
    '''The ROM filtering options MUST select the entries matched against and listed as missing, and be counted.'''
    dats, roms = library
    output = tmp_path / 'report.csv'
    result = _invoke('--no-bios', '--min-match', 'missing', str(dats), str(roms), str(output))

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert json.loads(result.stdout) == {'matched': 2, 'ignored': 1, 'filtered': 0, 'filtered_entries': 1, 'missing': 1, 'errors': 0}
    assert {(row['dat'], row['game'], row['status']) for row in _read_csv(output)} == {
        ('Homebrew', 'Lost Game (World) (Proto)', 'MISSING'),
        ('Homebrew', 'Test Game (World)', 'EXACT'),
    }

    output.unlink()
    result = _invoke('-X', '/^test game/i', '--only-retail', '--min-match', 'missing', str(dats), str(roms), str(output))

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert json.loads(result.stdout) == {'matched': 0, 'ignored': 1, 'filtered': 2, 'filtered_entries': 3, 'missing': 0, 'errors': 0}
    assert _read_csv(output) == []


def test_filtered_regex_file(workers: int, library: tuple[Path, Path], tmp_path: Path) -> None:
    '''A value of a regular expression option naming an existing file MUST be read as one pattern per line.'''
    dats, roms = library
    patterns = tmp_path / 'patterns.txt'
    patterns.write_text('^Nothing\n\n/\\[bios\\]/i\n', encoding='utf-8')
    output = tmp_path / 'report.csv'
    result = _invoke('-x', str(patterns), str(dats), str(roms), str(output))

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert {row['dat'] for row in _read_csv(output)} == {'Other'}
    assert json.loads(result.stdout)['filtered_entries'] == 2


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)), indirect=True)
def test_recorded_output(workers: int, tmp_path: Path) -> None:
    '''The full output for the report library MUST be as recorded.'''
    library = make_report_library(tmp_path / 'library')
    output = tmp_path / 'report.json'
    result = _invoke('--no-raw-fallback', '--report-format', 'json', '--min-match', 'missing', str(library.dat), str(library.roms), str(output))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    library.check('cli-dat', {
        'errors': sorted(message for _, message in log_messages(result.stderr)),
        'rows': json.loads(output.read_text(encoding='utf-8')),
        'summary': json.loads(result.stdout),
    }, concurrent=workers > 0)


def test_trimmed(workers: int, tmp_path: Path) -> None:
    '''A trimmed ROM MUST be listed with its size, that of the full dump, and the padding byte.'''
    data = synthetic_gba_rom(1024)
    roms, output = tmp_path / 'roms', tmp_path / 'report.csv'
    roms.mkdir()
    (roms / 'game.gba').write_bytes(data)
    dat = _write_dat(tmp_path / 'test.dat', 'Test', (('Full', _rom_xml('game.gba', data.ljust(0x20000, b'\xff'))),))

    assert _summary(_invoke(str(dat), str(roms), str(output))) == (1, 0, 0, 0)
    assert _read_csv(output) == [
        {'dat': 'Test', 'game': 'Full', 'status': 'DERIVED', 'path': 'game.gba'} | RETAIL
        | {'stored_size': '1024', 'full_size': str(0x20000), 'padding_byte': '255'},
    ]


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)), indirect=True)
def test_match_hashes(workers: int, nes_data: bytes, tmp_path: Path) -> None:
    '''The selected hashes MUST be used by every process, and DATs recording none of them MUST be named on stderr.'''
    dats, roms = tmp_path / 'dats', tmp_path / 'roms'
    roms.mkdir()
    (roms / 'game.nes').write_bytes(nes_data)
    file = f'<rom name="g.nes" size="{len(nes_data)}" sha1="{"0" * 40}"'
    _write_dat(dats / 'a.dat', 'Both', (('Game', f'{file} crc="{zlib.crc32(nes_data):08x}"/>'),))
    _write_dat(dats / 'b.dat', 'Only SHA1', (('Other', f'{file}/>'),))

    default = _invoke(str(dats), str(roms), str(tmp_path / 'default.csv'))
    assert _summary(default) == (0, 1, 0, 0)
    assert 'none of the hashes' not in default.stderr

    selected = _invoke('--match-hashes', 'crc32', str(dats), str(roms), str(tmp_path / 'selected.csv'))
    assert _summary(selected) == (1, 0, 0, 0)
    assert [(row['dat'], row['game']) for row in _read_csv(tmp_path / 'selected.csv')] == [('Both', 'Game')]
    assert 'Only SHA1 records none of the hashes selected for matching (crc32)' in selected.stderr
    assert 'Both records' not in selected.stderr


@pytest.mark.sandbox_unsafe
def test_report_raw_file(tmp_path: Path) -> None:
    '''DAT reports MUST include raw matches by default and omit them when disabled.'''
    roms = tmp_path / 'roms'
    roms.mkdir()
    (roms / 'data').write_bytes(b'raw data')
    dat = _write_dat(tmp_path / 'raw.dat', 'Raw data', (('Raw game', f'<rom name="data" size="8" crc="{zlib.crc32(b"raw data"):08x}"/>'),))
    output = tmp_path / 'report.csv'
    assert _summary(_invoke(str(dat), str(roms), str(output))) == (1, 0, 0, 0)
    assert _read_csv(output)[0]['game'] == 'Raw game'
    assert _summary(_invoke('--no-raw-fallback', str(dat), str(roms), str(tmp_path / 'disabled.csv'))) == (0, 1, 0, 0)
