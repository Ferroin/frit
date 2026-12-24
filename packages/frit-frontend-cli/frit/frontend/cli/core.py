# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Core CLI functionality for frit.'''

import importlib.util

from pathlib import Path
from typing import TYPE_CHECKING, Self, get_args
lazy import logging.config
lazy import os
lazy import sys

lazy from dataclasses import replace

import rich_click as click

lazy from rich.console import Console

from frit.config import SizeUnit
lazy from frit.config import Config, ConfigError, LoggingConfig, load_config, load_plugin_modules
lazy from frit.frontend._common.workers import apply_core_settings

from ._group import Group
from ._help import HelpCommand
from ._status import STATUS_KEY, start_status
from .util import CONFIG_FILE_KEY, CONFIG_KEY, LOG_THRESHOLDS_KEY, OUTPUT_FORMAT_KEY, OutputFormat, processing_status

if TYPE_CHECKING:
    from typing import Final


_MCP_COMMAND: Final = 'mcp'
_MCP_INVOCATION_KEY: Final = 'frit.frontend.cli.mcp_invocation'
_QUIET_INVOCATION_KEY: Final = 'frit.frontend.cli.quiet_invocation'
_CONFIG_INVOCATION_KEY: Final = 'frit.frontend.cli.config_invocation'

#: Paths of the commands that do not use the configuration, so that it is not loaded when they are invoked.
_CONFIG_FREE_COMMANDS: Final = frozenset({('config', 'check'), ('config', 'set'), ('config', 'setup'), ('version',)})


def _uses_loaded_config(path: tuple[str | None, ...], option_args: list[str]) -> bool:
    '''Return whether invoking `path` with `option_args` requires loading the active configuration.'''
    if path in _CONFIG_FREE_COMMANDS or path[:1] == ('hash',):
        return False
    if path == ('config', 'get') and any(flag in option_args for flag in ('--raw', '--default')):
        return False
    return True


class _RootGroup(Group):
    '''Recognize invocations that bypass CLI configuration or status messages, and report the status of commands.'''
    __slots__ = ()

    def parse_args(self: Self, ctx: click.Context, args: list[str]) -> list[str]:
        # Running frit without any arguments runs the help command.
        args = args or ['help']
        if isinstance(ctx, click.RichContext) and (sys.stdout is None or not sys.stdout.isatty() or os.environ.get('NO_COLOR')):
            ctx.help_config = replace(ctx.help_config, color_system=None)
        return super().parse_args(ctx, args)

    def _generate_rich_help_config(self: Self) -> click.RichHelpConfiguration:
        # rich-click uses this configuration for errors after the command context has closed.
        config = super()._generate_rich_help_config()
        terminal = sys.stderr is not None and sys.stderr.isatty()
        return replace(config, force_terminal=terminal, color_system=config.color_system if terminal and not os.environ.get('NO_COLOR') else None)

    def resolve_command(self: Self, ctx: click.Context, args: list[str]) -> tuple[str | None, click.Command | None, list[str]]:
        # Click invokes the root callback before parsing subcommand options.
        name, command, remaining = super().resolve_command(ctx, args)
        ctx.meta[_MCP_INVOCATION_KEY] = name == _MCP_COMMAND and name in self.lazy_commands
        path, leaf, leaf_args = self._resolve_path(ctx, name, command, remaining)
        option_args = leaf_args[:leaf_args.index('--')] if '--' in leaf_args else leaf_args
        help_requested = 'help' in path or '--help' in path or '--help' in option_args
        ctx.meta[_QUIET_INVOCATION_KEY] = (
            help_requested or path in (('version',), ('rom', 'fs', 'cat'), ('container', 'cat')) or '--quiet' in option_args
        )
        # Help and incomplete or unknown command paths only show help or report a usage error.
        runs_command = not (help_requested or leaf is None or isinstance(leaf, click.Group))
        ctx.meta[_CONFIG_INVOCATION_KEY] = runs_command and _uses_loaded_config(path, option_args)
        # Status reports follow the same rules as status messages. The MCP server does not report its status this way.
        if (
            runs_command and not ctx.meta[_QUIET_INVOCATION_KEY] and not ctx.meta.get(_MCP_INVOCATION_KEY)
            and ctx.params.get('output_format') == OutputFormat.HUMAN.value
        ):
            start_status(ctx, ' '.join(('frit', *map(str, path))))
        return name, command, remaining

    def invoke(self: Self, ctx: click.Context) -> object:
        # The status reported for the command is started by resolve_command(), and ended here once the command ends.
        try:
            result = super().invoke(ctx)
        except BaseException as e:
            if (status := ctx.meta.get(STATUS_KEY)) is not None:
                status.finish(e)
            raise
        if (status := ctx.meta.get(STATUS_KEY)) is not None:
            status.finish(None)
        return result

    @staticmethod
    def _resolve_path(
        ctx: click.Context, name: str | None, command: click.Command | None, args: list[str],
    ) -> tuple[tuple[str | None, ...], click.Command | None, list[str]]:
        '''Return the path of names of the invoked command, the command, and the arguments that follow its name.

           The path ends with the first name that does not name a command of a group, with the command as `None`.'''
        path: tuple[str | None, ...] = (name,)
        while isinstance(command, Group) and args:
            if args[0] == '--':
                args = args[1:]
                if not args:
                    break

            part = args[0]
            command = command.get_command(ctx, part)
            path += (part,)
            args = args[1:]

        return path, command, args


