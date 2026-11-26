# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for help commands of frit command groups.'''

from typing import TYPE_CHECKING

import pytest
import rich_click as click

lazy from click.testing import CliRunner

from frit.frontend.cli._help import HelpTopic
lazy from frit.frontend.cli._group import Group
lazy from frit.frontend.cli.util import ExitStatus

if TYPE_CHECKING:
    from typing import Final

TOPIC: Final = HelpTopic(name='formats', description='Supported formats.', help_text='Topic help text.')


def _callback(ctx: click.Context) -> None:
    pass


@click.command('sub')
def _sub() -> None:
    '''Run the subcommand.'''


def _group(topics: tuple[HelpTopic, ...]) -> Group:
    return Group(name='test', help='Test group\n\nLonger description.', callback=_callback, commands=(_sub,), help_topics=topics)


@pytest.mark.parametrize('arguments', (('help',), ('help', '')))
def test_group_help(arguments: tuple[str, ...]) -> None:
    '''Help without a topic MUST print the help for the group itself.'''
    result = CliRunner().invoke(_group((TOPIC,)), arguments)
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert result.output.splitlines()[1].strip() == 'Usage: test [OPTIONS] COMMAND [ARGS]...'
    assert 'Test group' in result.output
    assert 'Longer description.' in result.output


def test_topic_help() -> None:
    '''Help for a supplementary topic MUST print the topic help text.'''
    result = CliRunner().invoke(_group((TOPIC,)), ('help', 'formats'))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert result.output == 'Topic help text.\n'


def test_subcommand_help() -> None:
    '''Help for a subcommand MUST print the help for that subcommand without listing topics.'''
    result = CliRunner().invoke(_group((TOPIC,)), ('help', 'sub'))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert result.output.splitlines()[1].strip() == 'Usage: test sub [OPTIONS]'
    assert 'Run the subcommand.' in result.output
    assert 'Recognized subcommands:' not in result.output


@pytest.mark.parametrize('topics', ((), (TOPIC,)))
def test_help_help(topics: tuple[HelpTopic, ...]) -> None:
    '''Help for the help command MUST also list the subcommands and any topics.'''
    result = CliRunner().invoke(_group(topics), ('help', 'help'))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert result.output.splitlines()[1].strip() == 'Usage: test help [OPTIONS] TOPIC'
    assert 'Print help for the test command.' in result.output
    assert '\nRecognized subcommands:\n  help  Print help for the test command.\n  sub   Run the subcommand.\n' in result.output
    assert ('\nAdditional help topics:\n  formats  Supported formats.\n' in result.output) is bool(topics)
    assert ('Additional help topics:' in result.output) is bool(topics)


@pytest.mark.parametrize('topics', ((), (TOPIC,)))
def test_unknown_topic(topics: tuple[HelpTopic, ...]) -> None:
    '''Help for an unknown topic MUST report the error, list subcommands and topics, and exit with the bad-arguments status.'''
    result = CliRunner().invoke(_group(topics), ('help', 'bogus'))
    assert result.exit_code == ExitStatus.BAD_ARGUMENTS
    assert result.output.startswith('bogus is not a recognized help topic.\n\nRecognized subcommands:\n')
    assert ('Additional help topics:' in result.output) is bool(topics)


def test_standalone_group_help() -> None:
    '''Help invoked without a parent context MUST print the group help using the group name.'''
    group = _group(())
    result = CliRunner().invoke(group.commands['help'], ())
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert result.output.splitlines()[1].strip() == 'Usage: test [OPTIONS] COMMAND [ARGS]...'


def test_nested_group_help() -> None:
    '''Help for a nested group MUST name the full command path exactly once.'''
    inner = Group(name='inner', help='Inner group', callback=_callback)
    outer = Group(name='outer', help='Outer group', callback=_callback, commands=(inner,))
    result = CliRunner().invoke(outer, ('inner', 'help'))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert result.output.splitlines()[1].strip() == 'Usage: outer inner [OPTIONS] COMMAND [ARGS]...'
