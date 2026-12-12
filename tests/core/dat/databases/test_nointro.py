# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for No-Intro DAT packs and DAT-o-MATIC terms acceptance.'''

import io
import zipfile

from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from frit.core.dat.databases import _datomatic, _logiqx
from frit.core.dat.databases.nointro import NoIntroDatabaseConfig, NoIntroDatabasePlugin, NoIntroFetchOptions
from frit.core.dat.plugin import DatabaseConfigError, DatabaseError, ProgressStep, ProgressUnit

if TYPE_CHECKING:
    from collections.abc import Iterator
    from types import TracebackType
    from typing import Any, Self


def _pack() -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as archive:
        for variant in ('', ' (Parent-Clone)'):
            for category in ('', 'Source Code - ', 'Unofficial - ', 'Non-Redump - ', 'Non-Game - '):
                name = f'{category}Example{variant}'
                path = f'Non-Game/Example{variant}.dat' if category == 'Non-Game - ' else f'nested/{name}.dat'
                archive.writestr(path, f'''<?xml version="1.0"?>
<datafile><header><name>{name}</name><description>{name}</description></header>
<game name="Sample"><description>Sample</description><rom name="sample.bin" size="1" crc="d202ef8d"/></game>
</datafile>''')
    return data.getvalue()


def _form(name: str, value: str) -> str:
    return f'<form><input type="hidden" name="csrf_token" value="fixture"><input type="submit" name="{name}" value="{value}"></form>'


@dataclass(slots=True, kw_only=True)
class _Response:
    url: str = _datomatic.DAILY_URL
    text: str = ''
    headers: dict[str, str] = field(default_factory=dict)
    content: bytes = b''

    def __enter__(self: Self) -> Self:
        return self

    def __exit__(self: Self, typ: type[BaseException] | None, value: BaseException | None, tb: TracebackType | None) -> None:
        pass

    def raise_for_status(self: Self) -> None:
        pass

    def iter_content(self: Self, size: int) -> Iterator[bytes]:
        for offset in range(0, len(self.content), size):
            yield self.content[offset:offset + size]


