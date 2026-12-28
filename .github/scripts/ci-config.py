#!/usr/bin/env python3

# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: BSD-3-Clause

'''Check the central CI configuration in .github/ci.yml, and generate the tool versions and job matrices from it.

   The ``check`` command checks the configuration against the repository. The ``outputs`` command writes the tool
   versions and the matrices of the CI jobs as GitHub Actions step outputs, to the file named by ``GITHUB_OUTPUT``, or to
   standard output when it is not set. The matrices are JSON lists, which are empty when a job has nothing to run.'''

from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Annotated, Any, Final, Self
lazy import json
lazy import os
lazy import re
lazy import sys
lazy import tomllib

lazy from argparse import ArgumentParser

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from ruamel.yaml import YAML as Yaml, YAMLError

SRC_DIR: Final = Path(__file__).resolve().parent.parent.parent
CONFIG_PATH: Final = SRC_DIR / '.github' / 'ci.yml'
PACKAGES_DIR: Final = SRC_DIR / 'packages'
NATIVE_PREFIX: Final = 'frit-native-'
DOCKER_ARCHES: Final = frozendict({'linux/amd64': 'x86_64', 'linux/arm64': 'aarch64'})

# The tools that the jobs running this script read from the configuration with sed, to install the tools that run it.
# The pattern MUST match the one the workflows use.
BOOTSTRAP_TOOLS: Final = ('python', 'uv')
BOOTSTRAP_REGEX: Final = r"^  (python|uv): '([^']+)'$"

# A changed file matching this selects every native distribution, as it affects the tests of all of them.
ALL_NATIVE_REGEX: Final = r'^(tests/native/[^/]*|\.github/scripts/native-tsan\.py)$'
NATIVE_TESTS_REGEX: Final = r'^tests/native/([^/]+)/'

Name = Annotated[str, Field(pattern=r'^[A-Za-z0-9._-]+$')]
Version = Annotated[str, Field(pattern=r'^v?[0-9]+(\.[0-9]+)*$')]
PythonVersion = Annotated[str, Field(pattern=r'^3\.[0-9]+$')]


class Model(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True, populate_by_name=True)


class Tools(Model):
    python: PythonVersion
    uv: Version
    sccache: Version
    rust_msrv: Version = Field(alias='rust-msrv')
    pex: Version
    clang_format: Version = Field(alias='clang-format')
    clang_tidy: Version = Field(alias='clang-tidy')


class Platform(Model):
    id: Annotated[str, Field(pattern=r'^(linux|macos|windows)-[a-z0-9_]+$')]
    runner: Name
    arch: Name
    standalone: bool = False
    pytest: Sequence[PythonVersion] = ()
    free_threaded: bool = Field(default=False, alias='free-threaded')

    @property
    def suffix(self: Self) -> str:
        '''The file name suffix of executables on the platform.'''
        return '.exe' if self.id.startswith('windows-') else ''


class Native(Model):
    rust: bool
    abi3t: bool
    module: Name | None = None


class Config(Model):
    tools: Tools
    platforms: Annotated[Sequence[Platform], Field(min_length=1)]
    docker: Mapping[str, Name]
    native: Annotated[Mapping[Annotated[str, Field(pattern=r'^[a-z0-9]+$')], Native], Field(min_length=1)]

    @model_validator(mode='after')
    def _unique_platforms(self: Self) -> Self:
        ids = [platform.id for platform in self.platforms]
        if len(ids) != len(set(ids)):
            raise ValueError('platform ids must be unique')
        if self.docker.keys() != DOCKER_ARCHES.keys():
            raise ValueError('docker must map linux/amd64 and linux/arm64')
        platforms = {platform.id: platform for platform in self.platforms}
        for oci, wheel in self.docker.items():
            platform = platforms.get(wheel)
            if platform is None or not wheel.startswith('linux-') or platform.arch != DOCKER_ARCHES[oci]:
                raise ValueError(f'docker {oci} must map to a Linux wheel platform for {DOCKER_ARCHES[oci]}')
        return self


def load(path: Path = CONFIG_PATH) -> Config:
    '''Load and validate the configuration, exiting with a message if it is invalid.'''
    try:
        return Config.model_validate(Yaml(typ='safe').load(path))
    except (OSError, YAMLError, ValidationError) as error:
        sys.exit(f'{path}: {error}')


