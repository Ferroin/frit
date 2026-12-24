# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the DAT conversion command.'''

import json

from importlib import import_module
from typing import TYPE_CHECKING, Protocol, cast

import pytest

lazy from click.testing import CliRunner

from frit.frontend.cli.util import ExitStatus
lazy from frit.core.dat.formats.clrmamepro import ClrMameProDAT
lazy from frit.core.dat.formats.frit_cache import write_cache
lazy from frit.core.dat.formats.logiqx import LogiqxDAT
lazy from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.file.node import CreateFlag
lazy from frit.frontend.cli.core import CLI

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final, Self

    from click.testing import Result


class _Packer(Protocol):
    __slots__ = ()

    def packb(self: Self, value: object, /) -> bytes: ...


_MSGPACK: Final = cast('_Packer', import_module('msgpack'))


def _make_rdb(*names: str) -> bytes:
    body = b''.join(_MSGPACK.packb({'name': name, 'crc': bytes(4)}) for name in names) + _MSGPACK.packb(None)
    return b'RARCHDB\0' + (0x10 + len(body)).to_bytes(8, 'big') + body + _MSGPACK.packb({'count': len(names)})


@pytest.fixture
def config(tmp_path: Path, database_manager: object) -> Path:
    '''Configure the libretro database to be found in local RDB files named A and B.'''
    local = tmp_path / 'lr_db'
    (local / 'sub').mkdir(parents=True)
    (local / 'A.rdb').write_bytes(_make_rdb('Game A'))
    (local / 'sub' / 'B.rdb').write_bytes(_make_rdb('Game B', 'Game C'))
    path = tmp_path / 'config.json'
    path.write_text(json.dumps({
        'version': 1,
        'state-dir': str(tmp_path / 'state'),
        'plugins': {'frit.core.dat.databases': {'libretro': {'discover_paths': [str(local)]}}},
    }))
    return path


def _invoke(*args: str, config: Path | None = None) -> Result:
    options = () if config is None else ('-c', str(config))
    return CliRunner().invoke(CLI, (*options, '--output-format', 'json', 'dat', 'convert', *args))


def test_convert_file(dat_file: Path, tmp_path: Path) -> None:
    '''A DAT file MUST be converted to a new file in the output format, and the result reported.'''
    output = tmp_path / 'out.dat'
    result = _invoke(str(dat_file), 'clrmamepro', str(output))

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert json.loads(result.stdout) == {
        'format': 'clrmamepro-txt', 'name': 'Test System', 'path': str(output), 'entries': 1, 'filtered': 0, 'losses': [],
    }
    assert tuple(ClrMameProDAT(output)) == tuple(LogiqxDAT(dat_file))
    assert ClrMameProDAT(output).metadata == LogiqxDAT(dat_file).metadata


def test_convert_into_directory(dat_file: Path, tmp_path: Path) -> None:
    '''An existing directory as output MUST receive a file named after the DAT, with the extension of the output format.'''
    directory = tmp_path / 'dir'
    directory.mkdir()
    result = _invoke('--format', 'logiqx', str(dat_file), 'logiqx', str(directory))

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert json.loads(result.stdout)['path'] == str(directory / 'Test System.dat')
    assert tuple(LogiqxDAT(directory / 'Test System.dat')) == tuple(LogiqxDAT(dat_file))


def test_convert_flags(dat_file: Path, tmp_path: Path) -> None:
    '''Write flags MUST be passed on to the output format.'''
    output = tmp_path / 'out.xml'
    result = _invoke('--flags', 'doctype=false', str(dat_file), 'logiqx', str(output))

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert 'DOCTYPE' not in output.read_text(encoding='utf-8')

    output = tmp_path / 'with.xml'
    assert _invoke('--flag', 'doctype', str(dat_file), 'logiqx', str(output)).exit_code == ExitStatus.SUCCESS
    assert 'DOCTYPE' in output.read_text(encoding='utf-8')


@pytest.mark.parametrize(('args', 'message'), (
    (('--flags', 'other', 'DAT', 'logiqx', 'OUT'), 'Unknown flag'),
    (('--flags', 'doctype', '--flags', 'doctype', 'DAT', 'logiqx', 'OUT'), 'given more than once'),
    (('--flags', 'doctype=maybe', 'DAT', 'logiqx', 'OUT'), 'Invalid value'),
    (('--flags', 'doctype', 'DAT', 'clrmamepro', 'OUT'), 'Unknown flag'),
    (('DAT', 'openmsx-xml', 'OUT'), 'cannot be written'),
    (('--dat', 'A', 'DAT', 'logiqx', 'OUT'), '--dat requires --db'),
    (('--db', '--format', 'logiqx', 'libretro', 'logiqx', 'OUT'), 'cannot be used'),
))
def test_convert_bad_arguments(args: tuple[str, ...], message: str, dat_file: Path, tmp_path: Path) -> None:
    '''Invalid flags, output formats that cannot be written, and conflicting options MUST be rejected before anything is written.'''
    replaced = tuple(str(dat_file) if arg == 'DAT' else str(tmp_path / 'out') if arg == 'OUT' else arg for arg in args)
    result = _invoke(*replaced)

    assert result.exit_code == 2, result.output
    assert message in result.stderr
    assert not (tmp_path / 'out').exists()


