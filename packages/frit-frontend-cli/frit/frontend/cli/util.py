# Copyright (c) 2025-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Utilities for frit CLI commands.'''

import logging

from contextlib import contextmanager
from enum import Enum, IntEnum, unique
from threading import Lock
from typing import TYPE_CHECKING, cast, overload
lazy import functools
lazy import json
lazy import multiprocessing
lazy import os
lazy import re
lazy import sys

lazy from concurrent.futures import ProcessPoolExecutor
lazy from logging.handlers import QueueListener

lazy import rich_click as click
lazy import yaml

lazy from rich.console import Console
lazy from rich.measure import Measurement
lazy from rich.progress import BarColumn, DownloadColumn, Progress, ProgressColumn, TextColumn, TimeElapsedColumn, TimeRemainingColumn
lazy from rich.syntax import Syntax
lazy from rich.text import Text
lazy from rich.tree import Tree

from frit.core.types.exceptions import FRITException
lazy from frit.config import CONFIG_VERSION, Config
lazy from frit.core.dat.types import FILE_HASHES, MATCH_HASHES
lazy from frit.core.file.patch import observe_patching
lazy from frit.core.rom.hash import ALL_SELECTION, DEFAULT_SELECTION, OPTIONAL_HASHES
lazy from frit.core.util import new_output as core_new_output, publish_new_output as publish_core_output
lazy from frit.frontend._common.match_hashes import match_hash_warnings, select_match_hashes
lazy from frit.frontend._common.workers import ForwardHandler, initialize_worker
lazy from frit.frontend.cli._progress import GroupedProgress, ReportingProgress
lazy from frit.frontend.cli._status import get_status

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Mapping, Sequence
    from multiprocessing.queues import Queue
    from pathlib import Path
    from typing import IO, Any, Final, Self, TextIO, TypeVar

    from rich.status import Status

    from frit.config import SizeUnit
    from frit.core.dat.collection import DatabaseCollection
    from frit.core.file.node import CreateFlag, CreateFlagValue
    from frit.core.file.patch import PatchStage
    from frit.core.rom.convert import ConversionOption, ConversionOptionValue
    from frit.core.types.options import OptionValue

    from .format_id import FormatRegistry

    _F = TypeVar('_F', bound=Callable[..., Any])

_LOGGER: Final = logging.getLogger(__name__)


@contextmanager
def new_output(path: Path) -> Generator[IO[bytes], None, None]:
    '''Write a new output and publish it once complete, reporting failures as command errors.

       Like frit.core.util.new_output(), this writes to a temporary file
       beside `path` and publishes the completed file. If hard links and
       exclusive renames are unavailable, a file created by another
       program between the destination check and rename can be replaced.
       Temporary data is removed when the context exits.'''
    if os.path.lexists(path):
        raise CLIError(f'Output already exists: {path}')

    written = False
    try:
        with core_new_output(path) as stream:
            yield stream
            written = True
    except OSError as error:
        # Errors from the caller's block are its own to report.
        if not written:
            raise
        if isinstance(error, FileExistsError):
            raise CLIError(f'Output already exists: {path}') from error
        raise CLIError(f'Unable to create output {path}: {error.strerror}') from error


def publish_new_output(temporary: str, path: Path) -> None:
    '''Publish a completed temporary file on the same filesystem without replacing an existing file.'''
    try:
        publish_core_output(temporary, path)
    except FileExistsError as error:
        raise CLIError(f'Output already exists: {path}') from error
    except OSError as error:
        raise CLIError(f'Unable to create output {path}: {error.strerror}') from error


@unique
class ExitStatus(IntEnum):
    '''Enumerable of exit statuses, to make it easier to understand code.'''
    __slots__ = ()
    SUCCESS = 0
    BAD_ARGUMENTS = 1
    FAILED_TO_OPEN_FILE = 2
    AUTODETECTION_FAILED = 3
    BAD_ROM = 4
    INVALID_FORMAT = 5
    BAD_PATCH = 6
    INVALID_SOURCE = 7
    PATCH_FAILED = 8
    NO_PATCHES = 9
    NOT_SUPPORTED = 10
    BAD_CONTAINER = 11
    BAD_DAT = 12
    NO_MATCH = 13
    BAD_CONFIGURATION = 14
    PARTIAL_FAILURE = 15


