# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Core CLI functionality for frit.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'frit.cli._group',
    'frit.cli.util',
    'frit.core.types.frozen',
    'logging.config',
    'typing',
)

import logging.config

from typing import TYPE_CHECKING

import click

from frit.core.types.frozen import frozendict

from ._group import Group
from .util import OUTPUT_FORMAT_KEY, OutputFormat

if TYPE_CHECKING:
    from typing import Final


def cb(
    ctx: click.Context,
    log_level: str | int,
    output_format: str,
) -> None:
    ctx.meta[OUTPUT_FORMAT_KEY] = OutputFormat(output_format)

    if log_level != 'NONE':
        logging.config.dictConfig({
            'version': 1,
            'formatters': {
                'basic': {
                    'format': '%(asctime)s %(levelname)-7s %(name)-20s %(message)s',
                    'datefmt': '%Y-%m-%d %H:%M:%S',
                },
            },
            'handlers': {
                'console': {
                    'class': 'logging.StreamHandler',
                    'formatter': 'basic',
                    'level': log_level,
                },
            },
            'root': {
                'handlers': [
                    'console'
                ],
                'level': log_level,
            },
            'disable_existing_loggers': False,
        })


CLI: Final = Group(
    name='frit',
    help="Ferroin's ROM Inspection Tool CLI",
    callback=cb,
    lazy_commands=frozendict({
        'patch': 'frit.cli.patch.PATCH',
        'rom': 'frit.cli.rom.ROM',
        'version': 'frit.cli.version.version',
    }),
    params=(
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
            param_decls=(
                '--output-format',
            ),
            type=click.Choice(
                tuple(x.value for x in OutputFormat),
                case_sensitive=False,
            ),
            default=OutputFormat.HUMAN.value,
            help='Specify the format of output written to stdout. '
                 '`human` (the default) is mostly human-friendly output that is not guaranteed to be stable across '
                 'versions of frit; scripts and other tools invoking frit should use one of the other formats. '
                 '`yaml` is strict YAML with document markers; `json` is pretty-printed JSON; `json-terse` is minified '
                 'JSON. Key ordering is not guaranteed to be stable in the `yaml`, `json`, and `json-terse` formats.',
        ),
    ),
)