def _load_config(ctx: click.Context, path: Path | None) -> Config:
    '''Load the configuration file at `path`, or the one found by searching if `path` is `None`.

       Errors are reported as a problem with the `--config-file` option.'''
    try:
        return load_config(path)
    except ConfigError as e:
        param = next(x for x in ctx.command.params if x.name == 'config_file')
        raise click.BadParameter(str(e), ctx=ctx, param=param) from e


def _log_file_error(ctx: click.Context, message: str, *, from_config: bool) -> click.BadParameter:
    '''Return the error reporting a problem with the log file, attributed to where the log file was specified.'''
    return click.BadParameter(message, ctx=ctx, param_hint="'logging.file' in the configuration file" if from_config else "'--log-file'")


def cb(
    ctx: click.Context,
    config_file: Path | None,
    log_file: Path | None,
    log_level: str | int,
    output_format: str,
    units: SizeUnit,
) -> None:
    '''Apply the global options, and load the configuration if the invoked command uses it.

       The configuration is only loaded for commands that use it, so that help, `version`, and the commands that handle
       configuration files themselves work without one, and even when it is invalid. When it is loaded, it supplies
       the values of the logging and units options that are not given on the command line, the thread limit is set
       from it, and the plugin modules it selects are loaded.
    '''
    if ctx.meta.get(_MCP_INVOCATION_KEY):
        return

    ctx.meta[OUTPUT_FORMAT_KEY] = OutputFormat(output_format)
    ctx.meta[CONFIG_FILE_KEY] = config_file
    config = _load_config(ctx, config_file) if ctx.meta.get(_CONFIG_INVOCATION_KEY) else None
    log_file_from_config = False

    if config is not None:
        def given(name: str) -> bool:
            source = ctx.get_parameter_source(name)
            return source is None or source is not type(source).DEFAULT

        log_file_from_config = not given('log_file')
        log_file = config.logging.file if log_file_from_config else log_file
        log_level = log_level if given('log_level') else config.logging.level
        units = units if given('units') else config.cli.units
        apply_core_settings(config)
        # Log file paths from the command line are made absolute, so that dumped configurations do not resolve them
        # against the directory containing the configuration file when they are loaded.
        ctx.meta[CONFIG_KEY] = config.model_copy(update={
            'logging': LoggingConfig.model_validate({
                'file': None if log_file is None else log_file.absolute(),
                'level': log_level,
            }),
            'cli': config.cli.model_copy(update={'units': units}),
        })

    ctx.meta[LOG_THRESHOLDS_KEY] = None

    if log_level != 'NONE':
        threshold = logging.getLevelNamesMapping()[log_level] if isinstance(log_level, str) else log_level
        ctx.meta[LOG_THRESHOLDS_KEY] = (threshold, logging.ERROR if log_file is not None else threshold)
        handlers: dict[str, dict[str, object]] = {
            'console': {
                'class': 'rich.logging.RichHandler',
                'console': Console(stderr=True),
                'level': 'ERROR' if log_file is not None else log_level,
            },
        }
        root_handlers = ['console']
        root_level = log_level

        if log_file is not None:
            # Missing directories are created, so that log files can be kept in directories that do not exist yet.
            try:
                log_file.parent.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                raise _log_file_error(
                    ctx, f'Cannot create the directory of log file {log_file}: {e}', from_config=log_file_from_config,
                ) from e

            handlers['file'] = {
                'class': 'logging.FileHandler',
                'filename': log_file,
                'formatter': 'basic',
                'level': log_level,
            }
            root_handlers.append('file')
            if str(log_level).upper() == 'CRITICAL' or log_level == 50:
                root_level = 'ERROR'

        try:
            logging.config.dictConfig({
                'version': 1,
                'formatters': {
                    'basic': {
                        'format': '%(asctime)s %(levelname)-7s %(name)-20s %(message)s',
                        'datefmt': '%Y-%m-%d %H:%M:%S',
                    },
                },
                'handlers': handlers,
                'root': {
                    'handlers': root_handlers,
                    'level': root_level,
                },
                'disable_existing_loggers': False,
            })
        except ValueError as e:
            # Handlers that cannot be created, such as file handlers for log files that cannot be opened, are reported as
            # a ValueError caused by the original error.
            if log_file is None or not isinstance(e.__cause__, OSError):
                raise
            raise _log_file_error(ctx, f'Cannot open log file {log_file}: {e.__cause__}', from_config=log_file_from_config) from e

    if config is None or ctx.invoked_subcommand == 'plugins':
        return

    # Plugins are loaded once logging is configured, so that messages from loading them are handled, and before the
    # parameters of the subcommand are processed, so that format IDs provided by plugins are accepted.
    try:
        with processing_status('Loading plugins', quiet=ctx.meta.get(_QUIET_INVOCATION_KEY, False)):
            load_plugin_modules(ctx.meta[CONFIG_KEY])
    except ConfigError as e:
        raise click.UsageError(str(e), ctx=ctx) from e


