# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the ROM report command.'''

import csv
import json
import os

from typing import TYPE_CHECKING, cast
lazy from io import BytesIO
lazy from zipfile import ZipFile

import pytest
import yaml

from click.testing import CliRunner

import frit.frontend.cli._report as shared_module
import frit.frontend.cli.rom.report as report_module

from frit.core.types.exceptions import FRITException
lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.core.formats.nintendo.nes import iNES
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.util import ExitStatus
lazy from tests.frontend.report_library import make_report_library
lazy from tests.helpers import require_symlinks

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Any, Final

    from frit.frontend.cli._report import Row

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
    (config_home / 'config.yaml').write_text(f'version: 1\nconcurrency:\n  workers: {count}\n', encoding='utf-8')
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


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)), indirect=True)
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


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)), indirect=True)
@pytest.mark.parametrize('output_format, interactive, visible', (
    ('human', True, True),
    ('human', False, False),
    ('json', True, False),
    ('yaml', True, False),
))
def test_progress(
    output_format: str, interactive: bool, visible: bool, workers: int, nes_data: bytes, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A progress bar whose total grows as paths are found MUST be shown only for human output on a terminal.'''
    from click import unstyle
    from click.testing import _NamedTextIOWrapper

    roms = tmp_path / 'roms'
    (roms / 'sub' / 'deeper').mkdir(parents=True)
    (roms / 'game.nes').write_bytes(nes_data)
    (roms / 'sub' / 'deeper' / 'other.nes').write_bytes(nes_data)
    (roms / 'readme.txt').write_text('not a ROM', encoding='utf-8')
    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda self: interactive)
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('COLUMNS', '100')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    monkeypatch.setenv('TTY_INTERACTIVE', '1')

    result = CliRunner().invoke(CLI, ('--output-format', output_format, 'rom', 'report', str(roms), str(tmp_path / 'report.csv')))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    lines = tuple(line for line in unstyle(result.stderr).splitlines() if 'Scanning paths' in line)
    assert 'Scanning paths' not in result.stdout

    if visible:
        assert any('1/4' in line for line in lines)
        assert any('6/6' in line for line in lines)
    else:
        assert lines == ()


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


def test_min_match(workers: int, nes_data: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Files MUST be listed only if their best match is at least the minimum match level, which is matched ignoring case.'''
    # Many formats match a file of zeros equally well by extension alone.
    monkeypatch.setattr(shared_module._FormatChooser, 'choose', lambda self, path, formats: formats[0])
    roms = tmp_path / 'roms'
    (roms / 'sub').mkdir(parents=True)
    (roms / 'game.nes').write_bytes(nes_data)
    (roms / 'sub' / 'game.bin').write_bytes(bytes(0x4000))

    assert _summary(_invoke(str(roms), str(tmp_path / 'default.csv'))) == (2, 0, 0)
    assert [row['match'] for row in _read_csv(tmp_path / 'default.csv')] == ['FULL_MATCH', 'POSSIBLE_MATCH']

    assert _summary(_invoke('--min-match', 'full_match', str(roms), str(tmp_path / 'full.csv'))) == (1, 1, 0)
    assert [row['path'] for row in _read_csv(tmp_path / 'full.csv')] == ['game.nes']


def test_current_directory(workers: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A ROM set in the current directory MUST be reported when that directory is given as `.`.'''
    roms = tmp_path / 'roms'
    roms.mkdir()
    for name in ('201-p1.p1', '201-c1.c1', '201-m1.m1'):
        (roms / name).write_bytes(name.encode())
    monkeypatch.chdir(roms)

    assert _summary(_invoke('.', str(tmp_path / 'report.csv'))) == (1, 0, 0)


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)), indirect=True)
@pytest.mark.parametrize('stdout_terminal', (False, True))
def test_tied_formats_prompt(workers: int, stdout_terminal: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The user MUST be asked once which of several formats that match ROMs equally well to load them as.'''
    from click.testing import _NamedTextIOWrapper

    roms = tmp_path / 'roms'
    (roms / 'sub').mkdir(parents=True)
    (roms / 'game.bin').write_bytes(bytes(0x4000))
    (roms / 'sub' / 'other.bin').write_bytes(bytes(0x4000))
    output = tmp_path / 'report.csv'
    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda self: stdout_terminal or self.name != '<stdout>')
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    monkeypatch.setenv('TTY_INTERACTIVE', '1')

    result = CliRunner().invoke(CLI, ('rom', 'report', str(roms), str(output)), input='atari-2600\n')

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert result.stderr.count('Select the format to use') == 1
    assert 'match' in result.stderr and 'equally well' in result.stderr
    assert [row['path'] for row in _read_csv(output)] == ['game.bin', os.path.join('sub', 'other.bin')]


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)), indirect=True)
def test_tied_formats_without_terminal(workers: int, tmp_path: Path) -> None:
    '''ROMs that several formats match equally well MUST be counted as errors when the user cannot be asked.'''
    roms = tmp_path / 'roms'
    roms.mkdir()
    (roms / 'game.bin').write_bytes(bytes(0x4000))
    (roms / 'other.bin').write_bytes(bytes(0x4000))

    assert _summary(_invoke(str(roms), str(tmp_path / 'report.csv'))) == (0, 0, 2)


