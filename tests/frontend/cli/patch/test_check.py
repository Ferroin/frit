# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the patch check command.'''

from typing import TYPE_CHECKING
lazy import logging

lazy from io import BytesIO

import pytest

lazy from click.testing import CliRunner

from frit.frontend.cli.util import ExitStatus
lazy import frit.frontend.cli.patch.check as check_module

lazy from frit.core.file.patch.ups import UPSPatch
lazy from frit.frontend.cli.core import CLI

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize('source, status', ((b'abcdef', ExitStatus.SUCCESS), (b'ghijkl', ExitStatus.PATCH_FAILED)))
@pytest.mark.parametrize('fmt', ((), ('--format', 'ups')))
def test_check(
    source: bytes, status: ExitStatus, fmt: tuple[str, ...], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Checking MUST succeed only for input files the patch can be applied to.'''
    patch = tmp_path / 'test.ups'
    patch.write_bytes(UPSPatch.generate(BytesIO(b'abcdef'), BytesIO(b'abXYef')))
    path = tmp_path / 'input.bin'
    path.write_bytes(source)
    messages: list[str] = []
    monkeypatch.setattr(check_module, 'log_message', lambda log, level, msg: messages.append(msg))
    result = CliRunner().invoke(check_module.check, (*fmt, str(path), str(patch)))
    assert result.exit_code == status, result.output
    valid = 'a valid' if status == ExitStatus.SUCCESS else 'not a valid'
    assert messages == [f'{path} is {valid} input file for {patch}']


@pytest.mark.parametrize('level, has_file, valid, console, recorded', (
    ('NONE', False, True, False, False),
    ('NONE', True, False, True, False),
    ('ERROR', False, True, False, False),
    ('ERROR', True, False, True, True),
    ('INFO', False, True, True, False),
    ('INFO', True, True, False, True),
    ('CRITICAL', False, False, True, False),
    ('CRITICAL', True, False, True, False),
))
def test_check_logging(
    level: str, has_file: bool, valid: bool, console: bool, recorded: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> None:
    '''The invocation filters logs, but reports command errors once even at NONE and CRITICAL.'''
    root = logging.getLogger()
    original_handlers = root.handlers
    monkeypatch.setattr(root, 'handlers', original_handlers.copy())
    monkeypatch.setattr(root, 'level', root.level)

    def close_invocation_handlers() -> None:
        for handler in root.handlers.copy():
            if handler not in original_handlers:
                root.removeHandler(handler)
                handler.close()

    request.addfinalizer(close_invocation_handlers)
    patch = tmp_path / 'test.ups'
    patch.write_bytes(UPSPatch.generate(BytesIO(b'abcdef'), BytesIO(b'abXYef')))
    path = tmp_path / 'input.bin'
    path.write_bytes(b'abcdef' if valid else b'wrong!')
    # Leave room for both paths, the message, and the Rich logging columns.
    monkeypatch.setenv('COLUMNS', str(len(str(path)) + len(str(patch)) + 100))
    config = tmp_path / 'config.json'
    config.write_text('{"version":0,"concurrency":{"workers":0}}')
    log = tmp_path / 'messages.log'
    flags = ('--log-file', str(log)) if has_file else ()
    result = CliRunner().invoke(CLI, ('-c', str(config), '--log-level', level, *flags, 'patch', 'check', str(path), str(patch)))
    assert result.exit_code == (ExitStatus.SUCCESS if valid else ExitStatus.PATCH_FAILED), result.output
    message = 'is a valid input file' if valid else 'is not a valid input file'
    assert result.stderr.count(message) == int(console)
    assert (log.read_text() if log.exists() else '').count(message) == int(recorded)
