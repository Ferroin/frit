# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Test release publication and promotion against simulated registry responses.'''

from pathlib import Path
from typing import Final, Self, cast
lazy import json
lazy import shutil
lazy import threading

lazy from importlib.util import module_from_spec, spec_from_file_location

import pytest

SCRIPT: Final = Path(__file__).resolve().parents[1] / '.github/scripts/publish-image.py'


@pytest.fixture
def publisher(monkeypatch: pytest.MonkeyPatch) -> object:
    import sys

    spec = spec_from_file_location('publish_image', SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError(f'could not import {SCRIPT}')
    module = module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


class Registry:
    __slots__ = ('copies', 'listed', 'tags_by_digest', 'unreadable', 'verified')

    def __init__(self: Self, tags: dict[str, str] | None = None) -> None:
        self.tags_by_digest = dict(tags or {})
        self.unreadable: set[str] = set()
        self.listed: list[str] | None = None
        self.copies: list[str] = []
        self.verified: list[str] = []

    def tags(self: Self) -> list[str]:
        if 'list' in self.unreadable:
            raise RuntimeError('tag listing failed on a later page')
        return list(self.tags_by_digest) if self.listed is None else self.listed

    def inspect(self: Self, tag: str) -> str | None:
        if tag in self.unreadable:
            raise RuntimeError('access denied')
        return self.tags_by_digest.get(tag)

    def copy(self: Self, source: str, tag: str) -> None:
        self.copies.append(tag)
        self.tags_by_digest[tag] = source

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
    image = getattr(publisher, 'Image')('1.2.3', 'rev', 'current', {})
    publish = getattr(publisher, 'publish')
    registry = Registry({'v1.2.2': 'old', 'latest': 'old', 'v1.2': 'old'})
    registry.unreadable.add('v1.2')
    publish(registry, image, 'current')
    assert registry.copies == ['v1.2.3', 'v1', 'latest']
    assert registry.verified == ['v1.2.3']
    registry.unreadable.clear()
    publish(registry, image, 'current')
    assert registry.copies == ['v1.2.3', 'v1', 'latest', 'v1.2']
    assert registry.verified == ['v1.2.3'] * 2


def test_conflicting_full_tag(publisher: object) -> None:
    image = getattr(publisher, 'Image')('1.2.3', 'rev', 'current', {})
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
    image = getattr(publisher, 'Image')('1.2.9', 'rev', 'current', {})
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
    image = getattr(publisher, 'Image')('1.2.3', 'rev', 'current', {})
    registry = Registry({**tags, 'v1': alias})
    getattr(publisher, 'publish')(registry, image, 'current')
    assert registry.tags_by_digest['v1'] == alias


@pytest.mark.parametrize('missing_current', [False, True])
def test_incomplete_listing_leaves_aliases_untouched(publisher: object, missing_current: bool) -> None:
    image = getattr(publisher, 'Image')('1.2.3', 'rev', 'current', {})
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
    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            registry = getattr(publisher, 'SkopeoRegistry')(f'127.0.0.1:{server.server_port}/test/image')
            assert registry.tags() == ('v1.2.3', 'v1.2.10')
            assert pages == [1, 2]
        finally:
            server.shutdown()
            thread.join()
