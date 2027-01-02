# Copyright (c) 2025-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Classes and functions for ROM format conversion.'''

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, cast
lazy import os
lazy import types

lazy from functools import partial

from ..types.options import OPTION_TYPE_NAMES, OptionType, OptionValue, option_info
lazy from ..struct import byte_order_transform
lazy from ..util import copy_file_data, new_output, preserve_stream_position

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from .base import ROM
    from ..types.info import InfoDict

type ConversionOptionValue = OptionValue
'''The type of the value of an option accepted by ROM.convert().'''

type ConversionOptionInput = ConversionOptionValue | Sequence[str] | None
'''The types accepted for the value of an option by ROM.convert(), where None selects the default of the format.'''

type ConversionOptions = Mapping[str, ConversionOptionValue]
'''Conversion options by name, as passed to conversion functions.'''

type _ConverterFunction = Callable[[ROM, Path], None] | Callable[[ROM, Path, ConversionOptions], None]


@dataclass(kw_only=True, frozen=True, slots=True)
class ConversionOption:
    '''Describes an option accepted when converting to a ROM format.

       `tuple` as the `type` stands for a tuple of strings. A `default` of
       None means that the conversion function chooses the value, based on
       the source ROM or on other options, and `doc` SHOULD say how.

       If `choices` is not empty, the value of a string option, or every
       element of a tuple option, MUST be one of the strings in it.'''
    type: OptionType
    default: ConversionOptionValue | None = None
    doc: str
    choices: tuple[str, ...] = ()


def _check_value(name: str, option: ConversionOption, value: object) -> ConversionOptionValue:
    '''Return the value of an option in its normal form, raising TypeError or ValueError if it is not valid.'''
    if option.type is tuple:
        if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or not all(isinstance(item, str) for item in value):
            raise TypeError(f'Conversion option {name!r} must be a list of strings, not {value!r}')

        elements = tuple(value)

        if '' in elements:
            raise ValueError(f'Conversion option {name!r} must not contain empty strings')
    elif type(value) is not option.type:
        raise TypeError(f'Conversion option {name!r} must be of type {OPTION_TYPE_NAMES[option.type]}, not {value!r}')
    else:
        elements = (cast(str, value),)

    if option.choices and (unknown := [item for item in elements if item not in option.choices]):
        raise ValueError(f'Invalid value {unknown[0]!r} for conversion option {name!r}, must be one of: {", ".join(option.choices)}')

    return elements if option.type is tuple else cast(ConversionOptionValue, value)