CLI: Final = _RootGroup(
    name='frit',
    help="Ferroin's ROM Indexing Tool CLI",
    callback=cb,
    lazy_commands=frozendict({
        'cache': 'frit.frontend.cli.cache.CACHE',
        'config': 'frit.frontend.cli.config.CONFIG',
        'container': 'frit.frontend.cli.container.CONTAINER',
        'dat': 'frit.frontend.cli.dat.DAT',
        'db': 'frit.frontend.cli.db.DB',
        **({_MCP_COMMAND: 'frit.frontend.mcp.cli.main'} if importlib.util.find_spec('frit.frontend.mcp') is not None else {}),
        'features': 'frit.frontend.cli.features.features',
        'hash': 'frit.frontend.cli.hash.HASH',
        'manage': 'frit.frontend.cli.manage.manage',
        'patch': 'frit.frontend.cli.patch.PATCH',
        'plugins': 'frit.frontend.cli.plugins.plugins',
        'rom': 'frit.frontend.cli.rom.ROM',
        'lr': 'frit.frontend.cli.lr.LR',
        'ra': 'frit.frontend.cli.ra.RA',
        'version': 'frit.frontend.cli.version.version',
    }),
    params=(
        click.Option(
            param_decls=(
                '--config-file',
                '-c',
            ),
            type=click.Path(
                exists=True,
                dir_okay=False,
                path_type=Path,
            ),
            default=None,
            help='Specify a configuration file to use instead of searching the user configuration directory for one.',
        ),
        click.Option(
            param_decls=(
                '--log-file',
            ),
            type=click.Path(
                dir_okay=False,
                writable=True,
                path_type=Path,
            ),
            default=None,
            help='Specify a file to write log messages to.',
        ),
        click.Option(
            param_decls=(
                '--log-level',
                '-l',
            ),
            type=click.Choice(
                ('DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL', 'NONE'),
                case_sensitive=False,
            ),
            default='NONE',
            help='Specify the lowest level of log messages to display.',
        ),
        click.Option(
            param_decls=('--units',),
            type=click.Choice(get_args(SizeUnit.__value__)),
            default='iec',
            show_default=True,
            help='Specify units for sizes in human output. Use iec or iso to choose units automatically.',
        ),
        click.Option(
            param_decls=(
                '--output-format',
            ),
            type=click.Choice(
                tuple(x.value for x in OutputFormat),
                case_sensitive=False,
            ),
            default=OutputFormat.HUMAN.value,
            help='Specify the format of output written to stdout. '
                 '`human` (the default) displays structured data as trees and may show status messages or progress bars on '
                 'a terminal. Its output may change across versions of frit. '
                 'Scripts and other tools invoking frit should use one of the other formats. '
                 '`yaml` is strict YAML with document markers; `json` is pretty-printed JSON; `json-terse` is minified '
                 'JSON. YAML and JSON formats use syntax highlighting on color terminals. '
                 '`shell` prints plain strings or structured values with JavaScript-style paths, one per line. '
                 'Mapping key order may change.',
        ),
    ),
)
CLI.add_command(HelpCommand())
