# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the ROM report command.'''

import csv
import json
import os

from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
lazy from io import BytesIO
lazy from zipfile import ZipFile

import pytest
import yaml

from click.testing import CliRunner

import frit.frontend.cli.rom.report as report_module

from frit.core.types.exceptions import FRITException
from frit.core.types.format import FormatMatch
lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.core.formats.nintendo.nes import iNES
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.util import ExitStatus

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Any, Final

    from frit.core.rom.base import ROM

NES_FORMATS: Final = 'nintendo-entertainment-system-nes2.0:nintendo-entertainment-system-ines'
ARCADE_NAMES: Final = ('861m01.k18', '861m02.k16', '861d01.d9')


@pytest.fixture
def nes_data(get_test_data: Callable[[str], Path]) -> bytes:
    '''The data of a homebrew NES ROM that matches both the iNES and NES 2.0 formats.'''
    return get_test_data('240pee.nes').read_bytes()


@pytest.fixture
def workers(request: pytest.FixtureRequest, config_home: Path) -> int:
    '''Configure the number of worker processes, which defaults to none.'''
    count = cast('int', getattr(request, 'param', 0))
    (config_home / 'config.yaml').write_text(f'version: 0\nconcurrency:\n  workers: {count}\n', encoding='utf-8')
    return count


def _invoke(*args: str) -> Any:
    '''Invoke the report command through the top-level group with JSON output, returning the result.'''
    return CliRunner().invoke(CLI, ('--output-format', 'json', 'rom', 'report', *args))


def _summary(result: Any) -> tuple[int, int, int]:
    '''Return the matched, ignored, and error counts printed by a successful invocation.'''
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    data = json.loads(result.stdout)
    return data['matched'], data['ignored'], data['errors']


def _read_csv(path: Path) -> list[dict[str, str]]:
    '''Read a CSV report, checking that it uses the Excel dialect and has the expected header.'''
    raw = path.read_bytes()
    assert raw.startswith(b'path,match,formats,autopatched,media,size,crc32,md5,sha1,sha256,retroachievements_hash,libretro_id\r\n')

    with open(path, encoding='utf-8', newline='') as file:
        return list(csv.DictReader(file, dialect='excel'))


