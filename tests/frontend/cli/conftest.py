# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fixtures for all tests of the CLI.'''

import logging

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture(autouse=True)
def wide_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Keep log messages from being wrapped, so that tests can look for them in the output.'''
    monkeypatch.setenv('COLUMNS', '2000')


@pytest.fixture(autouse=True)
def restore_logging() -> Iterator[None]:
    '''Restore the handlers and level of the root logger, which every invocation of the CLI replaces.'''
    root = logging.getLogger()
    handlers = tuple(root.handlers)
    level = root.level

    try:
        yield
    finally:
        for handler in tuple(root.handlers):
            if handler not in handlers:
                root.removeHandler(handler)
                handler.close()
        for handler in handlers:
            root.addHandler(handler)
        root.setLevel(level)
