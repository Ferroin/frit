#!/usr/bin/env python3

# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Record OCI image digests and publish a verified stable release to one registry.'''

from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Protocol, Self
lazy import hashlib
lazy import json
lazy import re
lazy import subprocess  # nosec B404
lazy import sys

lazy from argparse import ArgumentParser
lazy from contextlib import closing, nullcontext
lazy from http import HTTPStatus
lazy from http.client import HTTPException, HTTPSConnection
lazy from pathlib import Path
lazy from urllib.parse import urlencode

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from contextlib import AbstractContextManager

type Version = tuple[int, ...]

PLATFORMS: Final = frozenset(('linux/amd64', 'linux/arm64'))
REPOSITORIES: Final = ('docker.io/ahferroin7/frit', 'quay.io/ahferroin7/frit')
STABLE: Final = r'(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)'
DIGEST: Final = r'sha256:[0-9a-f]{64}'
MANIFEST_TYPES: Final = ', '.join((
    'application/vnd.oci.image.index.v1+json',
    'application/vnd.oci.image.manifest.v1+json',
    'application/vnd.docker.distribution.manifest.list.v2+json',
    'application/vnd.docker.distribution.manifest.v2+json',
))
MISSING: Final = r': manifest unknown(?:: [^\r\n]+)?"?$'


def stable_version(version: str) -> Version | None:
    '''Parse a canonical stable version without a tag prefix.'''
    if re.fullmatch(STABLE, version):
        return tuple(map(int, version.split('.')))
    return None


def digest(content: bytes) -> str:
    return f'sha256:{hashlib.sha256(content).hexdigest()}'


def platform_digests(raw: bytes) -> dict[str, str]:
    index = json.loads(raw)
    if index['mediaType'] != 'application/vnd.oci.image.index.v1+json':
        raise ValueError('expected an OCI image index')
    platforms = {}
    for manifest in index['manifests']:
        platform = manifest['platform']
        name = f'{platform["os"]}/{platform["architecture"]}'
        if (name in platforms or manifest['mediaType'] != 'application/vnd.oci.image.manifest.v1+json'
                or not re.fullmatch(DIGEST, manifest['digest'])):
            raise ValueError(f'invalid or repeated platform descriptor for {name}')
        platforms[name] = manifest['digest']
    if platforms.keys() != PLATFORMS:
        raise ValueError(f'expected exactly {sorted(PLATFORMS)}, got {sorted(platforms)}')
    return platforms


def skopeo(*args: str) -> bytes:
    command = subprocess.run(('skopeo', '--command-timeout', '10m', *args), capture_output=True, check=False)  # nosec B603
    if command.returncode:
        raise RuntimeError(command.stderr.decode(errors='replace').strip())
    return command.stdout


@dataclass(frozen=True, kw_only=True, slots=True)
class Image:
    version: str
    revision: str
    index: str
    platforms: dict[str, str]

    @classmethod
    def read(cls: type[Self], archive: Path, version: str, revision: str) -> Self:
        raw = skopeo('inspect', '--raw', f'oci-archive:{archive}')
        return cls(version=version, revision=revision, index=digest(raw), platforms=platform_digests(raw))

    def write(self: Self, path: Path) -> None:
        path.write_text(json.dumps({
            'version': self.version, 'revision': self.revision, 'index': self.index, 'platforms': self.platforms,
        }, indent=2, sort_keys=True) + '\n')


def docker_hub_pull_token(repository: str) -> str:
    '''Get a read-only token for the public repository without using publishing credentials.'''
    query = urlencode({'service': 'registry.docker.io', 'scope': f'repository:{repository}:pull'})
    with closing(HTTPSConnection('auth.docker.io', timeout=15)) as connection:
        connection.request('GET', f'/token?{query}')
        with connection.getresponse() as response:
            if response.status != HTTPStatus.OK:
                raise RuntimeError(f'Docker Hub token request returned HTTP {response.status}')
            payload = json.loads(response.read())
    token = payload.get('token') if isinstance(payload, dict) else None
    if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9._~+/=-]+', token):
        raise RuntimeError('Docker Hub did not return a valid pull token')
    return token


