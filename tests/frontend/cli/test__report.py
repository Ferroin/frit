# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the support for report commands.'''

from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

import frit.frontend.cli._report as report_module

from frit.core.types.exceptions import FRITException
from frit.core.types.format import FormatMatch
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.frontend.cli.util import get_config

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Any

    from frit.core.rom.base import ROM


def _options(root: Path) -> report_module.ScanOptions:
    '''Return scan options for the given root, with autopatching disabled.'''
    return report_module.ScanOptions(
        root=root,
        autopatch=False,
        skip_formats=(),
        skip_patch_formats=(),
        skip_container_formats=(),
        patch_limits=get_config().limits.patch.to_patch_limits(),
    )


def _fake_format(fmt_id: str, priority: int, fallback: bool = False) -> type[ROM]:
    '''Return a stand-in for a ROM format with the given ID and fallback flag, registered with the given priority.'''
    return cast('type[ROM]', SimpleNamespace(META=SimpleNamespace(id=fmt_id, fallback=fallback), priority=priority))


@pytest.mark.parametrize('results, expected_level, expected_ids', (
    ((), None, ()),
    ((('a', 1, False, FormatMatch.UNDETECTABLE),), None, ()),
    (
        (('a', 2, False, FormatMatch.FULL_MATCH), ('b', 1, False, FormatMatch.FULL_MATCH), ('c', 0, False, FormatMatch.STRUCTURE_MATCH)),
        FormatMatch.FULL_MATCH, ('b', 'a'),
    ),
    (
        (('a', 1, False, FormatMatch.POSSIBLE_MATCH), ('f', 0, True, FormatMatch.FULL_MATCH)),
        FormatMatch.POSSIBLE_MATCH, ('a',),
    ),
    (
        (('a', 1, False, FormatMatch.NO_MATCH), ('f', 0, True, FormatMatch.EXTENSION_MATCH)),
        FormatMatch.EXTENSION_MATCH, ('f',),
    ),
    (
        (('a', 1, False, FormatMatch.NO_MATCH), ('f', 0, True, FormatMatch.NO_MATCH)),
        FormatMatch.NO_MATCH, ('f', 'a'),
    ),
    ((('f', 0, True, FormatMatch.INVALID),), FormatMatch.INVALID, ('f',)),
))
def test_best_formats(
    results: tuple[tuple[str, int, bool, FormatMatch], ...],
    expected_level: FormatMatch | None,
    expected_ids: tuple[str, ...],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''The best formats MUST be those tied for the best match, ordered by priority, with fallbacks used as in autodetection.'''
    formats = {fmt_id: _fake_format(fmt_id, priority, fallback) for fmt_id, priority, fallback, _ in results}
    monkeypatch.setattr(report_module, 'FORMAT_REGISTRY', SimpleNamespace(priority=lambda x: x.priority))
    level, best = report_module.best_formats(tuple((formats[fmt_id], match) for fmt_id, _, _, match in results))

    assert level == expected_level
    assert tuple(f.META.id for f in best) == expected_ids


def test_load_rom_tries_formats(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Each format MUST be tried in order, and the first error MUST be raised if none can load the ROM.'''
    path = tmp_path / 'game.nes'
    path.write_bytes(get_test_data('240pee.nes').read_bytes())
    options = _options(tmp_path)
    first = FRITException('first')
    second = FRITException('second')

    def failing(error: FRITException) -> type[ROM]:
        class Failing:
            __slots__ = ()
            META = SimpleNamespace(id='failing')

            def __init__(self: Failing, *args: Any, **kwargs: Any) -> None:
                raise error

        return cast('type[ROM]', Failing)

    ines = cast('type[ROM]', FORMAT_REGISTRY['nintendo-entertainment-system-ines'])
    assert type(report_module.load_rom(path, (failing(first), ines), options)) is ines

    with pytest.raises(FRITException) as info:
        report_module.load_rom(path, (failing(first), failing(second)), options)

    assert info.value is first

    with pytest.raises(FRITException):
        report_module.load_rom(path, (), options)


def test_scan_path_ignores_undescribed(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''A ROM for which nothing is reported MUST be ignored.'''
    path = tmp_path / 'game.nes'
    path.write_bytes(get_test_data('240pee.nes').read_bytes())
    options = _options(tmp_path)

    def nothing(*args: Any) -> tuple[str, ...]:
        return ()

    def described(*args: Any) -> tuple[str, ...]:
        return ('described',)

    assert report_module.scan_path(path, options, FormatMatch.POSSIBLE_MATCH, nothing) == report_module.ScanResult(ignored=True)
    assert report_module.scan_path(path, options, FormatMatch.POSSIBLE_MATCH, described) == report_module.ScanResult(items=('described',))
