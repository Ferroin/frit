# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for CLI utility import behavior.'''

import io

from typing import TYPE_CHECKING
lazy import errno
lazy import json
lazy import logging
lazy import os
lazy import pickle
lazy import re
lazy import subprocess
lazy import sys
lazy import threading

lazy from pathlib import Path

import click
import pytest
lazy import yaml

lazy from click.testing import CliRunner
lazy from rich.progress import MofNCompleteColumn

from frit.core.threads import get_max_threads, reserve_threads
from frit.core.types.format import FormatBase, FormatMatch, LiteAutodetectionRegistry, _FormatMeta
from frit.frontend._common.workers import initialize_worker
from frit.frontend.cli.util import (
    CONFIG_KEY,
    EXECUTOR_KEY,
    OUTPUT_FORMAT_KEY,
    CLIError,
    ExitStatus,
    OutputFormat,
    _format_size,
    autopatch_option,
    emit_output,
    exclude_formats_option,
    get_executor,
    get_output_format,
    make_progress,
    new_output,
    parse_flags,
    progress_option,
    show_progress,
)
lazy import frit.frontend.cli.util

lazy from frit.config import Config
lazy from frit.core.file.node import CreateFlag
lazy from frit.core.rom.convert import ConversionOption
lazy from tests.helpers import require_hard_links, require_symlinks

if TYPE_CHECKING:
    from typing import Any, Final, Self

    from frit.config import SizeUnit
    from frit.core.file import FileObjectInfo


def test_runtime_imports() -> None:
    '''Runtime dependencies MUST be deferred on 3.15+, with type-only imports absent.'''
    source = Path(__file__).parents[3] / 'packages' / 'frit-frontend-cli' / 'frit' / 'frontend' / 'cli' / 'util.py'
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
assert 'rich_click' not in sys.modules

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
    with pytest.raises(CLIError, match='already exists'):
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
        require_hard_links(tmp_path)
        path.hardlink_to(original)
    else:
        require_symlinks(tmp_path)
        path.symlink_to(original if kind == 'symlink' else tmp_path / 'missing')
    before = set(tmp_path.iterdir())
    with pytest.raises(CLIError, match='already exists'):
        with new_output(path):
            pytest.fail('Existing output was opened')
    assert original.read_bytes() == b'preserve'
    assert set(tmp_path.iterdir()) == before


def _no_links(monkeypatch: pytest.MonkeyPatch) -> None:
    def link(*args: object, **kwargs: object) -> None:
        raise PermissionError(errno.EPERM, 'Operation not permitted')

    monkeypatch.setattr(os, 'link', link)


