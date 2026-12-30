# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.frontend.mcp tool implementations.'''

import logging

from typing import TYPE_CHECKING, Any, NoReturn
lazy import base64
lazy import gc
lazy import hashlib
lazy import io
lazy import os
lazy import re
lazy import zipfile
lazy import zlib

lazy from pathlib import Path

import pytest

lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from frit.config import ConcurrencyConfig, Config
lazy from frit.core.file import DEFAULT_CHANGE_CHECK_INTERVAL, get_change_check_interval
lazy from frit.core.formats.atari.lynx import AtariLynxHeadered
lazy from frit.core.threads import get_max_threads, set_max_threads
lazy from frit.core.types.format import LiteAutodetectionRegistry
lazy from frit.frontend._common import workers as workers_module
lazy from frit.frontend.mcp import _dispatch as dispatch_module, _worker as worker_module
lazy from frit.frontend.mcp._worker import sanitize_paths
lazy from frit.frontend.mcp.tools import ToolState, create_tools
lazy from tests.core.file.patch.helpers import detection_only_format

from .helpers import IN_PROCESS

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator
    from multiprocessing.queues import Queue
    from threading import Barrier
    from typing import Self

    from frit.core.rom.base import ROM


def _lynx_rom_bytes() -> bytes:
    '''Create minimal synthetic Atari Lynx LNX ROM bytes.'''
    raw = bytearray(0x40)
    raw[0:0x4] = b'LYNX'
    raw[0x4:0x6] = (0x100).to_bytes(2, 'little')
    raw[0x6:0x8] = (0).to_bytes(2, 'little')
    raw[0x8:0xa] = (1).to_bytes(2, 'little')
    return bytes(raw) + bytes(0x100 * 256)


def _ips_patch_bytes() -> bytes:
    '''Create minimal synthetic IPS patch bytes.'''
    return b'PATCH\x00\x00\x02\x00\x02XYEOF'


def _zip_container_bytes() -> bytes:
    '''Create minimal synthetic ZIP archive bytes.'''
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as zf:
        zf.writestr('test.txt', b'test data')
    return buf.getvalue()


def test_sanitize_paths() -> None:
    '''Rewrite staged source paths while preserving metadata names and member paths.'''
    source = Path('/tmp/temporary/Mario')
    data = {
        'path': str(source),
        'sub': [{'path': str(source / 'game.rom')}, {'path': 'other.rom'}],
        'name': 'Super Mario World (USA)',
        'error': f'Could not open {source}',
    }
    sanitized = sanitize_paths(data, source, 'client/Mario')
    assert sanitized == {
        'path': 'Mario',
        'sub': [{'path': str(Path('Mario') / 'game.rom')}, {'path': 'other.rom'}],
        'name': 'Super Mario World (USA)',
        'error': 'Could not open Mario',
    }


def test_rom_format_list() -> None:
    '''rom_format_list MUST return supported ROM formats, including aliases if requested.'''
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    res_no_aliases = tools['rom_format_list'](aliases=False)['result']
    assert isinstance(res_no_aliases, list)
    assert 'atari-lynx-lnx' in res_no_aliases

    res_aliases = tools['rom_format_list'](aliases=True)['result']
    assert isinstance(res_aliases, list)
    assert len(res_aliases) >= len(res_no_aliases)