def test_official_download_and_terms(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Official updates MUST reuse acceptance and ask again before submitting changed terms.'''
    terms = '<head><title>Ignored</title></head><body><h1>Terms</h1><p>Version one</p></body>'
    form_response = _form('download_request', 'Request')
    request_page = _form('terms_accept', 'I accept')
    download_response = _form('download_file', 'Download!!')
    pack = _pack()
    advanced: dict[ProgressUnit, int] = dict.fromkeys(ProgressUnit, 0)
    prompts: list[str] = []
    posted: list[tuple[str, dict[str, str]]] = []
    download_url = 'https://datomatic.no-intro.org/index.php?page=manager&download=1'

    class Session:
        __slots__ = ('max_redirects',)

        def __init__(self: Self, **kwargs: object) -> None:
            self.max_redirects = 0

        def __enter__(self: Self) -> Self:
            return self

        def __exit__(self: Self, typ: type[BaseException] | None, value: BaseException | None, tb: TracebackType | None) -> None:
            pass

        def get(self: Self, url: str, **kwargs: object) -> _Response:
            if url == _datomatic.TERMS_URL:
                return _Response(url=url, text=terms)
            assert url == _datomatic.DAILY_URL
            return _Response(text=request_page)

        def post(self: Self, url: str, *, data: dict[str, str], **kwargs: object) -> _Response:
            posted.append((url, data))
            if 'terms_accept' in data:
                return _Response(text=form_response)
            if 'download_request' in data:
                return _Response(url=download_url, text=download_response)
            assert url == download_url and 'download_file' in data
            return _Response(url=url, headers={'Content-Length': str(len(pack))}, content=pack)

    @dataclass(slots=True)
    class Step:
        unit: ProgressUnit

        def advance(self: Self, amount: int = 1, /) -> None:
            advanced[self.unit] += amount

        def update(self: Self, completed: int, total: int | None, /) -> None:
            advanced[self.unit] = completed

    @contextmanager
    def progress(_label: str, total: int | None, unit: ProgressUnit) -> Iterator[ProgressStep]:
        assert total == (len(pack) if unit is ProgressUnit.BYTES else 3)
        yield Step(unit)

    def confirm(url: str) -> bool:
        prompts.append(url)
        return True

    class RequestError(Exception):
        pass

    monkeypatch.setattr(_datomatic, 'REMOTE_AVAILABLE', True)
    monkeypatch.setitem(vars(_datomatic), 'Session', Session)
    monkeypatch.setitem(vars(_datomatic), 'RequestException', RequestError)
    plugin = NoIntroDatabasePlugin(NoIntroDatabaseConfig(state_dir=tmp_path))
    with pytest.raises(DatabaseConfigError, match='require acceptance'):
        plugin.fetch()
    with pytest.raises(DatabaseConfigError, match='declined'):
        plugin.fetch(options=NoIntroFetchOptions(accept_terms=lambda url: False))
    assert not posted and not plugin.fetched

    plugin.fetch(progress=progress, options=NoIntroFetchOptions(accept_terms=confirm))
    assert advanced == {ProgressUnit.BYTES: len(pack), ProgressUnit.ITEMS: 3}
    assert prompts == [_datomatic.TERMS_URL]
    assert posted[1][1] == {
        'csrf_token': 'fixture', 'download_request': 'Request', 'dat_type': 'pc', 'include_standard': 'Ok',
        'set[1]': 'Ok', 'set[3]': 'Ok', 'set[4]': 'Ok',
    }
    assert plugin.populate().databases == 3

    terms = '<body class="new-style"><h1>Terms</h1> <p>Version one</p></body>'
    plugin.fetch()
    assert len(prompts) == 1

    terms = terms.replace('Version one', 'Version two')
    with pytest.raises(DatabaseConfigError, match='require acceptance'):
        plugin.fetch()
    plugin.fetch(options=NoIntroFetchOptions(accept_terms=confirm))
    assert len(prompts) == 2

    request_page = form_response.replace('</form>', '<input name="unsubmitted" type="text" value="ignored"></form>')
    posted.clear()
    plugin.fetch()
    assert len(posted) == 2
    assert 'download_request' in posted[0][1]
    assert 'unsubmitted' not in posted[0][1]
    request_page = _form('terms_accept', 'I accept')

    download_url = 'https://unexpected.invalid/'
    with pytest.raises(DatabaseError, match='unexpected host'):
        plugin.fetch()
    download_response = '<p>No download</p>'
    with pytest.raises(DatabaseError, match='did not prepare'):
        plugin.fetch()
    form_response = '<p>No request form</p>'
    with pytest.raises(DatabaseError, match='did not show'):
        plugin.fetch()
    terms = '<head><title>Ignored</title></head><script>ignored</script>'
    with pytest.raises(DatabaseError, match='empty terms page'):
        plugin.fetch()


def test_local_pack_and_discovery(tmp_path: Path) -> None:
    '''Local selections MUST combine filename globs, variants, and category flags.'''
    source = tmp_path / 'source.zip'
    source.write_bytes(_pack())
    local = tmp_path / 'local'
    local.mkdir()
    selected = local / 'Example.dat'
    selected.touch()
    (local / 'Example (Parent-Clone).dat').touch()

    plugin = NoIntroDatabasePlugin(NoIntroDatabaseConfig(
        state_dir=tmp_path, source_path=source, discover_paths=(local,), pattern='*Example.dat', parent_clone=False,
        include_source_code=True, include_unofficial=False, include_non_redump=False, include_non_game=True,
    ))
    assert plugin.sources() == (selected,)
    plugin.fetch()
    assert plugin.populate().databases == 3
    collection = plugin.collection
    assert collection is not None
    assert {db.name for db in collection} == {'Example', 'Non-Game - Example', 'Source Code - Example'}

    narrowed = NoIntroDatabasePlugin(NoIntroDatabaseConfig(
        state_dir=tmp_path, source_path=source, pattern='Example.dat', parent_clone=False, include_non_game=True,
    ))
    narrowed.fetch()
    assert narrowed.populate().databases == 2
    narrowed_collection = narrowed.collection
    assert narrowed_collection is not None
    assert {db.name for db in narrowed_collection} == {'Example', 'Non-Game - Example'}


def test_official_regular_request() -> None:
    config = NoIntroDatabaseConfig(parent_clone=False, include_source_code=True, include_unofficial=False, include_non_redump=False,
                                   include_non_game=True)
    assert _datomatic._request_data(config) == {
        'dat_type': 'dat', 'set[1]': 'Ok', 'set[2]': 'Ok', 'set[5]': 'Ok', 'include_standard': 'Ok',
    }


@pytest.mark.parametrize(('settings', 'error', 'message'), (
    ({'include_non_game': 1}, TypeError, 'must be a boolean'),
    ({'source_path': 1}, TypeError, 'must be a path'),
    ({'source_path': 'pack.zip', 'source_url': 'https://example.invalid/pack.zip'}, ValueError, 'only one'),
))
def test_invalid_config(settings: dict[str, Any], error: type[Exception], message: str) -> None:
    with pytest.raises(error, match=message):
        NoIntroDatabaseConfig(**settings)


def test_custom_pack_download(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = 'https://example.invalid/pack.zip'

    def download(source: str, **_options: object) -> bytes:
        assert source == url
        return _pack()

    monkeypatch.setattr(_logiqx, '_download_zip', download)
    plugin = NoIntroDatabasePlugin(NoIntroDatabaseConfig(state_dir=tmp_path, source_url=url, pattern='Example (Parent-Clone).dat'))
    plugin.fetch()
    assert plugin.populate().databases == 1


@pytest.mark.parametrize(('transient', 'fails', 'expected_calls'), (
    (True, False, 2),
    (True, True, 3),
    (False, True, 1),
))
def test_daily_pack_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, transient: bool, fails: bool, expected_calls: int,
) -> None:
    class RequestError(Exception):
        pass

    class TemporaryError(RequestError):
        pass

    attempts = 0

    def daily_pack(*_arguments: object) -> bytes:
        nonlocal attempts
        attempts += 1
        if fails or attempts == 1:
            raise (TemporaryError if transient else RequestError)('connection failure')
        return b'pack'

    monkeypatch.setattr(_datomatic, 'REMOTE_AVAILABLE', True)
    for name in ('ConnectionError', 'Timeout', 'ChunkedEncodingError'):
        monkeypatch.setitem(vars(_datomatic), name, TemporaryError)
    monkeypatch.setitem(vars(_datomatic), 'RequestException', RequestError)
    monkeypatch.setattr(_datomatic, '_daily_pack', daily_pack)
    config = NoIntroDatabaseConfig()
    receipt = tmp_path / 'terms'
    if fails:
        with pytest.raises(DatabaseError, match='connection failure'):
            _datomatic.download_daily_pack(config, receipt, None, 2, None)
    else:
        assert _datomatic.download_daily_pack(config, receipt, None, 2, None) == b'pack'
    assert attempts == expected_calls


def test_daily_pack_requires_remote_dependency(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_datomatic, 'REMOTE_AVAILABLE', False)
    with pytest.raises(DatabaseConfigError, match='requires the niquests package'):
        _datomatic.download_daily_pack(NoIntroDatabaseConfig(), tmp_path / 'terms', None, 0, None)
