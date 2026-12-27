# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the dispatch of MCP tool calls.'''

import contextlib

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast
lazy from pathlib import Path

import pytest

lazy from mcp.server.mcpserver.exceptions import ToolError

from frit.core.file.exceptions import ContainerError
from frit.core.rom.optical.chd import CHDError
lazy from frit.frontend.mcp._dispatch import _waits_for_dats, wrap_tool

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Self

    from frit.frontend.mcp._dispatch import ToolState


@dataclass
class _State:
    workers: int = 0
    local_files: bool = True
    submissions: SimpleNamespace = field(default_factory=lambda: SimpleNamespace(directory=Path('/private/submissions')))
    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = field(default_factory=list)
    events: list[str] = field(default_factory=list)

    @property
    def snapshot(self: Self) -> SimpleNamespace:
        return SimpleNamespace(local_files=self.local_files)

    @contextlib.contextmanager
    def read_lock(self: Self) -> Iterator[None]:
        self.events.append('lock')
        yield
        self.events.append('unlock')

    def wait_for_dats(self: Self) -> None:
        self.events.append('wait')

    def run_tool(self: Self, name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, args, kwargs))
        return {'result': 'worker'}


def _wrap(state: _State, name: str, fn: Any) -> Any:
    return wrap_tool(cast('ToolState', state), name, fn)


def test_in_process_calls() -> None:
    '''Without workers, tools MUST run under the read lock, and their errors MUST be raised as ToolError.'''
    state = _State()
    assert _wrap(state, 'features', lambda value: {'result': value})(1) == {'result': 1}
    assert state.events == ['lock', 'unlock']

    def fail() -> dict[str, Any]:
        raise ValueError('bad value')

    with pytest.raises(ToolError, match='bad value'):
        _wrap(state, 'features', fail)()

    def crash() -> dict[str, Any]:
        raise RuntimeError('bug')

    with pytest.raises(RuntimeError, match='bug'):
        _wrap(state, 'features', crash)()


@pytest.mark.parametrize('workers', (0, 2))
@pytest.mark.parametrize('storage_failure', (False, True))
def test_submission_errors_are_redacted(workers: int, storage_failure: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Tool errors MUST identify submitted files without exposing the cache directory.'''
    cache = tmp_path / 'private-cache'
    state = _State(workers=workers, local_files=False, submissions=SimpleNamespace(directory=cache))

    def fail(*args: Any) -> dict[str, Any]:
        if storage_failure:
            raise OSError(13, 'Permission denied', str(cache))
        companion = cache / ('a' * 64) / 'track.bin'
        raise ToolError(f'Could not read {companion}')

    monkeypatch.setattr(state, 'run_tool', fail)
    with pytest.raises(ToolError) as caught:
        _wrap(state, 'rom_info', fail)()
    assert str(cache.parent) not in str(caught.value)
    assert ('<submission cache>' if storage_failure else 'track.bin') in str(caught.value)


@pytest.mark.parametrize('error', (CHDError, ContainerError))
def test_native_errors_are_redacted(error: type[Exception], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Errors raised for those of native packages MUST NOT expose the cache directory.'''
    cache = tmp_path / 'private-cache'
    state = _State(local_files=False, submissions=SimpleNamespace(directory=cache))

    def fail() -> dict[str, Any]:
        try:
            raise OSError(f'Cannot read {cache / ("a" * 64) / "game.bin"}')
        except OSError as exc:
            raise error(str(exc)) from exc

    with pytest.raises(ToolError) as caught:
        _wrap(state, 'rom_info', fail)()
    assert str(caught.value) == 'Cannot read game.bin'


def test_local_only_tools() -> None:
    '''Tools requiring local files MUST be refused when local files are disabled.'''
    state = _State(local_files=False)
    with pytest.raises(ToolError, match='requires mcp.local-files'):
        _wrap(state, 'rom_report', lambda: {'result': None})()
    assert _wrap(state, 'features', lambda: {'result': None})() == {'result': None}


def test_worker_calls() -> None:
    '''With workers, calls MUST be sent to a worker by name with their arguments, without running the tool here.'''
    state = _State(workers=2)

    def tool(*args: Any, **kwargs: Any) -> dict[str, Any]:
        pytest.fail('the tool ran in the calling process')

    assert _wrap(state, 'rom_info', tool)(1, skip_hashes=True) == {'result': 'worker'}
    assert state.calls == [('rom_info', (1,), {'skip_hashes': True})]


@pytest.mark.parametrize(('kwargs', 'waits'), (
    ({}, True),
    ({'db_ids': []}, True),
    ({'db_ids': ['nointro']}, False),
    ({'dat_path': 'a.dat'}, False),
    ({'dat_data': 'eA==', 'dat_filename': 'a.dat'}, False),
))
def test_dat_match_waits(kwargs: dict[str, Any], waits: bool) -> None:
    '''dat_match calls with no DAT and no databases MUST wait for DAT caching before taking a worker.'''
    def dat_match(
        data: str | None = None, *, dat_data: str | None = None, dat_filename: str | None = None,
        dat_path: str | None = None, db_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        return {'result': None}

    assert _waits_for_dats(kwargs) is waits
    state = _State(workers=1)
    _wrap(state, 'dat_match', dat_match)('eA==', **kwargs)
    assert ('wait' in state.events) is waits
    state = _State(workers=1)
    _wrap(state, 'dat_info', dat_match)('eA==', **kwargs)
    assert 'wait' not in state.events