def test_format_info_preferred_extension(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The format information MUST show the configured extension instead of the one that the format prefers itself.'''
    from frit.core.registry import FORMAT_REGISTRY

    fmt = FORMAT_REGISTRY['nintendo-64-native']
    monkeypatch.setattr(FORMAT_REGISTRY._find(fmt), 'preferred_extension', '.other')
    info = create_tools(Config(version=1, concurrency=IN_PROCESS))['rom_format_info'](format_id='nintendo-64-native')['result']
    assert info['preferred_extension'] == '.other'
    assert sorted(info['output_extensions']) == ['.n64', '.z64']


def test_rom_format_info() -> None:
    '''rom_format_info MUST return metadata for valid format IDs and raise ToolError for invalid ones.'''
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    info = tools['rom_format_info'](format_id='atari-lynx-lnx')['result']
    assert isinstance(info, dict)
    assert info['id'] == 'atari-lynx-lnx'

    with pytest.raises(ToolError, match='is not a recognized ROM format ID'):
        tools['rom_format_info'](format_id='nonexistent_rom_format')


def test_rom_format_detect() -> None:
    '''rom_format_detect MUST detect valid ROM formats and honor exclusion filters.'''
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    rom_data = base64.b64encode(_lynx_rom_bytes()).decode('ascii')

    res = tools['rom_format_detect'](data=rom_data, filename='game.lnx')['result']
    assert 'atari-lynx-lnx' in res
    assert res['atari-lynx-lnx']['match'] == 'FULL_MATCH'

    res_filtered = tools['rom_format_detect'](
        data=rom_data,
        filename='game.lnx',
        exclude_rom_formats=['atari-lynx-lnx'],
    )['result']
    assert 'atari-lynx-lnx' not in res_filtered

    res_unknown = tools['rom_format_detect'](
        data=base64.b64encode(b'not a rom file').decode('ascii'),
        filename='unknown.bin',
    )['result']
    assert res_unknown == {}

    res_ignore_ext = tools['rom_format_detect'](
        data=rom_data,
        filename='game.dat',
        ignore_extensions=True,
    )['result']
    assert res_ignore_ext['atari-lynx-lnx']['match'] == 'STRUCTURE_MATCH'


def test_rom_info() -> None:
    '''rom_info MUST dump metadata with sanitized paths and reject invalid requests.'''
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    rom_data = base64.b64encode(_lynx_rom_bytes()).decode('ascii')

    res = tools['rom_info'](data=rom_data, filename='game.lnx')['result']
    assert isinstance(res, dict)
    assert res['path'] == 'game.lnx'

    res_explicit = tools['rom_info'](data=rom_data, filename='game.lnx', format='atari-lynx-lnx')['result']
    assert res_explicit['path'] == 'game.lnx'

    with pytest.raises(ToolError, match='is not a recognized ROM format ID'):
        tools['rom_info'](data=rom_data, filename='game.lnx', format='bogus_format')

    with pytest.raises(ToolError, match='Could not determine format'):
        tools['rom_info'](data=base64.b64encode(b'garbage').decode('ascii'), filename='game.bin', raw_fallback=False)


def test_rom_info_skip_hashes(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The skip option MUST bypass hashing while preserving the sanitized metadata.'''
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    args = {'data': base64.b64encode(_lynx_rom_bytes()).decode('ascii'), 'filename': 'game.lnx'}

    def fail(self: AtariLynxHeadered) -> None:
        pytest.fail('ROM hashes were accessed')

    with monkeypatch.context() as patch:
        patch.setattr(AtariLynxHeadered, 'hashes', property(fail))
        skipped = tools['rom_info'](**args, skip_hashes=True)['result']

    normal = tools['rom_info'](**args)['result']
    assert normal['hashes']
    assert skipped == normal | {'hashes': {}}
    assert tools['rom_info'](**args, skip_hashes=True)['result'] == skipped


@pytest.mark.parametrize(('configured', 'hashes', 'expected'), (
    (None, None, ('crc32', 'md5', 'sha1', 'sha256', 'ra_hash', 'lr_crc', 'libretro_derived_id')),
    (None, ['sha1', ' LR_CRC '], ('sha1', 'lr_crc')),
    (None, ['-sha256', '-ra_hash'], ('crc32', 'md5', 'sha1', 'lr_crc', 'libretro_derived_id')),
    (None, [], ()),
    (('md5',), None, ('md5',)),
    (('md5',), ['+crc32'], ('crc32', 'md5')),
    ((), ['default', '-md5'], ('crc32', 'sha1', 'sha256', 'ra_hash', 'lr_crc', 'libretro_derived_id')),
))
def test_rom_info_hashes(configured: tuple[str, ...] | None, hashes: list[str] | None, expected: tuple[str, ...]) -> None:
    '''The hashes argument MUST select the reported hashes, starting from the configured hashes.'''
    config = Config(version=1, concurrency=IN_PROCESS) if configured is None else Config(
        version=1, concurrency=IN_PROCESS, hashes=configured,
    )
    tools = create_tools(config)
    args = {'data': base64.b64encode(_lynx_rom_bytes()).decode('ascii'), 'filename': 'game.lnx'}
    full = create_tools(Config(version=1, concurrency=IN_PROCESS))['rom_info'](**args)['result']
    result = tools['rom_info'](**args, hashes=hashes)['result']
    expected_hashes = {name: full['hashes'][name] for name in ('crc32', 'md5', 'sha1', 'sha256') if name in expected} | {
        'retroachievements_hash': full['hashes']['retroachievements_hash'] if 'ra_hash' in expected else 'Skipped',
        'libretro_crc': full['hashes']['libretro_crc'] if 'lr_crc' in expected else 'Skipped',
        'libretro_derived_id': full['hashes']['libretro_derived_id'] if 'libretro_derived_id' in expected else 'Skipped',
        'components': {
            name: {k: v for k, v in digests.items() if k in expected} for name, digests in full['hashes']['components'].items()
        },
        'container': full['hashes']['container'],
    }
    assert full['hashes']['components']
    assert result == full | {'hashes': expected_hashes}


def test_rom_info_hashes_invalid() -> None:
    '''Unknown hash names MUST produce tool errors, and skip_hashes MUST take precedence over hashes.'''
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    args = {'data': base64.b64encode(_lynx_rom_bytes()).decode('ascii'), 'filename': 'game.lnx'}

    for hashes, name in ((['md5', 'bogus'], 'bogus'), (['md5,sha1'], 'md5,sha1'), (['md5', ''], ''), (['+-md5'], '-md5')):
        with pytest.raises(ToolError, match=f"Unknown hash names: '{re.escape(name)}'"):
            tools['rom_info'](**args, hashes=hashes)

    assert tools['rom_info'](**args, hashes=['md5'], skip_hashes=True)['result']['hashes'] == {}


class _FakeRegistry(dict[str, object]):
    '''Mapping standing in for a format registry, passing excluded format IDs through unchanged.'''
    __slots__ = ()

    def normalize_excluded(self: Self, ids: Iterable[str]) -> tuple[str, ...]:
        return tuple(ids)

    @property
    def aliases(self: Self) -> dict[str, str]:
        return {}


def test_rom_reuse(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Loaded ROMs MUST be reused for the same data, filename, and options, and only for those.'''
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    rom_data = base64.b64encode(_lynx_rom_bytes()).decode('ascii')
    loads: list[object] = []
    real = worker_module.FORMAT_REGISTRY['atari-lynx-lnx']

    def counting(path: Path, *, autopatch: bool, skip_container_formats: tuple[str, ...]) -> ROM:
        loads.append(path)
        return real(path, autopatch=autopatch, skip_container_formats=skip_container_formats)

    monkeypatch.setattr(worker_module, 'FORMAT_REGISTRY', _FakeRegistry({'atari-lynx-lnx': counting}))
    for _ in range(2):
        tools['rom_info'](data=rom_data, filename='game.lnx', format='atari-lynx-lnx')
    assert len(loads) == 1
    tools['rom_info'](data=rom_data, filename='game.lnx', format='atari-lynx-lnx', exclude_container_formats=['zip'])
    tools['rom_info'](data=rom_data, filename='other.lnx', format='atari-lynx-lnx')
    assert len(loads) == 3


def test_patch_format_list() -> None:
    '''patch_format_list MUST return supported patch formats.'''
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    res = tools['patch_format_list'](aliases=False)['result']
    assert 'ips' in res

    res_aliases = tools['patch_format_list'](aliases=True)['result']
    assert 'ips' in res_aliases


def test_patch_format_info() -> None:
    '''patch_format_info MUST return patch format metadata or raise ToolError.'''
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    info = tools['patch_format_info'](format_id='ips')['result']
    assert info['id'] == 'ips'

    with pytest.raises(ToolError, match='is not a recognized patch format ID'):
        tools['patch_format_info'](format_id='bogus_patch_format')


def test_patch_format_detect() -> None:
    '''patch_format_detect MUST detect patch formats and honor exclusion filters.'''
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    patch_data = base64.b64encode(_ips_patch_bytes()).decode('ascii')

    res = tools['patch_format_detect'](data=patch_data, filename='patch.ips')['result']
    assert 'ips' in res

    res_excluded = tools['patch_format_detect'](
        data=patch_data,
        filename='patch.ips',
        exclude_patch_formats=['ips'],
    )['result']
    assert 'ips' not in res_excluded

    res_ignore_ext = tools['patch_format_detect'](
        data=patch_data,
        filename='patch.dat',
        ignore_extensions=True,
    )['result']
    assert res_ignore_ext['ips']['match'] == 'STRUCTURE_MATCH'


def test_patch_info() -> None:
    '''patch_info MUST dump patch metadata and reject invalid formats.'''
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    patch_data = base64.b64encode(_ips_patch_bytes()).decode('ascii')

    res = tools['patch_info'](data=patch_data, filename='patch.ips')['result']
    assert isinstance(res, dict)
    assert res['name'] == 'patch.ips'
    assert res['format'] == 'IPS Patch'

    res_explicit = tools['patch_info'](data=patch_data, filename='patch.ips', format='ips')['result']
    assert res_explicit['name'] == 'patch.ips'
    assert res_explicit['format'] == 'IPS Patch'

    with pytest.raises(ToolError, match='is not a recognized patch format ID'):
        tools['patch_info'](data=patch_data, filename='patch.ips', format='bogus')

    with pytest.raises(ToolError, match='Could not determine format'):
        tools['patch_info'](data=base64.b64encode(b'not a patch').decode('ascii'), filename='bad.ips')


@pytest.mark.parametrize('fmt', (None, 'detect'))
def test_patch_info_detection_only(fmt: str | None, monkeypatch: pytest.MonkeyPatch) -> None:
    '''patch_info MUST reject patches in formats that can only be detected.'''
    registry: LiteAutodetectionRegistry[Any] = LiteAutodetectionRegistry(plugin_manager=None)
    registry.register(detection_only_format())
    monkeypatch.setattr(worker_module, 'PATCH_REGISTRY', registry)
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    patch_data = base64.b64encode(b'patch').decode('ascii')

    with pytest.raises(ToolError, match='Detection-only patch files can be detected but not read'):
        tools['patch_info'](data=patch_data, filename='patch.det', format=fmt)


def test_patch_info_limits() -> None:
    '''patch_info MUST enforce the configured `limits.patch` resource limits.'''
    config = Config.model_validate({'version': 1, 'concurrency': {'workers': 0}, 'limits': {'patch': {'max-patch-size': 1}}})
    tools = create_tools(config)
    patch_data = base64.b64encode(_ips_patch_bytes()).decode('ascii')

    with pytest.raises(ToolError, match='exceeds configured resource budget'):
        tools['patch_info'](data=patch_data, filename='patch.ips')

    with pytest.raises(ToolError, match='exceeds configured resource budget'):
        tools['patch_info'](data=patch_data, filename='patch.ips', format='ips')


def test_container_format_list() -> None:
    '''container_format_list MUST return supported container formats.'''
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    res = tools['container_format_list'](aliases=False)['result']
    assert 'zip' in res

    res_aliases = tools['container_format_list'](aliases=True)['result']
    assert 'zip' in res_aliases


def test_container_format_info() -> None:
    '''container_format_info MUST return container format metadata or raise ToolError.'''
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    info = tools['container_format_info'](format_id='zip')['result']
    assert info['id'] == 'zip'

    with pytest.raises(ToolError, match='is not a recognized container format ID'):
        tools['container_format_info'](format_id='bogus_container_format')


def test_container_format_detect() -> None:
    '''container_format_detect MUST detect container formats and honor exclusion filters.'''
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    container_data = base64.b64encode(_zip_container_bytes()).decode('ascii')

    res = tools['container_format_detect'](data=container_data, filename='test.zip')['result']
    assert 'zip' in res

    res_excluded = tools['container_format_detect'](
        data=container_data,
        filename='test.zip',
        exclude_container_formats=['zip'],
    )['result']
    assert 'zip' not in res_excluded

    res_ignore_ext = tools['container_format_detect'](
        data=container_data,
        filename='test.dat',
        ignore_extensions=True,
    )['result']
    assert res_ignore_ext['zip']['match'] == 'STRUCTURE_MATCH'


def test_container_info() -> None:
    '''container_info MUST dump container metadata and reject invalid formats.'''
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    container_data = base64.b64encode(_zip_container_bytes()).decode('ascii')

    res = tools['container_info'](data=container_data, filename='test.zip')['result']
    assert isinstance(res, dict)
    assert res['path'] == 'test.zip'
    assert res['format'] == 'zip'

    res_explicit = tools['container_info'](data=container_data, filename='test.zip', format='zip')['result']
    assert res_explicit['path'] == 'test.zip'
    assert res_explicit['format'] == 'zip'

    with pytest.raises(ToolError, match='is not a recognized container format ID'):
        tools['container_info'](data=container_data, filename='test.zip', format='bogus')

    with pytest.raises(ToolError, match='Could not determine format'):
        tools['container_info'](data=base64.b64encode(b'not a container').decode('ascii'), filename='bad.unknown')

    with pytest.raises(ToolError, match='Parsing bad.zip as zip container failed'):
        tools['container_info'](data=base64.b64encode(b'not a container').decode('ascii'), filename='bad.zip')


def test_tool_error_handling(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Tools MUST handle OSError, FRITException, and ambiguous detection results gracefully.'''
    from frit.core.file.container import REGISTRY as C_REG
    from frit.core.file.patch import REGISTRY as P_REG
    from frit.core.registry import FORMAT_REGISTRY as R_REG
    from frit.core.types.exceptions import FRITException
    from frit.core.types.format import FormatMatch

    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    dummy_b64 = base64.b64encode(b'dummy data').decode('ascii')

    # rom_format_detect OSError
    monkeypatch.setattr(type(R_REG), 'detect_format', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('disk read error')))
    with pytest.raises(ToolError, match='Failed to open file'):
        tools['rom_format_detect'](data=dummy_b64, filename='game.rom')

    # rom_info explicit format errors
    fmt_mock = R_REG['atari-lynx-lnx']
    monkeypatch.setattr(fmt_mock, '__init__', lambda *args, **kwargs: (_ for _ in ()).throw(FRITException('parse error')))
    with pytest.raises(ToolError, match='Parsing game.lnx as atari-lynx-lnx ROM failed'):
        tools['rom_info'](data=dummy_b64, filename='game.lnx', format='atari-lynx-lnx')

    monkeypatch.setattr(fmt_mock, '__init__', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('read error')))
    with pytest.raises(ToolError, match='Failed to open file'):
        tools['rom_info'](data=dummy_b64, filename='game.lnx', format='atari-lynx-lnx')

    # rom_info autodetection errors
    monkeypatch.setattr(type(R_REG), 'detect_format', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('io error')))
    with pytest.raises(ToolError, match='Failed to open file'):
        tools['rom_info'](data=dummy_b64, filename='game.rom')

    monkeypatch.setattr(type(R_REG), 'detect_format', lambda *args, **kwargs: [(fmt_mock, FormatMatch.FULL_MATCH)])
    monkeypatch.setattr(fmt_mock, '__init__', lambda *args, **kwargs: (_ for _ in ()).throw(FRITException('parse err')))
    with pytest.raises(ToolError, match='Parsing game.rom as atari-lynx-lnx ROM failed'):
        tools['rom_info'](data=dummy_b64, filename='game.rom')

    monkeypatch.setattr(fmt_mock, '__init__', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('io err')))
    with pytest.raises(ToolError, match='Failed to open file'):
        tools['rom_info'](data=dummy_b64, filename='game.rom')

    monkeypatch.setattr(type(R_REG), 'detect_format', lambda *args, **kwargs: [
        (fmt_mock, FormatMatch.FULL_MATCH),
        (fmt_mock, FormatMatch.FULL_MATCH),
    ])
    with pytest.raises(ToolError, match='Multiple ROM formats detected'):
        tools['rom_info'](data=dummy_b64, filename='game.rom')

    # patch_format_detect OSError
    monkeypatch.setattr(type(P_REG), 'detect_format', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('patch io err')))
    with pytest.raises(ToolError, match='Failed to open file'):
        tools['patch_format_detect'](data=dummy_b64, filename='patch.ips')

    # patch_info explicit errors
    p_mock = P_REG['ips']
    monkeypatch.setattr(p_mock, '__init__', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('p io')))
    with pytest.raises(ToolError, match='Failed to open file'):
        tools['patch_info'](data=dummy_b64, filename='patch.ips', format='ips')

    monkeypatch.setattr(p_mock, '__init__', lambda *args, **kwargs: (_ for _ in ()).throw(ValueError('bad patch')))
    with pytest.raises(ToolError, match='Parsing patch.ips as ips patch failed'):
        tools['patch_info'](data=dummy_b64, filename='patch.ips', format='ips')

    # patch_info autodetect errors
    monkeypatch.setattr(type(P_REG), 'detect_format', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('autodetect err')))
    with pytest.raises(ToolError, match='Failed to open file'):
        tools['patch_info'](data=dummy_b64, filename='patch.ips')

    monkeypatch.setattr(type(P_REG), 'detect_format', lambda *args, **kwargs: [(p_mock, FormatMatch.FULL_MATCH)])
    monkeypatch.setattr(p_mock, '__init__', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('p io 2')))
    with pytest.raises(ToolError, match='Failed to open file'):
        tools['patch_info'](data=dummy_b64, filename='patch.ips')

    monkeypatch.setattr(p_mock, '__init__', lambda *args, **kwargs: (_ for _ in ()).throw(ValueError('p val 2')))
    with pytest.raises(ToolError, match='Parsing patch.ips as ips patch failed'):
        tools['patch_info'](data=dummy_b64, filename='patch.ips')

    monkeypatch.setattr(type(P_REG), 'detect_format', lambda *args, **kwargs: [
        (p_mock, FormatMatch.FULL_MATCH),
        (p_mock, FormatMatch.FULL_MATCH),
    ])
    with pytest.raises(ToolError, match='Multiple patch formats detected'):
        tools['patch_info'](data=dummy_b64, filename='patch.ips')

    # container_format_detect OSError
    monkeypatch.setattr(type(C_REG), 'detect_format', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('c detect err')))
    with pytest.raises(ToolError, match='Failed to open file'):
        tools['container_format_detect'](data=dummy_b64, filename='cont.zip')

    # container_info explicit errors
    c_mock = C_REG['zip']
    monkeypatch.setattr(c_mock, 'check_structure', lambda path: False)
    with pytest.raises(ToolError, match='Parsing cont.zip as zip container failed'):
        tools['container_info'](data=dummy_b64, filename='cont.zip', format='zip')

    monkeypatch.setattr(c_mock, 'check_structure', lambda path: (_ for _ in ()).throw(RuntimeError('struct crash')))
    with pytest.raises(ToolError, match='Parsing cont.zip as zip container failed'):
        tools['container_info'](data=dummy_b64, filename='cont.zip', format='zip')

    # container_info autodetect errors
    monkeypatch.setattr(type(C_REG), 'detect_format', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('c auto err')))
    with pytest.raises(ToolError, match='Failed to open file'):
        tools['container_info'](data=dummy_b64, filename='cont.zip')

    monkeypatch.setattr(type(C_REG), 'detect_format', lambda *args, **kwargs: [(c_mock, FormatMatch.FULL_MATCH)])
    monkeypatch.setattr(c_mock, 'check_structure', lambda path: (_ for _ in ()).throw(RuntimeError('crash')))
    with pytest.raises(ToolError, match='Parsing cont.zip as zip container failed'):
        tools['container_info'](data=dummy_b64, filename='cont.zip')

    monkeypatch.setattr(type(C_REG), 'detect_format', lambda *args, **kwargs: [
        (c_mock, FormatMatch.FULL_MATCH),
        (c_mock, FormatMatch.FULL_MATCH),
    ])
    with pytest.raises(ToolError, match='Multiple container formats detected'):
        tools['container_info'](data=dummy_b64, filename='cont.zip')


