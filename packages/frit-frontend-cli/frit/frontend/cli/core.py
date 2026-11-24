# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Core CLI functionality for frit.'''

import importlib.util

from pathlib import Path
from typing import TYPE_CHECKING, Self, get_args
lazy import logging.config

import click

lazy from rich.console import Console

from frit.config import SizeUnit
lazy from frit.config import ConfigError, LoggingConfig, load_config, load_plugin_modules
lazy from frit.core.threads import set_max_threads

from ._group import Group
from .util import CONFIG_FILE_KEY, CONFIG_KEY, OUTPUT_FORMAT_KEY, OutputFormat, processing_status

if TYPE_CHECKING:
    from typing import Final


_MCP_COMMAND: Final = 'mcp'
_MCP_INVOCATION_KEY: Final = 'frit.frontend.cli.mcp_invocation'
_QUIET_INVOCATION_KEY: Final = 'frit.frontend.cli.quiet_invocation'


class _RootGroup(Group):
    '''Recognize invocations that bypass CLI configuration or status reporting.'''
    __slots__ = ()

    def parse_args(self: Self, ctx: click.Context, args: list[str]) -> list[str]:
        if args and args[0] == _MCP_COMMAND and _MCP_COMMAND in self.lazy_commands:
            ctx.meta[_MCP_INVOCATION_KEY] = True
        return super().parse_args(ctx, args)

    def resolve_command(self: Self, ctx: click.Context, args: list[str]) -> tuple[str | None, click.Command | None, list[str]]:
        # Click invokes the root callback before parsing subcommand options.
        name, command, remaining = super().resolve_command(ctx, args)
        ctx.meta[_QUIET_INVOCATION_KEY] = self._quiet_status(ctx, name, command, remaining)
        return name, command, remaining

    def _quiet_status(
        self: Self, ctx: click.Context, name: str | None, command: click.Command | None, args: list[str],
    ) -> bool:
        if name in ('help', 'version'):
            return True

        if not {'help', 'cat', '--help', '--quiet'}.intersection(args):
            return False

        path: tuple[str | None, ...] = (name,)
        while isinstance(command, Group) and args:
            if args[0] == '--':
                args = args[1:]
                if not args:
                    break

            part = args[0]
            if part in ('help', '--help') or (path == ('rom', 'fs') and part == 'cat'):
                return True
            command = command.get_command(ctx, part)
            path += (part,)
            args = args[1:]

        option_args = args[:args.index('--')] if '--' in args else args
        return '--help' in option_args or '--quiet' in option_args


def config_cb(ctx: click.Context, param: click.Parameter, value: Path | None) -> None:
    '''Load the configuration file and use it to supply the default values of the other global options.

    The `--config-file` option is eager, so this runs before the other options are processed. Options given on the
    command line still take precedence over the defaults supplied here.
    '''
    if ctx.meta.get(_MCP_INVOCATION_KEY):
        return

    try:
        config = load_config(value)
    except ConfigError as e:
        raise click.BadParameter(str(e), ctx=ctx, param=param) from e

    set_max_threads(config.concurrency.reader_threads)
    ctx.meta[CONFIG_KEY] = config
    ctx.meta[CONFIG_FILE_KEY] = value
    ctx.default_map = {
        **(ctx.default_map or {}),
        'log_file': config.logging.file,
        'log_level': config.logging.level,
        'units': config.cli.units,
    }


def _log_file_error(ctx: click.Context, message: str) -> click.BadParameter:
    '''Return the error reporting a problem with the log file, attributed to where the log file was specified.'''
    from_config = ctx.get_parameter_source('log_file') is click.core.ParameterSource.DEFAULT_MAP
    return click.BadParameter(message, ctx=ctx, param_hint="'logging.file' in the configuration file" if from_config else "'--log-file'")


def cb(
    ctx: click.Context,
    log_file: Path | None,
    log_level: str | int,
    output_format: str,
    units: SizeUnit,
) -> None:
    if ctx.meta.get(_MCP_INVOCATION_KEY):
        return

    ctx.meta[OUTPUT_FORMAT_KEY] = OutputFormat(output_format)
    # Log file paths from the command line are made absolute, so that dumped configurations do not resolve them
    # against the directory containing the configuration file when they are loaded.
    config = ctx.meta[CONFIG_KEY]
    ctx.meta[CONFIG_KEY] = config.model_copy(update={
        'logging': LoggingConfig.model_validate({
            'file': None if log_file is None else log_file.absolute(),
            'level': log_level,
        }),
        'cli': config.cli.model_copy(update={'units': units}),
    })

    if log_level != 'NONE':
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
                raise _log_file_error(ctx, f'Cannot create the directory of log file {log_file}: {e}') from e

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
            raise _log_file_error(ctx, f'Cannot open log file {log_file}: {e.__cause__}') from e

    if ctx.invoked_subcommand == 'plugins':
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
        **({'cache': 'frit.frontend.cli.cache.CACHE'} if importlib.util.find_spec('frit.dat') is not None else {}),
        'config': 'frit.frontend.cli.config.CONFIG',
        'container': 'frit.frontend.cli.container.CONTAINER',
        **({'dat': 'frit.frontend.cli.dat.DAT'} if importlib.util.find_spec('frit.dat') is not None else {}),
        **({_MCP_COMMAND: 'frit.frontend.mcp.cli.main'} if importlib.util.find_spec('frit.frontend.mcp') is not None else {}),
        'features': 'frit.frontend.cli.features.features',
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
            is_eager=True,
            expose_value=False,
            callback=config_cb,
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
