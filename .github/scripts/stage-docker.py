#!/usr/bin/env python3

# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Stage compatible release wheels and verified lockfile artifacts using the target Python image.'''

from typing import TYPE_CHECKING
lazy import hashlib
lazy import json
lazy import shutil
lazy import sys
lazy import tomllib

lazy from importlib import import_module
lazy from pathlib import Path
lazy from urllib.parse import urlsplit
lazy from urllib.request import urlopen

if TYPE_CHECKING:
    from packaging.tags import Tag


def select_locked(lock: Path, ranks: dict[Tag, int], *, allow_sources: bool) -> dict[str, tuple[str, str]]:
    '''Select one compatible wheel or locked source distribution per applicable package.'''
    # Use the tag and marker implementation shipped with pip in the target base image.
    markers = import_module('pip._vendor.packaging.markers')
    utils = import_module('pip._vendor.packaging.utils')
    selected = {}
    for package in tomllib.loads(lock.read_text())['packages']:
        if 'marker' in package and not markers.Marker(package['marker']).evaluate():
            continue
        candidates = []
        for wheel in package.get('wheels', ()):
            name = Path(urlsplit(wheel['url']).path).name
            tags = utils.parse_wheel_filename(name)[-1]
            if compatible := ranks.keys() & tags:
                candidates.append((min(map(ranks.__getitem__, compatible)), name, wheel))
        if candidates:
            artifact = min(candidates, key=lambda item: item[:2])[-1]
        elif allow_sources and 'sdist' in package:
            artifact = package['sdist']
        else:
            raise ValueError(f'no compatible locked artifact for {package["name"]} {package["version"]}')

        url = artifact['url']
        selected[Path(urlsplit(url).path).name] = (url, artifact['hashes']['sha256'])
    return selected


def download(output: Path) -> None:
    '''Fetch the files selected in the target image and verify their locked digests.'''
    plan = output / 'download.json'
    record = json.loads(plan.read_text())
    for group in ('runtime', 'build'):
        target = output / group
        target.mkdir()
        digests = {}
        for name, (url, digest) in record[group].items():
            parsed = urlsplit(url)
            if (parsed.scheme != 'https' or parsed.hostname != 'files.pythonhosted.org'
                    or name != Path(parsed.path).name or name in ('', '.', '..')):
                raise ValueError(f'unsupported lockfile artifact: {name!r} from {url}')
            with urlopen(url, timeout=60) as response:  # nosec B310
                content = response.read()
            if hashlib.sha256(content).hexdigest() != digest:
                raise ValueError(f'locked hash mismatch for {name}')
            (target / name).write_bytes(content)
            digests[name] = digest
        record[group] = digests
    (output / 'inputs.json').write_text(json.dumps(record, indent=2, sort_keys=True) + '\n')
    plan.unlink()


def stage_release(
    wheel_dirs: tuple[Path, Path], output: Path, ranks: dict[Tag, int], version: str, native: dict[str, str],
) -> dict[str, str]:
    '''Select exactly one release wheel for each required first-party distribution.'''
    parse = import_module('pip._vendor.packaging.utils').parse_wheel_filename
    expected = {'frit-core', 'frit-config', 'frit-frontend-common', 'frit-frontend-cli', 'frit-frontend-mcp'}
    expected.update(f'frit-native-{name}' for name in native)
    output.mkdir()
    selected: dict[str, tuple[int, Path]] = {}
    for wheel_dir in wheel_dirs:
        for path in wheel_dir.glob('*.whl'):
            name, wheel_version, _, tags = parse(path.name)
            if name not in expected or str(wheel_version) != version:
                continue
            compatible = [ranks[tag] for tag in tags if tag in ranks and
                          (tag.platform.startswith('manylinux') if name.startswith('frit-native-')
                           else tag.platform == 'any')]
            if compatible:
                rank = min(compatible)
                if name not in selected or (rank, path.name) < (selected[name][0], selected[name][1].name):
                    selected[name] = rank, path
    if missing := expected - selected.keys():
        raise ValueError(f'missing release wheels for {version}: {", ".join(sorted(missing))}')
    recorded = {}
    for _, path in selected.values():
        shutil.copyfile(path, output / path.name)
        recorded[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return recorded


def select(root: Path, output: Path, version: str, native: dict[str, str]) -> None:
    '''Evaluate lock markers and wheel compatibility inside the target image.'''
    tags = import_module('pip._vendor.packaging.tags')
    ranks = {tag: rank for rank, tag in enumerate(tags.sys_tags())}
    output.mkdir(parents=True, exist_ok=False)
    record = {
        'release': stage_release((root / 'common', root / 'native'), output / 'release', ranks, version, native),
        'runtime': select_locked(root / 'pylock.runtime.toml', ranks, allow_sources=True),
        'build': select_locked(root / 'pylock.build.toml', ranks, allow_sources=False),
    }
    (output / 'download.json').write_text(json.dumps(record, indent=2, sort_keys=True) + '\n')


def main() -> None:
    _, command, *args = sys.argv
    if command == 'select':
        inputs, destination, version, native = args
        select(Path(inputs), Path(destination), version, json.loads(native))
    elif command == 'download':
        destination, = args
        download(Path(destination))
    else:
        sys.exit(f'unknown command: {command}')


if __name__ == '__main__':
    main()
