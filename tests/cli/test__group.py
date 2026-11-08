# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for lazy command loading with the supported Click command API.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'click.testing',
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

from click.testing import CliRunner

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


def test_short_help_and_doc_name() -> None:
    '''The short help MUST default to the first line of the help text unless explicitly specified.'''
    default = Group(name='test', help='First line\nSecond line', callback=_callback)
    explicit = Group(name='test', help='First line\nSecond line', callback=_callback, short_help='Short', doc_name='doc')
    assert default.short_help == 'First line'
    assert explicit.short_help == 'Short'


def test_list_commands() -> None:
    '''Lazy commands MUST be listed in sorted order after the eagerly defined commands.'''
    group = Group(
        name='test', help='Test group', callback=_callback,
        commands=(click.Command('eager'),),
        lazy_commands={'zeta': 'module.zeta', 'alpha': 'module.alpha'},
    )
    with click.Context(group) as ctx:
        assert group.list_commands(ctx) == ['eager', 'help', 'alpha', 'zeta']
    assert group.lazy_commands == {'zeta': 'module.zeta', 'alpha': 'module.alpha'}


def test_eager_and_unknown_commands() -> None:
    '''Eagerly defined commands MUST be returned directly, and unknown commands MUST return None.'''
    eager = click.Command('eager')
    group = Group(name='test', help='Test group', callback=_callback, commands=(eager,))
    with click.Context(group) as ctx:
        assert group.get_command(ctx, 'eager') is eager
        assert group.get_command(ctx, 'missing') is None


def test_callback_context() -> None:
    '''The group callback MUST receive the current context followed by the group parameters.'''
    calls: list[tuple[click.Context, str]] = []

    def callback(ctx: click.Context, value: str) -> None:
        calls.append((ctx, value))

    group = Group(
        name='test', help='Test group', callback=callback,
        commands=(click.Command('sub'),),
        params=(click.Option(('--value',), default='x'),),
    )
    result = CliRunner().invoke(group, ('--value', 'y', 'sub'))
    assert result.exit_code == 0, result.output
    assert len(calls) == 1
    assert calls[0][0].command is group
    assert calls[0][1] == 'y'