class CLIError(FRITException):
    '''Raised to end the command with an error that is not about how it was used.

       The message is logged as an error by the logger named `logger_name`,
       and frit exits with `exit_status`. Problems with the arguments of a
       command are reported with `click.UsageError` and its subclasses
       instead, which are shown even if logging is disabled.'''
    __slots__ = ('exit_status', 'logger_name')

    def __init__(
        self: Self, message: str, exit_status: ExitStatus = ExitStatus.BAD_ARGUMENTS, *, logger_name: str = 'frit.frontend.cli',
    ) -> None:
        super().__init__(message)
        self.exit_status = exit_status
        self.logger_name = logger_name

    def __reduce__(self: Self) -> tuple[Callable[..., Self], tuple[str, ExitStatus], dict[str, object] | None]:
        return functools.partial(type(self), logger_name=self.logger_name), (str(self), self.exit_status), self.__dict__ or None


@unique
class OutputFormat(Enum):
    '''Formats that command output can be written in.

       HUMAN output is intended for people. It may include status messages
       or progress bars when the corresponding stream is connected to a terminal.
       Its output may change across versions of frit. Scripts and other
       tools should use one of the other formats. Key ordering may change
       in any format.'''
    __slots__ = ()
    HUMAN = 'human'
    YAML = 'yaml'
    JSON = 'json'
    JSON_TERSE = 'json-terse'
    SHELL = 'shell'


OUTPUT_FORMAT_KEY: Final = 'frit.frontend.cli.output_format'

#: Value of the `--exclude-*-formats` options that excludes no formats.
NO_FORMATS: Final = 'none'

#: Key in `click.Context.meta` holding the effective `frit.config.Config` for the current invocation.
CONFIG_KEY: Final = 'frit.frontend.cli.config'

#: Key in `click.Context.meta` holding the path given with `--config-file`, or `None` if it was not given.
CONFIG_FILE_KEY: Final = 'frit.frontend.cli.config_file'

#: Key in `click.Context.meta` holding the value of `--progress/--no-progress`, which is None when neither was given.
PROGRESS_KEY: Final = 'frit.frontend.cli.progress'

#: Key in the `meta` of the root `click.Context` holding the pool of worker processes returned by get_executor().
EXECUTOR_KEY: Final = 'frit.frontend.cli.executor'

_EXECUTOR_LOCK: Final = Lock()


def get_output_format() -> OutputFormat:
    '''Return the output format selected for the current invocation.

       Commands invoked without the top-level group use the human-friendly format.'''
    ctx = click.get_current_context(silent=True)
    return OutputFormat.HUMAN if ctx is None else cast(OutputFormat, ctx.meta.get(OUTPUT_FORMAT_KEY, OutputFormat.HUMAN))


@contextmanager
def processing_status(message: str, *, quiet: bool = False) -> Generator[Status | None, None, None]:
    '''Show a transient status on stderr for human output on a terminal.'''
    stderr = sys.stderr
    if quiet or get_output_format() is not OutputFormat.HUMAN or stderr is None or not stderr.isatty():
        yield None
        return

    console = Console(file=stderr, color_system=None if os.environ.get('NO_COLOR') else 'auto')
    with console.status(message) as status:
        @contextmanager
        def patch_progress(stage: PatchStage) -> Generator[None, None, None]:
            previous = status.status
            title = 'Detecting automatic patches' if stage == 'checking' else 'Applying Patch'
            # Supplying the spinner makes Rich refresh immediately.
            status.update(title, spinner='dots')
            try:
                yield
            finally:
                status.update(previous, spinner='dots')

        with observe_patching(patch_progress):
            yield status