def test_min_match_below_possible(workers: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Directories and archives MUST still be scanned when the minimum match level is below POSSIBLE_MATCH.'''
    # Several formats fail to match text files equally well, which MUST NOT need a choice.
    monkeypatch.setattr(shared_module._FormatChooser, 'choose', lambda self, path, formats: pytest.fail('A format was asked for'))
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


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)), indirect=True)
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


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)), indirect=True)
@pytest.mark.filterwarnings(
    r'ignore:game\.wbf[12] is not the first file of a split WBFS image, reading the image from game\.wbfs$:UserWarning',
)
def test_multi_file_rom(workers: int, nes_data: bytes, tmp_path: Path) -> None:
    '''The other files of a multi-file ROM MUST NOT be listed or counted, even when they are scanned before the ROM.'''
    from tests.dolphin_images import write_split_wbfs

    roms = tmp_path / 'roms'
    roms.mkdir()
    # The later files of the image sort before its .wbfs file, so they are scanned first.
    write_split_wbfs(roms)
    (roms / 'other.nes').write_bytes(nes_data)
    output = tmp_path / 'report.csv'

    assert _summary(_invoke(str(roms), str(output))) == (2, 0, 0)
    assert [(row['path'], row['formats']) for row in _read_csv(output)] == [
        ('game.wbfs', 'nintendo-wii-wbfs'),
        ('other.nes', NES_FORMATS),
    ]


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)), indirect=True)
@pytest.mark.filterwarnings(
    r'ignore:game\.wbf[12] is not the first file of a split WBFS image, reading the image from game\.wbfs$:UserWarning',
)
def test_multi_file_rom_families(workers: int, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Each kind of multi-file ROM MUST be listed once, without its other files being listed or counted.'''
    from tests.disc_descriptors import tracks_from_cue, write_ccd, write_mds, write_toc
    from tests.dolphin_images import build_minimal_wii_disc, nfs_block, nfs_header, write_split_wbfs

    roms = tmp_path / 'roms'
    iso = get_test_data('iso9660-plain.iso').read_bytes()
    sync = b'\x00' + b'\xff' * 10 + b'\x00'
    cue = roms / 'cue' / 'disc.cue'
    cue.parent.mkdir(parents=True)
    (cue.parent / 'data.bin').write_bytes(b''.join(sync + b'\x00\x02\x00\x01' + iso[i:i + 2048] + bytes(288) for i in range(0, len(iso), 2048)))
    (cue.parent / 'audio.bin').write_bytes(bytes(2352 * 4))
    cue.write_text(
        'FILE "data.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'
        'FILE "audio.bin" BINARY\n  TRACK 02 AUDIO\n    INDEX 01 00:00:00\n',
    )
    tracks = tracks_from_cue(cue)

    for directory, write in (('ccd', write_ccd), ('mds', write_mds), ('toc', write_toc)):
        (roms / directory).mkdir()
        write(roms / directory, tracks)

    sectors = (roms / 'ccd' / 'disc.img').stat().st_size // 2352
    write_ccd(roms / 'ccd', tracks, sub=bytes(sectors * 96))
    (roms / 'wbfs').mkdir()
    write_split_wbfs(roms / 'wbfs')
    # An NFS image whose key file is found in a directory scanned before the directory holding the image.
    key = bytes(range(0x40, 0x50))
    disc = build_minimal_wii_disc()
    blocks = [index for index in range(len(disc) // 0x8000) if any(disc[index * 0x8000:(index + 1) * 0x8000])]
    nfs = roms / 'nfs' / 'content' / 'hif_000000.nfs'
    nfs.parent.mkdir(parents=True)
    nfs.write_bytes(nfs_header([(index, 1) for index in blocks]) + b''.join(
        nfs_block(key, index, disc[index * 0x8000:(index + 1) * 0x8000]) for index in blocks
    ))
    (roms / 'nfs' / 'code').mkdir()
    (roms / 'nfs' / 'code' / 'htk.bin').write_bytes(key)
    output = tmp_path / 'report.csv'

    assert _summary(_invoke(str(roms), str(output))) == (6, 0, 0)
    assert [row['path'] for row in _read_csv(output)] == [
        os.path.join('ccd', 'disc.ccd'),
        os.path.join('cue', 'disc.cue'),
        os.path.join('mds', 'disc.mds'),
        os.path.join('nfs', 'content', 'hif_000000.nfs'),
        os.path.join('toc', 'disc.toc'),
        os.path.join('wbfs', 'game.wbfs'),
    ]


@pytest.mark.parametrize('worker_count', (0, pytest.param(1, marks=pytest.mark.sandbox_unsafe)))
def test_rom_report_expansion_limit(worker_count: int, config_home: Path, nes_data: bytes, tmp_path: Path) -> None:
    '''ROM reports MUST use the configured limit in both the CLI process and spawned workers.'''
    import gzip

    from frit.core.file.expansion import get_max_expanded_size, set_max_expanded_size

    (config_home / 'config.yaml').write_text(
        f'version: 1\nconcurrency:\n  workers: {worker_count}\nlimits:\n  max-expanded-size: {len(nes_data)}\n',
        encoding='utf-8',
    )
    roms = tmp_path / 'roms'
    roms.mkdir()
    (roms / 'allowed.nes.gz').write_bytes(gzip.compress(nes_data))
    (roms / 'oversized.nes.gz').write_bytes(gzip.compress(nes_data + b'x'))
    output = tmp_path / 'roms.csv'
    previous = get_max_expanded_size()
    try:
        assert _summary(_invoke(str(roms), str(output))) == (1, 0, 1)
        assert [row['path'] for row in _read_csv(output)] == ['allowed.nes.gz']
    finally:
        set_max_expanded_size(previous)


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


def test_set_beside_other_files(workers: int, nes_data: bytes, tmp_path: Path) -> None:
    '''A directory holding one set directory alongside other files MUST be scanned rather than listed as a set.'''
    roms = tmp_path / 'roms'
    (roms / 'board').mkdir(parents=True)

    for name in ARCADE_NAMES:
        (roms / 'board' / name).write_bytes(name.encode())

    with ZipFile(roms / 'games.zip', 'w') as archive:
        archive.writestr('game.nes', nes_data)

    output = tmp_path / 'report.csv'

    assert _summary(_invoke(str(roms), str(output))) == (2, 0, 0)
    assert [(row['path'], row['formats']) for row in _read_csv(output)] == [
        ('board', 'arcade'),
        (os.path.join('games.zip', 'game.nes'), NES_FORMATS),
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

    def fail(path: Path, *args: Any, **kwargs: Any) -> tuple[Row]:
        if path.name == 'bad.nes':
            raise FRITException('broken')
        return describe(path, *args, **kwargs)

    messages: list[str] = []
    monkeypatch.setattr(report_module, '_describe', fail)
    monkeypatch.setattr(shared_module, 'log_message', lambda log, level, msg: messages.append(msg))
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

    require_symlinks()
    (roms / 'sub' / 'loop').symlink_to(roms, target_is_directory=True)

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
    monkeypatch.setattr(report_module, 'run_scan', lambda *args: pytest.fail('The directory was scanned'))

    result = _invoke('--report-format', 'json', str(roms))
    assert result.exit_code == ExitStatus.BAD_ARGUMENTS
    assert 'Output already exists' in result.output
    assert existing.read_text(encoding='utf-8') == 'keep'

    result = _invoke(str(roms), str(tmp_path / 'missing' / 'report.csv'))
    assert result.exit_code == ExitStatus.BAD_ARGUMENTS
    assert 'Output directory does not exist' in result.output


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)), indirect=True)
def test_recorded_output(workers: int, tmp_path: Path) -> None:
    '''The full output for the report library MUST be as recorded.'''
    library = make_report_library(tmp_path / 'library')
    output = tmp_path / 'report.json'
    result = _invoke('--report-format', 'json', str(library.roms), str(output))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    library.check('cli-rom', {
        'errors': sorted(result.stderr.splitlines()),
        'rows': json.loads(output.read_text(encoding='utf-8')),
        'summary': json.loads(result.stdout),
    }, concurrent=workers > 0)
