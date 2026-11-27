# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for consistency of the packaging metadata of the frit distributions.'''

from pathlib import Path
from typing import TYPE_CHECKING
lazy import tomllib

lazy from runpy import run_path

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
