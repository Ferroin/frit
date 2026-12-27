# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the logging support shared by the frontends.'''

import logging

from typing import TYPE_CHECKING
lazy import warnings

lazy from concurrent.futures import ThreadPoolExecutor
lazy from io import StringIO

import pytest

lazy from frit.frontend._common.logging import NONE_LOG_LEVEL, buffer_log_records, capture_warnings, disable_warning_capture, enable_warning_capture

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Self


class Recorder(logging.Handler):
    '''Records the messages it handles.'''
    __slots__ = ('messages',)

    def __init__(self: Self) -> None:
        super().__init__()
        self.messages: list[str] = []

    def emit(self: Self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


@pytest.fixture
def recorder() -> Iterator[Recorder]:
    '''Attach a handler to the root logger, and restore the level of the root logger after the test.'''
    root = logging.getLogger()
    level = root.level
    handler = Recorder()
    root.addHandler(handler)
    try:
        yield handler
    finally:
        root.removeHandler(handler)
        root.setLevel(level)


def _warn(message: str = 'broken', filename: str = 'here.py') -> None:
    warnings.warn_explicit(message, UserWarning, filename, 1)


def test_none_level() -> None:
    '''The level that disables logging MUST be higher than that of any message.'''
    assert NONE_LOG_LEVEL > logging.CRITICAL


def test_buffer(recorder: Recorder) -> None:
    '''Records MUST be collected whatever the level was, and handled once, in order, by the configuration at the time of the flush.'''
    root = logging.getLogger()
    root.setLevel(NONE_LOG_LEVEL)
    handlers = tuple(root.handlers)

    with buffer_log_records() as buffer:
        logging.getLogger('frit.test.a').debug('first')
        logging.getLogger('frit.test.b').warning('second %s', 'message')
        root.error('third')

    assert root.level == NONE_LOG_LEVEL
    assert tuple(root.handlers) == handlers
    assert recorder.messages == []

    root.setLevel(logging.WARNING)
    buffer.flush()
    assert recorder.messages == ['second message', 'third']
    buffer.flush()
    assert recorder.messages == ['second message', 'third']


def test_buffer_error(recorder: Recorder) -> None:
    '''The root logger MUST be restored after an error, and the records dropped.'''
    root = logging.getLogger()
    before = root.level, tuple(root.handlers)

    with pytest.raises(ValueError, match='broken'), buffer_log_records():
        root.error('dropped')
        raise ValueError('broken')

    assert (root.level, tuple(root.handlers)) == before
    assert recorder.messages == []


def test_capture(recorder: Recorder, capfd: pytest.CaptureFixture[str]) -> None:
    '''Warnings MUST be logged on a single line, with their location if it is known.'''
    with capture_warnings():
        _warn()
        _warn('100%s', '')

    assert recorder.messages == ['here.py:1: UserWarning: broken', 'UserWarning: 100%s']
    assert capfd.readouterr() == ('', '')


def test_capture_filters(recorder: Recorder) -> None:
    '''The filters of the warnings module MUST still apply.'''
    registry: dict[str | tuple[str, type[Warning], int], int] = {}

    with warnings.catch_warnings(), capture_warnings():
        warnings.simplefilter('default')
        for _ in range(2):
            warnings.warn_explicit('once', UserWarning, 'here.py', 1, registry=registry)
        warnings.simplefilter('ignore', DeprecationWarning)
        warnings.warn_explicit('hidden', DeprecationWarning, 'here.py', 2)

    assert recorder.messages == ['here.py:1: UserWarning: once']


def test_capture_nested() -> None:
    '''Warnings MUST be captured until the last user is done, also after an error.'''
    original = warnings.showwarning

    with pytest.raises(ValueError, match='broken'), capture_warnings():
        hook = warnings.showwarning
        assert hook != original
        with capture_warnings():
            assert warnings.showwarning == hook
        assert warnings.showwarning == hook
        raise ValueError('broken')

    assert warnings.showwarning is original


def test_capture_unbalanced() -> None:
    '''Disabling the capture more often than it was enabled MUST be an error.'''
    with pytest.raises(RuntimeError, match='not being captured'):
        disable_warning_capture()


def test_capture_replaced(monkeypatch: pytest.MonkeyPatch) -> None:
    '''A function that other code installed MUST NOT be removed.'''
    def other(*_args: object) -> None:
        pass

    original = warnings.showwarning

    with capture_warnings():
        monkeypatch.setattr(warnings, 'showwarning', other)

    assert warnings.showwarning is other
    # monkeypatch would restore the function of the capture, which is no longer active.
    monkeypatch.undo()
    warnings.showwarning = original


def test_capture_function_restored(monkeypatch: pytest.MonkeyPatch, recorder: Recorder) -> None:
    '''Other code that restores the function of a capture that is over MUST NOT break warnings or later captures.'''
    shown: list[str] = []

    def original(message: Warning | str, *_args: object) -> None:
        shown.append(str(message))

    monkeypatch.setattr(warnings, 'showwarning', original)

    with capture_warnings():
        hook = warnings.showwarning
        monkeypatch.setattr(warnings, 'showwarning', lambda *_args: None)

    monkeypatch.setattr(warnings, 'showwarning', hook)
    _warn('not captured')
    assert shown == ['not captured']
    assert recorder.messages == []

    with capture_warnings():
        _warn('captured')
        warnings.showwarning(UserWarning('to file'), UserWarning, 'here.py', 1, StringIO())

    assert shown == ['not captured', 'to file']
    assert recorder.messages == ['here.py:1: UserWarning: captured']
    assert warnings.showwarning is original


def test_capture_buffered(recorder: Recorder, capfd: pytest.CaptureFixture[str]) -> None:
    '''Warnings captured while records are buffered, as during startup, MUST be logged in order when they are flushed.'''
    root = logging.getLogger()

    with capture_warnings():
        with buffer_log_records() as buffer:
            root.warning('before')
            _warn()
            root.warning('after')

        assert recorder.messages == []
        root.setLevel(logging.WARNING)
        buffer.flush()
        _warn('later')

    assert recorder.messages == ['before', 'here.py:1: UserWarning: broken', 'after', 'here.py:1: UserWarning: later']
    assert capfd.readouterr() == ('', '')


def test_capture_cause(recorder: Recorder, caplog: pytest.LogCaptureFixture) -> None:
    '''The traceback of the exception that caused a warning MUST be logged with it.'''
    warning = UserWarning('broken')

    try:
        raise KeyError('original')
    except KeyError as error:
        warning.__cause__ = error

    with capture_warnings():
        warnings.warn_explicit(warning, UserWarning, 'here.py', 1)

    assert recorder.messages == ['here.py:1: UserWarning: broken']
    assert 'Traceback (most recent call last)' in caplog.text
    assert "KeyError: 'original'" in caplog.text


def test_capture_file(recorder: Recorder, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Warnings that are written to a file MUST NOT be logged.'''
    calls: list[tuple[object, ...]] = []
    monkeypatch.setattr(warnings, 'showwarning', lambda *args: calls.append(args))
    warning = UserWarning('broken')
    file = StringIO()

    with capture_warnings():
        warnings.showwarning(warning, UserWarning, 'here.py', 1, file)

    assert calls == [(warning, UserWarning, 'here.py', 1, file, None)]
    assert recorder.messages == []


def test_capture_reentrant(monkeypatch: pytest.MonkeyPatch) -> None:
    '''A warning caused by logging a warning MUST be shown as if warnings were not captured.'''
    shown: list[str] = []
    monkeypatch.setattr(warnings, 'showwarning', lambda message, *_args: shown.append(str(message)))

    class Handler(logging.Handler):
        __slots__ = ()

        def emit(self: Self, record: logging.LogRecord) -> None:
            _warn('nested')

    handler = Handler()
    logger = logging.getLogger('py.warnings')
    logger.addHandler(handler)
    try:
        with capture_warnings():
            _warn()
            assert shown == ['nested']
            _warn()
            assert shown == ['nested', 'nested']
    finally:
        logger.removeHandler(handler)


def test_capture_threads() -> None:
    '''The original function MUST be restored after concurrent use.'''
    original = warnings.showwarning

    def use(_index: int) -> None:
        for _ in range(200):
            enable_warning_capture()
            disable_warning_capture()

    with ThreadPoolExecutor(8) as executor:
        tuple(executor.map(use, range(8)))

    assert warnings.showwarning is original