def progress_option() -> Callable[[_F], _F]:
    '''Return a decorator adding the `--progress/--no-progress` option to a command that may show a progress bar.

       The value is not passed to the command, but is stored for
       show_progress() to use.'''
    def store(ctx: click.Context, param: click.Parameter, value: bool | None) -> None:
        ctx.meta[PROGRESS_KEY] = value

    return click.option(
        '--progress/--no-progress', default=None, expose_value=False, callback=store,
        help=('Always show progress bars for human output, even when they would be written somewhere other than a '
              'terminal, or never show them. By default they are only shown on a terminal.'),
    )


def show_progress(stream: TextIO | None) -> bool:
    '''Return whether a progress bar should be shown on `stream`.

       Progress bars are only shown for human output. `--progress` shows
       them whether or not `stream` is a terminal, `--no-progress` never
       shows them, and otherwise they are shown only when `stream` is a
       terminal.'''
    if get_output_format() is not OutputFormat.HUMAN or stream is None:
        return False
    ctx = click.get_current_context(silent=True)
    forced = None if ctx is None else cast('bool | None', ctx.meta.get(PROGRESS_KEY))
    return stream.isatty() if forced is None else forced


def make_progress(
    stream: TextIO, counter: ProgressColumn, *columns: ProgressColumn, groups: Sequence[str] | None = None,
    redirect_stderr: bool = False,
) -> Progress:
    '''Create a terminal display that refreshes on callbacks and from a background thread.

       The display is redrawn whenever a task is updated with
       ``refresh=True``, and also four times a second by a thread that
       Rich starts while the display is running, so that the elapsed and
       remaining times keep advancing between updates. That thread only
       redraws the terminal and does no processing, so it is deliberately
       not reserved with `frit.core.threads.reserve_threads()` and does
       not count towards the `concurrency.readers` limit.

       Each task is shown with its description, a bar, `counter`, any
       further `columns`, the time elapsed, and the estimated time
       remaining, and the bar grows to fill the width of the terminal.
       The time remaining is shown as `-:--:--` until enough progress
       has been made to estimate it, and is left blank when the total is
       unknown. The display is always rendered as it is on a terminal, so
       that it is shown when `--progress` is given for another stream, but
       is only colored on a terminal.

       The overall progress of the tasks shown is also reported with the
       status report of the invocation, if there is one. With `groups`,
       the tasks are kept together by their `group` field, in the order of
       `groups`, as described for GroupedProgress. With `redirect_stderr`,
       or when `stream` is `sys.stderr` and a terminal, what is written to
       `sys.stderr` while the display is shown is printed above it instead
       of through it.'''
    redirect_stderr = redirect_stderr or (stream is sys.stderr and stream.isatty())
    arguments: dict[str, Any] = {
        'console': Console(file=stream, force_terminal=True, color_system='auto' if stream.isatty() else None),
        'auto_refresh': True, 'refresh_per_second': 4, 'redirect_stdout': False, 'redirect_stderr': redirect_stderr, 'expand': True,
        'status': get_status(),
    }
    shown = (
        TextColumn('{task.description}', style='progress.description', markup=False), BarColumn(bar_width=None), counter, *columns,
        TimeElapsedColumn(), TimeRemainingColumn(),
    )
    return ReportingProgress(*shown, **arguments) if groups is None else GroupedProgress(*shown, groups=groups, **arguments)


@contextmanager
def copy_progress(description: str, total: Callable[[], int]) -> Generator[Callable[[int], None] | None, None, None]:
    '''Show the bytes copied out of a total on stderr when show_progress() allows it.

       `total` is only called once the bar is shown, so that measuring the
       data to be copied costs nothing when no progress is shown. Until it
       returns, the bar is shown without a total. Yields a callback that
       adds its argument to the number of bytes copied, or None when no
       progress is shown.'''
    stderr = sys.stderr
    if not show_progress(stderr):
        yield None
        return

    with make_progress(stderr, DownloadColumn()) as display:
        task = display.add_task(description, total=None)
        display.refresh()
        display.update(task, total=total(), refresh=True)

        def advance(copied: int) -> None:
            display.update(task, advance=copied, refresh=True)

        yield advance


