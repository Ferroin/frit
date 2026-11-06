# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for lazy command loading with the supported Click command API.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'frit.cli._group',
    'pytest',
    'sys',
    'types',
    'typing',
)

import sys

from types import ModuleType
from typing import TYPE_CHECKING

import click
import pytest

from frit.cli._group import Group

if TYPE_CHECKING:
    from typing import Final


def _callback(ctx: click.Context) -> None:
    pass


@pytest.mark.parametrize('command', (click.Command('test'), click.Group('test')))
def test_lazy_command(command: click.Command, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Lazy loading MUST accept commands and groups and cache the result.'''
    module = ModuleType('frit_test_lazy_commands')
    monkeypatch.setattr(module, 'command', command, raising=False)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    group = Group(
        name='test', help='Test group', callback=_callback,
        lazy_commands={'lazy': f'{module.__name__}.command'},
    )

    with click.Context(group) as ctx:
        assert group.get_command(ctx, 'lazy') is command
        monkeypatch.delattr(module, 'command')
        assert group.get_command(ctx, 'lazy') is command


def test_invalid_lazy_command(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Lazy loading MUST reject objects that are not Click commands.'''
    module = ModuleType('frit_test_lazy_commands')
    monkeypatch.setattr(module, 'command', object(), raising=False)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    group = Group(
        name='test', help='Test group', callback=_callback,
        lazy_commands={'lazy': f'{module.__name__}.command'},
    )

    with click.Context(group) as ctx:
        with pytest.raises(ValueError, match='a non-command object'):
            group.get_command(ctx, 'lazy')
