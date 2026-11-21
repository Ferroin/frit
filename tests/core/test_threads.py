# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.threads'''

lazy from typing import cast

import pytest

lazy from frit.core.threads import get_max_threads, set_max_threads


def test_default(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Without a limit, one thread MUST be allowed per usable CPU, and at least one if that is unknown.'''
    set_max_threads(None)
    monkeypatch.setattr('os.process_cpu_count', lambda: 6)
    assert get_max_threads() == 6
    monkeypatch.setattr('os.process_cpu_count', lambda: None)
    assert get_max_threads() == 1


def test_limit() -> None:
    '''A configured limit MUST be returned as it is, and removed again by None.'''
    try:
        set_max_threads(3)
        assert get_max_threads() == 3
    finally:
        set_max_threads(None)


@pytest.mark.parametrize('value', (0, -1, True, 2.0, '2'))
def test_invalid(value: object) -> None:
    '''Limits other than None and positive integers MUST be rejected.'''
    with pytest.raises(ValueError):
        set_max_threads(cast('int', value))


def test_concurrent_get_set() -> None:
    '''get_max_threads() MUST always return a positive int while set_max_threads() toggles between int and None.'''
    from threading import Barrier, Event, Thread

    stop = Event()
    barrier = Barrier(3)
    errors: list[BaseException] = []

    def writer() -> None:
        barrier.wait()
        try:
            for _ in range(500):
                set_max_threads(2)
                set_max_threads(None)
        except BaseException as exc:
            errors.append(exc)
        finally:
            set_max_threads(None)
            stop.set()

    def reader() -> None:
        barrier.wait()
        try:
            while not stop.is_set():
                val = get_max_threads()
                assert isinstance(val, int) and val >= 1
        except BaseException as exc:
            errors.append(exc)

    threads = [Thread(target=writer), Thread(target=reader), Thread(target=reader)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