def test_readers_from_config() -> None:
    '''`create_tools` MUST apply `concurrency.readers` and `cache.file-check-interval`, using their defaults when unset.'''
    try:
        create_tools(Config.model_validate({'version': 1, 'concurrency': {'workers': 0, 'readers': 2}, 'cache': {'file-check-interval': 25}}))
        assert get_max_threads() == 2
        assert get_change_check_interval() == 0.025

        create_tools(Config.model_validate({'version': 1, 'concurrency': {'workers': 0}}))
        assert get_max_threads() == ConcurrencyConfig().reader_threads
        assert get_change_check_interval() == DEFAULT_CHANGE_CHECK_INTERVAL
    finally:
        set_max_threads(None)


def _sample_rom_and_dat_bytes() -> tuple[bytes, bytes]:
    '''Create a small Atari Lynx ROM and a matching Logiqx XML DAT.'''
    rom_data = _lynx_rom_bytes()
    crc = f'{zlib.crc32(rom_data) & 0xFFFF_FFFF:08x}'
    md5 = hashlib.md5(rom_data).hexdigest()  # nosec B324
    sha1 = hashlib.sha1(rom_data).hexdigest()  # nosec B324
    sha256 = hashlib.sha256(rom_data).hexdigest()
    dat_xml = (
        '<?xml version="1.0"?>\n'
        '<datafile>\n'
        '  <header>\n'
        '    <name>Test System</name>\n'
        '    <description>Test DAT</description>\n'
        '    <version>2026-01-01</version>\n'
        '  </header>\n'
        '  <game name="Sample Game">\n'
        '    <description>Sample Game (Test)</description>\n'
        f'    <rom name="sample.lnx" size="{len(rom_data)}" crc="{crc}" md5="{md5}" sha1="{sha1}" sha256="{sha256}"/>\n'
        '  </game>\n'
        '</datafile>\n'
    ).encode('utf-8')
    return rom_data, dat_xml


def test_dat_format_list() -> None:
    '''dat_format_list MUST return supported DAT formats, including aliases if requested.'''
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    res_no_aliases = tools['dat_format_list'](aliases=False)['result']
    res_aliases = tools['dat_format_list'](aliases=True)['result']
    assert 'logiqx-xml' in res_no_aliases
    assert len(res_aliases) >= len(res_no_aliases)


def test_dat_format_info() -> None:
    '''dat_format_info MUST return format metadata or raise ToolError for unknown IDs.'''
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    info = tools['dat_format_info'](format_id='logiqx-xml')['result']
    assert info['id'] == 'logiqx-xml'

    with pytest.raises(ToolError, match='is not a recognized DAT format ID'):
        tools['dat_format_info'](format_id='not_a_real_dat_format')