class ROMConverter:
    '''Class describing format conversion behavior for a ROM format.

       Takes a mapping of source ROM format IDs to functions for converting to that format.

       Each conversion function should take a ROM instance of the
       associated type and a Path object pointing to the location to
       write the new file and return nothing.

       `options` declares the conversion options of the format by name. If
       there are any, the conversion functions are also passed a mapping of
       options returned by check_options() as a third argument. It is not
       passed if the converter declares no options.

       `validate_options` is called with the mapping check_options() is
       about to return, and should raise ValueError if the options are not
       valid together, or are out of range. It can only check what does not
       depend on the source ROM. Anything else has to be checked by the
       conversion functions, before they write any output.

       Instances can be called to perform the conversion, and will return
       NotImplemented if the source ROM is not a supported type.'''
    __slots__ = (
        '__converters',
        '__options',
        '__validate_options',
    )

    def __init__(
        self: Self,
        converters: Mapping[str, _ConverterFunction] = frozendict(),
        options: Mapping[str, ConversionOption] = frozendict(),
        validate_options: Callable[[ConversionOptions], None] | None = None,
    ) -> None:
        self.__converters = frozendict(converters)
        self.__options = frozendict(options)
        self.__validate_options = validate_options

    def __bool__(self: Self) -> bool:
        return bool(self.__converters)

    def __call__(
        self: Self, rom: ROM, target: Path, options: Mapping[str, ConversionOptionInput] = frozendict(),
    ) -> None | types.NotImplementedType:
        if rom.META.id not in self.__converters:
            return cast(None | types.NotImplementedType, NotImplemented)

        checked = self.check_options(options)
        convert = self.__converters[rom.META.id]

        if self.__options:
            return cast('Callable[[ROM, Path, ConversionOptions], None]', convert)(rom, target, checked)

        return cast('Callable[[ROM, Path], None]', convert)(rom, target)

    @property
    def formats(self: Self) -> frozenset[str]:
        '''Frozen set of source formats supported by the converter.'''
        return frozenset(self.__converters.keys())

    @property
    def options(self: Self) -> frozendict[str, ConversionOption]:
        '''The conversion options of the format by name.'''
        return self.__options

    @property
    def info(self: Self) -> InfoDict:
        '''User-facing information about the conversion options by name.'''
        return {name: option_info(option) for name, option in self.__options.items()}

    def check_options(self: Self, options: Mapping[str, ConversionOptionInput]) -> frozendict[str, ConversionOptionValue]:
        '''Validate conversion options as far as possible without a source ROM.

           Returns the options with lists of strings normalized to tuples,
           and with defaults filled in for those that are not given or None.
           Options without a fixed default are left out instead.

           Raises ValueError for options the format does not declare and
           values that are not allowed, and TypeError for values of the
           wrong type.'''
        if unknown := [name for name in options if name not in self.__options]:
            if not self.__options:
                raise ValueError(f'Unknown conversion option {unknown[0]!r}, the format has no conversion options')

            raise ValueError(f'Unknown conversion option {unknown[0]!r}, must be one of: {", ".join(self.__options)}')

        checked: dict[str, ConversionOptionValue] = {}

        for name, option in self.__options.items():
            value = options.get(name)

            if value is not None:
                checked[name] = _check_value(name, option, value)
            elif option.default is not None:
                checked[name] = option.default

        ret = frozendict(checked)

        if self.__validate_options is not None:
            self.__validate_options(ret)

        return ret


#: Conversion option for formats that include text files without a fixed line ending. See resolve_line_ending().
LINE_ENDING_OPTION: Final = ConversionOption(
    type=str,
    default='lf',
    doc='Line ending of text files: `lf`, `crlf`, or `native` for the one normally used by the system running frit.',
    choices=('lf', 'crlf', 'native'),
)


#: Conversion option for TeleDisk floppy disk images. See frit.core.rom.magnetic.disk.td0_convert.td0_converter().
TD0_COMPRESSION_OPTION: Final = ConversionOption(
    type=str,
    default='none',
    doc='Compression of the image: `none`, or `advanced` for the advanced compression of TeleDisk 2.x, which takes longer to read.',
    choices=('none', 'advanced'),
)


def resolve_line_ending(value: ConversionOptionValue) -> str:
    '''Return the line ending selected by a value of LINE_ENDING_OPTION.'''
    match value:
        case 'lf':
            return '\n'
        case 'crlf':
            return '\r\n'
        case 'native':
            return os.linesep
        case _:
            raise ValueError(f'Unknown line ending: {value!r}')


def check_compression_level(options: ConversionOptions, levels: Mapping[str, tuple[int, int]]) -> None:
    '''Validate the `compression-level` option of a format that also has a `compression` option with a default.

       `levels` maps the values of `compression` that accept a level to
       the lowest and highest one. Raises ValueError if a level is given
       that is not in the range, or that the algorithm does not accept.'''
    level = options.get('compression-level')
    if level is None:
        return

    compression = cast(str, options['compression'])
    if compression not in levels:
        raise ValueError(f'The {compression!r} compression does not accept a compression level')

    low, high = levels[compression]
    if not low <= cast(int, level) <= high:
        raise ValueError(f'The compression level for {compression} must be from {low} to {high}, not {level}')


def convert_byte_order(transform: Sequence[int]) -> Callable[[ROM, Path], None]:
    '''Factory function for generating functions that convert ROM images between specific byte orders.

       The generated functions convert the whole ROM file with any
       softpatches applied. The output only appears at the target once it
       is complete.'''
    def f(source: ROM, target: Path) -> None:
        data = source['patched']
        with new_output(target) as t, preserve_stream_position(data):
            data.seek(0, os.SEEK_SET)
            copy_file_data(data, t, transform=partial(byte_order_transform, transform=transform))

    return f