@pytest.mark.parametrize('workers', (0, 2), indirect=True)
def test_csv_report(workers: int, nes_data: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The default report MUST be a CSV file in the current directory listing every ROM under the directory.'''
    roms = tmp_path / 'roms'
    (roms / 'sub' / 'deeper').mkdir(parents=True)
    (roms / 'game.nes').write_bytes(nes_data)
    (roms / 'sub' / 'deeper' / 'other.nes').write_bytes(nes_data)
    (roms / 'readme.txt').write_text('not a ROM', encoding='utf-8')
    cwd = tmp_path / 'cwd'
    cwd.mkdir()
    monkeypatch.chdir(cwd)

    assert _summary(_invoke(str(roms))) == (2, 1, 0)

    rows = _read_csv(cwd / 'frit-rom-report.csv')
    rom = iNES(roms / 'game.nes', autopatch=False)
    expected = {
        'path': 'game.nes',
        'match': 'FULL_MATCH',
        'formats': NES_FORMATS,
        'autopatched': 'False',
        'media': str(rom.media),
        'size': str(len(nes_data)),
        'crc32': rom.hashes['crc32'],
        'md5': rom.hashes['md5'],
        'sha1': rom.hashes['sha1'],
        'sha256': rom.hashes['sha256'],
        'retroachievements_hash': rom.hashes['retroachievements_hash'],
        'libretro_id': rom.hashes['libretro_crc'],
    }
    assert rows == [expected, expected | {'path': os.path.join('sub', 'deeper', 'other.nes')}]


@pytest.mark.parametrize('report_format', ('yaml', 'json', 'JSON'))
def test_structured_report(report_format: str, workers: int, nes_data: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''YAML and JSON reports MUST hold a top-level array with an object per ROM keyed by the CSV column names.'''
    roms = tmp_path / 'roms'
    roms.mkdir()
    (roms / 'game.nes').write_bytes(nes_data)
    monkeypatch.chdir(tmp_path)

    assert _summary(_invoke('--report-format', report_format, str(roms))) == (1, 0, 0)

    text = (tmp_path / f'frit-rom-report.{report_format.lower()}').read_text(encoding='utf-8')
    data = json.loads(text) if report_format.lower() == 'json' else yaml.safe_load(text)
    assert isinstance(data, list) and len(data) == 1
    assert tuple(data[0]) == report_module.COLUMNS
    assert data[0]['path'] == 'game.nes'
    assert data[0]['autopatched'] is False
    assert data[0]['size'] == len(nes_data)
    assert data[0]['crc32'] == iNES(roms / 'game.nes', autopatch=False).hashes['crc32']


def test_empty_report(workers: int, tmp_path: Path) -> None:
    '''A directory without ROMs MUST produce a report without ROMs.'''
    roms = tmp_path / 'roms'
    roms.mkdir()
    output = tmp_path / 'report.json'

    assert _summary(_invoke('--report-format', 'json', str(roms), str(output))) == (0, 0, 0)
    assert json.loads(output.read_text(encoding='utf-8')) == []


def test_min_match(workers: int, nes_data: bytes, tmp_path: Path) -> None:
    '''Files MUST be listed only if their best match is at least the minimum match level, which is matched ignoring case.'''
    roms = tmp_path / 'roms'
    (roms / 'sub').mkdir(parents=True)
    (roms / 'game.nes').write_bytes(nes_data)
    (roms / 'sub' / 'game.bin').write_bytes(bytes(0x4000))

    assert _summary(_invoke(str(roms), str(tmp_path / 'default.csv'))) == (2, 0, 0)
    assert [row['match'] for row in _read_csv(tmp_path / 'default.csv')] == ['FULL_MATCH', 'POSSIBLE_MATCH']

    assert _summary(_invoke('--min-match', 'full_match', str(roms), str(tmp_path / 'full.csv'))) == (1, 1, 0)
    assert [row['path'] for row in _read_csv(tmp_path / 'full.csv')] == ['game.nes']


def test_min_match_below_possible(workers: int, tmp_path: Path) -> None:
    '''Directories and archives MUST still be scanned when the minimum match level is below POSSIBLE_MATCH.'''
    roms = tmp_path / 'roms'
    (roms / 'sub').mkdir(parents=True)
    (roms / 'sub' / 'notes.txt').write_text('notes', encoding='utf-8')

    with ZipFile(roms / 'docs.zip', 'w') as archive:
        archive.writestr('readme.txt', 'readme')

    output = tmp_path / 'report.json'
    result = _invoke('--report-format', 'json', '--min-match', 'NO_MATCH', str(roms), str(output))

    assert _summary(result) == (2, 0, 0)
    data = json.loads(output.read_text(encoding='utf-8'))
    assert [(row['path'], row['match']) for row in data] == [
        (os.path.join('docs.zip', 'readme.txt'), 'NO_MATCH'),
        (os.path.join('sub', 'notes.txt'), 'NO_MATCH'),
    ]


def test_invalid_min_match(tmp_path: Path) -> None:
    '''UNDETECTABLE MUST NOT be accepted as a minimum match level.'''
    result = _invoke('--min-match', 'UNDETECTABLE', str(tmp_path), str(tmp_path / 'report.csv'))
    assert result.exit_code == 2
    assert not (tmp_path / 'report.csv').exists()


@pytest.mark.parametrize('workers', (0, 2), indirect=True)
def test_archives(workers: int, nes_data: bytes, tmp_path: Path) -> None:
    '''Archives MUST be listed as one ROM only if they match a multi-file format, and every member of other archives MUST be scanned.'''
    roms = tmp_path / 'roms'
    roms.mkdir()

    with ZipFile(roms / 'games.zip', 'w') as archive:
        archive.writestr('game.nes', nes_data)
        archive.writestr('more/other.nes', nes_data)
        archive.writestr('readme.txt', 'readme')

    with ZipFile(roms / 'board.zip', 'w') as archive:
        for name in ARCADE_NAMES:
            archive.writestr(name, name.encode())

    with ZipFile(roms / 'collection.zip', 'w') as archive:
        archive.writestr('docs/readme.txt', 'readme')
        archive.writestr('docs/manual.txt', 'manual')

    output = tmp_path / 'report.csv'

    assert _summary(_invoke(str(roms), str(output))) == (3, 3, 0)
    assert [(row['path'], row['formats']) for row in _read_csv(output)] == [
        ('board.zip', 'arcade'),
        (os.path.join('games.zip', 'game.nes'), NES_FORMATS),
        (os.path.join('games.zip', 'more', 'other.nes'), NES_FORMATS),
    ]


def test_rom_directory(workers: int, nes_data: bytes, tmp_path: Path) -> None:
    '''Directories that match as ROMs MUST be listed as one ROM without scanning their contents.'''
    roms = tmp_path / 'roms'

    for board in ('board1', 'board2'):
        (roms / board).mkdir(parents=True)

        for name in ARCADE_NAMES:
            (roms / board / name).write_bytes(name.encode())

    (roms / 'board1' / 'game.nes').write_bytes(nes_data)
    output = tmp_path / 'report.json'

    assert _summary(_invoke('--report-format', 'json', str(roms), str(output))) == (2, 0, 0)
    data = json.loads(output.read_text(encoding='utf-8'))
    assert [(row['path'], row['match'], row['formats'], row['size']) for row in data] == [
        ('board1', 'HEURISTIC_MATCH', 'arcade', None),
        ('board2', 'HEURISTIC_MATCH', 'arcade', None),
    ]


def test_root_is_rom(workers: int, tmp_path: Path) -> None:
    '''A directory that matches as a ROM itself MUST be listed as one ROM with the path `.`.'''
    for name in ARCADE_NAMES:
        (tmp_path / name).write_bytes(name.encode())

    output = tmp_path.parent / f'{tmp_path.name}.csv'

    assert _summary(_invoke(str(tmp_path), str(output))) == (1, 0, 0)
    assert [row['path'] for row in _read_csv(output)] == ['.']


def test_autopatched(workers: int, nes_data: bytes, tmp_path: Path) -> None:
    '''ROMs MUST be reported as autopatched only when autopatching applied patches to them.'''
    roms = tmp_path / 'roms'
    roms.mkdir()
    patched = bytearray(nes_data)
    patched[0x20] ^= 0xFF
    (roms / 'game.nes').write_bytes(nes_data)
    (roms / 'game.ips').write_bytes(IPSPatch.generate(BytesIO(nes_data), BytesIO(bytes(patched))))
    (roms / 'plain.nes').write_bytes(nes_data)

    assert _summary(_invoke(str(roms), str(tmp_path / 'on.csv'))) == (2, 1, 0)
    rows = {row['path']: row for row in _read_csv(tmp_path / 'on.csv')}
    assert (rows['game.nes']['autopatched'], rows['plain.nes']['autopatched']) == ('True', 'False')
    assert rows['game.nes']['sha1'] != rows['plain.nes']['sha1']

    assert _summary(_invoke('--no-autopatch', str(roms), str(tmp_path / 'off.csv'))) == (2, 1, 0)
    rows = {row['path']: row for row in _read_csv(tmp_path / 'off.csv')}
    assert rows['game.nes']['autopatched'] == 'False'
    assert rows['game.nes']['sha1'] == rows['plain.nes']['sha1']


def test_exclude_formats(workers: int, nes_data: bytes, tmp_path: Path) -> None:
    '''Excluded ROM and container formats MUST NOT be used.'''
    roms = tmp_path / 'roms'
    roms.mkdir()
    (roms / 'game.nes').write_bytes(nes_data)

    with ZipFile(roms / 'game.zip', 'w') as archive:
        archive.writestr('game.nes', nes_data)

    output = tmp_path / 'report.csv'
    result = _invoke(
        '--exclude-rom-formats', 'nintendo-entertainment-system-nes2.0',
        '--exclude-container-formats', 'zip',
        str(roms), str(output),
    )

    assert _summary(result) == (1, 1, 0)
    assert [(row['path'], row['formats']) for row in _read_csv(output)] == [('game.nes', 'nintendo-entertainment-system-ines')]


def test_errors(workers: int, nes_data: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''ROMs that cannot be processed MUST be counted as errors, reported, and left out of the report.'''
    roms = tmp_path / 'roms'
    roms.mkdir()
    (roms / 'bad.nes').write_bytes(nes_data)
    (roms / 'good.nes').write_bytes(nes_data)
    describe = report_module._describe

    def fail(path: Path, *args: Any) -> report_module._Row:
        if path.name == 'bad.nes':
            raise FRITException('broken')
        return describe(path, *args)

    messages: list[str] = []
    monkeypatch.setattr(report_module, '_describe', fail)
    monkeypatch.setattr(report_module, 'log_message', lambda log, level, msg: messages.append(msg))
    output = tmp_path / 'report.csv'

    assert _summary(_invoke(str(roms), str(output))) == (1, 0, 1)
    assert [row['path'] for row in _read_csv(output)] == ['good.nes']
    assert messages == [f'Failed to process {roms / "bad.nes"}: broken']


@pytest.mark.skipif(not hasattr(os, 'mkfifo'), reason='Named pipes are not supported on this platform.')
def test_special_files_skipped(workers: int, nes_data: bytes, tmp_path: Path) -> None:
    '''Special files MUST NOT be opened or counted.'''
    roms = tmp_path / 'roms'
    roms.mkdir()
    (roms / 'game.nes').write_bytes(nes_data)
    os.mkfifo(roms / 'pipe.nes')

    assert _summary(_invoke(str(roms), str(tmp_path / 'report.csv'))) == (1, 0, 0)


def test_symlink_loop(workers: int, nes_data: bytes, tmp_path: Path) -> None:
    '''Directories already scanned through another path MUST NOT be scanned again.'''
    roms = tmp_path / 'roms'
    (roms / 'sub').mkdir(parents=True)
    (roms / 'sub' / 'game.nes').write_bytes(nes_data)

    try:
        (roms / 'sub' / 'loop').symlink_to(roms, target_is_directory=True)
    except OSError:
        pytest.skip('Symbolic links cannot be created on this system.')

    output = tmp_path / 'report.csv'

    assert _summary(_invoke(str(roms), str(output))) == (1, 0, 0)
    assert [row['path'] for row in _read_csv(output)] == [os.path.join('sub', 'game.nes')]


def test_existing_output(workers: int, nes_data: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''An existing report MUST NOT be replaced, and a missing output directory MUST be an error, before anything is scanned.'''
    roms = tmp_path / 'roms'
    roms.mkdir()
    (roms / 'game.nes').write_bytes(nes_data)
    existing = tmp_path / 'frit-rom-report.json'
    existing.write_text('keep', encoding='utf-8')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(report_module, '_run', lambda *args: pytest.fail('The directory was scanned'))

    result = _invoke('--report-format', 'json', str(roms))
    assert result.exit_code == ExitStatus.BAD_ARGUMENTS
    assert 'Output already exists' in result.output
    assert existing.read_text(encoding='utf-8') == 'keep'

    result = _invoke(str(roms), str(tmp_path / 'missing' / 'report.csv'))
    assert result.exit_code == ExitStatus.BAD_ARGUMENTS
    assert 'Output directory does not exist' in result.output


def _fake_format(fmt_id: str, priority: int, fallback: bool = False) -> type[ROM]:
    '''Return a stand-in for a ROM format with the given ID and fallback flag, registered with the given priority.'''
    return cast('type[ROM]', SimpleNamespace(META=SimpleNamespace(id=fmt_id, fallback=fallback), priority=priority))


@pytest.mark.parametrize('results, expected_level, expected_ids', (
    ((), None, ()),
    ((('a', 1, False, FormatMatch.UNDETECTABLE),), None, ()),
    (
        (('a', 2, False, FormatMatch.FULL_MATCH), ('b', 1, False, FormatMatch.FULL_MATCH), ('c', 0, False, FormatMatch.STRUCTURE_MATCH)),
        FormatMatch.FULL_MATCH, ('b', 'a'),
    ),
    (
        (('a', 1, False, FormatMatch.POSSIBLE_MATCH), ('f', 0, True, FormatMatch.FULL_MATCH)),
        FormatMatch.POSSIBLE_MATCH, ('a',),
    ),
    (
        (('a', 1, False, FormatMatch.NO_MATCH), ('f', 0, True, FormatMatch.EXTENSION_MATCH)),
        FormatMatch.EXTENSION_MATCH, ('f',),
    ),
    (
        (('a', 1, False, FormatMatch.NO_MATCH), ('f', 0, True, FormatMatch.NO_MATCH)),
        FormatMatch.NO_MATCH, ('f', 'a'),
    ),
    ((('f', 0, True, FormatMatch.INVALID),), FormatMatch.INVALID, ('f',)),
))
def test_best_formats(
    results: tuple[tuple[str, int, bool, FormatMatch], ...],
    expected_level: FormatMatch | None,
    expected_ids: tuple[str, ...],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''The best formats MUST be those tied for the best match, ordered by priority, with fallbacks used as in autodetection.'''
    formats = {fmt_id: _fake_format(fmt_id, priority, fallback) for fmt_id, priority, fallback, _ in results}
    monkeypatch.setattr(report_module, 'FORMAT_REGISTRY', SimpleNamespace(priority=lambda x: x.priority))
    level, best = report_module._best_formats(tuple((formats[fmt_id], match) for fmt_id, _, _, match in results))

    assert level == expected_level
    assert tuple(f.META.id for f in best) == expected_ids


def test_describe_tries_formats(nes_data: bytes, tmp_path: Path) -> None:
    '''Each tied format MUST be tried in order, and the first error MUST be raised if none can load the ROM.'''
    path = tmp_path / 'game.nes'
    path.write_bytes(nes_data)
    options = report_module._Options(
        root=tmp_path,
        min_match=FormatMatch.POSSIBLE_MATCH,
        autopatch=False,
        skip_formats=(),
        skip_patch_formats=(),
        skip_container_formats=(),
        patch_limits=report_module.get_config().limits.patch.to_patch_limits(),
    )
    first = FRITException('first')
    second = FRITException('second')

    def failing(error: FRITException) -> type[ROM]:
        class Failing:
            __slots__ = ()
            META = SimpleNamespace(id='failing')

            def __init__(self: Failing, *args: Any, **kwargs: Any) -> None:
                raise error

        return cast('type[ROM]', Failing)

    ines = cast('type[ROM]', FORMAT_REGISTRY['nintendo-entertainment-system-ines'])
    row = report_module._describe(path, FormatMatch.FULL_MATCH, (failing(first), ines), options)
    assert row[0] == 'game.nes'
    assert row[3:6] == (False, 'Cartridge', len(nes_data))

    with pytest.raises(FRITException) as info:
        report_module._describe(path, FormatMatch.FULL_MATCH, (failing(first), failing(second)), options)

    assert info.value is first

    with pytest.raises(FRITException):
        report_module._describe(path, FormatMatch.FULL_MATCH, (), options)