def test_dat_format_detect(monkeypatch: pytest.MonkeyPatch) -> None:
    '''dat_format_detect MUST detect DAT formats and handle options and errors.'''
    from frit.core.dat.registry import DATABASE_REGISTRY
    from frit.core.registry import FormatMatch

    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    _, dat_bytes = _sample_rom_and_dat_bytes()
    dat_b64 = base64.b64encode(dat_bytes).decode('ascii')

    detected = tools['dat_format_detect'](data=dat_b64, filename='test.dat')['result']
    assert 'logiqx-xml' in detected

    all_res = tools['dat_format_detect'](
        data=dat_b64,
        filename='test.dat',
        formats=['logiqx-xml'],
        include_all=True,
        ignore_extensions=True,
    )['result']
    assert 'logiqx-xml' in all_res

    excluded = tools['dat_format_detect'](
        data=dat_b64,
        filename='test.dat',
        exclude_dat_formats=['logiqx-xml'],
    )['result']
    assert 'logiqx-xml' not in excluded

    monkeypatch.setattr(type(DATABASE_REGISTRY), 'detect_format', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('dat io err')))
    with pytest.raises(ToolError, match='Failed to open file'):
        tools['dat_format_detect'](data=dat_b64, filename='test.dat')

    _ = FormatMatch


def test_dat_info(monkeypatch: pytest.MonkeyPatch) -> None:
    '''dat_info MUST dump DAT metadata, sanitize paths, and handle all error branches.'''
    from frit.core.dat.registry import DATABASE_REGISTRY
    from frit.core.registry import FormatMatch

    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    _, dat_bytes = _sample_rom_and_dat_bytes()
    dat_b64 = base64.b64encode(dat_bytes).decode('ascii')
    bad_b64 = base64.b64encode(b'not a dat').decode('ascii')

    auto_info = tools['dat_info'](data=dat_b64, filename='test.dat')['result']
    assert auto_info['name'] == 'Test System'
    assert auto_info['path'] == 'test.dat'

    explicit_info = tools['dat_info'](data=dat_b64, filename='test.dat', format='logiqx-xml')['result']
    assert explicit_info['name'] == 'Test System'

    nes_data = base64.b64encode(dat_bytes.replace(b'Test System', b'Nintendo - NES')).decode('ascii')
    nes_info = tools['dat_info'](data=nes_data, filename='NES', format='logiqx-xml')['result']
    assert nes_info['name'] == 'Nintendo - NES'
    assert nes_info['path'] == 'NES'

    with pytest.raises(ToolError, match='is not a recognized DAT format ID'):
        tools['dat_info'](data=dat_b64, filename='test.dat', format='bogus')

    with pytest.raises(ToolError, match='Parsing bad.dat as logiqx-xml DAT failed'):
        tools['dat_info'](data=bad_b64, filename='bad.dat', format='logiqx-xml')

    with pytest.raises(ToolError, match='Could not determine format'):
        tools['dat_info'](data=bad_b64, filename='bad.dat')

    d_cls = DATABASE_REGISTRY['logiqx-xml']
    monkeypatch.setattr(d_cls, '__init__', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('d io')))
    with pytest.raises(ToolError, match='Failed to open file'):
        tools['dat_info'](data=dat_b64, filename='test.dat', format='logiqx-xml')

    monkeypatch.setattr(type(DATABASE_REGISTRY), 'detect_format', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('d auto err')))
    with pytest.raises(ToolError, match='Failed to open file'):
        tools['dat_info'](data=dat_b64, filename='test.dat')

    monkeypatch.setattr(type(DATABASE_REGISTRY), 'detect_format', lambda *args, **kwargs: [(d_cls, FormatMatch.FULL_MATCH)])
    with pytest.raises(ToolError, match='Failed to open file'):
        tools['dat_info'](data=dat_b64, filename='test.dat')

    monkeypatch.setattr(d_cls, '__init__', lambda *args, **kwargs: (_ for _ in ()).throw(ValueError('bad d')))
    with pytest.raises(ToolError, match='Parsing test.dat as logiqx-xml DAT failed'):
        tools['dat_info'](data=dat_b64, filename='test.dat')

    monkeypatch.setattr(type(DATABASE_REGISTRY), 'detect_format', lambda *args, **kwargs: [
        (d_cls, FormatMatch.FULL_MATCH),
        (d_cls, FormatMatch.FULL_MATCH),
    ])
    with pytest.raises(ToolError, match='Multiple DAT formats detected'):
        tools['dat_info'](data=dat_b64, filename='test.dat')


def test_dat_match_custom_and_configured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''dat_match MUST support both custom submitted DATs and the configured dats path.'''
    from frit.core.dat.collection import DatabaseCollection, ScanError

    rom_bytes, dat_bytes = _sample_rom_and_dat_bytes()
    rom_b64 = base64.b64encode(rom_bytes).decode('ascii')
    other_rom = bytearray(rom_bytes)
    other_rom[-1] ^= 0xFF
    other_rom_b64 = base64.b64encode(bytes(other_rom)).decode('ascii')
    dat_b64 = base64.b64encode(dat_bytes).decode('ascii')

    tools_no_dats = create_tools(Config(version=1, concurrency=IN_PROCESS))

    # Custom DAT match
    res = tools_no_dats['dat_match'](
        data=rom_b64,
        filename='sample.lnx',
        dat_data=dat_b64,
        dat_filename='custom.dat',
        dat_formats=['logiqx-xml'],
        min_match='exact',
    )['result']
    assert res['matched'] is True
    assert len(res['matches']) == 1
    assert res['matches'][0]['entry'] == 'Sample Game'
    assert res['errors'] == []

    rom_path = tmp_path / 'sample.lnx'
    rom_path.write_bytes(rom_bytes)
    dat_path = tmp_path / 'custom.dat'
    dat_path.write_bytes(dat_bytes)
    assert tools_no_dats['dat_match'](
        file_path=str(rom_path), dat_path=str(dat_path), dat_formats=['logiqx-xml'], min_match='exact',
    )['result'] == res

    # Custom DAT no match
    no_match = tools_no_dats['dat_match'](
        data=other_rom_b64,
        filename='other.lnx',
        dat_data=dat_b64,
        dat_filename='custom.dat',
    )['result']
    assert no_match['matched'] is False
    assert no_match['matches'] == []

    # Partial custom DAT arguments
    with pytest.raises(ToolError, match='Both dat_data and dat_filename must be specified'):
        tools_no_dats['dat_match'](data=rom_b64, filename='sample.lnx', dat_data=dat_b64)
    with pytest.raises(ToolError, match='Both dat_data and dat_filename must be specified'):
        tools_no_dats['dat_match'](data=rom_b64, filename='sample.lnx', dat_filename='custom.dat')

    # Invalid minimum match kind
    with pytest.raises(ToolError, match='is not a recognized match kind'):
        tools_no_dats['dat_match'](
            data=rom_b64,
            filename='sample.lnx',
            dat_data=dat_b64,
            dat_filename='custom.dat',
            min_match='bogus',
        )

    # Missing config.dats
    with pytest.raises(ToolError, match='No DAT file specified and no default `dats` path configured'):
        tools_no_dats['dat_match'](data=rom_b64, filename='sample.lnx')

    # Nonexistent config.dats
    missing_dats = tmp_path / 'missing_dats'
    tools_missing = create_tools(Config.model_validate({'version': 1, 'concurrency': {'workers': 0}, 'dats': str(missing_dats)}))
    with pytest.raises(ToolError, match='does not exist'):
        tools_missing['dat_match'](data=rom_b64, filename='sample.lnx')

    # Valid config.dats directory
    dats_dir = tmp_path / 'dats'
    dats_dir.mkdir()
    (dats_dir / 'test.dat').write_bytes(dat_bytes)
    tools_with_dats = create_tools(Config.model_validate({'version': 1, 'concurrency': {'workers': 0}, 'dats': str(dats_dir)}))

    cfg_res = tools_with_dats['dat_match'](
        data=rom_b64,
        filename='sample.lnx',
        exclude_dat_formats=[],
        exclude_container_formats=[],
    )['result']
    assert cfg_res['matched'] is True
    assert len(cfg_res['matches']) == 1

    # Unreadable config.dats
    monkeypatch.setattr(os, 'access', lambda path, mode: False)
    with pytest.raises(ToolError, match='is not readable'):
        tools_with_dats['dat_match'](data=rom_b64, filename='sample.lnx')
    monkeypatch.undo()

    # ScanError path sanitization for custom DAT
    def scan_failure(_cls: type[DatabaseCollection], path: Path, **_kwargs: object) -> DatabaseCollection:
        return DatabaseCollection((), errors=(ScanError(path=path, error=ValueError(f'bad entry in {path}')),))

    monkeypatch.setattr(DatabaseCollection, 'scan', classmethod(scan_failure))
    err_res = tools_no_dats['dat_match'](
        data=rom_b64,
        filename='sample.lnx',
        dat_data=dat_b64,
        dat_filename='custom.dat',
    )['result']
    assert err_res['errors'][0] == {'path': 'custom.dat', 'error': 'bad entry in custom.dat'}

    # DatabaseCollection.scan failure
    monkeypatch.setattr(DatabaseCollection, 'scan', classmethod(lambda cls, *args, **kwargs: (_ for _ in ()).throw(OSError('scan fail'))))
    with pytest.raises(ToolError, match='Failed to load DATs from custom.dat'):
        tools_no_dats['dat_match'](
            data=rom_b64,
            filename='sample.lnx',
            dat_data=dat_b64,
            dat_filename='custom.dat',
        )


def test_dat_match_disk_cache(tmp_path: Path, cache_home: Path) -> None:
    '''dat_match MUST cache DATs from the configured dats path on disk, and MUST NOT cache submitted DATs.'''
    from frit.core.dat.diskcache import DiskCache

    rom_bytes, dat_bytes = _sample_rom_and_dat_bytes()
    rom_b64 = base64.b64encode(rom_bytes).decode('ascii')
    dat_b64 = base64.b64encode(dat_bytes).decode('ascii')
    dats_dir = tmp_path / 'dats'
    dats_dir.mkdir()
    (dats_dir / 'test.dat').write_bytes(dat_bytes)
    cache_dir = tmp_path / 'cache'
    config = Config.model_validate({
        'version': 1, 'concurrency': {'workers': 0}, 'dats': str(dats_dir), 'cache': {'path': str(cache_dir), 'dat': {'mem-entries': 2}},
    })
    tools = create_tools(config)

    submitted = tools['dat_match'](data=rom_b64, filename='sample.lnx', dat_data=dat_b64, dat_filename='custom.dat')['result']
    assert submitted['matched'] is True
    assert DiskCache(cache_dir / 'dat-v1').stat().entries == 0

    first = tools['dat_match'](data=rom_b64, filename='sample.lnx')['result']
    second = tools['dat_match'](data=rom_b64, filename='sample.lnx')['result']
    assert first == second
    assert first['matched'] is True
    assert DiskCache(cache_dir / 'dat-v1').stat().entries == 1
    assert not (cache_home / 'dat-v1').exists()


def test_dat_match_runs_concurrently(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Concurrent dat_match calls MUST NOT wait for each other, as the threads they use are shared through reserve_threads().'''
    from threading import Barrier, BrokenBarrierError, Thread

    from frit.core.dat.collection import DatabaseCollection

    rom_bytes, dat_bytes = _sample_rom_and_dat_bytes()
    rom_b64 = base64.b64encode(rom_bytes).decode('ascii')
    dat_b64 = base64.b64encode(dat_bytes).decode('ascii')
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    barrier = Barrier(2, timeout=5.0)
    scan = DatabaseCollection.scan

    def scan_together(*args: Any, **kwargs: Any) -> DatabaseCollection:
        # Each call waits here until the other one arrives, which never happens if the calls are serialized.
        barrier.wait()
        return scan(*args, **kwargs)

    monkeypatch.setattr(DatabaseCollection, 'scan', staticmethod(scan_together))
    results: list[bool] = []
    errors: list[BaseException] = []

    def call() -> None:
        try:
            result = tools['dat_match'](data=rom_b64, filename='sample.lnx', dat_data=dat_b64, dat_filename='custom.dat')
            results.append(result['result']['matched'])
        except (BrokenBarrierError, ToolError) as exc:
            errors.append(exc)

    threads = [Thread(target=call) for _ in range(2)]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join(timeout=10.0)

    assert errors == []
    assert results == [True, True]


