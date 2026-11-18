# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Command-line interface for the frit MCP server frontend.'''

from pathlib import Path
from typing import TYPE_CHECKING, Literal

import click

lazy import anyio

lazy from frit.config import ConfigError, MCPConfig, load_config

lazy from .logging import LogManager
lazy from .server import create_server_controller

if TYPE_CHECKING:
    from typing import Final

_TRANSPORT_CHOICES: Final = ('stdio', 'http', 'sse', 'streamable-http')
_LOG_LEVEL_CHOICES: Final = ('DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL', 'NONE')


@click.command('frit-mcp')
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
    type=int,
    default=None,
    help='Port number to listen on for HTTP transport. Overrides configuration file setting.',
)
@click.option(
    '--log-file',
    type=click.Path(dir_okay=False, writable=True, path_type=Path),
    default=None,
    help='File to write log messages to.',
)
@click.option(
    '--log-level', '-l',
    type=click.Choice(_LOG_LEVEL_CHOICES, case_sensitive=False),
    default=None,
    help='Lowest level of log messages to display.',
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
    try:
        config = load_config(config_file)
    except ConfigError as e:
        raise click.ClickException(str(e)) from e

    mcp_cfg = config.mcp if config.mcp is not None else MCPConfig()
    chosen_transport = transport.lower() if transport is not None else mcp_cfg.transport
    chosen_host = host if host is not None else mcp_cfg.host
    chosen_port = port if port is not None else mcp_cfg.port

    log_manager = LogManager(cli_level=log_level, cli_file=log_file)
    log_manager.configure(config)

    try:
        controller = create_server_controller(config, config_file=config_file, log_manager=log_manager)
    except ConfigError as e:
        log_manager.close()
        raise click.ClickException(str(e)) from e

    actual_transport: Literal['stdio', 'sse', 'streamable-http'] = (
        'stdio' if chosen_transport == 'stdio' else 'sse' if chosen_transport == 'sse' else 'streamable-http'
    )

    try:
        anyio.run(lambda: controller.run_async(transport=actual_transport, host=chosen_host, port=chosen_port))
    finally:
        log_manager.close()