def get_config() -> Config:
    '''Return the effective configuration for the current invocation.

       This is the loaded configuration with the global options given on
       the command line applied on top. The top-level group only loads the
       configuration for commands that use it; commands that it does not
       load the configuration for, and commands invoked without the
       top-level group, use the default configuration.'''
    ctx = click.get_current_context(silent=True)
    config = None if ctx is None else ctx.meta.get(CONFIG_KEY)
    return Config(version=CONFIG_VERSION) if config is None else cast(Config, config)


def _shutdown(pool: ProcessPoolExecutor, listener: QueueListener, log_queue: Queue[logging.LogRecord]) -> None:
    '''Stop a pool created by get_executor() and the forwarding of the log records of its worker processes.'''
    pool.shutdown(wait=True, cancel_futures=True)
    listener.stop()
    log_queue.close()
    log_queue.join_thread()


def get_executor() -> ProcessPoolExecutor | None:
    '''Return the pool of worker processes used to process several files in parallel during the current invocation.

       The pool has as many worker processes as `concurrency.worker_processes` gives, which load the
       plugin modules selected by the effective configuration, apply
       `concurrency.readers`, and send their log records to this process.
       It is started the first time this is called during an invocation,
       and shut down when the invocation ends. None is returned when
       `concurrency.workers` is 0, so that the files are processed in this
       process, and outside of an invocation.'''
    ctx = click.get_current_context(silent=True)

    if ctx is None:
        return None

    config = get_config()
    workers = config.concurrency.worker_processes

    if workers == 0:
        return None

    root = ctx.find_root()

    with _EXECUTOR_LOCK:
        pool = cast('ProcessPoolExecutor | None', root.meta.get(EXECUTOR_KEY))

        if pool is None:
            context = multiprocessing.get_context()
            log_queue: Queue[logging.LogRecord] = context.Queue()
            listener = QueueListener(log_queue, ForwardHandler())
            listener.start()

            try:
                pool = ProcessPoolExecutor(
                    max_workers=workers,
                    mp_context=context,
                    initializer=initialize_worker,
                    initargs=(config, log_queue, logging.getLogger().getEffectiveLevel()),
                )
            except BaseException:
                listener.stop()
                log_queue.close()
                raise

            root.meta[EXECUTOR_KEY] = pool
            root.call_on_close(functools.partial(_shutdown, pool, listener, log_queue))

        return pool


def _emit_structured_output(output: str, lexer: str) -> None:
    '''Write serialized output, highlighting its syntax on a terminal.'''
    stdout = sys.stdout
    if stdout is not None and stdout.isatty():
        console = Console(file=stdout)
        if console.color_system is not None and not console.no_color:
            highlighted = Syntax(output, lexer, theme='ansi_dark').highlight(output)
            console.print(highlighted, end='', soft_wrap=True)
            return
    click.echo(output, nl=False)


def _tree_text(value: object) -> str:
    '''Display a value literally, escaping control characters and empty strings.'''
    text = str(value)
    return text if text and text.isprintable() else repr(text)


_IEC_UNITS: Final = ('bytes', 'kiB', 'MiB', 'GiB', 'TiB')
_ISO_UNITS: Final = ('bytes', 'kB', 'MB', 'GB', 'TB')
_UNIT_SCALES: Final = frozendict({
    **{unit: 1024 ** index for index, unit in enumerate(_IEC_UNITS)},
    **{unit: 1000 ** index for index, unit in enumerate(_ISO_UNITS)},
})


