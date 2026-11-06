# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Utilities for frit CLI commands.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'enum',
    'logging',
    'typing',
    'yaml',
)

import logging

from enum import IntEnum, unique
from typing import TYPE_CHECKING

import click
import yaml

if TYPE_CHECKING:
    from typing import Any, Final


@unique
class ExitStatus(IntEnum):
    '''Enumerable of exit statuses, to make it easier to understand code.'''
    __slots__ = ()
    SUCCESS = 0
    BAD_ARGUMENTS = 1
    FAILED_TO_OPEN_FILE = 2
    AUTODETECTION_FAILED = 3
    BAD_ROM = 4
    INVALID_FORMAT = 5
    BAD_PATCH = 6
    INVALID_SOURCE = 7
    PATCH_FAILED = 8
    NO_PATCHES = 9
    NOT_SUPPORTED = 10


def dump_yaml(data: Any) -> str:
    '''Convert the specified data to YAML.'''
    return yaml.dump(
        data,
        default_flow_style=False,
        sort_keys=False,
        width=float('inf'),
    )


def log_message(log: logging.Logger, level: int, msg: str) -> None:
    '''Log a message either via the logger or to stderr.'''
    if bool(logging.getLogger().handlers):
        log.log(level, msg)
    else:
        click.echo(msg, err=True)
