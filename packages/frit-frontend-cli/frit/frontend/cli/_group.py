# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Custom rich-click command group class for lazy loading of subcommands.'''

import functools

from typing import TYPE_CHECKING, Concatenate, ParamSpec, Self, TypeVar
lazy import importlib

import rich_click as click

lazy from ._help import hide_help_option

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence


P = ParamSpec('P')
T = TypeVar('T')


class Group(click.RichGroup):
    '''Base class used for all command groups in frit.

       This extends the rich-click RichGroup by handling lazy loading of commands, and by hiding the `--help` option
       of the group and its commands from their help output while keeping it usable.'''
    __slots__ = ('__lazy_commands',)

    def __init__(
            self: Self,
            name: str,
            help: str,
            callback: Callable[Concatenate[click.Context, P], T],
            commands: Sequence[click.Command] = (),
            lazy_commands: Mapping[str, str] = frozendict(),
            doc_name: str | None = None,
            short_help: str | None = None,
            epilog: str | None = None,
            params: Sequence[click.Parameter] = (),
            hidden: bool = False,
            deprecated: bool = False,
            ) -> None:
        self.__lazy_commands = frozendict(lazy_commands)

        if short_help is None:
            short_help = help.splitlines()[0]

        if doc_name is None:
            doc_name = name

        @click.pass_context
        @functools.wraps(callback)
        def f(ctx: click.Context, *args: P.args, **kwargs: P.kwargs) -> T:
            return callback(ctx, *args, **kwargs)

        super().__init__(
            name=name,
            help=help,
            epilog=epilog,
            short_help=short_help,
            callback=f,
            params=list(params),
            commands=commands,
            add_help_option=True,
            no_args_is_help=False,
            hidden=hidden,
            deprecated=deprecated,
        )

        self.name = name

    def list_commands(self: Self, ctx: click.Context) -> list[str]:
        base = super().list_commands(ctx)
        lazy = sorted(self.__lazy_commands.keys())
        return base + lazy

    def parse_args(self: Self, ctx: click.Context, args: list[str]) -> list[str]:
        # The help option is processed while parsing, so it is hidden before then.
        hide_help_option(self, ctx)
        return super().parse_args(ctx, args)

    def get_command(self: Self, ctx: click.Context, name: str) -> click.Command | None:
        command = self._lazy_load(name) if name in self.__lazy_commands else super().get_command(ctx, name)

        if command is not None:
            hide_help_option(command, ctx)

        return command

    @property
    def lazy_commands(self: Self) -> Mapping[str, str]:
        '''A mapping of the lazy-loaded commands for this group.'''
        return self.__lazy_commands

    @functools.cache
    def _lazy_load(self: Self, cmd_name: str) -> click.Command:
        import_path = self.__lazy_commands[cmd_name]
        modname, cmd_name = import_path.rsplit('.', 1)
        mod = importlib.import_module(modname)
        cmd = getattr(mod, cmd_name)

        if not isinstance(cmd, click.Command):
            raise ValueError(
                f'Lazy loading of {import_path} failed by returning '
                'a non-command object'
            )

        return cmd