def test_new_output_without_links(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Publication without hard links MUST create the output and remove temporary data.'''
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
    with pytest.raises(CLIError, match='Output already exists'):
        with new_output(path) as stream:
            stream.write(b'new')
            path.write_bytes(b'concurrent')
    assert path.read_bytes() == b'concurrent'
    assert tuple(tmp_path.iterdir()) == (path,)


def test_cli_error() -> None:
    '''CLIError MUST exit with BAD_ARGUMENTS by default, and MUST keep its values when it is pickled.'''
    error = CLIError('broken')
    assert (str(error), error.exit_status, error.logger_name) == ('broken', ExitStatus.BAD_ARGUMENTS, 'frit.frontend.cli')
    restored = pickle.loads(pickle.dumps(CLIError('broken', ExitStatus.BAD_ROM, logger_name='frit.test')))
    assert (str(restored), restored.exit_status, restored.logger_name) == ('broken', ExitStatus.BAD_ROM, 'frit.test')


def _emit(output_format: OutputFormat | None, data: object, capsys: pytest.CaptureFixture[str]) -> str:
    '''Run emit_output() in a context selecting the specified output format, and return what it printed.'''
    with click.Context(click.Command('test')) as ctx:
        if output_format is not None:
            ctx.meta[OUTPUT_FORMAT_KEY] = output_format
        emit_output(data)
    return capsys.readouterr().out


def test_output_format_default() -> None:
    '''The human output format MUST be used without a context or without a selected format.'''
    assert get_output_format() is OutputFormat.HUMAN
    with click.Context(click.Command('test')):
        assert get_output_format() is OutputFormat.HUMAN


@pytest.mark.parametrize('output_format', (None, OutputFormat.HUMAN))
def test_emit_human(output_format: OutputFormat | None, capsys: pytest.CaptureFixture[str]) -> None:
    '''The human output format MUST print the human-friendly text unchanged.'''
    assert _emit(output_format, 'human text', capsys) == 'human text\n'


@pytest.mark.parametrize(('size', 'units', 'expected'), (
    (0, 'iec', '0.0 B'),
    (1023, 'iec', '1023.0 B'),
    (1024, 'iec', '1.0 KiB'),
    (1536, 'iec', '1.5 KiB'),
    (1024 ** 2, 'iec', '1.0 MiB'),
    (1024 ** 3, 'iec', '1.0 GiB'),
    (1024 ** 5, 'iec', '1024.0 TiB'),
    (999, 'iso', '999.0 B'),
    (1000, 'iso', '1.0 kB'),
    (10 ** 6, 'iso', '1.0 MB'),
    (10 ** 9, 'iso', '1.0 GB'),
    (10 ** 12, 'iso', '1.0 TB'),
    (2 ** 55 + 1, 'bytes', '36028797018963969.0 B'),
    (1024 ** 2, 'kiB', '1024.0 KiB'),
    (1024, 'MiB', '0.0 MiB'),
    (2 * 1024 ** 3, 'GiB', '2.0 GiB'),
    (2 * 1024 ** 4, 'TiB', '2.0 TiB'),
    (1050, 'kB', '1.1 kB'),
    (1049, 'kB', '1.0 kB'),
    (-1500, 'kB', '-1.5 kB'),
    (2 * 10 ** 6, 'MB', '2.0 MB'),
    (2 * 10 ** 9, 'GB', '2.0 GB'),
    (2 * 10 ** 12, 'TB', '2.0 TB'),
))
def test_format_size(size: int, units: SizeUnit, expected: str) -> None:
    '''The configured unit MUST determine how byte counts are rounded and displayed.'''
    assert _format_size(size, units) == expected


@pytest.mark.parametrize(('data', 'expected'), (
    ({}, '{}\n'),
    ([], '[]\n'),
    (('one', 'two'), 'Results\n├── one\n└── two\n'),
    (
        {'items': [1, {'tag': '[red]literal[/red]'}, []], 'missing': None, 'empty': {}, 4: 'a\nb', 'blank': ''},
        'Results\n'
        '├── items\n'
        '│   ├── 1\n'
        '│   ├── [1]\n'
        '│   │   └── tag: [red]literal[/red]\n'
        '│   └── []\n'
        '├── missing: None\n'
        '├── empty: {}\n'
        "├── 4: 'a\\nb'\n"
        "└── blank: ''\n",
    ),
))
def test_emit_human_tree(data: object, expected: str, capsys: pytest.CaptureFixture[str]) -> None:
    '''Human output MUST show nested data in order and display labels literally.'''
    assert _emit(OutputFormat.HUMAN, data, capsys) == expected


def test_emit_human_tree_without_stdout(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Tree output MUST tolerate a missing stdout stream.'''
    with monkeypatch.context() as patch:
        patch.setattr(sys, 'stdout', None)
        emit_output({'name': 'example'})


def test_emit_human_tree_color(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Tree labels MUST only be colored in terminals when NO_COLOR is unset or empty.'''
    from click.testing import _NamedTextIOWrapper

    @click.command()
    def command() -> None:
        emit_output({'name': 'example'})

    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    monkeypatch.setenv('COLUMNS', '80')
    monkeypatch.setenv('NO_COLOR', '')
    runner = CliRunner()
    plain = 'Results\n└── name: example\n'
    assert runner.invoke(command).stdout == plain

    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda self: True)
    terminal = runner.invoke(command)
    assert '\x1b[' in terminal.stdout
    assert click.unstyle(terminal.stdout) == plain

    monkeypatch.setenv('NO_COLOR', '1')
    assert runner.invoke(command).stdout == plain


@pytest.mark.parametrize(('data', 'expected'), (
    ('00001234', "--- '00001234'\n...\n"),
    ('frit 1.0', "--- 'frit 1.0'\n...\n"),
    ({'missing': None, 'list': [None]}, '---\nmissing: null\nlist:\n- null\n...\n'),
    (['b', 'a'], '---\n- b\n- a\n...\n'),
    ({'z': 1, 'a': {'b': 'x ' * 60}}, f"---\nz: 1\na:\n  b: '{'x ' * 60}'\n...\n"),
))
def test_emit_yaml(data: object, expected: str, capsys: pytest.CaptureFixture[str]) -> None:
    '''Strict YAML output MUST have document markers, quote top-level strings, keep key order, and not wrap lines.'''
    output = _emit(OutputFormat.YAML, data, capsys)
    assert output == expected
    assert yaml.safe_load(output) == data


@pytest.mark.parametrize('data', ('00001234', ['b', 'a'], {'z': 1, 'a': {'b': [1, 2]}}, {'missing': None, 'list': [None]}))
def test_emit_json(data: object, capsys: pytest.CaptureFixture[str]) -> None:
    '''JSON output MUST be pretty-printed, and terse JSON output MUST be minified, both on a single document.'''
    pretty = _emit(OutputFormat.JSON, data, capsys)
    terse = _emit(OutputFormat.JSON_TERSE, data, capsys)
    assert pretty == json.dumps(data, indent=2) + '\n'
    assert terse == json.dumps(data, separators=(',', ':')) + '\n'
    assert json.loads(pretty) == json.loads(terse) == data


@pytest.mark.parametrize(('data', 'expected'), (
    (['one two', '"quoted"', 'line\nbreak\r', ''], 'one two\n"quoted"\nline\\nbreak\\r\n\n'),
    (('one', 'two'), 'one\ntwo\n'),
    ([], ''),
    ({}, ''),
    (None, 'null\n'),
    (
        {'items': [{'title': 'one\ntwo', 'a.b': True}, ('a', 'b'), [], {}], 4: None, 'a"b': 3},
        'items[0].title: "one\\ntwo"\n'
        'items[0]["a.b"]: true\n'
        'items[1][0]: "a"\n'
        'items[1][1]: "b"\n'
        '["4"]: null\n'
        '["a\\"b"]: 3\n',
    ),
    ([{'$id': 1}, 'two'], '[0].$id: 1\n[1]: "two"\n'),
))
def test_emit_shell(data: object, expected: str, capsys: pytest.CaptureFixture[str]) -> None:
    '''Shell output MUST print plain string lists and one line per structured leaf.'''
    assert _emit(OutputFormat.SHELL, data, capsys) == expected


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


def test_exclude_formats_unknown(caplog: pytest.LogCaptureFixture) -> None:
    '''`--exclude-test-formats` MUST warn about and drop unknown format IDs.'''
    caplog.set_level(logging.WARNING)
    result = CliRunner().invoke(_exclude_command, ('--exclude-test-formats', 'alpha,bogus,other'))
    assert result.exit_code == 0, result.output
    assert result.stdout == "('alpha',)\n"
    assert [r.getMessage() for r in caplog.records if r.levelname == 'WARNING'] == [
        'Ignoring unknown excluded format IDs: bogus, other',
    ]


def test_publish_new_output_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''publish_new_output MUST translate FileExistsError and OSError into CLIError.'''
    from frit.frontend.cli import util as util_mod

    target = tmp_path / 'out.bin'

    def raise_exists(_tmp: str, _path: Path) -> None:
        raise FileExistsError('exists')

    def raise_os(_tmp: str, _path: Path) -> None:
        raise OSError(13, 'Permission denied')

    monkeypatch.setattr(util_mod, 'publish_core_output', raise_exists)
    with pytest.raises(CLIError, match='Output already exists'):
        util_mod.publish_new_output('tmp', target)

    monkeypatch.setattr(util_mod, 'publish_core_output', raise_os)
    with pytest.raises(CLIError, match='Unable to create output'):
        util_mod.publish_new_output('tmp', target)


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
    config = Config.model_validate({'version': 1, 'exclude-formats': {'rom': ['ALPHA']}})
    monkeypatch.setattr(frit.frontend.cli.util, 'get_config', lambda: config)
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
        config = Config.model_validate({'version': 1, 'cli': {'autopatch': configured}})
        monkeypatch.setattr(frit.frontend.cli.util, 'get_config', lambda: config)
    result = CliRunner().invoke(_autopatch_command, arguments)
    assert result.exit_code == 0, result.output
    assert result.output == f'{expected!r}\n'


def _context(workers: int) -> click.Context:
    '''Return a context for an invocation with `concurrency.workers` set to `workers`.'''
    ctx = click.Context(click.Command('test'))
    ctx.meta[CONFIG_KEY] = Config.model_validate({'version': 1, 'concurrency': {'workers': workers}})
    return ctx


def test_get_executor_none() -> None:
    '''No pool MUST be used outside of an invocation, or when `concurrency.workers` is 0.'''
    assert get_executor() is None

    with _context(0):
        assert get_executor() is None


def test_get_executor(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The pool MUST have `concurrency.workers` processes, be shared by the invocation, and be shut down when it ends.'''
    from concurrent.futures import ProcessPoolExecutor

    created: list[dict[str, object]] = []
    shutdowns: list[tuple[bool, bool]] = []

    class _Pool(ProcessPoolExecutor):
        __slots__ = ()

        def __init__(self: Self, **kwargs: Any) -> None:
            created.append(kwargs)
            super().__init__(**kwargs)

        def shutdown(self: Self, wait: bool = True, *, cancel_futures: bool = False) -> None:
            shutdowns.append((wait, cancel_futures))
            super().shutdown(wait=wait, cancel_futures=cancel_futures)

    monkeypatch.setattr(frit.frontend.cli.util, 'ProcessPoolExecutor', _Pool)

    with _context(3) as ctx:
        with click.Context(click.Command('child'), parent=ctx):
            pool = get_executor()

        assert pool is not None
        assert get_executor() is pool
        assert ctx.meta[EXECUTOR_KEY] is pool
        assert shutdowns == []

    assert [x['max_workers'] for x in created] == [3]
    assert created[0]['initializer'] is initialize_worker
    assert shutdowns == [(True, True)]


def test_get_executor_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    '''A pool that cannot be started MUST NOT leave the forwarding of log records running.'''
    from logging.handlers import QueueListener

    stopped: list[bool] = []
    real_stop = QueueListener.stop

    def stop(self: QueueListener) -> None:
        stopped.append(True)
        real_stop(self)

    def fail(**_kwargs: object) -> None:
        raise OSError('too many processes')

    monkeypatch.setattr(QueueListener, 'stop', stop)
    monkeypatch.setattr(frit.frontend.cli.util, 'ProcessPoolExecutor', fail)

    with _context(1) as ctx, pytest.raises(OSError, match='too many processes'):
        get_executor()

    assert stopped == [True]
    assert EXECUTOR_KEY not in ctx.meta


def test_make_progress_times() -> None:
    '''Progress bars end with the elapsed and remaining time.'''
    stream = io.StringIO()
    with make_progress(stream, MofNCompleteColumn()) as display:
        display.console.width = 120
        display.add_task('Work', total=4)
        display.refresh()
    # The display is drawn as on a terminal, so control sequences are removed first.
    lines = re.sub(r'\x1b\[[0-9;?]*[A-Za-z]', '', stream.getvalue()).replace('\r', '\n').splitlines()
    line = [line for line in lines if line.strip()][-1].rstrip()
    assert re.search(r' 0/4 \d+:\d\d:\d\d -:--:--$', line)


def test_make_progress_background_refresh() -> None:
    '''Progress bars refresh from a thread that is not reserved against the thread limit.'''
    before = set(threading.enumerate())
    with make_progress(io.StringIO(), MofNCompleteColumn()) as display:
        assert display.live.auto_refresh
        (refresher,) = set(threading.enumerate()) - before
        assert refresher.is_alive()
        with reserve_threads(get_max_threads()) as reservation:
            assert reservation.count == get_max_threads() - 1
    # Rich signals the thread to stop without waiting for it to finish.
    refresher.join(5)
    assert not refresher.is_alive()


class _Stream(io.StringIO):
    '''A text stream that reports whether it is a terminal as given.'''
    __slots__ = ('__terminal',)

    def __init__(self: Self, *, terminal: bool) -> None:
        super().__init__()
        self.__terminal = terminal

    def isatty(self: Self) -> bool:
        return self.__terminal


@pytest.mark.parametrize(('args', 'terminal', 'expected'), (
    ((), True, True),
    ((), False, False),
    (('--progress',), False, True),
    (('--progress',), True, True),
    (('--no-progress',), True, False),
    (('--no-progress',), False, False),
))
def test_progress_option(args: tuple[str, ...], terminal: bool, expected: bool) -> None:
    '''--progress MUST force progress bars, --no-progress MUST suppress them, and the default MUST follow the terminal.'''
    shown: list[bool] = []

    @click.command()
    @progress_option()
    def command() -> None:
        shown.append(show_progress(_Stream(terminal=terminal)))

    result = CliRunner().invoke(command, args)
    assert result.exit_code == 0, result.output
    assert shown == [expected]


@pytest.mark.parametrize('forced', (None, True))
def test_show_progress_requirements(forced: bool | None) -> None:
    '''Progress bars MUST NOT be shown for other output formats or without a stream, even with --progress.'''
    assert not show_progress(None)
    with click.Context(click.Command('test')) as ctx:
        ctx.meta[frit.frontend.cli.util.PROGRESS_KEY] = forced
        assert not show_progress(None)
        ctx.meta[OUTPUT_FORMAT_KEY] = OutputFormat.JSON
        assert not show_progress(_Stream(terminal=True))


def test_show_progress_without_context() -> None:
    '''Without a context, progress bars MUST follow whether the stream is a terminal.'''
    assert show_progress(_Stream(terminal=True))
    assert not show_progress(_Stream(terminal=False))


@pytest.mark.parametrize('terminal', (False, True))
def test_make_progress_forced(terminal: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Progress bars MUST be drawn on any stream, but MUST only be colored on a terminal.'''
    monkeypatch.delenv('NO_COLOR', raising=False)
    monkeypatch.setenv('TERM', 'xterm-256color')
    stream = _Stream(terminal=terminal)
    with make_progress(stream, MofNCompleteColumn()) as display:
        display.add_task('Work', total=4)
        display.refresh()
        assert (display.console.color_system is not None) is terminal
    assert 'Work' in stream.getvalue()


def test_new_output_block_errors(tmp_path: Path) -> None:
    '''Errors raised while writing MUST propagate unchanged, without publishing partial output.'''
    with pytest.raises(OSError, match='disk failed') as raised:
        with new_output(tmp_path / 'output') as stream:
            stream.write(b'partial')
            raise OSError(errno.EIO, 'disk failed')
    assert not isinstance(raised.value, CLIError)
    assert not tuple(tmp_path.iterdir())


def test_parse_flags() -> None:
    '''Flags MUST be parsed by their declared types, with bare boolean flags set and integers accepting base prefixes.'''
    declared = {
        'on': CreateFlag(type=bool, default=False, doc='A switch.'),
        'level': CreateFlag(type=int, default=0, doc='A number.'),
        'mode': CreateFlag(type=str, default='a', doc='A mode.'),
    }

    assert parse_flags(declared, ('on', 'level=0x10', 'mode=b'), 'test files') == {'on': True, 'level': 16, 'mode': 'b'}
    assert parse_flags(declared, ('on=no',), 'test files') == {'on': False}
    assert parse_flags(declared, (), 'test files') == {}


@pytest.mark.parametrize(('values', 'message'), (
    (('other',), "Unknown flag 'other' for test files"),
    (('on', 'on=yes'), "Flag 'on' given more than once"),
    (('level',), "Flag 'level' requires a value"),
    (('level=ten',), "Invalid value for flag 'level'"),
    (('on=maybe',), "Invalid value for flag 'on'"),
))
def test_parse_flags_invalid(values: tuple[str, ...], message: str) -> None:
    '''Unknown, repeated, missing, and unparsable flag values MUST be rejected as bad --flags parameters.'''
    declared = {
        'on': CreateFlag(type=bool, default=False, doc='A switch.'),
        'level': CreateFlag(type=int, default=0, doc='A number.'),
    }

    with pytest.raises(click.BadParameter, match=re.escape(message)) as caught:
        parse_flags(declared, values, 'test files')

    assert caught.value.param_hint == '--flags'

    with pytest.raises(click.BadParameter) as caught:
        parse_flags(declared, values, 'test files', option='--other')
    assert caught.value.param_hint == '--other'


@pytest.mark.parametrize(('value', 'expected'), (
    ('codecs=', ()),
    ('codecs= ', ()),
    ('codecs=cdzs', ('cdzs',)),
    ('codecs=a, b ,c=d', ('a', 'b', 'c=d')),
))
def test_parse_flags_list(value: str, expected: tuple[str, ...]) -> None:
    '''Lists MUST be split at commas, without surrounding whitespace, and be empty without a value.'''
    declared = {'codecs': ConversionOption(type=tuple, doc='Codecs.')}
    assert parse_flags(declared, (value,), 'test files') == {'codecs': expected}


@pytest.mark.parametrize('value', ('codecs', 'codecs=a,,b', 'codecs=a, ', 'codecs=,'))
def test_parse_flags_list_invalid(value: str) -> None:
    declared = {'codecs': ConversionOption(type=tuple, doc='Codecs.')}
    with pytest.raises(click.BadParameter, match='requires a value|Empty items'):
        parse_flags(declared, (value,), 'test files')
