# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared helpers for the tests of frit.frontend.mcp.'''

from concurrent.futures import CancelledError
from typing import TYPE_CHECKING, Any
lazy import multiprocessing
lazy import os
lazy import time

lazy from functools import partial
lazy from pathlib import Path
lazy from threading import Event

lazy import anyio

lazy from mcp import Client
lazy from mcp.types import TextContent

from frit.config import ConcurrencyConfig
lazy import frit.frontend._common.write as write_module
lazy import frit.frontend.mcp._dispatch as dispatch_module

lazy from frit.frontend.mcp.server import create_server_controller
lazy from tests.frontend.rom_library import Library

if TYPE_CHECKING:
    import logging

    from collections.abc import Awaitable, Callable
    from ctypes import c_byte
    from multiprocessing.queues import Queue
    from multiprocessing.synchronize import Event as ProcessEvent
    from typing import Final, Self

    import pytest

    from frit.config import Config
    from frit.frontend.mcp.server import MCPServerController

#: Concurrency settings that run the work of tool calls in the test process, so that monkeypatching affects it.
IN_PROCESS: Final = ConcurrencyConfig(workers=0)

#: The number of seconds after which a test that waits for another thread or process fails.
TIMEOUT: Final = 30.0


def _hold(cancelled: Callable[[], bool], block: bytes, entered: Event | ProcessEvent, release: Event | ProcessEvent) -> bytes:
    '''Hold a block that is being copied until `release` is set or the job is cancelled.'''
    entered.set()

    while not release.is_set():
        if cancelled():
            raise CancelledError
        time.sleep(0.005)

    return block


def _copy_data(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Make jobs copy the data of files also if the filesystem of the temporary directory supports reflinks.'''
    monkeypatch.setattr(write_module, '_reflink_devices', lambda output, options: None)


class CopyGate:
    '''Holds the copies of files in the test process until `release` is set. `entered` is set when the first is held.'''
    __slots__ = ('entered', 'release')

    def __init__(self: Self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.entered = Event()
        self.release = Event()
        _copy_data(monkeypatch)
        monkeypatch.setattr(write_module, '_pass_block', lambda cancelled, block: _hold(cancelled, block, self.entered, self.release))


def gate_workers(monkeypatch: pytest.MonkeyPatch, *, crash: bool = False) -> tuple[ProcessEvent, ProcessEvent]:
    '''Make worker processes that are started later hold copies as CopyGate does, or die, returning its `entered` and `release`.'''
    context = multiprocessing.get_context()
    entered, release = context.Event(), context.Event()
    _copy_data(monkeypatch)
    # The worker processes import this module.
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3]))
    monkeypatch.setattr(
        dispatch_module, '_initialize_worker', partial(_initialize_gated_worker, entered=entered, release=release, crash=crash),
    )
    return entered, release


def _initialize_gated_worker(
    config: Config, log_queue: Queue[logging.LogRecord], log_level: int, config_file: Path | None, cancel_flag: c_byte,
    *, entered: ProcessEvent, release: ProcessEvent, crash: bool,
) -> None:
    '''Set up a worker process that holds copies as CopyGate does, or that dies when it copies a file.'''
    dispatch_module._initialize_worker(config, log_queue, log_level, config_file, cancel_flag)

    def pass_block(cancelled: Callable[[], bool], block: bytes, /) -> bytes:
        if crash and not release.is_set():
            entered.set()
            os._exit(1)

        return _hold(cancelled, block, entered, release)

    write_module._pass_block = pass_block


async def call(client: Client, name: str, arguments: dict[str, Any], **options: Any) -> dict[str, Any]:
    '''Return the result of a call that MUST NOT fail.'''
    result = await client.call_tool(name, arguments, **options)
    assert not result.is_error, result.content
    assert result.structured_content is not None
    value = result.structured_content['result']
    assert isinstance(value, dict)
    return value


async def finished(client: Client, job_id: str) -> dict[str, Any]:
    '''Ask for the state of a job until it has ended.'''
    while True:
        status = await call(client, 'job_status', {'job_id': job_id})
        if status['state'] not in {'running', 'cancelling'}:
            return status
        await anyio.sleep(0.01)


class JobServer:
    '''A server with a library of ROMs, for the tests of tools that start jobs.

       configure() creates the server. It has no worker processes unless
       `workers` is changed before.'''
    __slots__ = ('config_file', 'controller', 'directory', 'library', 'workers')

    def __init__(self: Self, directory: Path) -> None:
        self.directory = directory
        self.library = Library(directory)
        self.config_file = directory / 'config.yaml'
        self.workers = 0
        self.controller: MCPServerController

    def configure(self: Self, text: str = '') -> None:
        self.write_config(text)
        self.controller = create_server_controller(config_file=self.config_file)

    def write_config(self: Self, text: str = '') -> None:
        self.config_file.write_text(
            f"version: 1\nconcurrency:\n  workers: {self.workers}\ncache:\n  path: '{self.directory / 'cache'}'\n{text}", encoding='utf-8',
        )

    def run[T](self: Self, function: Callable[[Client], Awaitable[T]]) -> T:
        '''Call `function` with a client that is connected to the server.'''
        async def connect() -> T:
            with anyio.fail_after(TIMEOUT):
                async with Client(self.controller.server) as client:
                    return await function(client)

        return anyio.run(connect)

    def call_error(self: Self, name: str, arguments: dict[str, Any]) -> str:
        '''Return the error of a call that MUST fail.'''
        async def fail(client: Client) -> str:
            result = await client.call_tool(name, arguments)
            assert result.is_error
            assert isinstance(result.content[0], TextContent)
            return result.content[0].text

        return self.run(fail)

    def close(self: Self) -> None:
        self.controller._MCPServerController__tool_state.close()  # type: ignore[attr-defined]
