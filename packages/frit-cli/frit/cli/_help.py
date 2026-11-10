# Copyright (c) 2023-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Class used to create help commands for frit command groups.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'dataclasses',
    'frit.cli.util',
    'frit.core.types.frozen',
    'typing',
)

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Self, cast

import click

from frit.core.types.frozen import frozendict

from .util import ExitStatus

if TYPE_CHECKING:
    from collections.abc import Iterable

    from ._group import Group


@dataclass(kw_only=True, frozen=True, slots=True)
class HelpTopic:
    '''Class representing a supplementary help topic.'''
    name: str
    description: str
    help_text: str


def _print_topics(ctx: click.Context, group: Group, topics: Iterable[HelpTopic]) -> None:
    '''Print out the topics for a help command.'''
    cmds = frozendict({n: cast(click.Command, group.get_command(ctx, n)) for n in group.list_commands(ctx) if group.get_command(ctx, n) is not None})
    cmds_width = max(tuple(map(lambda x: len(x), cmds))) + 2

    click.echo('')
    click.echo('Recognized subcommands:')
    for name, cmd in cmds.items():
        output = f'{name}{" " * (cmds_width - len(name) - 2)}  {cmd.get_short_help_str()}'
        click.echo(click.wrap_text(output, initial_indent='  ', subsequent_indent=(' ' * (cmds_width + 2))))

    topics = tuple(topics)

    if topics:
        topics_width = max(tuple(map(lambda x: len(x.name), topics))) + 2

        click.echo('')
        click.echo('Additional help topics:')
        for topic in topics:
            output = f'{topic.name}{" " * (topics_width - len(topic.name) - 2)}  {topic.description}'
            click.echo(click.wrap_text(output, initial_indent='  ', subsequent_indent=(' ' * (topics_width + 2))))


class HelpCommand(click.Command):
    '''Class used for constructing help commands for frit command groups.

       This handles creation of the actual command callback, as well
       as collation of the list of commands in the group, handling of
       secondary topics, and even setup of arguments.'''
    __slots__ = ()

    def __init__(
            self: Self,
            group: Group,
            topics: Iterable[HelpTopic],
            ) -> None:
        topic_map = frozendict({t.name: t for t in topics})

        @click.pass_context
        def cb(ctx: click.Context, topic: str | None) -> None:
            match topic:
                case '' | None:
                    # The group's own context yields the group's command path; the help context would repeat the group name.
                    group_ctx = ctx.parent if ctx.parent is not None else click.Context(group, info_name=group.name)
                    click.echo(group.get_help(group_ctx))
                    ctx.exit(ExitStatus.SUCCESS)
                case t if t in topic_map:
                    click.echo(topic_map[t].help_text)
                    ctx.exit(ExitStatus.SUCCESS)
                case t:
                    subcmd = group.get_command(ctx, topic)

                    if subcmd is None:
                        click.echo(f'{topic} is not a recognized help topic.')
                        _print_topics(ctx, group, topics)
                        ctx.exit(ExitStatus.BAD_ARGUMENTS)
                    else:
                        ctx.info_name = topic
                        click.echo(subcmd.get_help(ctx))
                        if t == 'help':
                            _print_topics(ctx, group, topics)
                        ctx.exit(ExitStatus.SUCCESS)

        super().__init__(
            name='help',
            help=f'''
            Print help for the {group.name} command.

            Without any arguments, prints the high-level help for the command itself.

            With an argument, prints help about that specific subcommand or topic.
            '''.lstrip().rstrip(),
            callback=cb,
            params=[
                click.Argument(
                    param_decls=('topic',),
                    metavar='TOPIC',
                    default='',
                    required=False,
                ),
            ],
        )
