# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for patch application output safety.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click.testing', 'frit.cli.patch.apply', 'frit.core.file.patch', 'pytest', 'types', 'typing',
)

from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from click.testing import CliRunner

import frit.cli.patch.apply as apply_module

from frit.core.file.patch import ApplyFailed, InvalidSource

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from frit.core.types.file import ROBinary, RWBinaryFile


@pytest.mark.parametrize('alias', (False, True))
def test_apply_preserves_existing(alias: bool, source_file: Path, ips_file: Path, tmp_path: Path) -> None:
    '''Application MUST reject both input aliases and unrelated existing outputs.'''
    output = source_file if alias else tmp_path / 'existing'
    output.write_bytes(b'abcdef')
    result = CliRunner().invoke(apply_module.apply, (str(source_file), str(ips_file), str(output)))
    assert result.exit_code != 0
    assert 'already exists' in result.output
    assert output.read_bytes() == source_file.read_bytes() == b'abcdef'


def test_apply_new_output(source_file: Path, ips_file: Path, tmp_path: Path) -> None:
    '''Successful application MUST publish complete data and preserve the input.'''
    output = tmp_path / 'output'
    result = CliRunner().invoke(apply_module.apply, (str(source_file), str(ips_file), str(output)))
    assert result.exit_code == 0, result.output
    assert output.read_bytes() == b'abXYef'
    assert source_file.read_bytes() == b'abcdef'
    assert not tuple(tmp_path.glob('.frit-*'))


@pytest.mark.parametrize('error', (InvalidSource, ApplyFailed))
def test_apply_failure_cleanup(
    error: type[InvalidSource | ApplyFailed], source_file: Path, ips_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''An application failure MUST leave no destination or temporary output.'''
    def fail(source: ROBinary, target: RWBinaryFile) -> None:
        target.write(b'partial')
        raise error()

    monkeypatch.setattr(apply_module, 'get_patch', lambda *args: SimpleNamespace(apply=fail))
    output = tmp_path / 'output'
    result = CliRunner().invoke(apply_module.apply, (str(source_file), str(ips_file), str(output)))
    assert result.exit_code in (7, 8)
    assert not output.exists()
    assert source_file.read_bytes() == b'abcdef'
    assert not tuple(tmp_path.glob('.frit-*'))
