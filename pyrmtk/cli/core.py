# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Core CLI functionality for pyrmtk.'''

from __future__ import annotations

import logging
import logging.config

from typing import Final

import click

_logger: Final = logging.getLogger(__name__)


@click.group()
@click.option(
    '--log-level', '-l', default='NONE',
    type=click.Choice(('DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL', 'NONE'), case_sensitive=False),
    help='Specify the lowest level of log messages to display.',
)
@click.version_option(package_name='pyrmtk')
def cli(
    log_level: str | int,
) -> None:
    '''The Python ROM Management Tool Kit - CLI Edition.'''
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