def test_convert_existing_output(dat_file: Path, tmp_path: Path) -> None:
    '''An existing output file MUST NOT be replaced.'''
    output = tmp_path / 'out.dat'
    output.write_bytes(b'kept')
    result = _invoke(str(dat_file), 'clrmamepro', str(output))

    assert result.exit_code == 1
    assert 'already exists' in result.stderr
    assert output.read_bytes() == b'kept'


def test_convert_unwritable_output(dat_file: Path, tmp_path: Path) -> None:
    '''Failures to write the output MUST be reported.'''
    result = _invoke(str(dat_file), 'clrmamepro', str(tmp_path / 'missing' / 'out.dat'))

    assert result.exit_code == 1
    assert 'Could not write' in result.stderr


def test_convert_losses(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    '''Losses MUST be logged as warnings and reported, and with --strict MUST fail the conversion without writing anything.'''
    source = tmp_path / 'source.dat'
    source.write_text('clrmamepro ( name test )\ngame ( name "x" rom ( name "a\'b" size 1 ) )\ngame ( name "empty" )\n', encoding='utf-8')
    output = tmp_path / 'out.xml'
    result = _invoke(str(source), 'logiqx', str(output))

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert [loss['kind'] for loss in json.loads(result.stdout)['losses']] == ['omitted-entry']
    assert "test: entry 'empty': items: No file has a size or a hash of its data" in caplog.text

    strict = tmp_path / 'strict.xml'
    result = _invoke('--strict', str(source), 'logiqx', str(strict))

    assert result.exit_code == ExitStatus.NOT_SUPPORTED
    assert 'nothing was written for it' in result.stderr
    assert not strict.exists()


def test_convert_internal(dat_file: Path, tmp_path: Path) -> None:
    '''DAT files internal to FRIT MUST NOT be converted, whether their format is given or detected.'''
    cache = write_cache(LogiqxDAT(dat_file), tmp_path / 'cache')
    result = _invoke('--format', 'frit-dat-cache-v1', str(cache), 'logiqx', str(tmp_path / 'out.xml'))

    assert result.exit_code == ExitStatus.NOT_SUPPORTED
    assert 'internal to FRIT' in result.stderr
    assert not (tmp_path / 'out.xml').exists()

    assert _invoke(str(cache), 'logiqx', str(tmp_path / 'out.xml')).exit_code == ExitStatus.NOT_SUPPORTED


def test_convert_twice(dat_file: Path, tmp_path: Path) -> None:
    '''A DAT file MUST be converted from its own format each time, not from a cached copy in an internal format.'''
    for name in ('first.dat', 'second.dat'):
        result = _invoke(str(dat_file), 'clrmamepro', str(tmp_path / name))
        assert result.exit_code == ExitStatus.SUCCESS, result.output


def test_convert_bad_source(tmp_path: Path) -> None:
    '''DAT files whose entries cannot be read MUST fail the conversion.'''
    source = tmp_path / 'bad.dat'
    source.write_text('<datafile><game name="x"><rom name="a" size="big"/></game></datafile>', encoding='utf-8')
    result = _invoke(str(source), 'clrmamepro', str(tmp_path / 'out.dat'))

    assert result.exit_code == ExitStatus.BAD_DAT
    assert 'Reading' in result.stderr
    assert not (tmp_path / 'out.dat').exists()


def test_convert_missing_source(tmp_path: Path) -> None:
    '''A DAT file that does not exist MUST be rejected.'''
    result = _invoke(str(tmp_path / 'missing.dat'), 'clrmamepro', str(tmp_path / 'out.dat'))

    assert result.exit_code == 2
    assert 'does not exist' in result.stderr


def test_convert_managed(config: Path, tmp_path: Path) -> None:
    '''Each DAT of a managed database MUST be written to its own file in the output directory, named after the DAT.'''
    output = tmp_path / 'out'
    result = _invoke('--db', 'libretro', 'clrmamepro', str(output), config=config)

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    reports = json.loads(result.stdout)
    assert sorted((report['name'], report['path'], report['entries']) for report in reports) == [
        ('A', str(output / 'A.dat'), 1), ('B', str(output / 'B.dat'), 2),
    ]
    assert [entry.name for entry in ClrMameProDAT(output / 'B.dat')] == ['Game B', 'Game C']

    again = _invoke('--db', 'libretro', 'clrmamepro', str(output), config=config)
    assert again.exit_code == 1
    assert 'already exists' in again.stderr


def test_convert_managed_one(config: Path, tmp_path: Path) -> None:
    '''With --dat, only the named DAT of a managed database MUST be written, to the output file.'''
    output = tmp_path / 'a.xml'
    result = _invoke('--db', '--dat', 'A', 'libretro', 'logiqx', str(output), config=config)

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert json.loads(result.stdout)['path'] == str(output)
    assert [entry.name for entry in LogiqxDAT(output)] == ['Game A']

    directory = tmp_path / 'dir'
    directory.mkdir()
    result = _invoke('--db', '--dat', 'B', 'libretro', 'logiqx', str(directory), config=config)

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert json.loads(result.stdout)['path'] == str(directory / 'B.dat')


def test_convert_managed_names(config: Path, tmp_path: Path) -> None:
    '''A --dat name that no DAT or several DATs of the database have MUST be rejected.'''
    result = _invoke('--db', '--dat', 'missing', 'libretro', 'logiqx', str(tmp_path / 'out.xml'), config=config)

    assert result.exit_code == ExitStatus.BAD_ARGUMENTS
    assert "no DAT named 'missing'" in result.stderr

    (tmp_path / 'lr_db' / 'sub' / 'A.rdb').write_bytes(_make_rdb('Other'))
    result = _invoke('--db', '--dat', 'A', 'libretro', 'logiqx', str(tmp_path / 'out.xml'), config=config)

    assert result.exit_code == ExitStatus.BAD_ARGUMENTS
    assert "more than one DAT named 'A'" in result.stderr
    assert not (tmp_path / 'out.xml').exists()


@pytest.mark.parametrize(('db_id', 'status', 'message'), (
    ('retroachievements', ExitStatus.NOT_SUPPORTED, 'cannot be converted'),
    ('missing', ExitStatus.BAD_DAT, 'Unknown database'),
    ('nointro', ExitStatus.BAD_DAT, 'Failed to load the nointro database'),
))
def test_convert_managed_errors(db_id: str, status: ExitStatus, message: str, config: Path, tmp_path: Path) -> None:
    '''Managed databases in internal formats, unknown databases, and databases that cannot be loaded MUST NOT be converted.'''
    result = _invoke('--db', db_id, 'logiqx', str(tmp_path / 'out'), config=config)

    assert result.exit_code == status, result.output
    assert message in result.stderr
    assert not (tmp_path / 'out').exists()


def test_convert_checked_flags(dat_file: Path, tmp_path: Path) -> None:
    '''Flag values that the output format rejects MUST be reported as invalid flags.'''
    class Choosy(
        LogiqxDAT,
        name='frit choosy test DAT', id='frit-choosy-test-dat', file_extensions=frozenset({'.choosy'}),
        write_flags=frozendict({'mode': CreateFlag(type=str, default='a', doc='Mode.', choices=('a', 'b'))}),
    ):
        __slots__ = ()

    owner = object()
    DATABASE_REGISTRY.register(Choosy, owner=owner)

    try:
        result = _invoke('--flags', 'mode=c', str(dat_file), 'frit-choosy-test-dat', str(tmp_path / 'out'))
    finally:
        DATABASE_REGISTRY.unregister(Choosy, owner=owner)

    assert result.exit_code == 2
    assert 'must be one of' in result.stderr


def test_convert_filtered(tmp_path: Path) -> None:
    '''Only the entries passing the ROM filtering options MUST be written, electing a new parent for clones of one left out.'''
    source = tmp_path / 'source.dat'
    source.write_text(
        '<?xml version="1.0"?>\n<datafile>\n  <header><name>Test</name></header>\n'
        '  <game name="Game (Beta)"><description>b</description><rom name="b.bin" size="1" crc="00000000"/></game>\n'
        '  <game name="Game (USA)" cloneof="Game (Beta)"><description>u</description>'
        '<rom name="u.bin" size="1" crc="00000001" merge="b.bin"/></game>\n'
        '  <game name="Game (Europe)" cloneof="Game (Beta)"><description>e</description><rom name="e.bin" size="1" crc="00000002"/></game>\n'
        '</datafile>\n',
        encoding='utf-8',
    )
    output = tmp_path / 'out.dat'
    result = _invoke('--no-beta', str(source), 'logiqx', str(output))

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    data = json.loads(result.stdout)
    assert (data['entries'], data['filtered']) == (2, 1)
    assert [(loss['field'], loss['entry']) for loss in data['losses']] == [('extra.merge', 'Game (USA)')]
    assert [(entry.name, entry.parent) for entry in LogiqxDAT(output)] == [('Game (USA)', None), ('Game (Europe)', 'Game (USA)')]

    assert _invoke('--strict', '--no-beta', str(source), 'logiqx', str(tmp_path / 'strict.dat')).exit_code == ExitStatus.NOT_SUPPORTED


def test_convert_managed_filtered(config: Path, tmp_path: Path) -> None:
    '''The ROM filtering options MUST apply to every DAT of a managed database.'''
    output = tmp_path / 'out'
    result = _invoke('--db', '-X', 'Game [AB]', 'libretro', 'clrmamepro', str(output), config=config)

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert [(report['name'], report['entries'], report['filtered']) for report in json.loads(result.stdout)] == [('A', 0, 1), ('B', 1, 1)]

    one = tmp_path / 'one.dat'
    result = _invoke('--db', '--dat', 'B', '-x', 'Game B', 'libretro', 'clrmamepro', str(one), config=config)
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert (json.loads(result.stdout)['entries'], json.loads(result.stdout)['filtered']) == (1, 1)
