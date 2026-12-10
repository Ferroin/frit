# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the helpers shared between test modules in tests/helpers.py.'''

from typing import TYPE_CHECKING
lazy import os
lazy import time

lazy from types import SimpleNamespace

import pytest

lazy import tests.helpers as helpers_module

if TYPE_CHECKING:
    from pathlib import Path


def _other_device(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    '''Make `path` appear to be on another file system than the temporary directory.'''
    real_stat = os.stat

    def fake_stat(target: str | Path) -> os.stat_result:
        st = real_stat(target)
        if os.fspath(target) != os.fspath(path):
            return st
        fields = list(st)
        fields[2] = st.st_dev + 1
        return os.stat_result(fields, {'st_mtime_ns': st.st_mtime_ns})

    monkeypatch.setattr(helpers_module, 'os', SimpleNamespace(stat=fake_stat, path=os.path))


def test_wait_for_new_timestamp(tmp_path: Path) -> None:
    '''Files written after waiting MUST get later modification times than the path waited on.'''
    path = tmp_path / 'file'
    path.touch()
    helpers_module.wait_for_new_timestamp(path)
    (tmp_path / 'later').touch()
    assert (tmp_path / 'later').stat().st_mtime_ns > path.stat().st_mtime_ns


def test_wait_for_new_timestamp_other_file_system(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''For a path on another file system than the temporary directory, waiting MUST also last until the clock passes
       the coarsest common timestamp resolution after its modification time.'''
    path = tmp_path / 'file'
    path.touch()
    now = time.time_ns()
    os.utime(path, ns=(now, now))
    _other_device(monkeypatch, path)
    helpers_module.wait_for_new_timestamp(path)
    assert time.time_ns() > now + helpers_module.TIMESTAMP_RESOLUTION_NS


def test_wait_for_new_timestamp_other_file_system_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Waiting for the clock MUST stop with TimeoutError once the timeout passes.'''
    path = tmp_path / 'file'
    path.touch()
    future = time.time_ns() + 60_000_000_000
    os.utime(path, ns=(future, future))
    _other_device(monkeypatch, path)
    with pytest.raises(TimeoutError, match='clock did not advance'):
        helpers_module.wait_for_new_timestamp(path, timeout=0.05)
