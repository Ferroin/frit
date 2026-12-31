# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the DAT matching command.'''

import json

from typing import TYPE_CHECKING
lazy import os
lazy import shutil
lazy import zipfile
lazy import zlib

lazy from io import BytesIO
lazy from pathlib import Path

import pytest
import yaml

lazy from click.testing import CliRunner

lazy import frit.frontend.cli.dat.match as match_module

lazy from frit.core.dat.diskcache import DiskCache
lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.dat.match import match
lazy from frit.frontend.cli.util import ExitStatus
lazy from tests.frontend.rom_library import Library
lazy from tests.helpers import synthetic_gba_rom, write_dreamcast_sheet

if TYPE_CHECKING:
    from collections.abc import Callable


def test_match_file(dat_file: Path, sample_rom: Path) -> None:
    '''Matching against a DAT file MUST report the matched entry.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'dat', 'match', '--format', 'a2600', str(dat_file), str(sample_rom)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    data = yaml.safe_load(result.stdout)
    assert data['matched'] is True
    assert len(data['matches']) == 1
    assert data['matches'][0]['entry'] == 'Sample Game'
    assert data['matches'][0]['kind'] == 'EXACT'
    assert data['errors'] == []


def test_match_trimmed(tmp_path: Path) -> None:
    '''A trimmed ROM MUST match its full dump, with the sizes and the byte that pads it.'''
    library = Library(tmp_path)
    data = synthetic_gba_rom(1024)
    path = library.write('game.gba', data)
    dat = library.dat('dat', {'Game': {'full.gba': data.ljust(0x2_0000, b'\xff')}})
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'dat', 'match', str(dat), str(path)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    found, = json.loads(result.stdout)['matches']
    assert (found['entry'], found['kind']) == ('Game', 'DERIVED')
    view = found['items'][0]['view']
    assert (view['stored_size'], view['full_size'], view['padding_byte']) == (1024, 0x2_0000, 0xff)


@pytest.mark.parametrize(('output_format', 'load'), (('yaml', yaml.safe_load), ('json', json.loads), ('json-terse', json.loads)))
def test_match_structured_output(output_format: str, load: Callable[[str], object], dat_file: Path, sample_rom: Path) -> None:
    '''The match command MUST support structured output formats.'''
    result = CliRunner().invoke(CLI, ('--output-format', output_format, 'dat', 'match', '--format', 'a2600', str(dat_file), str(sample_rom)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    data = load(result.stdout)
    assert isinstance(data, dict)
    assert data['matched'] is True
    assert data['matches'][0]['database'] == 'Test System'


def test_match_unchecked_files(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''The match command MUST name the files that a ROM lacks and those that could not be checked.'''
    files = write_dreamcast_sheet(get_test_data('dreamcast-synthetic.chd'), tmp_path)
    data = files['disc (Track 01).trk']
    dat = tmp_path / 'test.dat'
    dat.write_text(
        '<datafile><game name="Disc"><rom name="Disc.cue" size="-" crc="xxxxxxxx"/><rom name="Other.bin" size="1" crc="00000000"/>'
        f'<rom name="Track 1.bin" size="{len(data)}" crc="{zlib.crc32(data):08x}"/></game></datafile>',
        encoding='utf-8',
    )
    command = ('--output-format', 'yaml', 'dat', 'match', '--format', 'sega-dreamcast-cue')
    result = CliRunner().invoke(CLI, (*command, str(dat), str(tmp_path / 'disc.cue')))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    match, = yaml.safe_load(result.stdout)['matches']
    assert (match['kind'], match['missing'], match['unverified']) == ('PARTIAL', ['Other.bin'], ['Disc.cue'])


def test_match_no_match(dat_file: Path, tmp_path: Path) -> None:
    '''Matching a non-matching ROM MUST exit 0 with matched: false when not quiet.'''
    other = tmp_path / 'other.bin'
    other.write_bytes(b'DIFFERENT-ROM-DATA')
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'dat', 'match', '--format', 'a2600', str(dat_file), str(other)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    data = yaml.safe_load(result.stdout)
    assert data == {'matched': False, 'matches': [], 'filtered': 0, 'errors': []}


