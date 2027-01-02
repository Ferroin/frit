# Copyright (c) 2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Support for plugin options that were replaced by conversion options.'''

import logging

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ...plugin import FormatPluginConfig

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any, Final, Self

    from ...rom.base import ROM
    from ...types.options import OptionValue

_LOGGER: Final = logging.getLogger(__name__)


@dataclass(kw_only=True, frozen=True, slots=True)
class LegacyConversionConfig(FormatPluginConfig):
    '''Base for the configurations of plugins with options that were replaced by conversion options.

       The old options are still used for conversion options that are neither
       given for the conversion nor configured for the target format.'''

    def _legacy_options(self: Self, fmt: Any, source: ROM | None, options: Mapping[str, object]) -> Mapping[str, str]:
        '''Return the names of the old options to use for a conversion, by the name of the conversion option replacing them.'''
        raise NotImplementedError

    def _legacy_value(self: Self, name: str) -> OptionValue:
        '''Return the value of an old option in the form used for the conversion option replacing it.'''
        value: OptionValue = getattr(self, name)
        return value

    def _warn_legacy(self: Self, *names: str) -> None:
        '''Log a warning for each of the named old options that does not have its default value.'''
        fields = type(self).__dataclass_fields__
        for name in names:
            if getattr(self, name) != fields[name].default:
                _LOGGER.warning(
                    f'The `{name}` plugin option is deprecated. To migrate, set the conversion options of the formats to convert to '
                    'in the `conversion` option of the plugin.',
                )

    def conversion_defaults(
        self: Self, fmt: Any, source: Any = None, options: Mapping[str, object] = frozendict(), /,
    ) -> Mapping[str, OptionValue]:
        configured = super(LegacyConversionConfig, self).conversion_defaults(fmt, source, options)
        given = {**configured, **options}
        legacy = {
            option: self._legacy_value(name) for option, name in self._legacy_options(fmt, source, given).items() if option not in given
        }
        return frozendict({**legacy, **configured})