def test_rom_format_detect_exclusions_normalized(caplog: pytest.LogCaptureFixture) -> None:
    '''Excluded format IDs from tool calls and the configuration MUST be matched ignoring case, with unknown IDs warned about.'''
    caplog.set_level(logging.WARNING)
    rom_data = base64.b64encode(_lynx_rom_bytes()).decode('ascii')
    configured = create_tools(Config.model_validate({
        'version': 1, 'concurrency': {'workers': 0}, 'exclude-formats': {'rom': ['ATARI-LYNX-LNX', 'bogus']},
    }))

    assert 'atari-lynx-lnx' not in configured['rom_format_detect'](data=rom_data, filename='game.lnx')['result']
    assert 'atari-lynx-lnx' in configured['rom_format_detect'](data=rom_data, filename='game.lnx', exclude_rom_formats=[])['result']

    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    res = tools['rom_format_detect'](data=rom_data, filename='game.lnx', exclude_rom_formats=['Atari-Lynx-LNX', 'other'])['result']

    assert 'atari-lynx-lnx' not in res
    assert [r.getMessage() for r in caplog.records if r.levelname == 'WARNING'] == [
        'Ignoring unknown excluded rom format IDs: bogus',
        'Ignoring unknown excluded rom format IDs: other',
    ]


def test_submission_cache_size_zero(cache_home: Path) -> None:
    '''Tool calls MUST work when mcp.submission-cache.max-entries is 0, deleting the submission only after use.'''
    rom_data = base64.b64encode(_lynx_rom_bytes()).decode('ascii')
    tools = create_tools(Config.model_validate({'version': 1, 'concurrency': {'workers': 0}, 'mcp': {'submission-cache': {'max-entries': 0}}}))

    detected = tools['rom_format_detect'](data=rom_data, filename='game.lnx')['result']
    assert 'atari-lynx-lnx' in detected

    dumped = tools['rom_info'](data=rom_data, filename='game.lnx')['result']
    assert dumped['format'] == 'Atari Lynx Cartridge Dump with LNX Header'
    assert not [x for x in (cache_home / 'mcp-submission').iterdir() if x.is_dir()]


def test_submission_cache_location(cache_home: Path, tmp_path: Path) -> None:
    '''Submissions MUST be stored in the `mcp-submission` subdirectory of `cache.path`, or in `mcp.submission-cache.path`.'''
    rom_data = base64.b64encode(_lynx_rom_bytes()).decode('ascii')
    create_tools(Config(version=1, concurrency=IN_PROCESS))['rom_format_detect'](data=rom_data, filename='game.lnx')
    assert [x.name for x in (cache_home / 'mcp-submission').iterdir() if x.is_dir()] != []

    custom = tmp_path / 'custom'
    tools = create_tools(Config.model_validate({'version': 1, 'concurrency': {'workers': 0}, 'mcp': {'submission-cache': {'path': str(custom)}}}))
    tools['rom_format_detect'](data=rom_data, filename='game.lnx')
    assert [x / 'game.lnx' for x in custom.iterdir() if x.is_dir()][0].read_bytes() == _lynx_rom_bytes()


def test_max_submission_size() -> None:
    '''Files larger than mcp.max-submission-size MUST be rejected before they are decoded.'''
    rom_data = base64.b64encode(_lynx_rom_bytes()).decode('ascii')
    limit = len(_lynx_rom_bytes()) - 1
    tools = create_tools(Config.model_validate({'version': 1, 'concurrency': {'workers': 0}, 'mcp': {'max-submission-size': limit}}))

    with pytest.raises(ToolError, match=f'more than the limit of {limit} bytes'):
        tools['rom_format_detect'](data=rom_data, filename='game.lnx')

    tools = create_tools(Config.model_validate({'version': 1, 'concurrency': {'workers': 0}, 'mcp': {'max-submission-size': limit + 1}}))
    assert 'atari-lynx-lnx' in tools['rom_format_detect'](data=rom_data, filename='game.lnx')['result']


class _FakeFuture:
    __slots__ = ('__error', '__value')

    def __init__(self: Self, value: object = None, error: BaseException | None = None) -> None:
        self.__value = value
        self.__error = error

    def result(self: Self) -> object:
        if self.__error is not None:
            raise self.__error
        return self.__value

    def cancel(self: Self) -> bool:
        return False

    def add_done_callback(self: Self, function: Callable[[Any], object]) -> None:
        # The result is known from the start.
        function(self)


@pytest.fixture
def root_logger() -> Iterator[logging.Logger]:
    '''Restore the handlers and level of the root logger after a test.'''
    root = logging.getLogger()
    handlers = tuple(root.handlers)
    level = root.level

    try:
        yield root
    finally:
        for handler in tuple(root.handlers):
            root.removeHandler(handler)

        for handler in handlers:
            root.addHandler(handler)

        root.setLevel(level)


def test_initialize(monkeypatch: pytest.MonkeyPatch, root_logger: logging.Logger) -> None:
    '''initialize() MUST load plugins, apply core settings, and install tools and log forwarding.'''
    import multiprocessing

    from logging.handlers import QueueHandler

    config = Config.model_validate({
        'version': 1,
        'concurrency': {'readers': 3},
        'cache': {'file-check-interval': 25},
        'temp-files': {'compression-level': 5, 'max-memory-size': '1MiB'},
    })
    loaded: list[Config] = []
    threads: list[int | None] = []
    intervals: list[float] = []
    monkeypatch.setattr(dispatch_module, 'load_plugin_modules', loaded.append)
    monkeypatch.setattr(workers_module, 'set_max_threads', threads.append)
    monkeypatch.setattr(workers_module, 'set_change_check_interval', intervals.append)
    levels: list[int] = []
    sizes: list[int] = []
    monkeypatch.setattr(workers_module, 'set_compression_level', levels.append)
    monkeypatch.setattr(workers_module, 'set_max_memory_size', sizes.append)
    monkeypatch.setattr(dispatch_module, '_WORKER_TOOLS', None)
    queue = multiprocessing.get_context().Queue()
    root_logger.addHandler(logging.NullHandler())

    # Capturing warnings applies to the whole process, which is that of the tests here.
    monkeypatch.setattr('frit.frontend._common.workers.enable_warning_capture', lambda: None)
    dispatch_module._initialize_worker(config, queue, logging.WARNING)

    assert loaded == [config]
    assert threads == [3]
    assert intervals == [0.025]
    assert levels == [5]
    assert sizes == [1 << 20]
    assert root_logger.level == logging.WARNING
    assert [type(x) for x in root_logger.handlers] == [QueueHandler]
    assert dispatch_module._call_tool('rom_format_list', (), {})['result']

    logging.getLogger('frit.test').warning('forwarded')
    logging.getLogger('frit.test').info('dropped')
    assert queue.get(timeout=5).getMessage() == 'forwarded'
    logging.getLogger('frit.test').warning('last')
    assert queue.get(timeout=5).getMessage() == 'last'

    queue.close()
    queue.join_thread()