@pytest.mark.parametrize('matched', (True, False))
def test_match_quiet(matched: bool, dat_file: Path, sample_rom: Path, tmp_path: Path) -> None:
    '''With --quiet, match MUST suppress output and exit non-zero when no match is found.'''
    target = sample_rom
    if not matched:
        target = tmp_path / 'other.bin'
        target.write_bytes(b'DIFFERENT-ROM-DATA')
    result = CliRunner().invoke(match, ('--format', 'a2600', '--quiet', str(dat_file), str(target)))
    assert result.exit_code == (ExitStatus.SUCCESS if matched else ExitStatus.NO_MATCH)
    assert result.stdout == ''


@pytest.mark.sandbox_unsafe
def test_match_directory_and_recursive(dat_file: Path, sample_rom: Path, tmp_path: Path) -> None:
    '''Matching against a directory MUST respect --recursive and --no-recursive.'''
    dat_dir = tmp_path / 'dats'
    sub_dir = dat_dir / 'sub'
    sub_dir.mkdir(parents=True)
    nested_dat = sub_dir / 'nested.dat'
    nested_dat.write_text(dat_file.read_text(encoding='utf-8'), encoding='utf-8')

    rec = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'dat', 'match', '--format', 'a2600', '--recursive', str(dat_dir), str(sample_rom)))
    assert rec.exit_code == ExitStatus.SUCCESS, rec.output
    assert yaml.safe_load(rec.stdout)['matched'] is True

    non_rec = CliRunner().invoke(
        CLI,
        ('--output-format', 'yaml', 'dat', 'match', '--format', 'a2600', '--no-recursive', str(dat_dir), str(sample_rom)),
    )
    assert non_rec.exit_code == ExitStatus.SUCCESS, non_rec.output
    assert yaml.safe_load(non_rec.stdout)['matched'] is False


def test_match_min_match(dat_file: Path, tmp_path: Path) -> None:
    '''Matching MUST filter results according to --min-match.'''
    named_only = tmp_path / 'sample.bin'
    named_only.write_bytes(b'WRONG-CONTENT')

    default_res = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'dat', 'match', '--format', 'a2600', str(dat_file), str(named_only)))
    assert default_res.exit_code == ExitStatus.SUCCESS, default_res.output
    assert yaml.safe_load(default_res.stdout)['matched'] is False

    name_res = CliRunner().invoke(
        CLI,
        ('--output-format', 'yaml', 'dat', 'match', '--format', 'a2600', '--min-match', 'NAME', str(dat_file), str(named_only)),
    )
    assert name_res.exit_code == ExitStatus.SUCCESS, name_res.output
    data = yaml.safe_load(name_res.stdout)
    assert data['matched'] is True
    assert data['matches'][0]['kind'] == 'NAME'


def test_match_dat_format_and_exclude(dat_file: Path, sample_rom: Path) -> None:
    '''Matching MUST respect --dat-format and --exclude-dat-formats.'''
    matched = CliRunner().invoke(
        CLI,
        ('--output-format', 'yaml', 'dat', 'match', '--format', 'a2600', '--dat-format', 'logiqx', str(dat_file), str(sample_rom)),
    )
    assert matched.exit_code == ExitStatus.SUCCESS, matched.output
    assert yaml.safe_load(matched.stdout)['matched'] is True

    excluded = CliRunner().invoke(
        CLI,
        ('--output-format', 'yaml', 'dat', 'match', '--format', 'a2600', '--exclude-dat-formats', 'logiqx', str(dat_file), str(sample_rom)),
    )
    assert excluded.exit_code == ExitStatus.SUCCESS, excluded.output
    assert yaml.safe_load(excluded.stdout)['matched'] is False


