# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for .github/scripts/ci-config.py, which checks the central CI configuration and generates the job matrices.'''

from pathlib import Path
from runpy import run_path
from typing import Any, Final

import pytest

SRC_DIR: Final = Path(__file__).resolve().parent.parent

CONFIG: Final = '''\
tools:
  python: '3.15'
  uv: '0.13.10'
  sccache: 'v0.20.1'
  rust-msrv: '1.89.0'
  pex: '2.107.1'
  clang-format: '23.1.5'
  clang-tidy: '23.1.6'
platforms:
  - {id: linux-x86_64, runner: ubuntu-24.04, arch: x86_64, standalone: true, pytest: ['3.15'], free-threaded: true}
  - {id: linux-aarch64, runner: ubuntu-24.04-arm, arch: aarch64}
  - {id: windows-x86_64, runner: windows-2025, arch: AMD64, standalone: true}
  - {id: macos-aarch64, runner: macos-15, arch: arm64}
docker:
  linux/amd64: linux-x86_64
  linux/arm64: linux-aarch64
native:
  c: {rust: false, abi3t: false, module: c_engine}
  r: {rust: true, abi3t: true}
'''


@pytest.fixture(scope='module')
def script() -> dict[str, Any]:
    '''The globals of the script.'''
    return run_path(str(SRC_DIR / '.github' / 'scripts' / 'ci-config.py'))


def make_repo(root: Path, config: str = CONFIG) -> Path:
    '''Create a repository with the distributions that *config* lists, and return the path of its configuration.'''
    (root / 'packages' / 'frit-native-c').mkdir(parents=True)
    (root / 'packages' / 'frit-native-c' / 'pyproject.toml').write_text('[tool.cibuildwheel]\n')
    (root / 'packages' / 'frit-native-r').mkdir(parents=True)
    (root / 'packages' / 'frit-native-r' / 'pyproject.toml').write_text(
        '[tool.cibuildwheel]\naudit-command = \'python audit-abi3t.py "{abi3_wheel}"\'\n')
    (root / 'packages' / 'frit-native-r' / 'Cargo.toml').write_text('[package]\nrust-version = "1.89"\n')
    path = root / 'ci.yml'
    path.write_text(config)
    return path


def test_repository_config(script: dict[str, Any]) -> None:
    '''The configuration of the repository MUST be consistent with it.'''
    assert script['check'](script['load'](), script['CONFIG_PATH'].read_text()) == []


def test_check_consistent(script: dict[str, Any], tmp_path: Path) -> None:
    '''A configuration that matches the repository MUST pass.'''
    path = make_repo(tmp_path)
    assert script['check'](script['load'](path), path.read_text(), tmp_path) == []


@pytest.mark.parametrize(('old', 'new', 'problem'), [
    ('  c: {rust: false, abi3t: false, module: c_engine}\n', '', 'frit-native-c is not listed in native'),
    ('  c: {rust: false, abi3t: false, module: c_engine}\n',
     '  c: {rust: false, abi3t: false, module: c_engine}\n  x: {rust: false, abi3t: false}\n',
     'native lists x, which has no distribution'),
    ('c: {rust: false', 'c: {rust: true', 'native c: rust must be false'),
    ('r: {rust: true, abi3t: true}', 'r: {rust: true, abi3t: false}', 'native r: abi3t must be true'),
    ("rust-msrv: '1.89.0'", "rust-msrv: '1.90.0'", "native r: its rust-version '1.89' does not match rust-msrv"),
    ("  uv: '0.13.10'", '  uv: "0.13.10"', "the uv version must be on a line of its own of the form `  uv: 'version'`"),
])
def test_check_inconsistent(script: dict[str, Any], tmp_path: Path, old: str, new: str, problem: str) -> None:
    '''Each inconsistency with the repository MUST be reported.'''
    path = make_repo(tmp_path, CONFIG.replace(old, new))
    assert script['check'](script['load'](path), path.read_text(), tmp_path) == [problem]


