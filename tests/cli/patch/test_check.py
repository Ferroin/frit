# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the patch check command.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click.testing',
    'frit.cli.patch.check',
    'frit.cli.util',
    'frit.core.file.patch.ups',
    'io',
    'pytest',
    'typing',
)

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from click.testing import CliRunner

import frit.cli.patch.check as check_module

from frit.cli.util import ExitStatus
from frit.core.file.patch.ups import UPSPatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


@pytest.mark.parametrize('source, status', ((b'abcdef', ExitStatus.SUCCESS), (b'ghijkl', ExitStatus.PATCH_FAILED)))
@pytest.mark.parametrize('fmt', ((), ('--format', 'ups')))
def test_check(
    source: bytes, status: ExitStatus, fmt: tuple[str, ...], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Checking MUST succeed only for input files the patch can be applied to.'''
    patch = tmp_path / 'test.ups'
    patch.write_bytes(UPSPatch.generate(BytesIO(b'abcdef'), BytesIO(b'abXYef')))
    path = tmp_path / 'input.bin'
    path.write_bytes(source)
    messages: list[str] = []
    monkeypatch.setattr(check_module, 'log_message', lambda log, level, msg: messages.append(msg))
    result = CliRunner().invoke(check_module.check, (*fmt, str(path), str(patch)))
    assert result.exit_code == status, result.output
    valid = 'a valid' if status == ExitStatus.SUCCESS else 'not a valid'
    assert messages == [f'{path} is {valid} input file for {patch}']
