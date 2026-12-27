# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Command-line interface for the frit MCP server frontend.'''

from pathlib import Path
from typing import TYPE_CHECKING, Literal, Self
lazy import os
lazy import sys

lazy from dataclasses import replace

import rich_click as click
lazy import anyio

lazy from frit.config import ConfigError, load_config
lazy from frit.core.util import raise_open_file_limit
lazy from frit.frontend._common.logging import buffer_log_records, capture_warnings

lazy from .logging import LogManager
lazy from .server import create_server_controller

if TYPE_CHECKING:
    from typing import Final

_TRANSPORT_CHOICES: Final = ('stdio', 'http', 'sse', 'streamable-http')
_LOG_LEVEL_CHOICES: Final = ('DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL', 'NONE')


class _ServerCommand(click.RichCommand):
    '''Render help and errors for the streams used by the standalone entry point.'''
    __slots__ = ()

    def parse_args(self: Self, ctx: click.Context, args: list[str]) -> list[str]:
        if ctx.parent is None and isinstance(ctx, click.RichContext):
            if sys.stdout is None or not sys.stdout.isatty() or os.environ.get('NO_COLOR'):
                ctx.help_config = replace(ctx.help_config, color_system=None)
        return super().parse_args(ctx, args)

    def _generate_rich_help_config(self: Self) -> click.RichHelpConfiguration:
        # rich-click uses this configuration for errors after the command context has closed.
        config = super()._generate_rich_help_config()
        terminal = sys.stderr is not None and sys.stderr.isatty()
        return replace(config, force_terminal=terminal, color_system=config.color_system if terminal and not os.environ.get('NO_COLOR') else None)


@click.command('mcp', cls=_ServerCommand)
@click.option(
    '--config-file', '-c',
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help='Path to a configuration file.',
)
@click.option(
    '--transport', '-t',
    type=click.Choice(_TRANSPORT_CHOICES, case_sensitive=False),
    default=None,
    help='Transport protocol to use. Overrides configuration file setting.',
)
@click.option(
    '--host', '-h',
    type=str,
    default=None,
    help='Host address to listen on for HTTP transport. Overrides configuration file setting.',
)
@click.option(
    '--port', '-p',
    type=click.IntRange(1, 65535),
    default=None,
    help='Port number to listen on for HTTP transport. Overrides configuration file setting.',
)
@click.option(
    '--log-file',
    type=click.Path(dir_okay=False, writable=True, path_type=Path),
    default=None,
    help='File to write log messages to, including warnings and errors, instead of showing them on stderr.',
)
@click.option(
    '--log-level', '-l',
    type=click.Choice(_LOG_LEVEL_CHOICES, case_sensitive=False),
    default=None,
    help='Lowest level of log messages to show, which is INFO by default. NONE disables logging.',
)
def main(
    config_file: Path | None,
    transport: str | None,
    host: str | None,
    port: int | None,
    log_file: Path | None,
    log_level: str | None,
) -> None:
    '''Run the FRIT MCP server frontend.'''
    raise_open_file_limit()

    ctx = click.get_current_context(silent=True)

    if ctx is not None and ctx.parent is not None:
        # The options of the `frit` command apply unless they are given for this one as well.
        parent = ctx.parent.params
        config_file = parent.get('config_file') if config_file is None else config_file
        log_file = parent.get('log_file') if log_file is None else log_file
        log_level = parent.get('log_level') if log_level is None else log_level

    log_manager = LogManager(cli_level=log_level, cli_file=log_file)

    with capture_warnings():
        # Messages from loading the configuration are only shown once it is known how to show them.
        try:
            with buffer_log_records() as buffered:
                config = load_config(config_file)
        except ConfigError as e:
            raise click.ClickException(str(e)) from e

        mcp_cfg = config.mcp
        chosen_transport = transport.lower() if transport is not None else mcp_cfg.transport
        chosen_host = host if host is not None else mcp_cfg.host
        chosen_port = port if port is not None else mcp_cfg.port
        actual_transport: Literal['stdio', 'sse', 'streamable-http'] = (
            'stdio' if chosen_transport == 'stdio' else 'sse' if chosen_transport == 'sse' else 'streamable-http'
        )

        try:
            log_manager.configure(config)
            buffered.flush()

            try:
                controller = create_server_controller(config, config_file=config_file, log_manager=log_manager)
            except ConfigError as e:
                raise click.ClickException(str(e)) from e

            anyio.run(lambda: controller.run_async(transport=actual_transport, host=chosen_host, port=chosen_port))
        finally:
            log_manager.close()
