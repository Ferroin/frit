# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Core CLI functionality for pyrmtk.'''

from __future__ import annotations

import logging.config

from typing import Final

import click

from ._group import Group


def cb(
    ctx: click.Context,
    log_level: str | int,
) -> None:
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


cli: Final = Group(
    name='pyrmtk',
    help='The Python ROM Management Tool Kit CLI interface.',
    callback=cb,
    lazy_commands={
        'container': 'pyrmtk.cli.container.container',
        'patch': 'pyrmtk.cli.patch.patch',
        'rom': 'pyrmtk.cli.rom.rom',
        'version': 'pyrmtk.cli.version.version',
    },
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
    ),
)
