# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Command line parameter handling for format IDs, resolved against format registries when used.

Format IDs are checked against their registry only when a value is converted, rather than when the CLI modules are
imported, so that formats provided by plugins, which are loaded after the configuration is read, are accepted. Reading a
registry loads the plugins providing formats for it.
'''

from typing import TYPE_CHECKING, Protocol

import rich_click as click

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping
    from typing import Any, Final, Self

    from click.shell_completion import CompletionItem


class FormatRegistry(Protocol):
    '''The parts of a format registry used to resolve format IDs.'''

    def __iter__(self: Self) -> Iterator[str]: ...

    @property
    def aliases(self: Self) -> Mapping[str, str]: ...

    def normalize_excluded(self: Self, ids: Iterable[str]) -> tuple[str, ...]: ...


def format_ids(registry: FormatRegistry) -> tuple[str, ...]:
    '''Return the sorted IDs and aliases of the formats in a registry.'''
    return tuple(sorted({*registry, *registry.aliases}))


def resolve_format_id(registry: FormatRegistry, value: str, /) -> str:
    '''Return the ID or alias of a format in `registry` as it was registered, matching `value` ignoring case.

       `value` is returned unchanged if it does not match any of them.'''
    lookup = {x.lower(): x for x in format_ids(registry)}
    return lookup.get(value.lower(), value)


class FormatIDType(click.ParamType):
    '''Parameter type accepting the ID or an alias of a format in a registry, matched ignoring case.

       The registry is obtained by calling `registry` when a value is
       converted or completed. The value is converted to the ID or alias
       as it was registered. `kind` names the type of format, such as ROM
       or patch, in messages.'''
    __slots__ = ('_kind', '_registry')

    name = 'format'

    def __init__(self: Self, registry: Callable[[], FormatRegistry], kind: str) -> None:
        self._registry = registry
        self._kind = kind

    @property
    def choices(self: Self) -> tuple[str, ...]:
        '''The sorted IDs and aliases accepted by this parameter type.'''
        return format_ids(self._registry())

    def get_metavar(self: Self, param: click.Parameter, ctx: click.Context) -> str:
        return 'FORMAT'

    def convert(self: Self, value: Any, param: click.Parameter | None, ctx: click.Context | None) -> str:
        lookup = {x.lower(): x for x in self.choices}

        if isinstance(value, str) and value.lower() in lookup:
            return lookup[value.lower()]

        self.fail(f'Unknown {self._kind} format ID: {value!r}', param, ctx)

    def shell_complete(self: Self, ctx: click.Context, param: click.Parameter, incomplete: str) -> list[CompletionItem]:
        matches = tuple(choice for choice in self.choices if choice.lower().startswith(incomplete.lower()))
        return click.Choice(matches).shell_complete(ctx, param, '')


__all__: Final = (
    'FormatIDType',
    'FormatRegistry',
    'format_ids',
    'resolve_format_id',
)