def test_invalid_config(script: dict[str, Any], tmp_path: Path) -> None:
    '''An invalid configuration MUST exit with an error.'''
    path = make_repo(tmp_path, CONFIG.replace('arch: arm64', 'arch: arm64, unknown: true'))
    with pytest.raises(SystemExit, match='unknown'):
        script['load'](path)


@pytest.mark.parametrize(('wheel', 'error'), [
    ('macos-aarch64', 'must map to a Linux wheel platform for aarch64'),
    ('linux-x86_64', 'must map to a Linux wheel platform for aarch64'),
    ('linux-missing', 'must map to a Linux wheel platform for aarch64'),
])
def test_invalid_docker_platform(script: dict[str, Any], tmp_path: Path, wheel: str, error: str) -> None:
    path = make_repo(tmp_path, CONFIG.replace('linux/arm64: linux-aarch64', f'linux/arm64: {wheel}'))
    with pytest.raises(SystemExit, match=error):
        script['load'](path)


def test_outputs(script: dict[str, Any], tmp_path: Path) -> None:
    '''The outputs MUST give the tool versions and the matrix of every job.'''
    outputs = script['outputs'](script['load'](make_repo(tmp_path)))
    assert outputs['python-tag'] == 'cp315'
    assert outputs['rust-msrv'] == '1.89.0'
    assert outputs['docker'] == [
        {'platform': 'linux/amd64', 'wheel': 'linux-x86_64', 'runner': 'ubuntu-24.04'},
        {'platform': 'linux/arm64', 'wheel': 'linux-aarch64', 'runner': 'ubuntu-24.04-arm'},
    ]
    assert outputs['docker-native'] == {'c': 'c_engine', 'r': 'r'}
    assert len(outputs['wheels']) == 8
    assert {'package': 'r', 'rust': True, 'platform': 'macos-aarch64', 'runner': 'macos-15',
            'arch': 'arm64'} in outputs['wheels']
    assert outputs['standalone'] == [{'platform': 'linux-x86_64', 'runner': 'ubuntu-24.04', 'suffix': ''},
                                     {'platform': 'windows-x86_64', 'runner': 'windows-2025', 'suffix': '.exe'}]
    assert outputs['pytest'] == [{'platform': 'linux-x86_64', 'runner': 'ubuntu-24.04', 'python': '3.15'}]
    assert outputs['native-rust'] == ['r']
    assert outputs['native-free-threaded'] == [{'package': 'r', 'platform': 'linux-x86_64', 'runner': 'ubuntu-24.04'}]
    assert outputs['native-tsan'] == [{'package': 'c', 'rust': False}, {'package': 'r', 'rust': True}]
    assert script['format_outputs']({'a': 'b', 'c': ['d']}) == 'a=b\nc=["d"]\n'


@pytest.mark.parametrize(('hooks', 'changed', 'selected'), [
    ([], [], set()),
    (['build-c', 'ruff', 'build-unknown'], [], {'c'}),
    ([], ['tests/native/c_engine/test_c.py'], {'c'}),
    ([], ['tests/native/r/test_r.py', 'tests/native/other/test.py'], {'r'}),
    ([], ['tests/native/conftest.py'], {'c', 'r'}),
    ([], ['.github/scripts/native-tsan.py'], {'c', 'r'}),
])
def test_select_native(script: dict[str, Any], tmp_path: Path, hooks: list[str], changed: list[str],
                       selected: set[str]) -> None:
    '''The native jobs MUST be limited to the distributions that a change selects.'''
    config = script['load'](make_repo(tmp_path))
    assert script['select_native'](config, hooks, changed) == selected
    outputs = script['outputs'](config, selected)
    assert [entry['package'] for entry in outputs['native-tsan']] == sorted(selected)
    assert len(outputs['wheels']) == 8
