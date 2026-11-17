# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests that the built-in formats are registered completely and in a stable order.

`tests/data/builtin-formats.json` records the contents of the global format registries, including the order formats
were registered in, which decides how formats with equal priority are ordered during detection. It MUST only be
regenerated when built-in formats are intentionally added, removed, or reordered.
'''

from pathlib import Path
from typing import TYPE_CHECKING

lazy import importlib
lazy import json
lazy import pkgutil

import pytest

lazy from frit.core.registry import CONTAINER_REGISTRY, FORMAT_REGISTRY, PATCH_REGISTRY
lazy from frit.dat.formats import LIBRETRO_RDB_AVAILABLE
lazy from frit.dat.registry import DATABASE_REGISTRY

if TYPE_CHECKING:
    from typing import Any, Final

_SNAPSHOT: Final = Path(__file__).parents[1] / 'data' / 'builtin-formats.json'

#: Formats that are only registered when their optional dependencies or external tools are available.
_OPTIONAL: Final = frozenset({'libretro-rdb', 'rar', 'rar-libarchive', '7z-libarchive'})


def _registry(kind: str) -> Any:
    '''Return the global registry for a kind of format.'''
    return {'rom': FORMAT_REGISTRY, 'patch': PATCH_REGISTRY, 'container': CONTAINER_REGISTRY, 'dat': DATABASE_REGISTRY}[kind]


def _snapshot(registry: Any) -> dict[str, Any]:
    '''Describe the contents of a registry in the form used by the snapshot.'''
    return {
        'formats': list(registry.formats),
        'compound': {k: [f.META.id for f in v.formats] for k, v in registry.compound.items()},
        'aliases': [[a, i] for a, i in sorted(registry.aliases.items())],
        'detection_order': [f.META.id for f in registry._detection_order()],
        'extensions': {k: [f.META.id for f in v] for k, v in registry.extensions.items()},
    }


def _without_unavailable(expected: dict[str, Any], registry: Any) -> dict[str, Any]:
    '''Remove optional formats that are not registered, as their dependencies are not available, from a snapshot.'''
    missing = {x for x in _OPTIONAL if x not in registry.formats}
    return {
        'formats': [x for x in expected['formats'] if x not in missing],
        'compound': expected['compound'],
        'aliases': [x for x in expected['aliases'] if x[1] not in missing],
        'detection_order': [x for x in expected['detection_order'] if x not in missing],
        'extensions': {k: w for k, v in expected['extensions'].items() if (w := [x for x in v if x not in missing])},
    }


@pytest.mark.parametrize('kind', ('rom', 'patch', 'container', 'dat'))
def test_builtin_formats(kind: str) -> None:
    '''The global registries MUST hold exactly the built-in formats, registered in the recorded order.'''
    registry = _registry(kind)
    expected = _without_unavailable(json.loads(_SNAPSHOT.read_text(encoding='utf-8'))[kind], registry)

    assert _snapshot(registry) == expected


def _declared_formats(package: str) -> list[Any]:
    '''Return the formats listed in the FORMATS tuples of all modules in a package.'''
    ret: list[Any] = []

    for info in pkgutil.walk_packages(importlib.import_module(package).__path__, f'{package}.'):
        if info.name.endswith('libretro_rdb') and not LIBRETRO_RDB_AVAILABLE:
            continue

        ret.extend(getattr(importlib.import_module(info.name), 'FORMATS', ()))

    return ret


@pytest.mark.parametrize(('kind', 'packages'), (
    ('rom', ('frit.core.formats',)),
    ('patch', ('frit.core.file.patch',)),
    ('container', ('frit.core.file.container',)),
    ('dat', ('frit.dat.formats',)),
))
def test_declared_formats(kind: str, packages: tuple[str, ...]) -> None:
    '''Each built-in format MUST be listed in the FORMATS tuple of exactly one module.'''
    registry = _registry(kind)
    declared = [x for package in packages for x in _declared_formats(package)]

    assert len(declared) == len({id(x) for x in declared})
    assert {x.META.id for x in declared} == {*registry.formats, *registry.compound}
    assert all(registry[x.META.id] is x for x in declared)
