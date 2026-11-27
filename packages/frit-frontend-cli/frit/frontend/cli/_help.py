# Copyright (c) 2023-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''The top-level help command of the frit CLI.'''

from typing import TYPE_CHECKING, Self

import rich_click as click

lazy from .util import ExitStatus

if TYPE_CHECKING:
    from collections.abc import Sequence


def hide_help_option(command: click.Command, ctx: click.Context) -> None:
    '''Hide the help option of `command` from its help output.

       The option still works when it is given on the command line.'''
    option = command.get_help_option(ctx)

    if option is not None:
        option.hidden = True


class HelpCommand(click.RichCommand):
    '''The `help` command, which prints the help for the command named by its arguments.

       `frit help X Y` prints the same help as `frit X Y --help`, and `frit help` prints the help for `frit` itself.'''
    __slots__ = ()

    def __init__(self: Self) -> None:
        @click.pass_context
        def cb(ctx: click.Context, command: Sequence[str]) -> None:
            # The root context yields the root command path; the help context would add `help` to it.
            target_ctx = ctx.find_root()
            target = target_ctx.command

            for name in command:
                if not isinstance(target, click.Group):
                    raise click.UsageError(f'{target_ctx.command_path} has no subcommand {name!r}.', ctx=ctx)

                subcommand = target.get_command(target_ctx, name)

                if subcommand is None:
                    raise click.UsageError(f'No such command {name!r}.', ctx=ctx)

                target_ctx = subcommand.context_class(subcommand, info_name=name, parent=target_ctx, **subcommand.context_settings)
                target = subcommand

            hide_help_option(target, target_ctx)
            click.echo(target_ctx.get_help())
            ctx.exit(ExitStatus.SUCCESS)

        super().__init__(
            name='help',
            help='''
            Print help for a command.

            Without any arguments, prints the help for frit itself. With arguments, prints the help for the command they
            name, so `frit help rom info` prints the same help as `frit rom info --help`.
            '''.strip(),
            short_help='Print help for a command.',
            callback=cb,
            params=[
                click.Argument(
                    param_decls=('command',),
                    metavar='[COMMAND]...',
                    nargs=-1,
                ),
            ],
        )
