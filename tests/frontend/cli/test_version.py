# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the version command.'''


lazy from click.testing import CliRunner

lazy from frit.core.version import VERSION
lazy from frit.frontend.cli.version import version


def test_version() -> None:
    '''The version command MUST print the frit version.'''
    result = CliRunner().invoke(version, ())
    assert result.exit_code == 0
    assert result.output == f'frit {VERSION}\n'
