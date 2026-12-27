# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the support for report commands.'''

from contextlib import nullcontext
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

import frit.frontend.cli._report as report_module
lazy import frit.frontend._common.scan as scan_module

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any, Self

    import click


@pytest.mark.parametrize('threads', (0, 2))
@pytest.mark.parametrize('interactive', (False, True))
@pytest.mark.parametrize('batch_size', (1, 2))
def test_run_scan_tied(threads: int, interactive: bool, batch_size: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Paths with tied formats MUST be scanned again with the format chosen once per set, or counted as errors without a terminal.'''
    from concurrent.futures import ThreadPoolExecutor

    prompts: list[tuple[str, ...]] = []

    def prompt(text: str, *, type: click.Choice[str], **kwargs: Any) -> str:
        prompts.append(tuple(type.choices))
        return str(type.choices[-1])

    tied = {'a': ('x', 'y'), 'b': ('x', 'y'), 'c': ('x', 'z')}

    def scan(path: Path, *, chosen: str | None = None) -> scan_module.ScanResult[tuple[str, str]]:
        if path == tmp_path:
            return scan_module.ScanResult(children=tuple(tmp_path / name for name in tied))

        if chosen is None:
            return scan_module.ScanResult(tied=tied[path.name])

        return scan_module.ScanResult(items=((path.name, chosen),))

    monkeypatch.setattr(report_module.click, 'prompt', prompt)
    monkeypatch.setattr('sys.stdin', SimpleNamespace(isatty=lambda: interactive))
    messages: list[str] = []
    monkeypatch.setattr(report_module._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))

    def scan_batch(requests: tuple[scan_module.ScanRequest, ...]) -> tuple[scan_module.ScanResult[tuple[str, str]], ...]:
        assert len(requests) <= batch_size
        return tuple(scan(path, chosen=chosen) for path, chosen in requests)

    with ThreadPoolExecutor(threads) if threads else nullcontext() as executor:
        if batch_size == 1:
            report = report_module.run_scan(tmp_path, scan, executor)
        else:
            report = report_module.run_scan(tmp_path, None, executor, scan_batch=scan_batch, batch_size=batch_size)

    if interactive:
        assert sorted(report.items) == [('a', 'y'), ('b', 'y'), ('c', 'z')]
        assert sorted(prompts) == [('x', 'y'), ('x', 'z')]
        assert report.errors == ()
    else:
        assert report.items == []
        assert prompts == []
        assert sorted(failure.path.name for failure in report.errors) == ['a', 'b', 'c']
        assert sorted(messages) == [
            f'Failed to process {tmp_path / name}: formats {", ".join(formats)} match it equally well, '
            'and one of them has to be chosen interactively'
            for name, formats in tied.items()
        ]


def test_scan_progress_pauses_and_restarts_status(monkeypatch: pytest.MonkeyPatch) -> None:
    '''When progress is disabled and a status spinner is active, paused() MUST stop and restart it.'''
    events: list[str] = []

    class FakeStatus:
        __slots__ = ()

        def stop(self: Self) -> None:
            events.append('stop')

        def start(self: Self) -> None:
            events.append('start')

    monkeypatch.setattr(report_module, 'show_progress', lambda _stream: False)
    monkeypatch.setattr(report_module, 'processing_status', lambda _desc: nullcontext(FakeStatus()))

    with report_module._scan_progress('Scanning') as display:
        with display.paused():
            events.append('inside')

    assert events == ['stop', 'inside', 'start']
