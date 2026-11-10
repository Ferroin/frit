# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Utilities for frit CLI commands.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'contextlib',
    'enum',
    'logging',
    'os',
    'tempfile',
    'typing',
    'yaml',
)

import logging
import os

from contextlib import contextmanager
from enum import IntEnum, unique
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING

import click
import yaml

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path
    from typing import IO, Any, Final


@contextmanager
def new_output(path: Path) -> Generator[IO[bytes], None, None]:
    '''Publish a completed output exclusively, cleaning up failed attempts.

       The output is written to a temporary file in the destination
       directory, which is then hard linked to the destination, so the
       complete output appears atomically and an existing destination is
       never replaced. On filesystems without hard links, the destination
       name is first reserved by exclusively creating an empty file, which
       the temporary file then atomically replaces. In that case an
       existing destination is still never replaced, and the destination
       only ever holds no data or the complete output.'''
    if os.path.lexists(path):
        raise click.ClickException(f'Output already exists: {path}')

    # A named file on the destination filesystem is required for atomic publication.
    temporary = NamedTemporaryFile(mode='w+b', prefix='.frit-', dir=path.parent, delete=False)
    try:
        with temporary:
            yield temporary.file
        try:
            os.link(temporary.name, path)
        except FileExistsError as error:
            raise click.ClickException(f'Output already exists: {path}') from error
        except OSError:
            _publish_without_link(temporary.name, path)
    finally:
        try:
            os.unlink(temporary.name)
        except FileNotFoundError:
            pass


def _publish_without_link(temporary: str, path: Path) -> None:
    '''Publish a temporary file by reserving the destination and then replacing the reservation.'''
    try:
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))
    except FileExistsError as error:
        raise click.ClickException(f'Output already exists: {path}') from error
    except OSError as error:
        raise click.ClickException(f'Unable to create output {path}: {error.strerror}') from error

    try:
        os.replace(temporary, path)
    except OSError as error:
        os.unlink(path)
        raise click.ClickException(f'Unable to create output {path}: {error.strerror}') from error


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