def test_call_uninitialized(monkeypatch: pytest.MonkeyPatch) -> None:
    '''call() MUST refuse to run tools in a process that was not initialized.'''
    monkeypatch.setattr(dispatch_module, '_WORKER_TOOLS', None)

    with pytest.raises(RuntimeError, match='not initialized'):
        dispatch_module._call_tool('features', (), {})


class _FakeExecutor:
    '''Stands in for ProcessPoolExecutor, running work in the test process and recording how it is used.'''
    __slots__ = ('barrier', 'broken', 'kwargs', 'shutdowns')

    created: list[_FakeExecutor] = []

    def __init__(self: Self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.broken = False
        self.barrier: Barrier | None = None
        self.shutdowns: list[tuple[bool, bool]] = []
        self.created.append(self)

    def submit(self: Self, function: Any, *args: Any) -> _FakeFuture:
        if self.barrier is not None:
            # Waits until every call expected to run in this pool has submitted to it.
            self.barrier.wait()

        if self.broken:
            from concurrent.futures.process import BrokenProcessPool

            return _FakeFuture(error=BrokenProcessPool('worker died'))

        return _FakeFuture(function(*args))

    def shutdown(self: Self, *, wait: bool, cancel_futures: bool) -> None:
        self.shutdowns.append((wait, cancel_futures))


@pytest.fixture
def fake_pool(monkeypatch: pytest.MonkeyPatch) -> list[_FakeExecutor]:
    '''Replace the process pool of the tools with _FakeExecutor, with workers initialized in the test process.'''
    created: list[_FakeExecutor] = []
    monkeypatch.setattr(_FakeExecutor, 'created', created)
    monkeypatch.setattr(dispatch_module, 'ProcessPoolExecutor', _FakeExecutor)
    config = Config(version=1, concurrency=IN_PROCESS)
    monkeypatch.setattr(dispatch_module, '_WORKER_TOOLS', create_tools(config))
    return created


def test_pool_lifecycle(fake_pool: list[_FakeExecutor]) -> None:
    '''The pool MUST be started on first use with `concurrency.workers` processes, and replaced by update() and close().'''

    rom_data = base64.b64encode(_lynx_rom_bytes()).decode('ascii')
    config = Config.model_validate({'version': 1, 'concurrency': {'workers': 3}})
    state = ToolState(config)
    tools = create_tools(config, state=state)
    assert state.workers == 3
    assert fake_pool == []
    assert tools['rom_format_list']()['result']
    assert len(fake_pool) == 1

    assert 'atari-lynx-lnx' in tools['rom_format_detect'](data=rom_data, filename='game.lnx')['result']
    assert tools['rom_info'](data=rom_data, filename='game.lnx')['result']['format']
    (pool,) = fake_pool
    assert pool.kwargs['max_workers'] == 3
    assert pool.kwargs['initializer'] is dispatch_module._initialize_worker
    initargs = pool.kwargs['initargs']
    assert initargs[0] is config
    assert initargs[2] == logging.getLogger().getEffectiveLevel()

    with state.write_lock():
        state.update(Config.model_validate({'version': 1, 'concurrency': {'workers': 1}}))

    assert pool.shutdowns == [(True, False)]
    assert state.workers == 1
    tools['rom_format_detect'](data=rom_data, filename='game.lnx')
    assert [x.kwargs['max_workers'] for x in fake_pool] == [3, 1]

    state.close()
    state.close()
    assert fake_pool[1].shutdowns == [(True, False)]

    with state.write_lock():
        state.update(Config.model_validate({'version': 1, 'concurrency': {'workers': 0}}))

    tools['rom_format_detect'](data=rom_data, filename='game.lnx')
    assert len(fake_pool) == 2


def test_pool_broken(fake_pool: list[_FakeExecutor]) -> None:
    '''A call whose worker process stops MUST fail with ToolError, and the next call MUST use a new pool.'''
    rom_data = base64.b64encode(_lynx_rom_bytes()).decode('ascii')
    tools = create_tools(Config.model_validate({'version': 1, 'concurrency': {'workers': 2}}))
    tools['rom_format_detect'](data=rom_data, filename='game.lnx')
    fake_pool[0].broken = True

    with pytest.raises(ToolError, match='worker process stopped unexpectedly'):
        tools['rom_format_detect'](data=rom_data, filename='game.lnx')

    assert fake_pool[0].shutdowns == [(False, True)]
    assert 'atari-lynx-lnx' in tools['rom_format_detect'](data=rom_data, filename='game.lnx')['result']
    assert len(fake_pool) == 2


def test_pool_broken_concurrent(fake_pool: list[_FakeExecutor]) -> None:
    '''Concurrent calls failing in the same broken pool MUST replace it once, without stopping its replacement.'''
    from threading import Barrier, Thread

    rom_data = base64.b64encode(_lynx_rom_bytes()).decode('ascii')
    tools = create_tools(Config.model_validate({'version': 1, 'concurrency': {'workers': 2}}))
    tools['rom_format_detect'](data=rom_data, filename='game.lnx')
    fake_pool[0].broken = True
    fake_pool[0].barrier = Barrier(2, timeout=5.0)
    errors: list[BaseException] = []

    def call() -> None:
        try:
            tools['rom_format_detect'](data=rom_data, filename='game.lnx')
        except ToolError as e:
            errors.append(e)

    threads = [Thread(target=call) for _ in range(2)]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join(timeout=10.0)

    assert len(errors) == 2
    assert fake_pool[0].shutdowns == [(False, True)]
    tools['rom_format_detect'](data=rom_data, filename='game.lnx')
    assert len(fake_pool) == 2
    assert fake_pool[1].shutdowns == []


def test_pool_start_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    '''A pool that cannot be started MUST stop the log listener, and a later call MUST try again.'''
    from logging.handlers import QueueListener

    stopped: list[bool] = []
    real_stop = QueueListener.stop

    def stop(self: QueueListener) -> None:
        stopped.append(True)
        real_stop(self)

    def fail(**_kwargs: object) -> None:
        raise OSError('too many processes')

    monkeypatch.setattr(QueueListener, 'stop', stop)
    monkeypatch.setattr(dispatch_module, 'ProcessPoolExecutor', fail)
    rom_data = base64.b64encode(_lynx_rom_bytes()).decode('ascii')
    tools = create_tools(Config.model_validate({'version': 1, 'concurrency': {'workers': 1}}))

    for count in (1, 2):
        with pytest.raises(OSError, match='too many processes'):
            tools['rom_format_detect'](data=rom_data, filename='game.lnx')

        assert stopped == [True] * count


@pytest.mark.sandbox_unsafe
def test_process_pool(caplog: pytest.LogCaptureFixture) -> None:
    '''Tools MUST work in worker processes, which load the configured plugins and send their log records to the server process.'''

    caplog.set_level(logging.INFO)
    rom_data = base64.b64encode(_lynx_rom_bytes()).decode('ascii')
    patch_data = base64.b64encode(_ips_patch_bytes()).decode('ascii')
    config = Config.model_validate({'version': 1, 'concurrency': {'workers': 2}, 'plugins': {'frit.core.file.patch': False}})
    state = ToolState(config)
    tools = create_tools(config, state=state)
    expected = create_tools(Config(version=1, concurrency=IN_PROCESS))

    try:
        for name, args in (
            ('rom_format_detect', {'data': rom_data, 'filename': 'game.lnx'}),
            ('rom_info', {'data': rom_data, 'filename': 'game.lnx'}),
            ('rom_info', {'data': rom_data, 'filename': 'game.lnx', 'skip_hashes': True}),
            ('container_format_detect', {'data': rom_data, 'filename': 'game.lnx'}),
        ):
            assert tools[name](**args) == expected[name](**args)

        assert tools['patch_format_list']()['result'] == []
        assert expected['patch_format_list']()['result']

        with pytest.raises(ToolError, match='Could not determine format of patch.ips'):
            tools['patch_info'](data=patch_data, filename='patch.ips')

        assert expected['patch_info'](data=patch_data, filename='patch.ips')['result']
    finally:
        state.close()

    remote = [r for r in caplog.records if r.getMessage().startswith('Running format autodetection') and r.process != os.getpid()]
    assert remote


def _initialize_parallel_test_worker(
    config: Config, log_queue: Queue[logging.LogRecord], log_level: int, *args: Any, barrier: Barrier,
) -> None:
    '''Install a tool that can only finish after a second worker starts running it.'''
    dispatch_module._initialize_worker(config, log_queue, log_level, *args)

    def features() -> dict[str, int]:
        barrier.wait(timeout=10)
        return {'result': os.getpid()}

    tools = dispatch_module._WORKER_TOOLS
    assert tools is not None
    tools['features'] = features


@pytest.mark.sandbox_unsafe
def test_parallel_complete_tool_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Two complete tool calls MUST be able to run at the same time in distinct worker processes.'''
    import multiprocessing

    from concurrent.futures import ThreadPoolExecutor
    from functools import partial

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3]))
    barrier = multiprocessing.get_context().Barrier(2)
    monkeypatch.setattr(dispatch_module, '_initialize_worker', partial(_initialize_parallel_test_worker, barrier=barrier))
    config = Config.model_validate({'version': 1, 'concurrency': {'workers': 2}})
    state = ToolState(config)
    features = create_tools(config, state=state)['features']

    try:
        with ThreadPoolExecutor(max_workers=2) as threads:
            calls = (threads.submit(features), threads.submit(features))
            pids = {call.result(timeout=15)['result'] for call in calls}
        assert len(pids) == 2
        assert os.getpid() not in pids
    finally:
        state.close()


def _dats(tmp_path: Path) -> Path:
    '''Create a directory holding two Logiqx DATs and one that cannot be loaded.'''
    _, dat_bytes = _sample_rom_and_dat_bytes()
    dats = tmp_path / 'dats'
    (dats / 'sub').mkdir(parents=True)
    (dats / 'a.dat').write_bytes(dat_bytes)
    (dats / 'sub' / 'b.dat').write_bytes(dat_bytes.replace(b'Test System', b'Other System'))
    (dats / 'broken.dat').write_text('<?xml version="1.0"?>\n<datafile><broken', encoding='utf-8')
    return dats


def _cache(state: ToolState) -> None:
    '''Cache the configured DATs of `state` in the background, wait for it to finish, and stop its worker processes.'''
    state.start_caching_dats()

    try:
        state.wait_for_dats()
    finally:
        state.close()


@pytest.mark.parametrize(('workers', 'single', 'pooled'), (
    (0, False, False),
    pytest.param(2, False, True, marks=pytest.mark.sandbox_unsafe),
    (2, True, False),
))
def test_cache_dats(workers: int, single: bool, pooled: bool, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    '''The configured DATs MUST be cached in the background, in the worker processes only for a directory when there are any.'''
    from frit.core.dat.diskcache import DiskCache

    caplog.set_level(logging.DEBUG)
    dats = _dats(tmp_path)
    path = dats / 'a.dat' if single else dats
    _cache(ToolState(Config.model_validate({
        'version': 1, 'dats': str(path), 'cache': {'path': str(tmp_path / 'cache')}, 'concurrency': {'workers': workers},
    })))

    assert DiskCache(tmp_path / 'cache' / 'dat-v1').stat().entries == (1 if single else 2)
    expected = '1 added, 0 updated, 0 failed' if single else '2 added, 0 updated, 1 failed'
    assert f'Cached the DAT files at {path}: {expected}' in caplog.text
    checks = [r for r in caplog.records if r.getMessage().startswith(f'Checking {dats / "a.dat"} against format')]
    assert checks
    assert all((r.process != os.getpid()) == pooled for r in checks)
    assert all((r.threadName or '').startswith('frit-dat-cache') for r in checks if not pooled)


def test_cache_dats_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    '''Nothing MUST be cached without a `dats` path or DAT disk cache, and missing paths and failures MUST only be logged.'''
    import frit.core.dat.collection as collection_module


    caplog.set_level(logging.WARNING, 'frit.frontend.mcp.tools')
    calls: list[object] = []
    monkeypatch.setattr(collection_module, 'populate_cache', lambda *args, **kwargs: calls.append(args))
    cache = {'path': str(tmp_path / 'cache')}

    for data in (
        {'version': 1, 'concurrency': {'workers': 0}, 'cache': cache},
        {'version': 1, 'concurrency': {'workers': 0}, 'dats': str(tmp_path), 'cache': {**cache, 'dat': {'disk-entries': 0}}},
        {'version': 1, 'concurrency': {'workers': 0}, 'dats': str(tmp_path / 'missing'), 'cache': cache},
    ):
        _cache(ToolState(Config.model_validate(data)))

    assert calls == []
    assert f'Configured DAT path {tmp_path / "missing"} does not exist' in caplog.text

    def fail(*_args: object, **_kwargs: object) -> NoReturn:
        raise OSError('cache unwritable')

    monkeypatch.setattr(collection_module, 'populate_cache', fail)
    _cache(ToolState(Config.model_validate({'version': 1, 'concurrency': {'workers': 0}, 'dats': str(tmp_path), 'cache': cache})))
    assert f'Failed to cache the DAT files at {tmp_path}: cache unwritable' in caplog.text


def test_cache_dats_broken_pool(
    fake_pool: list[_FakeExecutor], tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A worker process stopping while caching MUST be logged, and the next use MUST start a new pool.'''
    caplog.set_level(logging.WARNING, 'frit.frontend.mcp.tools')
    dats = _dats(tmp_path)
    state = ToolState(Config.model_validate({
        'version': 1, 'dats': str(dats), 'cache': {'path': str(tmp_path / 'cache')}, 'concurrency': {'workers': 2},
    }))
    _cache(state)
    assert fake_pool[0].shutdowns == [(True, False)]

    def broken_pool(**kwargs: Any) -> _FakeExecutor:
        # The pool is broken before it is returned, as caching starts submitting to it right away in another thread.
        pool = _FakeExecutor(**kwargs)
        pool.broken = True
        return pool

    with monkeypatch.context() as patch:
        patch.setattr(dispatch_module, 'ProcessPoolExecutor', broken_pool)
        state.start_caching_dats()
        state.wait_for_dats()
    assert 'A worker process stopped unexpectedly while caching' in caplog.text
    assert fake_pool[1].shutdowns == [(False, True)]
    state.close()
    _cache(state)
    assert len(fake_pool) == 3


@pytest.mark.parametrize('workers', (0, pytest.param(1, marks=pytest.mark.sandbox_unsafe)))
def test_dat_match_waits_for_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, workers: int) -> None:
    '''dat_match calls using the configured DATs MUST wait for them to be cached, and other calls MUST NOT.'''
    from threading import Event, Thread

    import frit.core.dat.collection as collection_module


    rom_bytes, dat_bytes = _sample_rom_and_dat_bytes()
    rom_b64 = base64.b64encode(rom_bytes).decode('ascii')
    dats = _dats(tmp_path)
    config = Config.model_validate({
        'version': 1, 'dats': str(dats), 'cache': {'path': str(tmp_path / 'cache')}, 'concurrency': {'workers': workers},
    })
    release = Event()
    real = collection_module.populate_cache

    def populate_cache(*args: Any, **kwargs: Any) -> Any:
        assert release.wait(timeout=10.0)
        return real(*args, **kwargs)

    monkeypatch.setattr(collection_module, 'populate_cache', populate_cache)
    state = ToolState(config)
    tools = create_tools(config, state=state)
    state.start_caching_dats()
    results: list[dict[str, Any]] = []
    waiting = Thread(target=lambda: results.append(tools['dat_match'](data=rom_b64, filename='sample.lnx')))

    try:
        waiting.start()
        waiting.join(timeout=0.2)
        assert waiting.is_alive()

        custom = tools['dat_match'](
            data=rom_b64, filename='sample.lnx', dat_data=base64.b64encode(dat_bytes).decode('ascii'), dat_filename='custom.dat',
        )
        assert custom['result']['matched'] is True
        assert 'atari-lynx-lnx' in tools['rom_format_detect'](data=rom_b64, filename='sample.lnx')['result']
        assert results == []
    finally:
        release.set()
        waiting.join(timeout=10.0)
        state.close()

    assert [len(x['result']['matches']) for x in results] == [2]