def check(config: Config, text: str, src: Path = SRC_DIR) -> list[str]:
    '''Return a description of each inconsistency between *config*, whose source is *text*, and the repository.'''
    problems = []

    bootstrap = dict(re.findall(BOOTSTRAP_REGEX, text, re.MULTILINE))
    for tool in BOOTSTRAP_TOOLS:
        if bootstrap.get(tool) != getattr(config.tools, tool):
            problems.append(f"the {tool} version must be on a line of its own of the form `  {tool}: 'version'`")

    packages = src / 'packages'
    found = {path.name.removeprefix(NATIVE_PREFIX) for path in packages.glob(f'{NATIVE_PREFIX}*') if path.is_dir()}
    problems.extend(f'{NATIVE_PREFIX}{name} is not listed in native' for name in sorted(found - set(config.native)))
    problems.extend(f'native lists {name}, which has no distribution' for name in sorted(set(config.native) - found))

    for name, native in config.native.items():
        directory = packages / f'{NATIVE_PREFIX}{name}'
        if name not in found:
            continue
        cargo = directory / 'Cargo.toml'
        if native.rust != cargo.is_file():
            problems.append(f'native {name}: rust must be {str(cargo.is_file()).lower()}')
        if native.rust and cargo.is_file():
            rust_version = tomllib.loads(cargo.read_text())['package'].get('rust-version', '')
            if not rust_version or not f'{config.tools.rust_msrv}.'.startswith(f'{rust_version}.'):
                problems.append(f'native {name}: its rust-version {rust_version!r} does not match rust-msrv')
        pyproject = tomllib.loads((directory / 'pyproject.toml').read_text())
        audit = pyproject.get('tool', {}).get('cibuildwheel', {}).get('audit-command', '')
        abi3t = 'audit-abi3t.py' in audit
        if native.abi3t != abi3t:
            problems.append(f'native {name}: abi3t must be {str(abi3t).lower()}')

    return problems


def select_native(config: Config, hooks: Collection[str], changed: Sequence[str]) -> set[str]:
    '''Return the native distributions that a change selects.

    A distribution is selected when its build hook is in *hooks*, or when its native tests, or the native test
    infrastructure, are among the *changed* files.'''
    selected = {hook.removeprefix('build-') for hook in hooks if hook.startswith('build-')}
    distributions = {entry.module or name: name for name, entry in config.native.items()}
    for file in changed:
        if re.match(ALL_NATIVE_REGEX, file):
            selected.update(config.native)
        elif match := re.match(NATIVE_TESTS_REGEX, file):
            selected.add(distributions.get(match.group(1), match.group(1)))
    return selected & set(config.native)


def outputs(config: Config, selected: Collection[str] | None = None) -> dict[str, Any]:
    '''Return the step outputs for *config*, with the native jobs limited to the *selected* distributions.'''
    native = {name: entry for name, entry in sorted(config.native.items()) if selected is None or name in selected}
    runners = {platform.id: platform.runner for platform in config.platforms}
    tools = config.tools.model_dump(by_alias=True)
    return {
        **tools,
        'docker': [{'platform': oci, 'wheel': wheel, 'runner': runners[wheel]} for oci, wheel in config.docker.items()],
        'docker-native': {name: entry.module or name for name, entry in config.native.items()},
        'python-tag': 'cp' + tools['python'].replace('.', ''),
        'wheels': [{'package': name, 'rust': entry.rust, 'platform': platform.id, 'runner': platform.runner,
                    'arch': platform.arch}
                   for name, entry in sorted(config.native.items()) for platform in config.platforms],
        'standalone': [{'platform': platform.id, 'runner': platform.runner, 'suffix': platform.suffix}
                       for platform in config.platforms if platform.standalone],
        'pytest': [{'platform': platform.id, 'runner': platform.runner, 'python': python}
                   for platform in config.platforms for python in platform.pytest],
        'native-rust': [name for name, entry in native.items() if entry.rust],
        'native-free-threaded': [{'package': name, 'platform': platform.id, 'runner': platform.runner}
                                 for name, entry in native.items() if entry.abi3t
                                 for platform in config.platforms if platform.free_threaded],
        'native-tsan': [{'package': name, 'rust': entry.rust} for name, entry in native.items()],
    }


def format_outputs(values: Mapping[str, Any]) -> str:
    '''Format *values* as lines of GitHub Actions step outputs, with lists and mappings as compact JSON.'''
    return ''.join(f'{key}={value if isinstance(value, str) else json.dumps(value, separators=(",", ":"))}\n'
                   for key, value in values.items())


def main() -> None:
    parser = ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('check', help='check the configuration against the repository')
    generate = commands.add_parser('outputs', help='write the tool versions and job matrices as step outputs')
    generate.add_argument('--hooks', type=json.loads,
                          help='a JSON list of the selected Prek hooks, which limits the native jobs to the change')
    generate.add_argument('--changed', type=Path, help='a file listing the changed files, one per line, with --hooks')
    arguments = parser.parse_args()

    config = load()

    if arguments.command == 'check':
        problems = check(config, CONFIG_PATH.read_text())
        for problem in problems:
            sys.stderr.write(f'{CONFIG_PATH.relative_to(SRC_DIR)}: {problem}\n')
        sys.exit(1 if problems else 0)

    selected = None
    if arguments.hooks is not None:
        changed = arguments.changed.read_text().splitlines() if arguments.changed else []
        selected = select_native(config, arguments.hooks, changed)

    text = format_outputs(outputs(config, selected))
    if target := os.environ.get('GITHUB_OUTPUT'):
        with Path(target).open('a') as file:
            file.write(text)
    sys.stdout.write(text)


if __name__ == '__main__':
    main()
