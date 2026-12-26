# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''The `filters` parameter of tools matching ROMs against databases.

   Its keys are the ROM filtering options of igir
   (https://igir.io/roms/filtering/), in snake case and without their
   leading dashes. Regular expressions use Python syntax.'''

from typing import TYPE_CHECKING, Annotated, TypedDict
lazy from typing import get_type_hints

from pydantic import ConfigDict, Field, with_config

lazy from frit.frontend._common.dat_filter import KINDS, build_filter
lazy from mcp.server.mcpserver.exceptions import ToolError

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Final

    from frit.core.dat.filter import EntryFilter

_CONFIG: Final = ConfigDict(extra='forbid')


@with_config(_CONFIG)
class NameFilters(TypedDict, total=False):
    '''Filters selecting the entries of a database by name, as the options of the same names of igir do.

    Regular expressions use Python syntax (https://docs.python.org/3/library/re.html), and may be written as
    /pattern/flags, with the flags i, m, s, and x of Python, and g and u, which have no effect.
    '''

    filter_regex: Annotated[list[str], Field(description='Only use entries whose names match at least one of these regular expressions.')]
    filter_regex_exclude: Annotated[list[str], Field(description='Do not use entries whose names match any of these regular expressions.')]


@with_config(_CONFIG)
class LibretroFilters(NameFilters, total=False):
    '''Filters selecting the entries of a database, as the ROM filtering options of igir of the same names do.

    Regular expressions use Python syntax (https://docs.python.org/3/library/re.html), and may be written as
    /pattern/flags, with the flags i, m, s, and x of Python, and g and u, which have no effect. All given filters must
    accept an entry for it to be used.
    '''

    filter_language: Annotated[list[str], Field(description=
        'Only use entries for at least one of these languages, given as two-letter codes such as EN, compared without '
        'regard to case. Each item may hold several codes separated by commas.',
    )]
    filter_region: Annotated[list[str], Field(description=
        'Only use entries for at least one of these regions, given as codes such as USA or EUR, compared without '
        'regard to case. Each item may hold several codes separated by commas. The codes are those of igir, and SCA for '
        'Scandinavia. Names of unknown regions in an entry are ignored.',
    )]
    only_retail: Annotated[bool, Field(description=
        'Only use retail releases, which are those that are not of any of the other kinds, bootlegs, or hacks.',
    )]
    no_bios: Annotated[bool, Field(description='Do not use BIOS entries.')]
    only_bios: Annotated[bool, Field(description='Only use BIOS entries.')]
    no_unlicensed: Annotated[bool, Field(description='Do not use unlicensed releases.')]
    only_unlicensed: Annotated[bool, Field(description='Only use unlicensed releases.')]
    no_debug: Annotated[bool, Field(description='Do not use debug releases.')]
    only_debug: Annotated[bool, Field(description='Only use debug releases.')]
    no_demo: Annotated[bool, Field(description='Do not use demos.')]
    only_demo: Annotated[bool, Field(description='Only use demos.')]
    no_beta: Annotated[bool, Field(description='Do not use beta releases.')]
    only_beta: Annotated[bool, Field(description='Only use beta releases.')]
    no_sample: Annotated[bool, Field(description='Do not use samples.')]
    only_sample: Annotated[bool, Field(description='Only use samples.')]
    no_prototype: Annotated[bool, Field(description='Do not use prototypes.')]
    only_prototype: Annotated[bool, Field(description='Only use prototypes.')]
    no_program: Annotated[bool, Field(description='Do not use programs that are not games.')]
    only_program: Annotated[bool, Field(description='Only use programs that are not games.')]
    no_aftermarket: Annotated[bool, Field(description='Do not use aftermarket releases.')]
    only_aftermarket: Annotated[bool, Field(description='Only use aftermarket releases.')]
    no_homebrew: Annotated[bool, Field(description='Do not use homebrew releases.')]
    only_homebrew: Annotated[bool, Field(description='Only use homebrew releases.')]
    no_unverified: Annotated[bool, Field(description='Do not use dumps that are not marked as verified with [!].')]
    only_unverified: Annotated[bool, Field(description='Only use dumps that are not marked as verified with [!].')]
    no_bad: Annotated[bool, Field(description='Do not use bad dumps.')]
    only_bad: Annotated[bool, Field(description='Only use bad dumps.')]


@with_config(_CONFIG)
class DatFilters(LibretroFilters, total=False):
    '''Filters selecting the entries of DATs, as the ROM filtering options of igir of the same names do.

    Regular expressions use Python syntax (https://docs.python.org/3/library/re.html), and may be written as
    /pattern/flags, with the flags i, m, s, and x of Python, and g and u, which have no effect. All given filters must
    accept an entry for it to be used.
    '''

    filter_category_regex: Annotated[list[str], Field(description=
        'Only use entries with a category matching at least one of these regular expressions.',
    )]
    no_device: Annotated[bool, Field(description='Do not use MAME device entries.')]
    only_device: Annotated[bool, Field(description='Only use MAME device entries.')]


type Filters = NameFilters | LibretroFilters | DatFilters


def entry_filter(filters: Filters | Mapping[str, object] | None, accepted: type[Filters] = DatFilters, /) -> EntryFilter | None:
    '''Return the filter that `filters` describe, or None if they select every entry.

       `accepted` is the TypedDict giving the keys the tool accepts. Raises
       ToolError for other keys, values of the wrong types, and invalid
       values.'''
    if not filters:
        return None

    allowed = get_type_hints(accepted).keys()

    if unknown := sorted(set(filters) - allowed):
        raise ToolError(f'Unknown filters: {", ".join(unknown)}; supported: {", ".join(sorted(allowed))}')

    def strings(key: str) -> list[str]:
        value = filters.get(key, [])

        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise ToolError(f'The {key} filter must be a list of strings')

        return value

    def flag(key: str) -> bool:
        value = filters.get(key, False)

        if not isinstance(value, bool):
            raise ToolError(f'The {key} filter must be true or false')

        return value

    try:
        result = build_filter(
            filter_regex=strings('filter_regex'),
            filter_regex_exclude=strings('filter_regex_exclude'),
            filter_language=strings('filter_language'),
            filter_region=strings('filter_region'),
            filter_category_regex=strings('filter_category_regex'),
            no=[kind for kind in KINDS if flag(f'no_{kind}')],
            only=[kind for kind in KINDS if flag(f'only_{kind}')],
            only_retail=flag('only_retail'),
        )
    except ValueError as error:
        raise ToolError(f'Invalid filters: {error}') from error

    return result if result else None


__all__: Final = (
    'DatFilters',
    'Filters',
    'LibretroFilters',
    'NameFilters',
    'entry_filter',
)