@contextmanager
def docker_hub_history(repository: str) -> Iterator[Callable[[str], str | None]]:
    '''Look up manifest digests without consuming the Docker Hub pull quota.'''
    token = None
    throttled = False
    with closing(HTTPSConnection('registry-1.docker.io', timeout=15)) as connection:
        def inspect(tag: str) -> str | None:
            nonlocal token, throttled
            if throttled:
                raise RuntimeError('Docker Hub rate limited historical tag inspection')
            try:
                if token is None:
                    token = docker_hub_pull_token(repository)
                connection.request('HEAD', f'/v2/{repository}/manifests/{tag}',
                                   headers={'Accept': MANIFEST_TYPES, 'Authorization': f'Bearer {token}'})
                with connection.getresponse() as response:
                    status = response.status
                    value = response.getheader('Docker-Content-Digest')
                    response.read()
            except (OSError, HTTPException, ValueError) as error:
                connection.close()
                raise RuntimeError(f'could not read Docker Hub manifest metadata for {tag}: {error}') from error
            if status == HTTPStatus.NOT_FOUND:
                return None
            if status != HTTPStatus.OK:
                throttled = status == HTTPStatus.TOO_MANY_REQUESTS
                raise RuntimeError(f'Docker Hub manifest metadata for {tag} returned HTTP {status}')
            if value is None or not re.fullmatch(DIGEST, value):
                raise RuntimeError(f'Docker Hub did not report a valid manifest digest for {tag}')
            return value

        yield inspect


class Registry(Protocol):
    __slots__ = ()

    def tags(self: Self) -> Sequence[str]: ...
    def inspect(self: Self, tag: str) -> str | None: ...
    def historical_inspector(self: Self) -> AbstractContextManager[Callable[[str], str | None]]: ...
    def verify(self: Self, tag: str, image: Image) -> None: ...
    def copy(self: Self, source: str, tag: str) -> None: ...


@dataclass(frozen=True, kw_only=True, slots=True)
class SkopeoRegistry:
    repository: str

    def tags(self: Self) -> Sequence[str]:
        # Skopeo follows the registry's pagination links, failing if a later page cannot be read.
        tags = json.loads(skopeo('list-tags', f'docker://{self.repository}'))['Tags']
        if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
            raise ValueError('unexpected registry tag list')
        return tuple(tags)

    def inspect(self: Self, tag: str) -> str | None:
        try:
            return digest(skopeo('inspect', '--raw', f'docker://{self.repository}:{tag}'))
        except RuntimeError as error:
            if re.search(MISSING, str(error), re.IGNORECASE):
                return None
            raise

    def historical_inspector(self: Self) -> AbstractContextManager[Callable[[str], str | None]]:
        if self.repository.startswith('docker.io/'):
            return docker_hub_history(self.repository.removeprefix('docker.io/'))
        return nullcontext(self.inspect)

    def verify(self: Self, tag: str, image: Image) -> None:
        ref = f'docker://{self.repository}'
        raw = skopeo('inspect', '--raw', f'{ref}:{tag}')
        actual = digest(raw)
        if actual != image.index or platform_digests(raw) != image.platforms:
            raise RuntimeError(f'{self.repository}:{tag} serves {actual}, expected {image.index}')
        for platform, expected in sorted(image.platforms.items()):
            actual = digest(skopeo('inspect', '--raw', f'{ref}@{expected}'))
            if actual != expected:
                raise RuntimeError(f'{self.repository}:{tag} serves {actual} for {platform}, expected {expected}')
            sys.stdout.write(f'{self.repository}:{tag} {platform} {actual}\n')
        sys.stdout.write(f'{self.repository}:{tag} index {image.index}\n')

    def copy(self: Self, source: str, tag: str) -> None:
        skopeo('copy', '--all', '--preserve-digests', source, f'docker://{self.repository}:{tag}')


