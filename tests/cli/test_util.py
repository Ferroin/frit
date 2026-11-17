# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for CLI utility import behavior.'''

from typing import TYPE_CHECKING

lazy import errno
lazy import json
lazy import logging
lazy import os
lazy import subprocess
lazy import sys

lazy from pathlib import Path

import click
import pytest

lazy import yaml

lazy from click.testing import CliRunner

from frit.cli.util import (OUTPUT_FORMAT_KEY, OutputFormat, autopatch_option, emit_output,
                           exclude_formats_option, get_output_format, log_message, new_output)
from frit.core.types.format import FormatBase, FormatMatch, LiteAutodetectionRegistry, _FormatMeta

lazy import frit.cli.util

lazy from frit.config import Config

if TYPE_CHECKING:
    from typing import Final, Self

    from frit.core.file import FileObjectInfo


def test_runtime_imports() -> None:
    '''Runtime dependencies MUST be deferred on 3.15+, with type-only imports absent.'''
    source = Path(__file__).parents[2] / 'packages' / 'frit-cli' / 'frit' / 'cli' / 'util.py'
    script = '''
import importlib.util
import sys
import types

spec = importlib.util.spec_from_file_location('cli_util', sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

assert module.TYPE_CHECKING is False
assert 'Any' not in vars(module)
assert 'Final' not in vars(module)

assert isinstance(vars(module)['yaml'], types.LazyImportType)
assert isinstance(vars(module)['click'], types.LazyImportType)
assert 'yaml' not in sys.modules
assert 'click' not in sys.modules

assert module.dump_yaml({'answer': 42}) == 'answer: 42\\n'
assert isinstance(vars(module)['yaml'], types.ModuleType)
assert 'yaml' in sys.modules
'''
    result = subprocess.run((sys.executable, '-c', script, str(source)), capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_new_output_publish(tmp_path: Path) -> None:
    '''A destination MUST only appear once its complete contents are ready.'''
    path = tmp_path / 'output'
    with new_output(path) as stream:
        stream.write(b'complete')
        assert not path.exists()
    assert path.read_bytes() == b'complete'
    assert tuple(tmp_path.iterdir()) == (path,)


def test_new_output_failure(tmp_path: Path) -> None:
    '''A failed operation MUST remove temporary data without publishing partial output.'''
    path = tmp_path / 'output'
    with pytest.raises(ValueError, match='failed'):
        with new_output(path) as stream:
            stream.write(b'partial')
            raise ValueError('failed')
    assert not tuple(tmp_path.iterdir())


def test_new_output_race(tmp_path: Path) -> None:
    '''A destination created during processing MUST survive publication unchanged.'''
    path = tmp_path / 'output'
    with pytest.raises(click.ClickException, match='already exists'):
        with new_output(path) as stream:
            stream.write(b'new')
            path.write_bytes(b'concurrent')
    assert path.read_bytes() == b'concurrent'
    assert tuple(tmp_path.iterdir()) == (path,)


@pytest.mark.parametrize('kind', ('same', 'regular', 'hardlink', 'symlink', 'dangling'))
def test_new_output_existing(kind: str, tmp_path: Path) -> None:
    '''Existing destinations and every type of alias MUST be rejected before writing.'''
    original = tmp_path / 'original'
    original.write_bytes(b'preserve')
    path = tmp_path / 'output'
    if kind == 'same':
        path = original
    elif kind == 'regular':
        path.write_bytes(b'preserve')
    elif kind == 'hardlink':
        path.hardlink_to(original)
    else:
        path.symlink_to(original if kind == 'symlink' else tmp_path / 'missing')
    before = set(tmp_path.iterdir())
    with pytest.raises(click.ClickException, match='already exists'):
        with new_output(path):
            pytest.fail('Existing output was opened')
    assert original.read_bytes() == b'preserve'
    assert set(tmp_path.iterdir()) == before


def _no_links(monkeypatch: pytest.MonkeyPatch) -> None:
    def link(*args: object, **kwargs: object) -> None:
        raise PermissionError(errno.EPERM, 'Operation not permitted')

    monkeypatch.setattr(os, 'link', link)


def test_new_output_without_links(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Filesystems without hard links MUST still publish complete outputs and remove temporary data.'''
    _no_links(monkeypatch)
    path = tmp_path / 'output'
    with new_output(path) as stream:
        stream.write(b'complete')
    assert path.read_bytes() == b'complete'
    assert tuple(tmp_path.iterdir()) == (path,)


def test_new_output_without_links_race(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Without hard links, a destination created during processing MUST survive unchanged.'''
    _no_links(monkeypatch)
    path = tmp_path / 'output'
    with pytest.raises(click.ClickException, match='already exists'):
        with new_output(path) as stream:
            stream.write(b'new')
            path.write_bytes(b'concurrent')
    assert path.read_bytes() == b'concurrent'
    assert tuple(tmp_path.iterdir()) == (path,)


@pytest.mark.parametrize('failing', ('open', 'replace'))
def test_new_output_without_links_failure(failing: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Publication failures MUST be reported without leaving a reservation or temporary data behind.'''
    _no_links(monkeypatch)
    original = getattr(os, failing)

    def fail(target: object, *args: object, **kwargs: object) -> object:
        if failing == 'open' and target != tmp_path / 'output':
            return original(target, *args, **kwargs)
        raise OSError(errno.EIO, 'Input/output error')

    monkeypatch.setattr(os, failing, fail)
    path = tmp_path / 'output'
    with pytest.raises(click.ClickException, match='Unable to create output .*: Input/output error'):
        with new_output(path) as stream:
            stream.write(b'new')
    assert not tuple(tmp_path.iterdir())


def test_log_message_handlers(caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]) -> None:
    '''Messages MUST be logged through the logger when logging handlers are configured.'''
    caplog.set_level(logging.INFO)
    log_message(logging.getLogger('frit.test'), logging.WARNING, 'message')
    assert [(r.name, r.levelno, r.message) for r in caplog.records] == [('frit.test', logging.WARNING, 'message')]
    assert capsys.readouterr().err == ''


def test_log_message_stderr(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    '''Messages MUST be written to stderr when no logging handlers are configured.'''
    monkeypatch.setattr(logging.getLogger(), 'handlers', [])
    log_message(logging.getLogger('frit.test'), logging.WARNING, 'message')
    assert capsys.readouterr().err == 'message\n'


def _emit(output_format: OutputFormat | None, data: object, human: str, capsys: pytest.CaptureFixture[str]) -> str:
    '''Run emit_output() in a context selecting the specified output format, and return what it printed.'''
    with click.Context(click.Command('test')) as ctx:
        if output_format is not None:
            ctx.meta[OUTPUT_FORMAT_KEY] = output_format
        emit_output(data, human)
    return capsys.readouterr().out


def test_output_format_default() -> None:
    '''The human output format MUST be used without a context or without a selected format.'''
    assert get_output_format() is OutputFormat.HUMAN
    with click.Context(click.Command('test')):
        assert get_output_format() is OutputFormat.HUMAN


@pytest.mark.parametrize('output_format', (None, OutputFormat.HUMAN))
def test_emit_human(output_format: OutputFormat | None, capsys: pytest.CaptureFixture[str]) -> None:
    '''The human output format MUST print the human-friendly text unchanged.'''
    assert _emit(output_format, {'a': 1}, 'human text', capsys) == 'human text\n'


@pytest.mark.parametrize(('data', 'expected'), (
    ('00001234', "--- '00001234'\n...\n"),
    ('frit 1.0', "--- 'frit 1.0'\n...\n"),
    ({'missing': None, 'list': [None]}, '---\nmissing: null\nlist:\n- null\n...\n'),
    (['b', 'a'], '---\n- b\n- a\n...\n'),
    ({'z': 1, 'a': {'b': 'x ' * 60}}, f"---\nz: 1\na:\n  b: '{'x ' * 60}'\n...\n"),
))
def test_emit_yaml(data: object, expected: str, capsys: pytest.CaptureFixture[str]) -> None:
    '''Strict YAML output MUST have document markers, quote top-level strings, keep key order, and not wrap lines.'''
    output = _emit(OutputFormat.YAML, data, 'unused', capsys)
    assert output == expected
    assert yaml.safe_load(output) == data


@pytest.mark.parametrize('data', ('00001234', ['b', 'a'], {'z': 1, 'a': {'b': [1, 2]}}, {'missing': None, 'list': [None]}))
def test_emit_json(data: object, capsys: pytest.CaptureFixture[str]) -> None:
    '''JSON output MUST be pretty-printed, and terse JSON output MUST be minified, both on a single document.'''
    pretty = _emit(OutputFormat.JSON, data, 'unused', capsys)
    terse = _emit(OutputFormat.JSON_TERSE, data, 'unused', capsys)
    assert pretty == json.dumps(data, indent=2) + '\n'
    assert terse == json.dumps(data, separators=(',', ':')) + '\n'
    assert json.loads(pretty) == json.loads(terse) == data


class _AlphaFormat(FormatBase, meta=_FormatMeta, name='Alpha', id='alpha', file_extensions=frozenset({'.alpha'})):
    '''Format registered in _TEST_REGISTRY.'''
    __slots__ = ('path',)

    def __init__(self: Self, path: Path) -> None:
        self.path = path

    @classmethod
    def _match_format(cls: type[_AlphaFormat], file: Path | FileObjectInfo) -> FormatMatch:
        return FormatMatch.NO_MATCH


class _BetaFormat(_AlphaFormat, meta=_FormatMeta, name='Beta', id='Beta', file_extensions=frozenset({'.beta'})):
    '''Format registered in _TEST_REGISTRY.'''
    __slots__ = ()


_TEST_REGISTRY: Final[LiteAutodetectionRegistry[_AlphaFormat]] = LiteAutodetectionRegistry(plugin_manager=None)
_TEST_REGISTRY.register(_AlphaFormat)
_TEST_REGISTRY.register(_BetaFormat)


@click.command()
@exclude_formats_option(lambda: _TEST_REGISTRY, 'Test')
def _exclude_command(exclude_test_formats: tuple[str, ...]) -> None:
    '''Echo the parsed excluded format IDs.'''
    click.echo(repr(exclude_test_formats))


@pytest.mark.parametrize(('arguments', 'expected'), (
    ((), ()),
    (('--exclude-test-formats', ''), ()),
    (('--exclude-test-formats', 'alpha'), ('alpha',)),
    (('--exclude-test-formats', 'ALPHA, beta,,'), ('alpha', 'Beta')),
    (('--exclude-test-formats', 'none'), ()),
    (('--exclude-test-formats', ' NoNe ,'), ()),
))
def test_exclude_formats(arguments: tuple[str, ...], expected: tuple[str, ...]) -> None:
    '''`--exclude-test-formats` MUST parse a comma-separated list of known IDs, ignoring case and empty items.'''
    result = CliRunner().invoke(_exclude_command, arguments)
    assert result.exit_code == 0, result.output
    assert result.output == f'{expected!r}\n'


def test_exclude_formats_unknown(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    '''`--exclude-test-formats` MUST warn about and drop unknown format IDs.'''
    caplog.set_level(logging.WARNING)
    # Other tests may configure logging in a way that disables loggers created before it was configured.
    monkeypatch.setattr(logging.getLogger('frit.core.types.format'), 'disabled', False)
    result = CliRunner().invoke(_exclude_command, ('--exclude-test-formats', 'alpha,bogus,other'))
    assert result.exit_code == 0, result.output
    assert result.stdout == "('alpha',)\n"
    assert [r.getMessage() for r in caplog.records if r.levelname == 'WARNING'] == [
        'Ignoring unknown excluded format IDs: bogus, other',
    ]


@pytest.mark.parametrize('value', ('none,alpha', 'alpha,NONE', 'none,none'))
def test_exclude_formats_none_combined(value: str) -> None:
    '''`none` MUST NOT be combined with other items.'''
    result = CliRunner().invoke(_exclude_command, ('--exclude-test-formats', value))
    assert result.exit_code == 2
    assert "'none' cannot be combined with Test format IDs" in result.output


@click.command()
@exclude_formats_option(lambda: _TEST_REGISTRY, 'Test', lambda config: config.exclude_formats.rom)
def _exclude_config_command(exclude_test_formats: tuple[str, ...]) -> None:
    '''Echo the parsed excluded format IDs, defaulting to the configured ROM exclusions.'''
    click.echo(repr(exclude_test_formats))


@pytest.mark.parametrize(('arguments', 'expected'), (
    ((), ('alpha',)),
    (('--exclude-test-formats', 'beta'), ('Beta',)),
    (('--exclude-test-formats', 'none'), ()),
    (('--exclude-test-formats', ''), ()),
))
def test_exclude_formats_config(arguments: tuple[str, ...], expected: tuple[str, ...], monkeypatch: pytest.MonkeyPatch) -> None:
    '''The configured exclusions MUST be used only when the option is not given, and `none` or empty MUST override them.'''
    config = Config.model_validate({'version': 0, 'exclude-formats': {'rom': ['ALPHA']}})
    monkeypatch.setattr(frit.cli.util, 'get_config', lambda: config)
    result = CliRunner().invoke(_exclude_config_command, arguments)
    assert result.exit_code == 0, result.output
    assert result.output == f'{expected!r}\n'


def test_exclude_formats_no_short_option() -> None:
    '''The option MUST be named after the kind of format in lower case, without a short option form.'''
    (param,) = _exclude_command.params
    assert param.opts == ['--exclude-test-formats']
    assert param.secondary_opts == []


@click.command()
@autopatch_option()
def _autopatch_command(autopatch: bool) -> None:
    '''Echo the parsed autopatch setting.'''
    click.echo(repr(autopatch))


@pytest.mark.parametrize(('configured', 'arguments', 'expected'), (
    (None, (), True),
    (True, (), True),
    (False, (), False),
    (True, ('--no-autopatch',), False),
    (False, ('--autopatch',), True),
    (None, ('--no-autopatch',), False),
))
def test_autopatch_option(
    configured: bool | None, arguments: tuple[str, ...], expected: bool, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''`--autopatch/--no-autopatch` MUST default to the `cli.autopatch` configuration key, and MUST override it when given.'''
    if configured is not None:
        config = Config.model_validate({'version': 0, 'cli': {'autopatch': configured}})
        monkeypatch.setattr(frit.cli.util, 'get_config', lambda: config)
    result = CliRunner().invoke(_autopatch_command, arguments)
    assert result.exit_code == 0, result.output
    assert result.output == f'{expected!r}\n'
