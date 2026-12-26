# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for consistency of the packaging metadata of the frit distributions.'''

from pathlib import Path
from typing import TYPE_CHECKING
lazy import importlib.metadata
lazy import sys
lazy import tomllib

lazy from runpy import run_path
lazy from sysconfig import get_config_var
lazy from unittest.mock import MagicMock

import pytest

lazy from frit.core.version import VERSION

if TYPE_CHECKING:
    from typing import Any, Final

PACKAGES: Final = Path(__file__).parents[1] / 'packages'


def project_metadata(name: str) -> dict[str, Any]:
    '''Return the project table from the pyproject.toml file of the named distribution.'''
    with open(PACKAGES / name / 'pyproject.toml', 'rb') as f:
        project: dict[str, Any] = tomllib.load(f)['project']

    return project


def test_shared_version() -> None:
    '''All distributions MUST use the version reported by frit.core.version.'''
    names = sorted(path.parent.name for path in PACKAGES.glob('*/pyproject.toml'))
    assert len(names) > 4
    assert {name: project_metadata(name)['version'] for name in names} == dict.fromkeys(names, VERSION)


def test_cli_requires_matching_core() -> None:
    '''The CLI distribution MUST depend on the release of the core distribution with the same version.'''
    assert f'frit-core=={VERSION}' in project_metadata('frit-frontend-cli')['dependencies']


def test_config_requires_matching_core() -> None:
    '''The configuration distribution MUST depend on the release of the core distribution with the same version.'''
    assert f'frit-core=={VERSION}' in project_metadata('frit-config')['dependencies']


def test_mcp_requires_matching_core_and_config() -> None:
    '''The MCP distribution MUST depend on the release of the core and config distributions with the same version.'''
    dependencies = project_metadata('frit-frontend-mcp')['dependencies']
    assert f'frit-core=={VERSION}' in dependencies
    assert f'frit-config=={VERSION}' in dependencies


def test_remote_extras() -> None:
    '''The core distribution MUST provide niquests through its `remote` extra, which the CLI and MCP extras of the same name MUST select.'''
    assert any(dep.startswith('niquests ') for dep in project_metadata('frit-core')['optional-dependencies']['remote'])
    for name in ('frit-frontend-cli', 'frit-frontend-mcp'):
        assert f'frit-core[remote]=={VERSION}' in project_metadata(name)['optional-dependencies']['remote']


def test_native_extras() -> None:
    '''The `native` extra of the core distribution MUST select every native distribution, and the CLI and MCP extras of the same name
       MUST select it.'''
    native = {f'{path.name}=={VERSION}' for path in PACKAGES.glob('frit-native-*')}
    assert native
    assert set(project_metadata('frit-core')['optional-dependencies']['native']) == native
    for name in ('frit-frontend-cli', 'frit-frontend-mcp'):
        assert f'frit-core[native]=={VERSION}' in project_metadata(name)['optional-dependencies']['native']


def test_pex_uses_native_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The standalone builder uses the staged venv and forwards Windows target options to PEX.'''
    root = PACKAGES.parent.resolve()
    script = root / 'build-pex.py'
    options = ['--scie-platform', 'windows-aarch64', '--pexrc-platform', 'windows-aarch64']
    pex = MagicMock()
    distribution = MagicMock(return_value=pex)
    monkeypatch.setattr(importlib.metadata, 'distribution', distribution)
    monkeypatch.setattr(sys, 'argv', [str(script), *options])

    run_path(str(script), run_name='__main__')

    distribution.assert_called_once_with('pex')
    pex.entry_points.select(group='console_scripts', name='pex')['pex'].load.return_value.assert_called_once_with([
        '--group', f'packages@{root}',
        '--venv-repository', str(root / 'dist' / 'pex-venv'),
        '--rc',
        '--scie', 'eager',
        '--scie-python-version', '3.15',
        '--scie-name-style', 'platform-file-suffix',
        '--console-script', 'frit',
        '-o', str(root / 'dist' / 'frit'),
        *options,
    ])


def check_standalone() -> dict[str, Any]:
    '''Return the globals of the script that checks the native extensions of a standalone executable.'''
    return run_path(str(PACKAGES.parent / '.github' / 'scripts' / 'check-standalone.py'))


def test_standalone_check_passes() -> None:
    '''The installed native extensions MUST pass the check, which MUST only object to a free-threaded interpreter.'''
    native = pytest.importorskip('frit.native')

    problems = check_standalone()['check'](native.__path__, 'frit.native')
    assert problems == ([f'the bundled interpreter is a free-threaded build: {sys.version}'] if get_config_var('Py_GIL_DISABLED')
                        else [])


def test_standalone_check_abi_mismatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Extension modules built for another ABI MUST be found and reported as failing to import.'''
    package = tmp_path / 'abi_mismatch'
    (package / 'sub').mkdir(parents=True)
    (package / '__init__.py').write_text('')
    (package / 'sub' / '__init__.py').write_text('')
    (package / 'sub' / '_ext.cpython-299-foreign.so').write_bytes(b'')
    (package / '_win.cp299-win_foreign.pyd').write_bytes(b'')
    monkeypatch.syspath_prepend(str(tmp_path))
    script = check_standalone()
    assert script['extension_modules']([str(package)], 'abi_mismatch') == ['abi_mismatch._win', 'abi_mismatch.sub._ext']
    problems = [problem for problem in script['check']([str(package)], 'abi_mismatch') if 'free-threaded' not in problem]
    assert [problem.split(' cannot', 1)[0] for problem in problems] == ['abi_mismatch._win', 'abi_mismatch.sub._ext']


def test_standalone_check_no_extensions(tmp_path: Path) -> None:
    '''A package without extension modules MUST be reported, as a missing build would otherwise pass.'''
    problems = check_standalone()['check']([str(tmp_path)], 'empty')
    assert 'no extension modules were found in empty' in problems
