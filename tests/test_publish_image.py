# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Test release publication and promotion against simulated registry responses.'''

from pathlib import Path
from typing import TYPE_CHECKING, Final, Self, cast
lazy import errno
lazy import hashlib
lazy import json
lazy import shutil
lazy import sys
lazy import threading

lazy from contextlib import nullcontext
lazy from http.client import HTTPResponse, HTTPSConnection
lazy from importlib.util import module_from_spec, spec_from_file_location
lazy from io import BytesIO
lazy from types import SimpleNamespace
lazy from unittest.mock import Mock

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable

SCRIPT: Final = Path(__file__).resolve().parents[1] / '.github/scripts/publish-image.py'


@pytest.fixture
def publisher(monkeypatch: pytest.MonkeyPatch) -> object:
    spec = spec_from_file_location('publish_image', SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError(f'could not import {SCRIPT}')
    module = module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


class Registry:
    __slots__ = ('copies', 'inspected', 'listed', 'tags_by_digest', 'unreadable', 'verified')

    def __init__(self: Self, tags: dict[str, str] | None = None) -> None:
        self.tags_by_digest = dict(tags or {})
        self.unreadable: set[str] = set()
        self.listed: list[str] | None = None
        self.copies: list[str] = []
        self.inspected: list[str] = []
        self.verified: list[str] = []

    def tags(self: Self) -> list[str]:
        if 'list' in self.unreadable:
            raise RuntimeError('tag listing failed on a later page')
        return list(self.tags_by_digest) if self.listed is None else self.listed

    def inspect(self: Self, tag: str) -> str | None:
        self.inspected.append(tag)
        if tag in self.unreadable:
            raise RuntimeError('access denied')
        return self.tags_by_digest.get(tag)

    def copy(self: Self, source: str, tag: str) -> None:
        self.copies.append(tag)
        self.tags_by_digest[tag] = source

    def historical_inspector(self: Self) -> nullcontext[Callable[[str], str | None]]:
        return nullcontext(self.inspect)

    def verify(self: Self, tag: str, image: object) -> None:
        assert self.tags_by_digest[tag] == getattr(image, 'index')
        self.verified.append(tag)


@pytest.mark.parametrize(('value', 'parsed'), [
    ('0.0.0', (0, 0, 0)), ('12.3.10', (12, 3, 10)), ('1.2', None), ('1.2.3rc1', None),
    ('1.2.3.post1', None), ('01.2.3', None), ('1.2.3+local', None), ('1.2.3\n', None),
])
def test_stable_version(publisher: object, value: str, parsed: tuple[int, ...] | None) -> None:
    assert getattr(publisher, 'stable_version')(value) == parsed


def test_missing_tag_and_partial_retry(publisher: object) -> None:
    image = getattr(publisher, 'Image')(version='1.2.3', revision='rev', index='current', platforms={})
    publish = getattr(publisher, 'publish')
    registry = Registry({'v1.2.2': 'old', 'latest': 'old', 'v1.2': 'old'})
    registry.unreadable.add('v1.2')
    with pytest.raises(RuntimeError, match=r'v1\.2: could not read alias.*access denied'):
        publish(registry, image, 'current')
    assert registry.copies == ['v1.2.3', 'v1', 'latest']
    assert registry.verified == ['v1.2.3']
    assert registry.inspected.count('v1.2.2') == 1
    registry.unreadable.clear()
    publish(registry, image, 'current')
    assert registry.copies == ['v1.2.3', 'v1', 'latest', 'v1.2']
    assert registry.verified == ['v1.2.3'] * 2


def test_conflicting_full_tag(publisher: object) -> None:
    image = getattr(publisher, 'Image')(version='1.2.3', revision='rev', index='current', platforms={})
    registry = Registry({'v1.2.3': 'different'})
    with pytest.raises(RuntimeError, match='already points'):
        getattr(publisher, 'publish')(registry, image, 'current')
    assert not registry.copies and not registry.verified


@pytest.mark.parametrize(('newer', 'promoted'), [
    ('v1.2.10', []), ('v1.10.0', ['v1.2']), ('v10.0.0', ['v1', 'v1.2']),
    ('v1.2.10rc1', ['v1', 'v1.2', 'latest']), ('v01.2.10', ['v1', 'v1.2', 'latest']),
])
@pytest.mark.parametrize('alias_exists', [False, True])
def test_newer_release_blocks_its_scopes(
    publisher: object, newer: str, promoted: list[str], alias_exists: bool,
) -> None:
    image = getattr(publisher, 'Image')(version='1.2.9', revision='rev', index='current', platforms={})
    tags = {'v1.2.8': 'old', newer: 'newer'}
    if alias_exists:
        tags.update(dict.fromkeys(('v1', 'v1.2', 'latest'), 'old'))
    registry = Registry(tags)
    getattr(publisher, 'publish')(registry, image, 'current')
    assert registry.copies == ['v1.2.9', *promoted]


@pytest.mark.parametrize(('tags', 'alias'), [
    ({}, 'unknown'), ({'v0.9.0': 'old'}, 'old'), ({'v1.1.0': 'old', 'v1.1.1': 'old'}, 'old'),
])
def test_unresolved_alias_is_untouched(publisher: object, tags: dict[str, str], alias: str) -> None:
    image = getattr(publisher, 'Image')(version='1.2.3', revision='rev', index='current', platforms={})
    registry = Registry({**tags, 'v1': alias})
    getattr(publisher, 'publish')(registry, image, 'current')
    assert registry.tags_by_digest['v1'] == alias


@pytest.mark.parametrize('missing_current', [False, True])
def test_incomplete_listing_leaves_aliases_untouched(publisher: object, missing_current: bool) -> None:
    image = getattr(publisher, 'Image')(version='1.2.3', revision='rev', index='current', platforms={})
    registry = Registry()
    if missing_current:
        registry.listed = ['v1.2.2']
    else:
        registry.unreadable.add('list')
    with pytest.raises(RuntimeError, match='tag list'):
        getattr(publisher, 'publish')(registry, image, 'current')
    assert registry.copies == ['v1.2.3']


def test_skopeo_paginates_registry_tags(publisher: object, monkeypatch: pytest.MonkeyPatch) -> None:
    if shutil.which('skopeo') is None:
        pytest.skip('Skopeo is unavailable')
    pages = []

    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        __slots__ = ()

        def do_GET(self: Self) -> None:
            self.send_response(200)
            tags = []
            if self.path == '/v2/test/image/tags/list':
                self.send_header('Link', '</v2/test/image/tags/list?n=1&last=v1.2.3>; rel="next"')
                tags = ['v1.2.3']
                pages.append(1)
            elif self.path == '/v2/test/image/tags/list?n=1&last=v1.2.3':
                tags = ['v1.2.10']
                pages.append(2)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Docker-Distribution-Api-Version', 'registry/2.0')
            self.end_headers()
            self.wfile.write(json.dumps({'name': 'test/image', 'tags': tags}).encode())

    original = getattr(publisher, 'skopeo')

    def local_list(command: str, ref: str) -> bytes:
        return cast(bytes, original(command, '--tls-verify=false', ref))

    monkeypatch.setattr(publisher, 'skopeo', local_list)
    try:
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    except OSError as error:
        if error.errno in (errno.EACCES, errno.EPERM, errno.EADDRNOTAVAIL, errno.EAFNOSUPPORT):
            pytest.skip(f'loopback server is unavailable: {error}')
        raise
    with server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            registry = getattr(publisher, 'SkopeoRegistry')(repository=f'127.0.0.1:{server.server_port}/test/image')
            assert registry.tags() == ('v1.2.3', 'v1.2.10')
            assert pages == [1, 2]
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize('problem', [None, 'index media type', 'manifest media type', 'duplicate', 'missing', 'extra', 'digest'])
def test_platform_digests(publisher: object, problem: str | None) -> None:
    expected = {'linux/amd64': 'sha256:' + '1' * 64, 'linux/arm64': 'sha256:' + '2' * 64}
    manifests = [
        {'mediaType': 'application/vnd.oci.image.manifest.v1+json', 'platform': {'os': 'linux', 'architecture': arch},
         'digest': expected[f'linux/{arch}']}
        for arch in ('amd64', 'arm64')
    ]
    index = {'mediaType': 'application/vnd.oci.image.index.v1+json', 'manifests': manifests}
    message = 'invalid or repeated platform descriptor'
    match problem:
        case 'index media type':
            index['mediaType'] = 'application/vnd.oci.image.manifest.v1+json'
            message = 'expected an OCI image index'
        case 'manifest media type':
            manifests[0]['mediaType'] = 'application/vnd.oci.image.index.v1+json'
        case 'duplicate':
            manifests.append(manifests[0])
        case 'missing':
            manifests.pop()
            message = 'expected exactly'
        case 'extra':
            manifests.append({**manifests[0], 'platform': {'os': 'linux', 'architecture': 'riscv64'}})
            message = 'expected exactly'
        case 'digest':
            manifests[0]['digest'] = 'sha256:invalid'
    raw = json.dumps(index).encode()
    if problem is None:
        assert getattr(publisher, 'platform_digests')(raw) == expected
    else:
        with pytest.raises(ValueError, match=message):
            getattr(publisher, 'platform_digests')(raw)


@pytest.mark.parametrize(('stderr', 'missing'), [
    ('Error: reading manifest v1.2.3 in example.test/frit: manifest unknown\n', True),
    ('time="2026-12-28T00:00:00Z" level=fatal msg="reading manifest v1.2.3: manifest unknown"\n', True),
    (r'time="2026-12-28T00:00:00Z" level=fatal msg="reading manifest v1.2.3: manifest unknown: no tag \"v1.2.3\""', True),
    ('time="2026-12-28T00:00:00Z" level=fatal msg="reading manifest v1.2.3: unauthorized"\n', False),
    ('Error: reading manifest v1.2.3: received unexpected HTTP status: 500 Internal Server Error\n', False),
    ('Error: reading manifest v1.2.3: manifest unknown\nError: unauthorized\n', False),
])
def test_skopeo_inspect_errors(publisher: object, monkeypatch: pytest.MonkeyPatch, stderr: str, missing: bool) -> None:
    result = SimpleNamespace(returncode=1, stderr=stderr.encode())
    command = ('skopeo', '--command-timeout', '10m', 'inspect', '--raw', 'docker://example.test/frit:v1.2.3')

    def invoke(args: tuple[str, ...], *, capture_output: bool, check: bool) -> SimpleNamespace:
        assert args == command
        assert capture_output and not check
        return result

    monkeypatch.setattr(publisher, 'subprocess', SimpleNamespace(run=invoke))
    registry = getattr(publisher, 'SkopeoRegistry')(repository='example.test/frit')
    if missing:
        assert registry.inspect('v1.2.3') is None
    else:
        with pytest.raises(RuntimeError) as error:
            registry.inspect('v1.2.3')
        assert str(error.value) == stderr.strip()


@pytest.mark.parametrize('history_error', ['disappeared after listing', 'access denied'])
def test_historical_tag_error_leaves_alias_untouched(publisher: object, history_error: str) -> None:
    image = getattr(publisher, 'Image')(version='1.2.3', revision='rev', index='current', platforms={})
    registry = Registry({'v1.2.2': 'old', 'v1': 'old', 'v1.2': 'current'})
    registry.listed = ['v1.2.2', 'v1.2.3']
    if history_error == 'access denied':
        registry.unreadable.add('v1.2.2')
    else:
        del registry.tags_by_digest['v1.2.2']
    with pytest.raises(RuntimeError, match=f'v1: could not resolve target.*{history_error}'):
        getattr(publisher, 'publish')(registry, image, 'current')
    assert registry.tags_by_digest['v1'] == 'old'
    assert registry.copies == ['v1.2.3', 'latest']


def test_alias_without_eligible_target_skips_other_scopes(publisher: object) -> None:
    image = getattr(publisher, 'Image')(version='1.2.3', revision='rev', index='current', platforms={})
    registry = Registry({'v0.9.0': 'old', 'v1.1.0': 'different', 'v1': 'old'})
    getattr(publisher, 'publish')(registry, image, 'current')
    assert 'v0.9.0' not in registry.inspected
    assert registry.tags_by_digest['v1'] == 'old'


def test_matching_tag_in_another_scope_makes_target_ambiguous(publisher: object) -> None:
    image = getattr(publisher, 'Image')(version='1.2.3', revision='rev', index='current', platforms={})
    registry = Registry({'v0.9.0': 'old', 'v1.2.2': 'old', 'v1': 'old'})
    getattr(publisher, 'publish')(registry, image, 'current')
    assert 'v0.9.0' in registry.inspected
    assert registry.tags_by_digest['v1'] == 'old'


@pytest.mark.parametrize(('unreadable', 'message'), [
    (False, 'v1 resolves to different, expected current'), (True, 'v1: could not verify the copied alias'),
])
def test_verify_copied_alias(publisher: object, unreadable: bool, message: str) -> None:
    class IncorrectRegistry(Registry):
        __slots__ = ()

        def copy(self: Self, source: str, tag: str) -> None:
            super().copy('different' if tag == 'v1' else source, tag)
            if tag == 'v1' and unreadable:
                self.unreadable.add(tag)

    image = getattr(publisher, 'Image')(version='1.2.3', revision='rev', index='current', platforms={})
    registry = IncorrectRegistry()
    with pytest.raises(RuntimeError, match=message):
        getattr(publisher, 'publish')(registry, image, 'current')
    assert registry.copies == (['v1.2.3', 'v1', 'v1.2', 'latest'] if unreadable else ['v1.2.3', 'v1'])


@pytest.mark.parametrize('wrong_manifest', [False, True])
def test_publish_from_archive(
    publisher: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wrong_manifest: bool,
) -> None:
    def digest(content: bytes) -> str:
        return f'sha256:{hashlib.sha256(content).hexdigest()}'

    ref = 'docker://docker.io/ahferroin7/frit'
    archive = f'oci-archive:{tmp_path / "image.tar"}'
    manifest_data = {arch: f'{{"architecture":"{arch}"}}'.encode() for arch in ('amd64', 'arm64')}
    platforms = {f'linux/{arch}': digest(raw) for arch, raw in manifest_data.items()}
    index = json.dumps({
        'mediaType': 'application/vnd.oci.image.index.v1+json',
        'manifests': [
            {'digest': platforms[f'linux/{arch}'], 'mediaType': 'application/vnd.oci.image.manifest.v1+json',
             'platform': {'architecture': arch, 'os': 'linux'}}
            for arch in manifest_data
        ],
    }).encode()
    manifests_by_ref = {f'{ref}@{digest(raw)}': raw for raw in manifest_data.values()}
    if wrong_manifest:
        manifests_by_ref[f'{ref}@{platforms["linux/arm64"]}'] = b'incorrect manifest'
    tags = []

    def skopeo(*args: str) -> bytes:
        match args:
            case ('inspect', '--raw', source) if source == archive or source.removeprefix(f'{ref}:') in tags:
                return index
            case ('inspect', '--raw', source) if source in manifests_by_ref:
                return manifests_by_ref[source]
            case ('inspect', '--raw', missing):
                raise RuntimeError(f'time="now" level=fatal msg="reading {missing}: manifest unknown"')
            case ('copy', '--all', '--preserve-digests', source, destination) if source == archive:
                assert destination.startswith(f'{ref}:')
                tags.append(destination.removeprefix(f'{ref}:'))
                return b''
            case ('list-tags', source) if source == ref:
                return json.dumps({'Tags': tags}).encode()
        raise AssertionError(f'unexpected Skopeo command: {args}')

    metadata = tmp_path / 'digests.json'
    args = [str(SCRIPT), str(tmp_path / 'image.tar'), str(metadata), '1.2.3', 'revision']
    monkeypatch.setattr(publisher, 'skopeo', skopeo)
    monkeypatch.setattr(sys, 'argv', args)
    getattr(publisher, 'main')()
    assert json.loads(metadata.read_text()) == {
        'version': '1.2.3', 'revision': 'revision', 'index': digest(index), 'platforms': platforms,
    }

    monkeypatch.setattr(sys, 'argv', [*args, '--repository', ref.removeprefix('docker://')])
    if wrong_manifest:
        with pytest.raises(RuntimeError, match='serves .* for linux/arm64'):
            getattr(publisher, 'main')()
        assert tags == ['v1.2.3']
    else:
        getattr(publisher, 'main')()
        assert tags == ['v1.2.3', 'v1', 'v1.2', 'latest']


@pytest.mark.parametrize(('status', 'digest_header', 'error'), [
    (200, 'sha256:' + 'a' * 64, None),
    (200, None, 'did not report a valid manifest digest'),
    (200, 'bad digest', 'did not report a valid manifest digest'),
    (404, None, None),
    (401, None, 'returned HTTP 401'),
    (429, None, 'returned HTTP 429'),
    (502, None, 'returned HTTP 502'),
])
def test_docker_hub_history(
    publisher: object, monkeypatch: pytest.MonkeyPatch, status: int, digest_header: str | None, error: str | None,
) -> None:
    requests = []
    closed = []

    class Response:
        __slots__ = ('status',)

        def __init__(self: Self, status: int) -> None:
            self.status = status

        def __enter__(self: Self) -> Self:
            return self

        def __exit__(self: Self, *_exc: object) -> None:
            pass

        def read(self: Self) -> bytes:
            return b'{"token": "example-pull-token"}'

        def getheader(self: Self, name: str) -> str | None:
            assert name == 'Docker-Content-Digest'
            return digest_header

    class Connection:
        __slots__ = ('host',)

        def __init__(self: Self, host: str, *, timeout: int) -> None:
            assert timeout > 0
            self.host = host

        def close(self: Self) -> None:
            closed.append(self.host)

        def request(self: Self, method: str, path: str, *, headers: dict[str, str] | None = None) -> None:
            requests.append((self.host, method, path))
            if self.host == 'registry-1.docker.io':
                assert headers is not None
                assert headers['Authorization'] == 'Bearer example-pull-token'
                assert 'application/vnd.oci.image.index.v1+json' in headers['Accept']
                assert 'application/vnd.docker.distribution.manifest.list.v2+json' in headers['Accept']

        def getresponse(self: Self) -> Response:
            return Response(200 if self.host == 'auth.docker.io' else status)

    monkeypatch.setattr(publisher, 'HTTPSConnection', Connection)
    registry = getattr(publisher, 'SkopeoRegistry')(repository='docker.io/example/frit')
    with registry.historical_inspector() as inspect:
        assert not requests
        if error is None:
            assert inspect('v1.2.2') == digest_header
            assert inspect('v1.2.1') == digest_header
        else:
            with pytest.raises(RuntimeError, match=error):
                inspect('v1.2.2')
            if status == 429:
                with pytest.raises(RuntimeError, match='rate limited'):
                    inspect('v1.2.1')
    assert requests[:2] == [
        ('auth.docker.io', 'GET', '/token?service=registry.docker.io&scope=repository%3Aexample%2Ffrit%3Apull'),
        ('registry-1.docker.io', 'HEAD', '/v2/example/frit/manifests/v1.2.2'),
    ]
    assert requests[2:] == ([('registry-1.docker.io', 'HEAD', '/v2/example/frit/manifests/v1.2.1')] if error is None else [])
    assert closed == ['auth.docker.io', 'registry-1.docker.io']


@pytest.mark.parametrize('broken_response', [b'malformed response\r\n', TimeoutError('read timed out')])
def test_docker_hub_history_reconnects(
    publisher: object, monkeypatch: pytest.MonkeyPatch, broken_response: bytes | TimeoutError,
) -> None:
    connection = HTTPSConnection('registry-1.docker.io')
    broken_socket = Mock()
    if isinstance(broken_response, bytes):
        broken_socket.makefile.return_value = BytesIO(broken_response)
    else:
        broken_socket.makefile.side_effect = broken_response
    healthy_socket = Mock()
    expected = 'sha256:' + 'a' * 64
    success = f'HTTP/1.1 200 OK\r\nDocker-Content-Digest: {expected}\r\nContent-Length: 123\r\n\r\n'.encode()
    healthy_socket.makefile.side_effect = [BytesIO(success), BytesIO(success)]
    sockets = iter((broken_socket, healthy_socket))
    token = Mock(return_value='example-pull-token')
    read = HTTPResponse.read
    drained = []

    def connect() -> None:
        connection.sock = next(sockets)

    def read_response(response: HTTPResponse, amount: int | None = None) -> bytes:
        data = read(response, amount)
        drained.append(data)
        return data

    monkeypatch.setattr(connection, 'connect', connect)
    monkeypatch.setattr(HTTPResponse, 'read', read_response)
    monkeypatch.setattr(publisher, 'HTTPSConnection', Mock(return_value=connection))
    monkeypatch.setattr(publisher, 'docker_hub_pull_token', token)
    with getattr(publisher, 'docker_hub_history')('example/frit') as inspect:
        with pytest.raises(RuntimeError, match=r'could not read Docker Hub manifest metadata for v1\.2\.2'):
            inspect('v1.2.2')
        assert inspect('v1.2.1') == expected
        assert inspect('v1.2.0') == expected
        assert connection.sock is healthy_socket
        broken_socket.close.assert_called_once()
        assert drained == [b'', b'']
    token.assert_called_once_with('example/frit')


def test_promotion_uses_historical_inspector_for_full_version_tags(publisher: object) -> None:
    class HistoryRegistry(Registry):
        __slots__ = ()

        def historical_inspector(self: Self) -> nullcontext[Callable[[str], str | None]]:
            return nullcontext(self.tags_by_digest.get)

    image = getattr(publisher, 'Image')(version='1.2.3', revision='rev', index='current', platforms={})
    registry = HistoryRegistry({'v1.2.2': 'old', 'v1.1.0': 'other', 'v1': 'old'})
    getattr(publisher, 'publish')(registry, image, 'current')
    assert registry.copies == ['v1.2.3', 'v1', 'v1.2', 'latest']
    assert 'v1.2.2' not in registry.inspected and 'v1.1.0' not in registry.inspected
