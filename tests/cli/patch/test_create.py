# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for patch creation and conversion output safety.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click.testing', 'frit.cli.patch.create', 'frit.file.patch.ips', 'io', 'pytest', 'types', 'typing',
)

from io import BytesIO
from types import SimpleNamespace
from typing import TYPE_CHECKING, Final, cast

import pytest

from click.testing import CliRunner

import frit.cli.patch.create as create_module

from frit.file.patch.ips import IPSPatch

if TYPE_CHECKING:
    from pathlib import Path

    from frit.types.file import RWBinaryFile


@pytest.fixture
def creatable(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Isolate preexisting format argument and registry lookup defects.'''
    factory = SimpleNamespace(generate=IPSPatch.generate, convert=IPSPatch.convert)
    monkeypatch.setattr(create_module, 'get_creatable_patch', lambda *args: factory)
    for command in (create_module.create, create_module.convert):
        for parameter in command.params:
            if parameter.name == 'format':
                monkeypatch.setattr(parameter, 'name', 'fmt')


@pytest.mark.parametrize('mode', ('create', 'convert'))
@pytest.mark.parametrize('existing', (False, True))
def test_patch_output(
    mode: str, existing: bool, creatable: None, source_file: Path, ips_file: Path, tmp_path: Path,
) -> None:
    '''Creation and conversion MUST preserve existing outputs and publish valid new ones.'''
    output = source_file if existing else tmp_path / 'output.ips'
    target = tmp_path / 'target'
    target.write_bytes(b'abXYef')
    command = create_module.create if mode == 'create' else create_module.convert
    second = target if mode == 'create' else ips_file
    result = CliRunner().invoke(command, ('ips', str(source_file), str(second), str(output)))
    assert source_file.read_bytes() == b'abcdef'
    assert not tuple(tmp_path.glob('.frit-*'))
    if existing:
        assert result.exit_code != 0
        assert 'already exists' in result.output
    else:
        assert result.exit_code == 0, result.output
        destination = tmp_path / 'patched'
        with IPSPatch(output) as patch, destination.open('w+b') as stream:
            patch.apply(BytesIO(b'abcdef'), cast('RWBinaryFile', stream))
        assert destination.read_bytes() == b'abXYef'
