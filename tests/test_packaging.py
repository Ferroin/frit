# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for consistency of the packaging metadata of the frit distributions.'''

from pathlib import Path
from typing import TYPE_CHECKING
lazy import sys
lazy import tomllib

lazy from base64 import urlsafe_b64encode
lazy from hashlib import sha256
lazy from runpy import run_path
lazy from sysconfig import get_config_var
lazy from zipfile import ZipFile

lazy from frit.core.version import VERSION

if TYPE_CHECKING:
    from typing import Any, Final

    import pytest

PACKAGES: Final = Path(__file__).parents[1] / 'packages'


def project_metadata(name: str) -> dict[str, Any]:
    '''Return the project table from the pyproject.toml file of the named distribution.'''
    with open(PACKAGES / name / 'pyproject.toml', 'rb') as f:
        project: dict[str, Any] = tomllib.load(f)['project']

    return project


def test_shared_version() -> None:
    '''All distributions MUST use the version reported by frit.core.version.'''
    assert project_metadata('frit-core')['version'] == VERSION
    assert project_metadata('frit-frontend-cli')['version'] == VERSION
    assert project_metadata('frit-config')['version'] == VERSION
    assert project_metadata('frit-frontend-mcp')['version'] == VERSION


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


def test_pex_wheel_links() -> None:
    '''The build must offer regular ABI wheels for each target without triggering PEX's free-threaded interpreter selection.'''
    root = PACKAGES.parent
    build = run_path(str(root / 'build-pex.py'))
    links = build['locked_wheel_links'](root / 'uv.lock')
    assert 'abi3t' not in links
    crypto = [line for line in links.splitlines() if '/cryptography-' in line and '-abi3-' in line]
    for platform in ('manylinux', 'win_amd64', 'macosx'):
        assert any(platform in line and '#sha256=' in line for line in crypto)


def test_pex_regular_abi_wheels(tmp_path: Path) -> None:
    '''Dual-tagged stable ABI wheels MUST be retagged for the regular ABI only, with consistent metadata.'''
    build = run_path(str(PACKAGES.parent / 'build-pex.py'))
    source = tmp_path / 'source'
    source.mkdir()
    wheel = 'Wheel-Version: 1.0\nTag: cp315-abi3-linux_x86_64\nTag: cp315-abi3t-linux_x86_64\n'
    with ZipFile(source / 'native-1.0-cp315-abi3.abi3t-linux_x86_64.whl', 'w') as archive:
        archive.writestr('native/__init__.py', '')
        archive.writestr('native-1.0.dist-info/WHEEL', wheel)
        archive.writestr('native-1.0.dist-info/RECORD', 'native/__init__.py,,\nnative-1.0.dist-info/WHEEL,sha256=x,1\n'
                         'native-1.0.dist-info/RECORD,,\n')
    (source / 'plain-1.0-py3-none-any.whl').write_bytes(b'plain')
    target = tmp_path / 'target'
    build['regular_abi_wheels'](source, target)
    assert sorted(path.name for path in target.iterdir()) == ['native-1.0-cp315-abi3-linux_x86_64.whl',
                                                             'plain-1.0-py3-none-any.whl']
    assert (target / 'plain-1.0-py3-none-any.whl').read_bytes() == b'plain'
    with ZipFile(target / 'native-1.0-cp315-abi3-linux_x86_64.whl') as archive:
        metadata = archive.read('native-1.0.dist-info/WHEEL')
        record = archive.read('native-1.0.dist-info/RECORD').decode('utf-8')
        assert archive.read('native/__init__.py') == b''
    assert metadata == b'Wheel-Version: 1.0\nTag: cp315-abi3-linux_x86_64\n'
    digest = urlsafe_b64encode(sha256(metadata).digest()).rstrip(b'=').decode('ascii')
    assert f'native-1.0.dist-info/WHEEL,sha256={digest},{len(metadata)}\n' in record
    assert record.startswith('native/__init__.py,,\n')


def check_standalone() -> dict[str, Any]:
    '''Return the globals of the script that checks the native extensions of a standalone executable.'''
    return run_path(str(PACKAGES.parent / '.github' / 'scripts' / 'check-standalone.py'))


def test_standalone_check_passes() -> None:
    '''The installed native extensions MUST pass the check, which MUST only object to a free-threaded interpreter.'''
    import frit.native

    problems = check_standalone()['check'](frit.native.__path__, 'frit.native')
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
