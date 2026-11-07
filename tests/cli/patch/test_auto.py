# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for automatic patch output safety.'''

from __future__ import annotations

__lazy_modules__: Final = ('click.testing', 'frit.cli.patch.auto', 'typing')

from typing import TYPE_CHECKING

from click.testing import CliRunner

from frit.cli.patch.auto import auto_apply

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


def test_auto_preserves_input(source_file: Path, ips_file: Path) -> None:
    '''Automatic patching MUST reject an output that aliases its input.'''
    result = CliRunner().invoke(auto_apply, (str(source_file), str(source_file)))
    assert result.exit_code != 0
    assert 'already exists' in result.output
    assert source_file.read_bytes() == b'abcdef'


def test_auto_new_output(source_file: Path, ips_file: Path, tmp_path: Path) -> None:
    '''Automatic patching MUST publish a complete new file.'''
    output = tmp_path / 'output'
    result = CliRunner().invoke(auto_apply, (str(source_file), str(output)))
    assert result.exit_code == 0, result.output
    assert output.read_bytes() == b'abXYef'
    assert source_file.read_bytes() == b'abcdef'
    assert not tuple(tmp_path.glob('.frit-*'))
