# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Test Docker wheel selection and staging without downloading artifacts.'''

from pathlib import Path
from typing import Final
lazy import hashlib
lazy import json
lazy import sys

lazy from importlib import import_module
lazy from importlib.util import module_from_spec, spec_from_file_location
lazy from io import BytesIO

import pytest

lazy from packaging.tags import Tag

SCRIPT: Final = Path(__file__).resolve().parents[1] / '.github/scripts/stage-docker.py'
PYPI: Final = 'https://files.pythonhosted.org/packages/'
COMMON: Final = ('frit_core', 'frit_config', 'frit_frontend_common', 'frit_frontend_cli', 'frit_frontend_mcp')


@pytest.fixture
def staging(monkeypatch: pytest.MonkeyPatch) -> object:
    spec = spec_from_file_location('stage_docker', SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError(f'could not import {SCRIPT}')
    module = module_from_spec(spec)
    spec.loader.exec_module(module)

    # uv need not install pip in the test environment. Use the same packaging API as the target image's vendored copy.
    monkeypatch.setattr(module, 'import_module', lambda name: import_module(name.removeprefix('pip._vendor.')))
    return module


@pytest.fixture
def ranks() -> dict[Tag, int]:
    tags = (
        Tag('cp315', 'cp315', 'musllinux_1_2_x86_64'),
        Tag('cp315', 'cp315', 'manylinux_2_28_x86_64'),
        Tag('cp315', 'cp315', 'manylinux_2_17_x86_64'),
        Tag('py3', 'none', 'any'),
    )
    return {tag: index for index, tag in enumerate(tags)}


def lockfile(path: Path, name: str, *, foreign_wheel: bool = False) -> Path:
    wheels: tuple[str, ...]
    if foreign_wheel:
        wheels = (f'{name}-1.0-cp315-cp315-manylinux_2_28_aarch64.whl',)
    else:
        # Both compatible wheels precede the best wheel in the exported lockfile.
        wheels = (f'{name}-1.0-py3-none-any.whl', f'{name}-1.0-cp315-cp315-manylinux_2_17_x86_64.whl',
                  f'{name}-1.0-cp315-cp315-manylinux_2_28_x86_64.whl')
    wheel_hash = hashlib.sha256(name.encode()).hexdigest()
    rows = '\n'.join(f'  {{url = "{PYPI}{wheel}", hashes = {{sha256 = "{wheel_hash}"}}}},' for wheel in wheels)
    path.write_text(f'''
[[packages]]
name = "{name}"
version = "1.0"
sdist = {{url = "{PYPI}{name}-1.0.tar.gz", hashes = {{sha256 = "source-hash"}}}}
wheels = [
{rows}
]

[[packages]]
name = "excluded"
version = "1.0"
marker = "python_version < '3.0'"
''')
    return path


def test_select_locked_prefers_best_compatible_wheel(
    staging: object, tmp_path: Path, ranks: dict[Tag, int],
) -> None:
    lock = lockfile(tmp_path / 'pylock.runtime.toml', 'dependency')
    wheel = 'dependency-1.0-cp315-cp315-manylinux_2_28_x86_64.whl'
    assert getattr(staging, 'select_locked')(lock, ranks, allow_sources=True) == {wheel: (PYPI + wheel, hashlib.sha256(b'dependency').hexdigest())}


def test_select_locked_source_fallback(staging: object, tmp_path: Path, ranks: dict[Tag, int]) -> None:
    lock = lockfile(tmp_path / 'pylock.runtime.toml', 'dependency', foreign_wheel=True)
    assert getattr(staging, 'select_locked')(lock, ranks, allow_sources=True) == {
        'dependency-1.0.tar.gz': (PYPI + 'dependency-1.0.tar.gz', 'source-hash'),
    }
    with pytest.raises(ValueError, match='no compatible locked artifact for dependency 1.0'):
        getattr(staging, 'select_locked')(lock, ranks, allow_sources=False)


@pytest.fixture
def wheel_dirs(tmp_path: Path) -> tuple[Path, Path]:
    common, native = tmp_path / 'common', tmp_path / 'native'
    for directory in (common, native):
        directory.mkdir()
    for name in COMMON:
        (common / f'{name}-1.0-py3-none-any.whl').write_bytes(name.encode())
    (common / 'frit_core-1.0-cp315-cp315-manylinux_2_28_x86_64.whl').write_bytes(b'not a common wheel')
    (common / 'frit_core-2.0-py3-none-any.whl').write_bytes(b'wrong release')
    for platform in ('musllinux_1_2_x86_64', 'manylinux_2_17_x86_64', 'manylinux_2_28_aarch64'):
        (native / f'frit_native_test-1.0-cp315-cp315-{platform}.whl').write_bytes(platform.encode())
    (native / 'frit_native_test-1.0-py3-none-any.whl').write_bytes(b'not a native wheel')
    (native / 'frit_native_test-2.0-cp315-cp315-manylinux_2_28_x86_64.whl').write_bytes(b'wrong release')
    return common, native


def test_stage_release_uses_matching_manylinux_and_common_wheels(
    staging: object, tmp_path: Path, wheel_dirs: tuple[Path, Path], ranks: dict[Tag, int],
) -> None:
    output = tmp_path / 'release'
    chosen = 'frit_native_test-1.0-cp315-cp315-manylinux_2_28_x86_64.whl'
    (wheel_dirs[1] / chosen).write_bytes(b'preferred native wheel')
    recorded = getattr(staging, 'stage_release')(wheel_dirs, output, ranks, '1.0', {'test': 'test'})
    expected = {f'{name}-1.0-py3-none-any.whl': name.encode() for name in COMMON} | {chosen: b'preferred native wheel'}
    assert {path.name: path.read_bytes() for path in output.iterdir()} == expected
    assert recorded == {name: hashlib.sha256(content).hexdigest() for name, content in expected.items()}


def test_stage_release_rejects_missing_compatible_native_wheel(
    staging: object, tmp_path: Path, wheel_dirs: tuple[Path, Path], ranks: dict[Tag, int],
) -> None:
    (wheel_dirs[1] / 'frit_native_test-1.0-cp315-cp315-manylinux_2_17_x86_64.whl').unlink()
    output = tmp_path / 'release'
    with pytest.raises(ValueError, match=r'missing release wheels for 1\.0: frit-native-test'):
        getattr(staging, 'stage_release')(wheel_dirs, output, ranks, '1.0', {'test': 'test'})
    assert not tuple(output.iterdir())


@pytest.mark.parametrize(('name', 'url'), [
    ('test.whl', 'http://files.pythonhosted.org/packages/test.whl'),
    ('test.whl', 'https://files.pythonhosted.org.example.test/packages/test.whl'),
    ('wrong.whl', PYPI + 'test.whl'),
    ('../test.whl', PYPI + 'test.whl'),
    ('..', PYPI + '..'),
])
def test_download_rejects_invalid_artifact_before_network_access(
    staging: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, url: str,
) -> None:
    plan = tmp_path / 'download.json'
    plan.write_text(json.dumps({'runtime': {name: (url, 'unused')}, 'build': {}}))

    def no_network(_url: str, *, timeout: int) -> BytesIO:
        pytest.fail('invalid artifact attempted a download')

    monkeypatch.setattr(staging, 'urlopen', no_network)
    with pytest.raises(ValueError, match='unsupported lockfile artifact'):
        getattr(staging, 'download')(tmp_path)
    assert plan.exists() and not tuple((tmp_path / 'runtime').iterdir())


def test_download_rejects_hash_mismatch(staging: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan = tmp_path / 'download.json'
    plan.write_text(json.dumps({'runtime': {'test.whl': (PYPI + 'test.whl', '0' * 64)}, 'build': {}}))
    monkeypatch.setattr(staging, 'urlopen', lambda _url, **_kwargs: BytesIO(b'unexpected artifact'))
    with pytest.raises(ValueError, match='locked hash mismatch for test.whl'):
        getattr(staging, 'download')(tmp_path)
    assert plan.exists() and not (tmp_path / 'runtime' / 'test.whl').exists()


def test_staging_commands(
    staging: object, tmp_path: Path, wheel_dirs: tuple[Path, Path], ranks: dict[Tag, int], monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Both locked groups select their best compatible wheel, then the host downloads them and keeps the release hashes.
    assert wheel_dirs == (tmp_path / 'common', tmp_path / 'native')
    for group in ('runtime', 'build'):
        lockfile(tmp_path / f'pylock.{group}.toml', group)
    monkeypatch.setattr(import_module('packaging.tags'), 'sys_tags', lambda: iter(ranks))
    output = tmp_path / 'staged'
    monkeypatch.setattr(sys, 'argv', [str(SCRIPT), 'select', str(tmp_path), str(output), '1.0', '{"test": "test"}'])
    getattr(staging, 'main')()

    plan = json.loads((output / 'download.json').read_text())
    downloads = []

    def fetch(url: str, *, timeout: int) -> BytesIO:
        assert timeout > 0
        downloads.append(url)
        return BytesIO(Path(url).name.split('-', 1)[0].encode())

    monkeypatch.setattr(staging, 'urlopen', fetch)
    monkeypatch.setattr(sys, 'argv', [str(SCRIPT), 'download', str(output)])
    getattr(staging, 'main')()

    expected = {group: f'{group}-1.0-cp315-cp315-manylinux_2_28_x86_64.whl' for group in ('runtime', 'build')}
    assert downloads == [PYPI + wheel for wheel in expected.values()]
    assert {group: (output / group / name).read_bytes() for group, name in expected.items()} == {
        'runtime': b'runtime', 'build': b'build',
    }
    assert json.loads((output / 'inputs.json').read_text()) == {
        'release': plan['release'],
        **{group: {wheel: hashlib.sha256(group.encode()).hexdigest()} for group, wheel in expected.items()},
    }
    assert not (output / 'download.json').exists()
