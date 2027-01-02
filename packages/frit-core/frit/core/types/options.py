# Copyright (c) 2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Descriptions of named options that formats declare in their metadata.

   These are shared by the creation flags of containers and patches and
   by the conversion options of ROM formats, so that frontends can parse
   and describe both in the same way.'''

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from typing import Final, Self

    from .info import InfoDict

type OptionType = type[bool] | type[int] | type[str] | type[tuple[str, ...]]
'''The type of the values of an option. `tuple` stands for a tuple of strings.'''

type OptionValue = bool | int | str | tuple[str, ...]
'''The value of an option.'''

#: User-facing names of option types.
OPTION_TYPE_NAMES: Final = frozendict({bool: 'bool', int: 'int', str: 'str', tuple: 'list[str]'})


class OptionDescriptor(Protocol):
    '''The attributes shared by the classes that describe options.'''

    @property
    def type(self: Self) -> OptionType:
        '''The type of the value.'''

    @property
    def default(self: Self) -> OptionValue | None:
        '''The value used if none is given, or None if it is only known once the option is used.'''

    @property
    def doc(self: Self) -> str:
        '''User-facing description of the option.'''

    @property
    def choices(self: Self) -> tuple[str, ...]:
        '''The strings accepted as the value, or as the elements of a tuple, or an empty tuple if they are not limited to a fixed set.'''


def option_info(option: OptionDescriptor, /) -> InfoDict:
    '''Return user-facing information about an option.'''
    info: InfoDict = {'type': OPTION_TYPE_NAMES[option.type], 'default': option.default, 'description': option.doc}

    if option.choices:
        info['choices'] = option.choices

    return info
