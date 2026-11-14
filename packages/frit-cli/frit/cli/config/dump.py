# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Commands for dumping the effective configuration in each supported configuration file format.

The dumped configuration is the loaded configuration with the global options given on the command line applied on
top. Unset values are omitted, as TOML cannot represent them. The output is always in the format of the command, and
ignores `--output-format`.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'frit.cli._group',
    'frit.cli.util',
    'json',
    'tomli_w',
    'typing',
    'yaml',
)

import json

from typing import TYPE_CHECKING

import click
import tomli_w
import yaml

from .._group import Group
from ..util import get_config

if TYPE_CHECKING:
    from typing import Final


def _data() -> dict[str, object]:
    return get_config().model_dump(mode='json', exclude_none=True)


@click.command(name='yaml')
def dump_yaml() -> None:
    '''Dump the effective configuration as YAML.'''
    click.echo(yaml.safe_dump(_data(), default_flow_style=False, explicit_start=True, sort_keys=False), nl=False)


@click.command(name='toml')
def dump_toml() -> None:
    '''Dump the effective configuration as TOML.'''
    click.echo(tomli_w.dumps(_data()), nl=False)


@click.command(name='json')
def dump_json() -> None:
    '''Dump the effective configuration as JSON.'''
    click.echo(json.dumps(_data(), indent=2))


DUMP: Final = Group(
    name='dump',
    help='Dump the effective configuration, with global options given on the command line applied.',
    callback=lambda x: None,
    commands=(dump_json, dump_toml, dump_yaml),
)
