# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the base parsed filename information classes.'''


from typing import Self

import pytest

lazy from frit.core.file.naming import REGISTRY


@pytest.mark.parametrize('name, fmt', (
    ('Legend of No-Intro, The (USA)', 'no-intro'),
    ('Legend of Redump, The (USA) (Disc 1)', 'redump'),
    ('Legend of TOSEC, The (1986)(Publisher)', 'tosec'),
))
def test_info_filename_format(name: str, fmt: str) -> None:
    '''NameInfo.info MUST include the matched name format ID under `filename_format` without adding it to the mapping itself.'''
    info = REGISTRY.parse_name(name, fmt)

    assert info is not None
    assert info.info['filename_format'] == fmt
    assert 'filename_format' not in info
    assert {k: v for k, v in info.info.items() if k != 'filename_format'} == dict(info)


def test_registry_mapping_and_duplicates() -> None:
    from frit.core.file.naming._base import NameInfoRegistry
    registry = NameInfoRegistry()
    fmt = REGISTRY['no-intro']
    assert len(registry) == 0
    registry.register(fmt)
    assert len(registry) == 1
    assert tuple(registry) == ('no-intro',)
    with pytest.raises(ValueError, match='Duplicate name format ID no-intro'):
        registry.register(fmt)
    assert registry['no-intro'] is fmt
    assert len(registry) == 1


def test_registry_init_and_cache() -> None:
    '''init() MUST load naming plugins, and the active parsers MUST be kept until parsers are registered or unregistered.'''
    from frit.core.file.naming._base import NameInfoRegistry
    from frit.core.plugin import PluginKind, PluginManager

    class RecordingManager(PluginManager):
        __slots__ = ('requests',)

        def __init__(self: Self) -> None:
            super().__init__()
            self.requests: list[tuple[PluginKind, ...]] = []

        def load_plugins(self: Self, *kinds: PluginKind) -> None:
            self.requests.append(kinds)
            super().load_plugins(*kinds)

    manager = RecordingManager()
    registry = NameInfoRegistry(plugin_manager=manager)
    owner = object()
    fmt = REGISTRY['no-intro']
    registry.register(fmt, owner=owner)

    registry.init()

    assert manager.requests == [(PluginKind.NAMING,)]
    active = registry._formats()
    assert tuple(active) == ('no-intro',)
    assert registry._formats() is active
    assert registry.unregister_owner(object()) == ()
    assert registry._formats() is active
    assert registry.unregister_owner(owner) == ('no-intro',)
    assert registry._formats() == {}
    registry.register(fmt, owner=owner)
    assert tuple(registry._formats()) == ('no-intro',)
    assert registry.parse_names('Example (USA)')[0].ID == 'no-intro'


def test_registry_generation() -> None:
    '''The generation MUST increase when parsers are registered or unregistered, and MUST NOT change otherwise.'''
    from frit.core.file.naming._base import NameInfoRegistry
    registry = NameInfoRegistry()
    owner = object()
    fmt = REGISTRY['no-intro']
    initial = registry.generation

    registry.register(fmt, owner=owner)
    registered = registry.generation
    assert registered > initial

    registry.init()
    assert tuple(registry) == ('no-intro',)
    assert registry.parse_names('Example (USA)')
    assert registry.detection_signature()
    assert registry.registrations(owner) == ('no-intro',)
    assert registry.unregister_owner(object()) == ()
    with pytest.raises(ValueError, match='Duplicate name format ID no-intro'):
        registry.register(fmt, owner=owner)
    assert registry.generation == registered

    assert registry.unregister_owner(owner) == ('no-intro',)
    assert registry.generation > registered


def test_explicit_format_parse_failure() -> None:
    assert REGISTRY.parse_name('example', 'missing-format') is None
    assert REGISTRY.parse_name('', 'no-intro') is None
    info = REGISTRY.parse_name('Example (USA)', 'no-intro')
    assert info is not None
    assert info.name == 'Example (USA)'


def test_regex_parser_requires_full_match() -> None:
    import re

    from frit.core.file.naming._base import NameInfo

    class _PrefixOnly(NameInfo, id='prefix-only', regex=re.compile(r'(?P<title>[A-Za-z]+)')):
        __slots__ = ()

    assert _PrefixOnly('Example')['title'] == 'Example'
    with pytest.raises(ValueError, match='Name does not match required format'):
        _PrefixOnly('Example trailing')
