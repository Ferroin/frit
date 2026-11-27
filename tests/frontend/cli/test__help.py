# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the top-level help command of the frit CLI.'''

import pytest
import rich_click as click

lazy from click.testing import CliRunner

lazy from frit.frontend.cli._group import Group
lazy from frit.frontend.cli._help import HelpCommand, hide_help_option
lazy from frit.frontend.cli.util import ExitStatus


def _callback(ctx: click.Context) -> None:
    pass


@click.command('sub')
@click.option('--flag', is_flag=True, help='A flag.')
def _sub(flag: bool) -> None:
    '''Run the subcommand.'''


def _group() -> Group:
    inner = Group(name='inner', help='Inner group', callback=_callback, commands=(_sub,))
    group = Group(name='test', help='Test group\n\nLonger description.', callback=_callback, commands=(inner,))
    group.add_command(HelpCommand())
    return group


@pytest.mark.parametrize('path', ((), ('inner',), ('inner', 'sub'), ('help',)))
def test_help_matches_help_option(path: tuple[str, ...]) -> None:
    '''`help X` MUST print the same help as `X --help`.'''
    expected = CliRunner().invoke(_group(), (*path, '--help'))
    result = CliRunner().invoke(_group(), ('help', *path))
    assert expected.exit_code == ExitStatus.SUCCESS, expected.output
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert result.output == expected.output


def test_help_output() -> None:
    '''Help MUST name the full command path, and MUST NOT list the help option.'''
    result = CliRunner().invoke(_group(), ('help', 'inner', 'sub'))
    assert result.output.splitlines()[1].strip() == 'Usage: test inner sub [OPTIONS]'
    assert 'Run the subcommand.' in result.output
    assert '--flag' in result.output
    assert '--help' not in result.output


def test_group_help_omits_help_option() -> None:
    '''Group help MUST NOT list the help option, and groups other than the root MUST NOT have a help command.'''
    result = CliRunner().invoke(_group(), ('--help',))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert '--help' not in result.output
    assert CliRunner().invoke(_group(), ('inner', 'help')).exit_code == click.UsageError.exit_code


@pytest.mark.parametrize(('path', 'message'), (
    (('bogus',), "No such command 'bogus'."),
    (('inner', 'bogus'), "No such command 'bogus'."),
    (('inner', 'sub', 'extra'), "test inner sub has no subcommand 'extra'."),
))
def test_unknown_command(path: tuple[str, ...], message: str) -> None:
    '''Help for an unknown command MUST report a usage error.'''
    result = CliRunner().invoke(_group(), ('help', *path))
    assert result.exit_code == click.UsageError.exit_code
    assert message in result.output


def test_hide_help_option_without_option() -> None:
    '''Hiding the help option of a command without one MUST do nothing.'''
    command = click.Command('plain', add_help_option=False)
    with click.Context(command) as ctx:
        hide_help_option(command, ctx)
        assert command.get_help_option(ctx) is None