def test_match_strict_and_errors(sample_rom: Path, tmp_path: Path) -> None:
    '''With --strict, unloadable DATs MUST fail with BAD_DAT; without it, errors MUST be reported in output.'''
    bad_dat = tmp_path / 'broken.dat'
    bad_dat.write_text('<?xml version="1.0"?>\n<datafile><broken', encoding='utf-8')

    non_strict = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'dat', 'match', '--format', 'a2600', str(bad_dat), str(sample_rom)))
    assert non_strict.exit_code == ExitStatus.SUCCESS, non_strict.output
    data = yaml.safe_load(non_strict.stdout)
    assert data['matched'] is False
    assert len(data['errors']) == 1

    strict = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'dat', 'match', '--format', 'a2600', '--strict', str(bad_dat), str(sample_rom)))
    assert strict.exit_code == ExitStatus.BAD_DAT


@pytest.mark.parametrize('strict', (False, True))
def test_match_damaged_dat(strict: bool, dat_file: Path, sample_rom: Path, tmp_path: Path, config_home: Path) -> None:
    '''A DAT of which only the header can be read MUST be handled like one that cannot be loaded, and other DATs MUST still match.'''
    dats = tmp_path / 'dats'
    dats.mkdir()
    shutil.copy(dat_file, dats / 'good.dat')
    (dats / 'cut.dat').write_text(dat_file.read_text(encoding='utf-8').replace('</datafile>', '<game name="cut">'), encoding='utf-8')
    (config_home / 'config.yaml').write_text('version: 1\nconcurrency:\n  workers: 0\n', encoding='utf-8')
    args = ('--output-format', 'json', 'dat', 'match', '--format', 'a2600', *(('--strict',) if strict else ()), str(dats), str(sample_rom))
    result = CliRunner().invoke(CLI, args)

    assert result.exit_code == (ExitStatus.BAD_DAT if strict else ExitStatus.SUCCESS), result.output

    if strict:
        assert 'InvalidXML' in ''.join(result.stderr.split())
    else:
        data = json.loads(result.stdout)
        assert [match['entry'] for match in data['matches']] == ['Sample Game']
        assert [Path(error['path']).name for error in data['errors']] == ['cut.dat']


def test_match_rom_options_patch_and_container(dat_file: Path, sample_rom: Path, tmp_path: Path) -> None:
    '''ROM parsing options (softpatching, --format, --exclude-container-formats) MUST be applied before matching.'''
    base_rom = tmp_path / 'base.bin'
    base_rom.write_bytes(b'X' * len(sample_rom.read_bytes()))
    patch_file = tmp_path / 'fix.ips'
    with base_rom.open('rb') as src, sample_rom.open('rb') as dst:
        patch_file.write_bytes(IPSPatch.generate(src, dst))

    unpatched = CliRunner().invoke(
        CLI,
        ('--output-format', 'yaml', 'dat', 'match', '--format', 'a2600', '--no-autopatch', str(dat_file), str(base_rom)),
    )
    assert unpatched.exit_code == ExitStatus.SUCCESS, unpatched.output
    assert yaml.safe_load(unpatched.stdout)['matched'] is False

    patched = CliRunner().invoke(
        CLI,
        ('--output-format', 'yaml', 'dat', 'match', '--format', 'a2600', '--no-autopatch', '--patch', str(patch_file),
         '--patch-format', 'ips', str(dat_file), str(base_rom)),
    )
    assert patched.exit_code == ExitStatus.SUCCESS, patched.output
    data = yaml.safe_load(patched.stdout)
    assert data['matched'] is True
    assert data['matches'][0]['kind'] == 'DERIVED'

    archive = tmp_path / 'dats.zip'
    with zipfile.ZipFile(archive, 'w') as zf:
        zf.write(dat_file, 'test.dat')
    excluded = CliRunner().invoke(
        CLI,
        ('--output-format', 'yaml', 'dat', 'match', '--format', 'a2600', '--exclude-container-formats', 'zip', str(archive), str(sample_rom)),
    )
    assert excluded.exit_code == ExitStatus.SUCCESS, excluded.output
    assert yaml.safe_load(excluded.stdout)['matched'] is False


