# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.cli.rom.format.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click.testing',
    'frit.cli.rom.format',
    'frit.cli.util',
    'pytest',
    'tests.helpers',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from click.testing import CliRunner

import frit.cli.rom.format as format_module

from frit.cli.util import ExitStatus

from ...helpers import ambiguous_archive

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final


@pytest.mark.parametrize('arguments, shown', (
    ((), True),
    (('--all',), True),
    (('--quiet',), False),
))
def test_detect_undetectable_archive(
    arguments: tuple[str, ...], shown: bool, get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Archives without a default member MUST fail detection, reporting why unless quiet.'''
    path = ambiguous_archive(get_test_data, tmp_path)
    messages: list[str] = []
    monkeypatch.setattr(format_module, 'log_message', lambda log, level, msg: messages.append(msg))

    result = CliRunner().invoke(format_module.detect, (*arguments, str(path)))

    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert result.exit_code == ExitStatus.AUTODETECTION_FAILED
    assert ('UNDETECTABLE' in result.output) is shown
    assert messages == ([f'Cannot determine format of {path}: the archive has no default member'] if shown else [])


def test_detect_known_format(get_test_data: Callable[[str], Path]) -> None:
    '''Detection still succeeds for files whose format can be determined.'''
    result = CliRunner().invoke(format_module.detect, (str(get_test_data('240pee.nes')),))

    assert result.exit_code == ExitStatus.SUCCESS
    assert 'nintendo-entertainment-system-ines' in result.output