def _format_size(size: int, units: SizeUnit) -> str:
    '''Display a byte count with one decimal digit in the selected unit.'''
    magnitude = abs(size)
    unit: str = units
    if units in ('iec', 'iso'):
        candidates = _IEC_UNITS if units == 'iec' else _ISO_UNITS
        unit = next((candidate for candidate in reversed(candidates[1:]) if magnitude >= _UNIT_SCALES[candidate]), 'bytes')

    scale = _UNIT_SCALES[unit]
    # Round in integer arithmetic so byte counts keep their precision even above the range of exact floats.
    whole, fractional = divmod((magnitude * 10 + scale // 2) // scale, 10)
    sign = '-' if size < 0 else ''
    label = {'bytes': 'B', 'kiB': 'KiB'}.get(unit, unit)
    return f'{sign}{whole}.{fractional} {label}'


def _add_tree_node(tree: Tree, value: object, label: Text, units: SizeUnit | None) -> None:
    '''Add a value as a leaf or a branch of the output tree.'''
    match value:
        case dict() | list() | tuple() if value:
            _fill_tree(tree.add(label), value, units)
        case _:
            if label:
                label.append(': ')
            label.append(_tree_text(value))
            tree.add(label)


def _fill_tree(tree: Tree, data: dict[object, object] | list[object] | tuple[object, ...], units: SizeUnit | None) -> None:
    '''Populate a tree with mapping entries or sequence items in order.'''
    if isinstance(data, dict):
        for key, value in data.items():
            if (units is not None and type(value) is int and isinstance(key, str)
                    and (key in ('size', 'length', 'freed') or key.endswith(('_size', '_bytes')))):
                value = _format_size(value, units)
            child_units = None if key in ('header', 'headers') else units
            _add_tree_node(tree, value, Text.assemble((_tree_text(key), 'cyan')), child_units)
    else:
        for index, value in enumerate(data):
            label = Text(f'[{index}]', style='cyan') if value and isinstance(value, (dict, list, tuple)) else Text()
            _add_tree_node(tree, value, label, units)


def _emit_human_output(data: object) -> None:
    '''Print scalars directly and render collections as a tree.'''
    if not isinstance(data, (dict, list, tuple)):
        click.echo(data)
        return

    stdout = sys.stdout
    if stdout is None:
        return
    if data:
        root = Tree('Results')
    else:
        root = Tree('{}' if isinstance(data, dict) else '[]')
    _fill_tree(root, data, get_config().cli.units)
    terminal = stdout.isatty()
    console = Console(file=stdout, color_system='auto' if terminal and not os.environ.get('NO_COLOR') else None)
    if not terminal:
        # Preserve long values such as paths when the output is redirected.
        console.width = Measurement.get(console, console.options.update_width(sys.maxsize), root).maximum
    console.print(root)


def _shell_leaves(data: object, path: str = '') -> Generator[str, None, None]:
    '''Yield structured output lines in traversal order.'''
    if isinstance(data, dict):
        for key, value in data.items():
            name = key if isinstance(key, str) else json.dumps(key)
            if re.fullmatch(r'[a-zA-Z_$][a-zA-Z0-9_$]*', name):
                child = f'{path}.{name}' if path else name
            else:
                child = f'{path}[{json.dumps(name)}]'
            yield from _shell_leaves(value, child)
    elif isinstance(data, (list, tuple)):
        for index, value in enumerate(data):
            yield from _shell_leaves(value, f'{path}[{index}]')
    else:
        value = json.dumps(data)
        yield f'{path}: {value}' if path else value


def _emit_shell_output(data: object) -> None:
    '''Emit plain strings or one line for each scalar in structured output.'''
    if isinstance(data, str):
        data = (data,)

    if isinstance(data, (list, tuple)) and all(isinstance(item, str) for item in data):
        lines = (item.replace('\r', r'\r').replace('\n', r'\n') for item in data)
    else:
        lines = _shell_leaves(data)

    for line in lines:
        click.echo(line)


def emit_output(data: object) -> None:
    '''Write command output to stdout in the selected output format.

       `data` is the structured output, which must be serializable as
       YAML and JSON, with missing values as None so that they are
       written as null. Human output presents collections as a tree.
       YAML and JSON output is syntax highlighted on color terminals.
       In the strict YAML format, a top-level string is always quoted.'''
    match get_output_format():
        case OutputFormat.HUMAN:
            _emit_human_output(data)
        case OutputFormat.YAML:
            _emit_structured_output(yaml.dump(
                data,
                default_flow_style=False,
                default_style="'" if isinstance(data, str) else None,
                explicit_start=True,
                explicit_end=True,
                sort_keys=False,
                width=float('inf'),
            ), 'yaml')
        case OutputFormat.JSON:
            _emit_structured_output(json.dumps(data, indent=2) + '\n', 'json')
        case OutputFormat.JSON_TERSE:
            _emit_structured_output(json.dumps(data, separators=(',', ':')) + '\n', 'json')
        case OutputFormat.SHELL:
            _emit_shell_output(data)


def dump_yaml(data: Any) -> str:
    '''Convert the specified data to YAML.'''
    return yaml.dump(
        data,
        default_flow_style=False,
        sort_keys=False,
        width=float('inf'),
    )


def _parse_list(raw: str) -> tuple[str, ...]:
    '''Split a list of strings at its commas, without surrounding whitespace. Raises ValueError for empty items.'''
    if not raw.strip():
        return ()

    items = tuple(item.strip() for item in raw.split(','))

    if not all(items):
        raise ValueError('Empty items are not allowed in a list')

    return items


@overload
def parse_flags(
    declared: Mapping[str, CreateFlag], values: Sequence[str], kind: str, /, *, option: str = '--flags',
) -> dict[str, CreateFlagValue]: ...


@overload
def parse_flags(
    declared: Mapping[str, ConversionOption], values: Sequence[str], kind: str, /, *, option: str = '--flags',
) -> dict[str, ConversionOptionValue]: ...


def parse_flags(
    declared: Mapping[str, CreateFlag] | Mapping[str, ConversionOption], values: Sequence[str], kind: str, /, *, option: str = '--flags',
) -> dict[str, CreateFlagValue] | dict[str, ConversionOptionValue]:
    '''Parse `NAME[=VALUE]` items given with the option named by `option` against the flags or conversion options a format declares.

       Boolean flags given without a value are set to True. Integers are
       parsed with any base prefix Python accepts. Lists of strings are
       separated by commas, and empty if nothing follows the `=`. `kind` describes the
       files of the format in errors, such as `zip containers`. Raises
       click.BadParameter for unknown flags, flags given more than once,
       and values that cannot be parsed. The values are not checked
       against declared choices; formats check them themselves.'''
    flags: dict[str, OptionValue] = {}

    for item in values:
        name, separator, raw = item.partition('=')
        flag = declared.get(name)

        if flag is None:
            raise click.BadParameter(f'Unknown flag {name!r} for {kind}', param_hint=option)

        if name in flags:
            raise click.BadParameter(f'Flag {name!r} given more than once', param_hint=option)

        try:
            if flag.type is bool:
                flags[name] = click.BOOL.convert(raw, None, None) if separator else True
            elif not separator:
                raise ValueError(f'Flag {name!r} requires a value')
            elif flag.type is int:
                flags[name] = int(raw, 0)
            elif flag.type is tuple:
                flags[name] = _parse_list(raw)
            else:
                flags[name] = raw
        except (ValueError, click.BadParameter) as error:
            raise click.BadParameter(f'Invalid value for flag {name!r}: {error}', param_hint=option) from error

    return cast('dict[str, CreateFlagValue] | dict[str, ConversionOptionValue]', flags)


def exclude_formats_option(
    registry: Callable[[], FormatRegistry],
    kind: str,
    config_default: Callable[[Config], tuple[str, ...]] | None = None,
) -> Callable[[_F], _F]:
    '''Return a decorator adding an option to exclude formats of a given kind from use to a command.

       The option is named `--exclude-<kind>-formats`, and takes a
       comma-separated list of format IDs, which is passed to the
       command as the `exclude_<kind>_formats` parameter as a tuple of
       IDs, with `kind` in lower case. Empty items are ignored. The value
       `none`, matched ignoring case, or an empty value excludes no
       formats, and `none` cannot be combined with format IDs. `kind`
       also names the type of format, such as ROM or patch, in messages.

       When the option is not given, the IDs returned by `config_default`
       for the effective configuration are used, or no formats are
       excluded if `config_default` is `None`.

       The IDs are normalized with the `normalize_excluded()` method of
       the registry returned by `registry`, which matches them ignoring
       case against the registered formats, including those provided by
       plugins, and logs a warning for and drops unknown IDs.'''
    name = kind.lower()

    def parse(ctx: click.Context, param: click.Parameter, value: str | None) -> tuple[str, ...]:
        if value is None:
            ids = () if config_default is None else config_default(get_config())
        else:
            ids = tuple(x.strip() for x in value.split(',') if x.strip())

            if any(x.lower() == NO_FORMATS for x in ids):
                if len(ids) > 1:
                    raise click.BadParameter(f'{NO_FORMATS!r} cannot be combined with {kind} format IDs')
                return ()

        return registry().normalize_excluded(ids) if ids else ()

    return click.option(
        f'--exclude-{name}-formats', f'exclude_{name}_formats', default=None,
        metavar='FORMAT[,FORMAT...]|none', callback=parse,
        help=(
            f'Comma-separated list of {kind} format IDs to never use, including during format autodetection, '
            f'or {NO_FORMATS!r} to exclude no formats. Defaults to the exclude-formats.{name} configuration key.'
        ),
    )


def hash_selection_option(name: str, purpose: str, details: str, /) -> Callable[[_F], _F]:
    '''Return a decorator adding an option to select some of the MATCH_HASHES to a command.

       `name` is that of the option, and `purpose` says in the help what the
       hashes are for. `details` holds further sentences for the
       help. The names of the selected hashes are passed to the command
       as the parameter named after the option. Invalid and empty
       selections are usage errors.'''
    def parse(ctx: click.Context, param: click.Parameter, value: str | None) -> tuple[str, ...]:
        try:
            return select_match_hashes(None if value is None else [item for item in value.split(',') if item.strip()])
        except ValueError as e:
            raise click.BadParameter(str(e)) from e

    return click.option(
        f'--{name}', name.replace('-', '_'), default=None, callback=parse, metavar='[+|-]HASH[,...]',
        help=(
            f'Comma-separated list of the hashes to {purpose}, from {", ".join(MATCH_HASHES)}. '
            f'{", ".join(OPTIONAL_HASHES)} need optional packages; run `frit features` to see which hashes are available. '
            f'Prefix a hash with + to add it to the default hashes ({", ".join(FILE_HASHES)}), or with - to remove it, '
            f'use {DEFAULT_SELECTION!r} to select the default hashes, and use {ALL_SELECTION!r} to select all available hashes. '
            f'{details}'
        ),
    )


def match_hashes_option() -> Callable[[_F], _F]:
    '''Return a decorator adding the `--match-hashes` option to a command, as for hash_selection_option().'''
    return hash_selection_option(
        'match-hashes', 'match files by',
        'Every selected hash that a DAT records for a file must be equal. DAT disk items only match if sha1 is selected.',
    )


def warn_match_hashes(collection: DatabaseCollection, hashes: Sequence[str]) -> None:
    '''Log a warning for each DAT that records none of the selected hashes.'''
    for message in match_hash_warnings(collection, hashes):
        _LOGGER.warning(message)


def raw_fallback_option(default_help: str | None = None) -> Callable[[_F], _F]:
    '''Return a decorator adding the raw fallback option, defaulting to the configuration.

       If the default depends on more than the configuration, `default_help`
       describes it in the help, and the command is passed None when the
       option is not given.'''

    def parse(ctx: click.Context, param: click.Parameter, value: bool | None) -> bool | None:
        return get_config().raw_fallback if value is None and default_help is None else value

    return click.option(
        '--raw-fallback/--no-raw-fallback', default=None, callback=parse,
        help=f'Use the raw format for unrecognized files. {default_help or "Defaults to the raw-fallback configuration key."}',
    )


def autopatch_option() -> Callable[[_F], _F]:
    '''Return a decorator adding the `--autopatch/--no-autopatch` option to a command.

       The value is passed to the command as the `autopatch` parameter.
       When neither option is given, the `cli.autopatch` key of the
       effective configuration is used.'''
    def parse(ctx: click.Context, param: click.Parameter, value: bool | None) -> bool:
        return get_config().cli.autopatch if value is None else value

    return click.option(
        '--autopatch/--no-autopatch', 'autopatch', default=None, callback=parse,
        help='Automatically softpatch the ROM with discovered patches. Defaults to the cli.autopatch configuration key.',
    )
