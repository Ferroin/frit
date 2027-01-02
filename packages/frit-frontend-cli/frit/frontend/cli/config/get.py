# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Command for reading a single configuration value or section by Python/JSON-style key path.'''

import logging

from typing import TYPE_CHECKING

import rich_click as click

lazy from frit.config import ConfigError
lazy from frit.frontend._common.config import query_config_value

lazy from ..util import CONFIG_FILE_KEY, ExitStatus, emit_output, get_config

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from frit.frontend._common.config import ConfigSource

_LOGGER: Final = logging.getLogger(__name__)


def _select_source(*, effective: bool, raw: bool, default: bool) -> ConfigSource:
    '''Validate mutual exclusion of `--effective`, `--raw`, and `--default` and return the selected source.'''
    if effective + raw + default > 1:
        raise click.UsageError('--effective, --raw, and --default are mutually exclusive')
    if raw:
        return 'file'
    if default:
        return 'default'
    return 'effective'


@click.command(name='get')
@click.option(
    '--effective',
    is_flag=True,
    default=False,
    help='Read from the effective configuration, including defaults and command-line overrides (the default).',
)
@click.option(
    '--raw',
    is_flag=True,
    default=False,
    help='Read the raw value written in the configuration file without applying defaults or path resolution.',
)
@click.option(
    '--default',
    'default_value',
    is_flag=True,
    default=False,
    help='Read the built-in default value for the option.',
)
@click.argument('key')
@click.pass_context
def get(ctx: click.Context, effective: bool, raw: bool, default_value: bool, key: str) -> None:
    '''Read a configuration value or section selected by a Python/JSON-style KEY path.

    KEY accepts dot-separated identifiers (both hyphenated configuration keys and underscored Python field names),
    quoted mapping keys in brackets such as `plugins["frit.core.formats"].nintendo_wii.wii_common_key`, and integer
    list indices such as `hashes[0]`.

    By default (or with `--effective`), reads from the active configuration with global command-line overrides
    applied. `--raw` reads only what is explicitly set in the configuration file, and `--default` reads the built-in
    default value. Exits with status 14 on configuration errors or missing keys.
    '''
    source = _select_source(effective=effective, raw=raw, default=default_value)
    config_file: Path | None = ctx.meta.get(CONFIG_FILE_KEY)
    try:
        value = query_config_value(
            key,
            source=source,
            effective_config=get_config() if source == 'effective' else None,
            config_file=config_file,
        )
    except ConfigError as e:
        _LOGGER.error(str(e))
        ctx.exit(ExitStatus.BAD_CONFIGURATION)

    emit_output(value)
