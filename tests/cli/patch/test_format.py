# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for patch format information commands.'''

from __future__ import annotations

__lazy_modules__: Final = ('click.testing', 'frit.cli.patch.format', 'pytest', 'typing', 'yaml')

from typing import TYPE_CHECKING

import pytest
import yaml

from click.testing import CliRunner

from frit.cli.patch.format import format_info

if TYPE_CHECKING:
    from typing import Final


@pytest.mark.parametrize('fmt, flags', (
    ('ips', {'ips32': {'type': 'bool', 'default': False, 'description': 'Write IPS32 even when classic IPS can address the files.'}}),
    ('xdelta3', {'xdelta3': {'type': 'bool', 'default': False, 'description': 'Write per-window Adler-32 checksums, as xdelta3 does.'}}),
    ('ups', {}),
))
def test_format_info_flags(fmt: str, flags: dict[str, dict[str, object]]) -> None:
    '''Format information MUST list the generation flags each format supports.'''
    result = CliRunner().invoke(format_info, (fmt,))
    assert result.exit_code == 0, result.output
    assert yaml.safe_load(result.output)['generate_flags'] == flags
