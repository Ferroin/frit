# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Command for directly modifying or unsetting configuration values by Python/JSON-style key path.'''

import logging

from typing import TYPE_CHECKING

import rich_click as click

lazy from frit.config import Config, ConfigError
lazy from frit.frontend._common.config import set_config_key, target_config_path

lazy from ..util import CONFIG_FILE_KEY, ExitStatus

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_LOGGER: Final = logging.getLogger(__name__)


def _disabled_tools_warnings(config: Config) -> list[str]:
    '''Return warnings about unknown tool names in `mcp.disabled-tools` when `frit.frontend.mcp` is installed.'''
    try:
        from frit.frontend.mcp import unknown_disabled_tools
    except ImportError:
        return []
    if unknown := unknown_disabled_tools(config.mcp):
        return [f'mcp.disabled-tools lists unknown tools: {", ".join(unknown)}']
    return []


@click.command(name='set')
@click.option(
    '--unset',
    is_flag=True,
    default=False,
    help='Remove KEY from the configuration file so that its default value is used.',
)
@click.argument('key')
@click.argument('value', required=False)
@click.pass_context
def set_command(ctx: click.Context, unset: bool, key: str, value: str | None) -> None:
    '''Set, extend, or unset a configuration value selected by a Python/JSON-style KEY path.

    Edits the file given with `--config-file`, or the file found in the user configuration directory, or creates a new
    `config.yaml` in that directory if none exists. Comments and formatting in the file are not preserved.

    KEY accepts dot-separated identifiers (both hyphenated configuration keys and underscored Python field names),
    quoted mapping keys in brackets such as `plugins["frit.core.formats"].nintendo_wii.wii_common_key`, and integer
    list indices such as `hashes[0]`. Suffix a list key with `[]` (such as `hashes[]`) to append a single element, or
    with `[+]` (such as `hashes[+]`) to extend the list with a comma-separated or JSON/YAML list of elements; unset
    lists start from their default value.

    Use `--unset KEY` without VALUE to remove KEY from the configuration file. Changes are validated before the file is
    atomically replaced; invalid changes exit with status 14 without modifying the file.
    '''
    if unset and value is not None:
        raise click.UsageError('VALUE cannot be given with --unset')
    if not unset and value is None:
        raise click.UsageError('Missing argument "VALUE" (or pass --unset to remove the key)')

    given: Path | None = ctx.meta.get(CONFIG_FILE_KEY)
    path = target_config_path(given)

    try:
        warnings = set_config_key(
            path,
            key,
            cli_text=value,
            unset=unset,
            explicit_yaml_start=True,
            extra_warnings=_disabled_tools_warnings,
        )
    except (ConfigError, OSError) as e:
        _LOGGER.error(str(e))
        ctx.exit(ExitStatus.BAD_CONFIGURATION)

    for warning in warnings:
        _LOGGER.warning(f'{path}: {warning}')
