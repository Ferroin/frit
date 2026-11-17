# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Command-line interface for the frit MCP server frontend.'''

from pathlib import Path
from typing import TYPE_CHECKING, Literal

lazy import logging.config
lazy import sys

import click

lazy from frit.config import ConfigError, MCPConfig, load_config

lazy from .server import create_server

if TYPE_CHECKING:
    from typing import Final

_TRANSPORT_CHOICES: Final = ('stdio', 'http', 'sse', 'streamable-http')
_LOG_LEVEL_CHOICES: Final = ('DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL', 'NONE')


def _setup_logging(log_level: str, log_file: Path | None) -> None:
    '''Configure logging for the MCP server process.'''
    normalized_level = log_level.upper()
    if normalized_level == 'NONE':
        return

    handlers: dict[str, dict[str, object]] = {
        'console': {
            'class': 'logging.StreamHandler',
            'stream': sys.stderr,
            'formatter': 'basic',
            'level': 'ERROR' if log_file is not None else normalized_level,
        },
    }
    root_handlers = ['console']
    root_level = normalized_level

    if log_file is not None:
        handlers['file'] = {
            'class': 'logging.FileHandler',
            'filename': str(log_file),
            'formatter': 'basic',
            'level': normalized_level,
        }
        root_handlers.append('file')
        if normalized_level == 'CRITICAL':
            root_level = 'ERROR'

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
            'level': root_level,
            'handlers': root_handlers,
        },
        # Loggers of modules imported before logging is configured, such as those of frit.core, MUST keep working.
        'disable_existing_loggers': False,
    })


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
    chosen_log_level = log_level.upper() if log_level is not None else config.logging.level
    chosen_log_file = log_file if log_file is not None else config.logging.file

    _setup_logging(chosen_log_level, chosen_log_file)

    try:
        server = create_server(config)
    except ConfigError as e:
        raise click.ClickException(str(e)) from e

    if chosen_transport == 'stdio':
        server.run(transport='stdio')
    else:
        actual_transport: Literal['sse', 'streamable-http'] = 'sse' if chosen_transport == 'sse' else 'streamable-http'
        server.run(transport=actual_transport, host=chosen_host, port=chosen_port)