@pytest.mark.parametrize('include_patched', (False, True))
def test_match_patched_data_only(dat_file: Path, sample_rom: Path, tmp_path: Path, include_patched: bool) -> None:
    '''DAT matching MUST use the patched data when a sidecar patch is applied.'''
    patched = sample_rom.read_bytes()
    original = b'X' + patched[1:]
    sample_rom.write_bytes(original)
    sample_rom.with_suffix('.ips').write_bytes(IPSPatch.generate(BytesIO(original), BytesIO(patched)))
    game = (f'<game name="Original"><rom name="sample.bin" size="{len(original)}" '
            f'crc="{zlib.crc32(original):08x}"/></game>')
    contents = dat_file.read_text(encoding='utf-8') if include_patched else '<datafile><header><name>Test</name></header></datafile>'
    dat = tmp_path / 'variants.dat'
    dat.write_text(contents.replace('</datafile>', game + '</datafile>'), encoding='utf-8')

    args = ('--output-format', 'yaml', 'dat', 'match', '--format', 'a2600')
    result = CliRunner().invoke(CLI, (*args, str(dat), str(sample_rom)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    matches = yaml.safe_load(result.stdout)['matches']
    assert [(match['entry'], match['kind']) for match in matches] == ([('Sample Game', 'DERIVED')] if include_patched else [])

    result = CliRunner().invoke(CLI, (*args, '--no-autopatch', str(dat), str(sample_rom)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert [match['entry'] for match in yaml.safe_load(result.stdout)['matches']] == ['Original']


def test_match_configured_dats(dat_file: Path, sample_rom: Path, config_home: Path) -> None:
    '''With one argument, match MUST use the `dats` path from configuration.'''
    (config_home / 'config.yaml').write_text(f'version: 1\ndats: {dat_file}\n', encoding='utf-8')
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'dat', 'match', '--format', 'a2600', str(sample_rom)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    data = yaml.safe_load(result.stdout)
    assert data['matched'] is True
    assert data['matches'][0]['entry'] == 'Sample Game'


@pytest.mark.parametrize('dat_args', ((), ('default',)))
def test_match_rom_named_default(
    dat_args: tuple[str, ...], dat_file: Path, sample_rom: Path, config_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''The ROM argument must remain a path, even if it is named default.'''
    (config_home / 'config.yaml').write_text(f'version: 1\ndats: {dat_file}\n', encoding='utf-8')
    shutil.copyfile(sample_rom, tmp_path / 'default')
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'dat', 'match', '--format', 'a2600', *dat_args, 'default'))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert json.loads(result.stdout)['matches'][0]['entry'] == 'Sample Game'


def test_match_unknown_database(sample_rom: Path, database_manager: object) -> None:
    '''A database ID in DATPATH must be known.'''
    result = CliRunner().invoke(CLI, ('dat', 'match', '--format', 'a2600', 'db:missing', str(sample_rom)))
    assert result.exit_code == ExitStatus.BAD_DAT
    assert "Unknown database 'missing'" in result.stderr


def test_match_explicit_datpath_overrides_config(dat_file: Path, sample_rom: Path, config_home: Path, tmp_path: Path) -> None:
    '''An explicit DATPATH argument MUST override the configured `dats` path.'''
    (config_home / 'config.yaml').write_text(f'version: 1\ndats: {tmp_path / "nonexistent"}\n', encoding='utf-8')
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'dat', 'match', '--format', 'a2600', str(dat_file), str(sample_rom)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.stdout)['matched'] is True


def test_match_missing_datpath_without_config(sample_rom: Path, config_home: Path) -> None:
    '''With one argument and no configured `dats` path, match MUST exit with BAD_ARGUMENTS.'''
    result = CliRunner().invoke(CLI, ('dat', 'match', '--format', 'a2600', str(sample_rom)))
    assert result.exit_code == ExitStatus.BAD_ARGUMENTS


def test_match_configured_dats_missing_path(sample_rom: Path, config_home: Path, tmp_path: Path) -> None:
    '''With one argument and a nonexistent configured `dats` path, match MUST exit with BAD_CONFIGURATION.'''
    (config_home / 'config.yaml').write_text(f'version: 1\ndats: {tmp_path / "missing"}\n', encoding='utf-8')
    result = CliRunner().invoke(CLI, ('dat', 'match', '--format', 'a2600', str(sample_rom)))
    assert result.exit_code == ExitStatus.BAD_CONFIGURATION


def test_match_configured_dats_unreadable(dat_file: Path, sample_rom: Path, config_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''With one argument and an unreadable configured `dats` path, match MUST exit with BAD_CONFIGURATION.'''
    (config_home / 'config.yaml').write_text(f'version: 1\ndats: {dat_file}\n', encoding='utf-8')
    real_access = os.access
    monkeypatch.setattr(os, 'access', lambda path, mode: False if path == dat_file else real_access(path, mode))
    result = CliRunner().invoke(CLI, ('dat', 'match', '--format', 'a2600', str(sample_rom)))
    assert result.exit_code == ExitStatus.BAD_CONFIGURATION


def test_match_rejects_unrecognized_directory_and_extra_args(dat_file: Path, sample_rom: Path, tmp_path: Path) -> None:
    '''An unrecognized directory must fail detection, and extra arguments must fail argument parsing.'''
    dir_rom = CliRunner().invoke(CLI, ('dat', 'match', str(dat_file), str(tmp_path)))
    assert dir_rom.exit_code == ExitStatus.AUTODETECTION_FAILED

    extra = CliRunner().invoke(CLI, ('dat', 'match', str(dat_file), str(sample_rom), str(sample_rom)))
    assert extra.exit_code == 2


def test_match_uses_disk_cache(dat_file: Path, sample_rom: Path, cache_home: Path) -> None:
    '''Matching MUST cache the DATs it loads, and give the same results when using the cache.'''
    first = CliRunner().invoke(CLI, ('--output-format', 'json', 'dat', 'match', '--format', 'a2600', str(dat_file), str(sample_rom)))
    second = CliRunner().invoke(CLI, ('--output-format', 'json', 'dat', 'match', '--format', 'a2600', str(dat_file), str(sample_rom)))

    assert first.exit_code == second.exit_code == ExitStatus.SUCCESS
    assert json.loads(first.stdout) == json.loads(second.stdout)
    assert json.loads(second.stdout)['matched'] is True
    assert DiskCache(cache_home / 'dat-v1').stat().entries == 1


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)))
def test_match_worker_pool(workers: int, dat_file: Path, sample_rom: Path, tmp_path: Path, config_home: Path) -> None:
    '''Directories of DATs MUST be loaded with `concurrency.workers` worker processes, with the same result, and files without.'''
    dats = tmp_path / 'dats'
    (dats / 'sub').mkdir(parents=True)
    shutil.copy(dat_file, dats / 'a.dat')
    shutil.copy(dat_file, dats / 'sub' / 'b.dat')
    (dats / 'bad.dat').write_text('<?xml version="1.0"?>\n<datafile><broken', encoding='utf-8')
    (config_home / 'config.yaml').write_text(f'version: 1\nconcurrency:\n  workers: {workers}\n')
    pools: list[object] = []
    real = match_module.get_executor

    def get_executor() -> object:
        pool = real()
        pools.append(pool)
        return pool

    with pytest.MonkeyPatch.context() as monkeypatch:
        # Allow enough space for Rich to display log messages containing full temporary paths on one line.
        monkeypatch.setenv('COLUMNS', str(len(str(dats)) + 200))
        monkeypatch.setattr(match_module, 'get_executor', get_executor)
        result = CliRunner().invoke(CLI, ('-l', 'debug', '--output-format', 'json', 'dat', 'match', '--format', 'a2600', str(dats), str(sample_rom)))
        assert result.exit_code == 0, result.output
        assert (pools[0] is not None) == bool(workers)
        single = CliRunner().invoke(CLI, ('--output-format', 'json', 'dat', 'match', '--format', 'a2600', str(dat_file), str(sample_rom)))
        assert single.exit_code == 0, single.output
        assert len(pools) == 1

    output = json.loads(result.stdout)
    assert [match['database'] for match in output['matches']] == ['Test System', 'Test System']
    assert [Path(error['path']).name for error in output['errors']] == ['bad.dat']
    # The DATs are checked in the worker processes when there are any, so these messages come from them.
    assert f'Checking {dats / "a.dat"} against format' in result.stderr


def test_match_filtered(dat_file: Path, sample_rom: Path) -> None:
    '''Matches of DAT entries left out by the ROM filtering options MUST be counted instead of listed.'''
    args = ('--output-format', 'json', 'dat', 'match', '--format', 'a2600')
    result = CliRunner().invoke(CLI, (*args, '-X', 'Sample', str(dat_file), str(sample_rom)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert json.loads(result.stdout) == {'matched': False, 'matches': [], 'filtered': 1, 'errors': []}

    result = CliRunner().invoke(CLI, (*args, '-x', 'Sample', '--no-bios', str(dat_file), str(sample_rom)))
    assert json.loads(result.stdout)['matches'][0]['entry'] == 'Sample Game'

    result = CliRunner().invoke(CLI, (*args, '--quiet', '-X', 'Sample', str(dat_file), str(sample_rom)))
    assert result.exit_code == ExitStatus.NO_MATCH


@pytest.mark.parametrize('options, message', (
    (('--no-bios', '--only-bios'), '--no-bios and --only-bios cannot be used together'),
    (('-R', 'USA,XX'), 'Unknown region code XX'),
    (('-L', 'XX'), 'Unknown language code XX'),
    (('-x', '('), 'Invalid regular expression'),
    (('--filter-category-regex', '/x/q'), 'Unknown regular expression flag'),
))
def test_match_filter_errors(options: tuple[str, ...], message: str, dat_file: Path, sample_rom: Path) -> None:
    '''Invalid ROM filtering options MUST be usage errors.'''
    result = CliRunner().invoke(CLI, ('dat', 'match', '--format', 'a2600', *options, str(dat_file), str(sample_rom)))
    assert result.exit_code == 2
    assert message in result.output


def test_match_filter_unreadable_file(dat_file: Path, sample_rom: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A file of regular expressions that cannot be read MUST be a usage error.'''
    import frit.frontend.cli.dat.util as util_module

    def fail(path: str) -> str:
        raise PermissionError(13, 'Permission denied', path)

    monkeypatch.setattr(util_module, 'read_shared_text', fail)
    result = CliRunner().invoke(CLI, ('dat', 'match', '--format', 'a2600', '-x', str(dat_file), str(dat_file), str(sample_rom)))
    assert result.exit_code == 2
    # Rich wraps the message in a box, so compare only its letters.
    letters = ''.join(filter(str.isalpha, result.output))
    assert f'Couldnotreadregularexpressionsfrom{"".join(filter(str.isalpha, str(dat_file)))}Permissiondenied' in letters


def test_match_filter_regex_like_path(dat_file: Path, sample_rom: Path, tmp_path: Path) -> None:
    '''A regular expression that looks like a path that cannot be checked MUST be used as a regular expression.'''
    locked = tmp_path / 'locked'
    locked.mkdir()
    locked.chmod(0)

    try:
        pattern = f'/{locked.as_posix()}/inner/i'
        args = ('--output-format', 'json', 'dat', 'match', '--format', 'a2600', '-X', pattern, str(dat_file), str(sample_rom))
        result = CliRunner().invoke(CLI, args)
    finally:
        locked.chmod(0o700)

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert json.loads(result.stdout)['matched'] is True


def test_match_filter_regex_file_lines(dat_file: Path, sample_rom: Path, tmp_path: Path) -> None:
    '''Each line of a file of regular expressions MUST be one of them, and a value that is not a file MUST be one regular expression.'''
    patterns = tmp_path / 'patterns.txt'
    patterns.write_text('^Nothing\n\nSample\n', encoding='utf-8')
    args = ('--output-format', 'json', 'dat', 'match', '--format', 'a2600')

    result = CliRunner().invoke(CLI, (*args, '-X', str(patterns), str(dat_file), str(sample_rom)))
    assert json.loads(result.stdout)['filtered'] == 1

    result = CliRunner().invoke(CLI, (*args, '-X', '/Sample  # a comment\n | Nothing/x', str(dat_file), str(sample_rom)))
    assert json.loads(result.stdout)['filtered'] == 1


@pytest.mark.parametrize(('selection', 'matched'), (
    ('sha1', ['sha1']),
    ('crc32,md5', ['crc32', 'md5']),
    ('-sha256,-sha1', ['crc32', 'md5']),
    ('+sha512', ['crc32', 'md5', 'sha1', 'sha256']),
))
def test_match_hashes(selection: str, matched: list[str], dat_file: Path, sample_rom: Path) -> None:
    '''The --match-hashes option MUST change the hashes that files are matched by.'''
    result = CliRunner().invoke(CLI, (
        '--output-format', 'json', 'dat', 'match', '--match-hashes', selection, '--format', 'a2600', str(dat_file), str(sample_rom),
    ))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert sorted(json.loads(result.stdout)['matches'][0]['items'][0]['matched']) == matched
    assert 'none of the hashes' not in result.stderr


@pytest.mark.parametrize('quiet', (False, True))
def test_match_hashes_not_recorded(quiet: bool, dat_file: Path, sample_rom: Path) -> None:
    '''DATs that record none of the selected hashes MUST be named in a warning.'''
    result = CliRunner().invoke(CLI, (
        '--output-format', 'json', 'dat', 'match', '--match-hashes', 'sha512',
        *(('--quiet',) if quiet else ()), '--format', 'a2600', str(dat_file), str(sample_rom),
    ))
    assert result.exit_code == (ExitStatus.NO_MATCH if quiet else ExitStatus.SUCCESS), result.output
    assert 'Test System records none of the hashes selected for matching (sha512)' in result.stderr
    assert quiet or json.loads(result.stdout) == {'matched': False, 'matches': [], 'filtered': 0, 'errors': []}


@pytest.mark.parametrize(('selection', 'message'), (
    ('', 'No hashes are selected'),
    ('-sha256,-sha1,-md5,-crc32', 'No hashes are selected'),
    ('shake_128', 'Unknown hash names'),
    ('+ra_hash', 'Unknown hash names'),
))
def test_match_hashes_invalid(selection: str, message: str, dat_file: Path, sample_rom: Path) -> None:
    '''Empty selections and names that are not hashes for matching MUST be usage errors.'''
    result = CliRunner().invoke(match, ('--match-hashes', selection, str(dat_file), str(sample_rom)))
    assert result.exit_code == 2
    assert message in result.stderr


@pytest.mark.usefixtures('missing_optional_hashes')
def test_match_hashes_missing_package(dat_file: Path, sample_rom: Path) -> None:
    '''Selecting a hash whose package is missing MUST be a usage error naming the package.'''
    result = CliRunner().invoke(match, ('--match-hashes', '+blake3', str(dat_file), str(sample_rom)))
    assert result.exit_code == 2
    assert 'frit-core[blake3]' in result.stderr


def test_match_raw_archive(tmp_path: Path) -> None:
    '''A lone unrecognized archive member MUST match a DAT by its raw bytes.'''
    path = tmp_path / 'unknown.zip'
    content = b'arbitrary data'
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('data', content)
    dat = tmp_path / 'raw.dat'
    dat.write_text(
        f'<datafile><header><name>Raw data</name></header><game name="Raw game">'
        f'<rom name="data" size="{len(content)}" crc="{zlib.crc32(content):08x}"/></game></datafile>',
    )
    arguments = ('--output-format', 'json', 'dat', 'match')
    result = CliRunner().invoke(CLI, (*arguments, str(dat), str(path)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert json.loads(result.stdout)['matches'][0]['entry'] == 'Raw game'
    result = CliRunner().invoke(CLI, (*arguments, '--no-raw-fallback', str(dat), str(path)))
    assert result.exit_code == ExitStatus.AUTODETECTION_FAILED, result.output
