# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for consistency of the packaging metadata of the frit distributions.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.version',
    'pathlib',
    'tomllib',
    'typing',
)

import tomllib

from pathlib import Path
from typing import TYPE_CHECKING

from frit.core.version import VERSION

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
    assert project_metadata('frit-cli')['version'] == VERSION
    assert project_metadata('frit-config')['version'] == VERSION
    assert project_metadata('frit-dat')['version'] == VERSION
    assert project_metadata('frit-mcp')['version'] == VERSION


def test_cli_requires_matching_core() -> None:
    '''The CLI distribution MUST depend on the release of the core distribution with the same version.'''
    assert f'frit-core=={VERSION}' in project_metadata('frit-cli')['dependencies']


def test_config_requires_matching_core() -> None:
    '''The configuration distribution MUST depend on the release of the core distribution with the same version.'''
    assert f'frit-core=={VERSION}' in project_metadata('frit-config')['dependencies']


def test_dat_requires_matching_core() -> None:
    '''The DAT distribution MUST depend on the release of the core distribution with the same version.'''
    assert f'frit-core=={VERSION}' in project_metadata('frit-dat')['dependencies']


def test_mcp_requires_matching_core_and_config() -> None:
    '''The MCP distribution MUST depend on the release of the core and config distributions with the same version.'''
    dependencies = project_metadata('frit-mcp')['dependencies']
    assert f'frit-core=={VERSION}' in dependencies
    assert f'frit-config=={VERSION}' in dependencies


def test_dat_extras_require_matching_dat() -> None:
    '''The core, CLI, config, and MCP distributions MUST provide a `dat` extra depending on the matching frit-dat release.'''
    for name in ('frit-core', 'frit-cli', 'frit-config', 'frit-mcp'):
        assert f'frit-dat=={VERSION}' in project_metadata(name)['optional-dependencies']['dat']
