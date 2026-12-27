# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Command for checking that the configuration file can be loaded.'''

import logging

from typing import TYPE_CHECKING

import rich_click as click

lazy from frit.config import ConfigError, find_config_file, load_config_file
lazy from frit.frontend._common.plugins import plugin_problems

lazy from ..util import CONFIG_FILE_KEY, ExitStatus, emit_output

if TYPE_CHECKING:
    from typing import Final

_LOGGER: Final = logging.getLogger(__name__)


@click.command(name='check')
@click.pass_context
def check(ctx: click.Context) -> None:
    '''Load and validate the configuration file, including the settings of the plugins in it.

    Checks the file given with --config-file, or else the file that would be loaded from the user configuration
    directory. The plugin modules enabled in the file are imported to check the options of their plugins, but the plugins
    are not loaded. Exits with status 14 and reports the problems on stderr if the file is invalid. Plugins that are
    configured but not provided by their module, and unknown tools in mcp.disabled-tools when the MCP frontend is
    installed, are reported as warnings on stderr, and do not make the file invalid.
    '''
    given = ctx.meta.get(CONFIG_FILE_KEY)
    path = find_config_file() if given is None else given

    if path is None:
        emit_output('No configuration file found; the default configuration is used')
        return

    try:
        config = load_config_file(path)
    except ConfigError as e:
        _LOGGER.error(str(e))
        ctx.exit(ExitStatus.BAD_CONFIGURATION)

    errors, warnings = plugin_problems(config)

    try:
        from frit.frontend.mcp import unknown_disabled_tools
    except ImportError:
        # The MCP frontend is optional, and without it there are no tool names to check against.
        pass
    else:
        if unknown := unknown_disabled_tools(config.mcp):
            warnings.append(f'mcp.disabled-tools lists unknown tools: {", ".join(unknown)}')

    for warning in warnings:
        _LOGGER.warning(f'{path}: {warning}')

    if errors:
        for error in errors:
            _LOGGER.error(f'{path}: {error}')
        ctx.exit(ExitStatus.BAD_CONFIGURATION)

    emit_output(f'{path} is valid')
