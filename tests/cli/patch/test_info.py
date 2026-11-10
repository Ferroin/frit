# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the patch information command.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click.testing',
    'frit.cli.patch.info',
    'frit.core.file.patch',
    'frit.core.file.patch.ips',
    'pytest',
    'typing',
    'yaml',
)

from typing import TYPE_CHECKING

import pytest
import yaml

from click.testing import CliRunner

from frit.cli.patch.info import info
from frit.core.file.patch import load_patch
from frit.core.file.patch.ips import IPSPatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


@pytest.mark.parametrize('fmt', ((), ('--format', 'ips')))
def test_info(fmt: tuple[str, ...], ips_file: Path) -> None:
    '''The info command MUST print the YAML information for the patch.'''
    result = CliRunner().invoke(info, (*fmt, str(ips_file)))
    assert result.exit_code == 0, result.output
    assert yaml.safe_load(result.output) == yaml.safe_load(load_patch(ips_file, IPSPatch).yaml)
