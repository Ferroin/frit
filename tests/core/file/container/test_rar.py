# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''RAR backend delegation and optional backend registration tests.

   Tool availability and rarfile are controlled to avoid requiring external
   RAR commands. These test the adapter contract, not RAR decoding.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'importlib.util',
    'io',
    'pytest',
    'rarfile',
    'sys',
    'typing',
    'unittest.mock',
)

import sys

from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest
import rarfile

if TYPE_CHECKING:
    from pathlib import Path
    from types import ModuleType
    from typing import Final


def load_backend(monkeypatch: pytest.MonkeyPatch, *, tools: bool) -> ModuleType:
    import frit.core.file.container.rar as original

    from frit.core.registry import CONTAINER_REGISTRY

    setup = Mock(side_effect=None if tools else rarfile.RarCannotExec('No test tools'))
    monkeypatch.setattr(rarfile, 'tool_setup', setup)
    # Keep isolated classes out of the live registry.
    monkeypatch.setattr(type(CONTAINER_REGISTRY), 'register', Mock())
    monkeypatch.setitem(sys.modules, 'frit.core.file.container._libarchive', None)
    name = 'frit.core.file.container._rar_test'
    assert original.__file__ is not None
    spec = spec_from_file_location(name, original.__file__)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    setup.assert_called_once_with()
    return module


@pytest.mark.parametrize('tools', (False, True))
def test_backend_availability(tools: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    module = load_backend(monkeypatch, tools=tools)
    assert hasattr(module, 'RAR') is tools
    assert not hasattr(module, 'LibArchiveRAR')


def test_rar_delegation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    module = load_backend(monkeypatch, tools=True)
    path = tmp_path / 'archive.rar'
    path.write_bytes(b'')
    backend = Mock()
    backend.namelist.return_value = ['member']
    backend.open.return_value = BytesIO(b'contents')
    constructor = Mock(return_value=backend)
    detect = Mock(return_value=True)
    monkeypatch.setattr(rarfile, 'RarFile', constructor)
    monkeypatch.setattr(rarfile, 'is_rarfile', detect)
    archive = module.RAR(path)
    constructor.assert_called_once_with(path, mode='r')
    assert archive.members == ['member']
    with archive.open_member('member') as member:
        assert member.read() == b'contents'
    backend.open.assert_called_once_with('member', mode='r')
    assert archive.check_structure(path)
    detect.assert_called_once_with(path)
