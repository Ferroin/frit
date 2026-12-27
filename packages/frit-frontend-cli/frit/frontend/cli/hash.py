# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Commands for computing file hashes.'''

from pathlib import Path
from typing import Final

import rich_click as click

from frit.core.rom.hash import available_file_hashes
lazy from frit.frontend._common.hash import hash_file

from ._group import Group
lazy from .util import CLIError


def _command(algorithm: str) -> click.Command:
    @click.command(name=algorithm, help=f'Print the {algorithm} digest of a file as lowercase hexadecimal.')
    @click.argument('file', type=click.Path(exists=True, dir_okay=False, path_type=Path))
    def command(file: Path) -> None:
        try:
            digest = hash_file(file, algorithm)
        except OSError as error:
            raise CLIError(str(error)) from error

        click.echo(digest)

    return command


HASH: Final = Group(
    name='hash',
    help='Compute hashes of file bytes.',
    callback=lambda ctx: None,
    commands=tuple(map(_command, available_file_hashes())),
)
