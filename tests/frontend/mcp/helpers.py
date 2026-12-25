# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared helpers for the tests of frit.frontend.mcp.'''

from concurrent.futures import CancelledError
from typing import TYPE_CHECKING
lazy import multiprocessing
lazy import os
lazy import time

lazy from functools import partial
lazy from pathlib import Path
lazy from threading import Event

from frit.config import ConcurrencyConfig
lazy import frit.frontend._common.write as write_module
lazy import frit.frontend.mcp._dispatch as dispatch_module

if TYPE_CHECKING:
    import logging

    from collections.abc import Callable
    from ctypes import c_byte
    from multiprocessing.queues import Queue
    from multiprocessing.synchronize import Event as ProcessEvent
    from typing import Final, Self

    import pytest

    from frit.config import Config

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