def test_close_stops_caching(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    '''close() MUST skip the DAT files whose caching has not started, and wait for those whose caching has.'''
    from threading import Event, Thread

    import frit.core.dat.collection as collection_module
    import frit.frontend.mcp._dispatch as module


    caplog.set_level(logging.INFO, 'frit.frontend.mcp.tools')
    entered = Event()
    release = Event()
    cancelled = Event()
    files: list[Path] = []
    real_cache_file = collection_module._cache_file
    real_cancel = module._CancellableExecutor.cancel

    def cache_file(file: Path, *args: Any) -> Any:
        files.append(file)
        entered.set()
        assert release.wait(timeout=10.0)
        return real_cache_file(file, *args)

    def cancel(self: Any) -> None:
        real_cancel(self)
        cancelled.set()

    monkeypatch.setattr(collection_module, '_cache_file', cache_file)
    monkeypatch.setattr(module._CancellableExecutor, 'cancel', cancel)
    state = ToolState(Config.model_validate({
        'version': 1, 'dats': str(_dats(tmp_path)), 'cache': {'path': str(tmp_path / 'cache')}, 'concurrency': {'workers': 0},
    }))
    state.start_caching_dats()
    assert entered.wait(timeout=10.0)
    closer = Thread(target=state.close)
    closer.start()
    assert cancelled.wait(timeout=10.0)
    release.set()
    closer.join(timeout=10.0)
    assert not closer.is_alive()
    state.wait_for_dats()
    assert len(files) == 1
    assert 'Stopped caching the DAT files' in caplog.text


def test_cancellable_executor() -> None:
    '''Tasks submitted after cancel() MUST be cancelled without running, and the underlying executor MUST keep running.'''
    from concurrent.futures import ThreadPoolExecutor, wait

    from frit.frontend.mcp._dispatch import _CancellableExecutor

    with ThreadPoolExecutor(max_workers=1) as pool:
        executor = _CancellableExecutor(pool)
        assert executor.submit(lambda: 1).result() == 1
        executor.cancel()
        late = executor.submit(lambda: 2)
        assert late.cancelled()
        # The task MUST count as ended, or a caller would wait for it forever.
        assert wait((late,), timeout=5).done == {late}
        assert pool.submit(lambda: 3).result() == 3


def test_cancellable_executor_tasks() -> None:
    '''cancel() MUST cancel waiting tasks but not the running one, and tasks that ended MUST NOT be kept.'''
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from weakref import ref

    from frit.frontend.mcp._dispatch import _CancellableExecutor

    class Result:
        __slots__ = ('__weakref__',)

    started, release = Event(), Event()

    def block() -> bool:
        started.set()
        return release.wait(10)

    with ThreadPoolExecutor(max_workers=1) as pool:
        executor = _CancellableExecutor(pool)
        result = ref(executor.submit(Result).result())
        # The thread of the pool drops its own reference before it runs the next task.
        running, waiting = executor.submit(block), executor.submit(block)
        assert started.wait(10)
        gc.collect()
        assert result() is None
        executor.cancel()
        assert waiting.cancelled()
        release.set()
        assert running.result() is True


def test_cancellable_executor_broken() -> None:
    '''A pool that ends tasks while it holds a lock that submitting needs MUST NOT cause a deadlock, as a broken process pool does.'''
    from concurrent.futures import Executor, Future
    from threading import Event, Lock, Thread

    from frit.frontend.mcp._dispatch import _CancellableExecutor

    lock = Lock()
    submitting, breaking = Event(), Event()
    first: Future[None] = Future()

    class Pool(Executor):
        __slots__ = ('calls',)

        def submit(self: Self, fn: Any, /, *args: Any, **kwargs: Any) -> Future[Any]:
            if not first.done() and submitting.is_set() is False and not breaking.is_set():
                submitting.set()
                return first

            breaking.wait(10)
            with lock:
                return Future()

    executor = _CancellableExecutor(Pool())
    executor.submit(print)

    def break_pool() -> None:
        with lock:
            breaking.set()
            first.set_exception(RuntimeError('broken'))

    threads = (Thread(target=executor.submit, args=(print,), daemon=True), Thread(target=break_pool, daemon=True))
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert not any(thread.is_alive() for thread in threads)


@pytest.mark.parametrize('valid', (True, False))
def test_container_verify(valid: bool) -> None:
    '''Verification MUST read member data and return the CRC result for it.'''
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    archive = _zip_container_bytes()
    if not valid:
        archive = archive.replace(b'test data', b'bad  data')
    result = tools['container_verify'](data=base64.b64encode(archive).decode('ascii'), filename='test.zip')['result']
    assert result['passed'] is valid
    assert [(check['check'], check['passed']) for check in result['checks']] == [
        ('Container structure', True), ('crc32', valid), ('Archive metadata and member listing', True),
    ]


@pytest.mark.parametrize('workers', (0, pytest.param(1, marks=pytest.mark.sandbox_unsafe)))
def test_container_verify_expansion_limit(workers: int) -> None:
    '''The configured limit applies to submitted archives in server and worker processes.'''
    from frit.core.file.expansion import get_max_expanded_size, set_max_expanded_size

    config = Config.model_validate({'version': 1, 'concurrency': {'workers': workers}, 'limits': {'max-expanded-size': 32}})
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as writer:
        writer.writestr('oversized', b'x' * 33)

    previous = get_max_expanded_size()
    state = ToolState(config)
    try:
        tools = create_tools(config, state=state)
        data = base64.b64encode(archive.getvalue()).decode('ascii')
        result = tools['container_verify'](data=data, filename='test.zip')['result']
        assert result['passed'] is False
        assert any('configured limit of 32 bytes' in check['detail'] for check in result['checks'])
    finally:
        state.close()
        set_max_expanded_size(previous)


def test_rom_verify_with_patch(tmp_path: Path) -> None:
    '''ROM verification MUST check stored bytes and validate the patched ROM header.'''
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    raw = _lynx_rom_bytes()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as archive:
        archive.writestr('game.lnx', raw)
    options = {'data': base64.b64encode(buf.getvalue()).decode('ascii'), 'filename': 'game.zip', 'format': 'atari-lynx-lnx'}
    original = tools['rom_verify'](**options)['result']
    assert original['passed'] is True, original

    # Set the Lynx rotation byte to a value outside its defined range.
    patch = b'PATCH\x00\x00\x3a\x00\x01\xffEOF'
    result = tools['rom_verify'](
        **options, patches=[{'data': base64.b64encode(patch).decode('ascii'), 'filename': 'rotation.ips'}],
    )['result']
    assert result['passed'] is False
    checks = {check['check']: check['passed'] for check in result['checks']}
    assert checks['crc32'] is True
    assert checks['Rotation'] is False

    patch_path = tmp_path / 'rotation.ips'
    patch_path.write_bytes(patch)
    assert tools['rom_verify'](**options, patches=[{'file_path': str(patch_path)}])['result'] == result


def test_local_file_submission(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Use the server working directory for local submissions and honor the configuration switch.'''
    monkeypatch.chdir(tmp_path)
    rom = tmp_path / 'game.lnx'
    rom.write_bytes(_lynx_rom_bytes())
    upload = {'data': base64.b64encode(rom.read_bytes()).decode('ascii'), 'filename': rom.name}
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    detect = tools['rom_format_detect']

    assert detect(file_path=rom.name) == detect(**upload)
    with pytest.raises(ToolError, match='together'):
        detect(file_path=rom.name, **upload)
    with pytest.raises(ToolError, match='both data and filename'):
        detect(filename=rom.name)
    with pytest.raises(ToolError, match='nonempty'):
        detect(file_path='')
    # Directories are accepted for ROMs stored as directories, such as extracted arcade sets.
    assert isinstance(detect(file_path='.')['result'], dict)
    with pytest.raises(ToolError, match='Cannot access local file'):
        detect(file_path='missing.lnx')

    disabled = create_tools(Config.model_validate({'version': 1, 'concurrency': {'workers': 0}, 'mcp': {'local_files': False}}))
    with pytest.raises(ToolError, match='Local file submissions are disabled'):
        disabled['rom_format_detect'](file_path=rom.name)
    assert disabled['rom_format_detect'](**upload) == detect(**upload)


def test_tool_families_cover_registered_tools(tmp_path: Path) -> None:
    '''Every tool of every family MUST be registered exactly once, in the documented order.'''
    from frit.frontend.mcp import tools as package
    from frit.frontend.mcp.tools import config, container, dat, hash, lookup, patch, report, rom
    from frit.frontend.mcp.tools._context import ToolContext

    config_ = Config.model_validate({'version': 1, 'concurrency': {'workers': 0}, 'cache': {'path': str(tmp_path)}})
    state = ToolState(config_)
    try:
        context = ToolContext(state)
        names = [name for family in (config, hash, rom, patch, container, dat, report, lookup) for name in family.tools(context)]
        assert sorted(names) == sorted(set(names)) == sorted(package._TOOL_ORDER)
        assert tuple(create_tools(config_, state=state)) == package._TOOL_ORDER
    finally:
        state.close()


def test_local_directory_rom(tmp_path: Path) -> None:
    '''ROM tools MUST accept local directory ROMs, such as arcade sets.'''
    source = tmp_path / 'set'
    source.mkdir()
    for name in ('homebrew-p1.p1', '100-m1.m1', '100-c1.c1', '100-c2.c2', 'sm1.sm1'):
        (source / name).write_bytes(b'x')
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    assert tools['rom_fs_list'](file_path=str(source), path='/')['result'] == []
    info = tools['rom_info'](file_path=str(source))['result']
    assert isinstance(info, dict)


@pytest.mark.parametrize('configured', (False, True))
def test_rom_info_raw_fallback(configured: bool) -> None:
    '''The per-call fallback option MUST override configuration, including for a previously cached file.'''
    tools = create_tools(Config.model_validate({'version': 1, 'concurrency': IN_PROCESS, 'raw-fallback': configured}))
    args = {'data': base64.b64encode(b'raw data').decode('ascii'), 'filename': 'data'}

    for option in ({}, {'raw_fallback': not configured}, {}):
        if option.get('raw_fallback', configured):
            result = tools['rom_info'](**args, **option)['result']
            assert result['format'] == 'Unrecognized file'
            assert 'format_id' not in result
        else:
            with pytest.raises(ToolError, match='Could not determine format'):
                tools['rom_info'](**args, **option)
