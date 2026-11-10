# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the version command.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click.testing',
    'frit.cli.version',
    'frit.core.version',
    'typing',
)

from typing import TYPE_CHECKING

from click.testing import CliRunner

from frit.cli.version import version
from frit.core.version import VERSION

if TYPE_CHECKING:
    from typing import Final


def test_version() -> None:
    '''The version command MUST print the frit version.'''
    result = CliRunner().invoke(version, ())
    assert result.exit_code == 0
    assert result.output == f'frit {VERSION}\n'
