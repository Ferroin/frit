# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM reports built from the cached metadata and hashes of a ROM, shared by the frontends.

   The hashes in a report are cached separately from it, so that they can
   be used by other commands, and are kept when the metadata is not. A
   template, which is the report without its hashes, only says which views
   of the ROM the report has hashes of. In it, each `hashes` section is
   replaced by one of these:

   - an empty mapping, if the report was made without hashes, so that this
     is not known;
   - None, if the section only holds digests of one view;
   - a mapping with the name of each entry of `components` and `container`,
     whose values are None, as for the hashes of a ROM.'''

from typing import TYPE_CHECKING, cast
lazy from contextlib import suppress

from frit.core.rom.hash import HASH_SELECTORS
from frit.core.types.exceptions import FRITException
lazy from frit.core.rom.cache import HashValue
lazy from frit.core.rom.hash import SKIPPED, normalize_hash_names

lazy from .rom_cache import cached_rom

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from contextlib import AbstractContextManager
    from typing import Final

    from frit.core.rom.base import ROM
    from frit.core.rom.cache import ROMDiskCache
    from frit.core.types.info import SafeInfoProp

    from .rom_cache import CachedROM, LoadSettings

    type _Section = Mapping[str | int, SafeInfoProp]
    # The hashes by view and algorithm.
    type _Hashes = Mapping[tuple[str, str], HashValue]

_ALGORITHMS: Final = tuple(HASH_SELECTORS.values())
_IDENTIFIERS: Final = frozenset({'retroachievements_hash', 'libretro_crc'})


class _Missing(FRITException):
    '''Raised if a report cannot be built, because a hash or the views are not known.'''


def _names(section: _Section, key: str) -> _Section:
    '''Return a mapping in the hashes of a ROM or their template.'''
    return cast('_Section', section[key])


def _split_section(section: _Section, view: str, size: int, hashes: list[HashValue] | None) -> SafeInfoProp:
    '''Return the template of a hash section, adding its hashes to `hashes`, other than those that Hashes.known() returns.

       `hashes` is None if the report was made without hashes. An empty
       section does not show that, as the selected hashes may not apply.'''
    if hashes is None:
        return {}
    if 'components' in section and 'container' in section:
        return {
            'components': dict.fromkeys(_names(section, 'components')), 'container': dict.fromkeys(_names(section, 'container')),
        }
    hashes.extend(
        HashValue(view=f'{view}rom', algorithm=str(algorithm), value=value, size=size)
        for algorithm, value in section.items() if isinstance(value, str)
    )
    return None


def _split_report(value: SafeInfoProp, hashes: list[HashValue] | None, view: str = '') -> SafeInfoProp:
    '''Return the template of a report, adding its hashes to `hashes`, which is None if it was made without them.

       `view` is the location of `value` in the report.'''
    if isinstance(value, list):
        return [_split_report(item, hashes, f'{view}{index}/') for index, item in enumerate(value)]
    if not isinstance(value, dict):
        return value
    size = value.get('size')
    result: dict[str | int, SafeInfoProp] = {}
    for key, item in value.items():
        if key != 'hashes':
            result[key] = _split_report(item, hashes, f'{view}{key}/')
        elif isinstance(item, dict):
            result[key] = _split_section(item, view, size if isinstance(size, int) else 0, hashes)
        else:
            raise ValueError('The hashes in a report must be a mapping')
    return result


def _digests(view: str, hashes: _Hashes, selected: frozenset[str]) -> dict[str | int, SafeInfoProp]:
    '''Return the selected digests of a view, leaving out those that do not apply to it.'''
    result: dict[str | int, SafeInfoProp] = {}
    for algorithm in _ALGORITHMS:
        if algorithm in selected and algorithm not in _IDENTIFIERS:
            digest = hashes.get((view, algorithm))
            if digest is None:
                raise _Missing
            if digest.value is not None:
                result[algorithm] = digest.value
    return result


def _render_section(template: SafeInfoProp, view: str, hashes: _Hashes, selected: frozenset[str]) -> SafeInfoProp:
    '''Return a hash section as FRIT reports it for a ROM that was loaded.'''
    if template is None:
        return _digests(f'{view}rom', hashes, selected)
    if not isinstance(template, dict) or not template:
        raise _Missing

    result = _digests(f'{view}rom', hashes, selected)
    for algorithm in _ALGORITHMS:
        if algorithm not in _IDENTIFIERS:
            continue
        if algorithm not in selected:
            result[algorithm] = SKIPPED
        else:
            identifier = hashes.get((f'{view}rom', algorithm))
            if identifier is None:
                raise _Missing
            if identifier.value is not None:
                result[algorithm] = identifier.value
    result['components'] = {
        name: _digests(f'{view}rom/components/{name}', hashes, selected) for name in _names(template, 'components')
    }
    container: dict[str | int, SafeInfoProp] = {}
    recorded = {digest.view: digest for digest in hashes.values()}
    for name in _names(template, 'container'):
        checksum = recorded.get(f'{view}container/{name}')
        if checksum is None:
            raise _Missing
        container[name] = {'type': checksum.algorithm, 'value': checksum.value, 'valid': checksum.valid}
    result['container'] = container
    return result


def _render_report(value: SafeInfoProp, hashes: _Hashes, selected: frozenset[str] | None, view: str = '') -> SafeInfoProp:
    '''Return the report for a template with the selected hashes, or with empty hash sections if `selected` is None.'''
    if isinstance(value, list):
        return [_render_report(item, hashes, selected, f'{view}{index}/') for index, item in enumerate(value)]
    if not isinstance(value, dict):
        return value
    return {
        key: _render_report(item, hashes, selected, f'{view}{key}/') if key != 'hashes'
        else {} if selected is None else _render_section(item, view, hashes, selected)
        for key, item in value.items()
    }


def rom_info(
    cache: ROMDiskCache | None, settings: LoadSettings, load: Callable[[CachedROM, str | None], AbstractContextManager[ROM]], /, *,
    hashes: Iterable[str] | None,
) -> SafeInfoProp:
    '''Return the report of a ROM, which is only loaded if its metadata or one of the selected hashes is not cached.

       `load` is called as for cached_rom(), with the CachedROM as another
       argument, so that it can call CachedROM.indefinite(). `hashes` are the
       names of the selected hashes, or None to report empty hash mappings.'''
    selected = None if hashes is None else normalize_hash_names(hashes)
    algorithms = None if selected is None else frozenset(HASH_SELECTORS[name] for name in selected)

    with cached_rom(cache, settings, lambda fmt: load(cached, fmt), report=True) as cached:
        if cached.report is not None:
            try:
                return _render_report(cached.report, {(digest.view, digest.algorithm): digest for digest in cached.hashes}, algorithms)
            except _Missing:
                pass

        rom = cached.rom()
        report = rom.serializable_info_without_hashes() if selected is None else rom.serializable_info_with_hashes(selected)
        # A report without hashes MUST NOT replace one that says which views there are.
        if cache is not None and (selected is not None or cached.report is None):
            values: list[HashValue] = []
            with suppress(ValueError):
                cached.report = _split_report(report, None if selected is None else values)
                cached.add_hashes(values)
        return report


__all__: Final = ('rom_info',)