def promote(
    registry: Registry, image: Image, current: Version, source: str, inspect_history: Callable[[str], str | None],
) -> None:
    '''Update aliases whose current target and release scope permit promotion.'''
    full_tag = f'v{image.version}'
    tags = set(registry.tags())
    if full_tag not in tags:
        raise RuntimeError(f'registry tag list did not include {full_tag}; aliases left unchanged')
    versions = {version: tag for tag in tags if tag.startswith('v') and (version := stable_version(tag[1:])) is not None}
    inspected: dict[str, str | None] = {full_tag: image.index}
    historical_tags = sorted(versions.values())
    failures = []

    def inspect_full_tag(tag: str) -> str:
        if tag not in inspected:
            inspected[tag] = inspect_history(tag)
        result = inspected[tag]
        if result is None:
            raise RuntimeError(f'{tag} disappeared after listing')
        return result

    def matches_older_release(target: str, eligible: set[str]) -> bool:
        # Only a unique match among eligible releases needs checking against other scopes.
        matches = (tag for tag in historical_tags if tag in eligible and inspect_full_tag(tag) == target)
        if next(matches, None) is None or next(matches, None) is not None:
            return False
        return not any(inspect_full_tag(tag) == target for tag in historical_tags if tag not in eligible)

    for alias, width in ((f'v{current[0]}', 1), (f'v{current[0]}.{current[1]}', 2), ('latest', 0)):
        candidates = [version for version in versions if version[:width] == current[:width]]
        if (newest := max(candidates)) > current:
            sys.stdout.write(f'{alias}: deferred to newer release {versions[newest]}\n')
            continue
        try:
            target = registry.inspect(alias)
        except RuntimeError as error:
            failures.append(f'{alias}: could not read alias, leaving it unchanged: {error}')
            continue
        if target == image.index:
            sys.stdout.write(f'{alias}: already points to {image.index}\n')
            continue
        if target is not None:
            eligible = {versions[version] for version in candidates if version < current}
            try:
                can_promote = matches_older_release(target, eligible)
            except RuntimeError as error:
                failures.append(f'{alias}: could not resolve target, leaving it unchanged: {error}')
                continue
            if not can_promote:
                sys.stdout.write(f'{alias}: target {target} is not uniquely associated with an older release in scope\n')
                continue
        registry.copy(source, alias)
        try:
            actual = registry.inspect(alias)
        except RuntimeError as error:
            failures.append(f'{alias}: could not verify the copied alias: {error}')
            continue
        if actual != image.index:
            raise RuntimeError(f'{alias} resolves to {actual}, expected {image.index}')
        sys.stdout.write(f'{alias}: published {actual}\n')

    if failures:
        raise RuntimeError('registry alias checks failed; retry publication:\n' + '\n'.join(failures))


def publish(registry: Registry, image: Image, source: str) -> None:
    '''Verify or create the immutable tag before making any promotion decisions.'''
    version = stable_version(image.version)
    if version is None:
        raise ValueError(f'not a canonical stable release: {image.version}')
    full_tag = f'v{image.version}'
    actual = registry.inspect(full_tag)
    if actual is None:
        registry.copy(source, full_tag)
    elif actual != image.index:
        raise RuntimeError(f'{full_tag} already points to {actual}, expected {image.index}')
    registry.verify(full_tag, image)
    with registry.historical_inspector() as inspect_history:
        promote(registry, image, version, source, inspect_history)


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('metadata', type=Path)
    parser.add_argument('version')
    parser.add_argument('revision')
    parser.add_argument('--repository', choices=REPOSITORIES)
    args = parser.parse_args()

    image = Image.read(args.archive, args.version, args.revision)
    if args.repository is None:
        image.write(args.metadata)
    else:
        expected = Image(**json.loads(args.metadata.read_text()))
        if image != expected:
            raise RuntimeError(f'archive differs from verified release metadata: expected {expected}, got {image}')
        sys.stdout.write(f'Publishing {image.version} at {image.revision}: {image.index}, platforms {image.platforms}\n')
        publish(SkopeoRegistry(repository=args.repository), image, f'oci-archive:{args.archive}')


if __name__ == '__main__':
    main()
