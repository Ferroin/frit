# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.frontend.mcp tool implementations.'''

import logging

from typing import TYPE_CHECKING, Any
lazy import base64
lazy import hashlib
lazy import io
lazy import os
lazy import tempfile
lazy import zipfile
lazy import zlib

lazy from pathlib import Path

import pytest

lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from frit.config import ConcurrencyConfig, Config
lazy from frit.core.threads import get_max_threads, set_max_threads
lazy from frit.frontend.mcp import tools as tools_module
lazy from frit.frontend.mcp.tools import _decode_chunks, _safe_filename, _sanitize_paths, _SubmissionStore, _text_digest, create_tools

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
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


@pytest.mark.parametrize('chunk_size', (4, 8, 4 << 20))
def test_decode_chunks(monkeypatch: pytest.MonkeyPatch, chunk_size: int) -> None:
    '''_decode_chunks MUST decode valid Base64 in chunks and reject what base64.b64decode(validate=True) rejects.'''
    monkeypatch.setattr(tools_module, 'DECODE_CHUNK_SIZE', chunk_size)
    raw = b'hello world'
    assert b''.join(_decode_chunks(base64.b64encode(raw).decode('ascii'))) == raw
    assert b''.join(_decode_chunks('')) == b''

    for invalid in ('invalid!base64!!', 'QQ==QUJD', 'QUJDQQ=', 'QUJD\n', 'é'):
        with pytest.raises(ValueError):
            base64.b64decode(invalid, validate=True)
        with pytest.raises(ToolError, match='Invalid base64-encoded file data'):
            b''.join(_decode_chunks(invalid))


@pytest.mark.parametrize('chunk_size', (4, 8, 4 << 20))
def test_text_digest(monkeypatch: pytest.MonkeyPatch, chunk_size: int) -> None:
    '''_text_digest MUST hash the text of the data in chunks, and reject text that is not ASCII.'''
    monkeypatch.setattr(tools_module, 'DECODE_CHUNK_SIZE', chunk_size)
    text = base64.b64encode(b'hello world').decode('ascii')
    assert _text_digest(text) == hashlib.sha256(text.encode('ascii')).digest()
    assert _text_digest('') == hashlib.sha256(b'').digest()

    with pytest.raises(ToolError, match='Invalid base64-encoded file data'):
        _text_digest('QUJD' * 3 + 'é')


def test_submission_store_decodes_once(monkeypatch: pytest.MonkeyPatch) -> None:
    '''A submission MUST only be decoded to store it, not to find it again.'''
    store = _SubmissionStore()
    decoded: list[str] = []
    real = tools_module._decode_chunks

    def chunks(data: str) -> Iterator[bytes]:
        decoded.append(data)
        return real(data)

    monkeypatch.setattr(tools_module, '_decode_chunks', chunks)

    with store.file(_b64(b'one'), 'a.bin') as first, store.file(_b64(b'one'), 'a.bin') as again:
        assert first == again

    assert decoded == [_b64(b'one')]

    with pytest.raises(ToolError, match='Invalid base64-encoded file data'), store.file('QQ==QUJD', 'a.bin'):
        pass


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode('ascii')


def test_submission_store_reuse() -> None:
    '''Identical submissions MUST share one file, and different contents or names MUST NOT.'''
    store = _SubmissionStore()
    with store.file(_b64(b'one'), 'dir/a.bin') as first:
        assert first.name == 'a.bin'
        assert first.read_bytes() == b'one'
    with store.file(_b64(b'one'), 'a.bin') as again, store.file(_b64(b'two'), 'a.bin') as other, \
            store.file(_b64(b'one'), 'b.bin') as renamed:
        assert again == first
        assert len({first, other, renamed}) == 3
        assert other.read_bytes() == b'two'
        assert renamed.read_bytes() == b'one'


def test_submission_store_eviction() -> None:
    '''Evicted files MUST be removed once no call uses them.'''
    store = _SubmissionStore(maxsize=1)
    with store.file(_b64(b'one'), 'a.bin') as held:
        with store.file(_b64(b'two'), 'a.bin') as second:
            pass
        assert held.exists()
        with store.file(_b64(b'three'), 'a.bin'):
            assert not second.exists()
    assert not held.exists()


@pytest.fixture
def created(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    '''Record the temporary directories created for submissions.'''
    ret: list[str] = []
    real = tempfile.TemporaryDirectory

    def directory(ignore_cleanup_errors: bool = False) -> tempfile.TemporaryDirectory[str]:
        made = real(ignore_cleanup_errors=ignore_cleanup_errors)
        ret.append(made.name)
        return made

    monkeypatch.setattr(tools_module.tempfile, 'TemporaryDirectory', directory)
    return ret


def test_submission_store_race(monkeypatch: pytest.MonkeyPatch, created: list[str]) -> None:
    '''A file stored concurrently by another call MUST be used, and the duplicate removed.'''
    store = _SubmissionStore()
    with store.file(_b64(b'one'), 'a.bin') as first:
        pass
    monkeypatch.setattr(_SubmissionStore, '_SubmissionStore__lookup', lambda _self, _key: None)
    with store.file(_b64(b'one'), 'a.bin') as again:
        assert again == first
    assert len(created) == 2
    assert first.exists()
    assert not os.path.exists(created[1])


def test_submission_store_write_error(monkeypatch: pytest.MonkeyPatch, created: list[str]) -> None:
    '''A failed write MUST remove the temporary directory and store nothing.'''
    store = _SubmissionStore()
    calls = 0

    def chunks(_data: str) -> Iterator[bytes]:
        nonlocal calls
        calls += 1
        yield b'x'
        if calls == 1:
            raise OSError('disk full')

    monkeypatch.setattr(tools_module, '_decode_chunks', chunks)
    with pytest.raises(OSError, match='disk full'), store.file('eA==', 'a.bin'):
        pass
    assert not os.path.exists(created[0])
    with store.file('eA==', 'a.bin') as path:
        assert path.read_bytes() == b'x'


def test_safe_filename() -> None:
    '''_safe_filename MUST extract basename and reject empty names.'''
    assert _safe_filename('test.bin') == 'test.bin'
    assert _safe_filename('/path/to/game.nes') == 'game.nes'
    assert _safe_filename('../../secret.rom') == 'secret.rom'

    with pytest.raises(ToolError, match='A valid, non-empty filename must be specified'):
        _safe_filename('')

    with pytest.raises(ToolError, match='A valid, non-empty filename must be specified'):
        _safe_filename('   ')


def test_sanitize_paths() -> None:
    '''_sanitize_paths MUST replace path strings with the client filename.'''
    data = {
        'path': '/tmp/temporary/file.rom',
        'sub': [{'path': '/tmp/temporary/file.rom', 'other': 123}],
        'name': 'file.rom',
    }
    sanitized = _sanitize_paths(data, 'client.rom')
    assert sanitized['path'] == 'client.rom'
    assert sanitized['sub'][0]['path'] == 'client.rom'
    assert sanitized['name'] == 'file.rom'


def test_rom_format_list() -> None:
    '''rom_format_list MUST return supported ROM formats, including aliases if requested.'''
    tools = create_tools(Config(version=0))
    res_no_aliases = tools['rom_format_list'](aliases=False)['result']
    assert isinstance(res_no_aliases, list)
    assert 'atari-lynx-lnx' in res_no_aliases

    res_aliases = tools['rom_format_list'](aliases=True)['result']
    assert isinstance(res_aliases, list)
    assert len(res_aliases) >= len(res_no_aliases)


def test_rom_format_info() -> None:
    '''rom_format_info MUST return metadata for valid format IDs and raise ToolError for invalid ones.'''
    tools = create_tools(Config(version=0))
    info = tools['rom_format_info'](format_id='atari-lynx-lnx')['result']
    assert isinstance(info, dict)
    assert info['id'] == 'atari-lynx-lnx'

    with pytest.raises(ToolError, match='is not a recognized ROM format ID'):
        tools['rom_format_info'](format_id='nonexistent_rom_format')


def test_rom_format_detect() -> None:
    '''rom_format_detect MUST detect valid ROM formats and honor exclusion filters.'''
    tools = create_tools(Config(version=0))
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


def test_rom_info_dump() -> None:
    '''rom_info_dump MUST dump metadata with sanitized paths and reject invalid requests.'''
    tools = create_tools(Config(version=0))
    rom_data = base64.b64encode(_lynx_rom_bytes()).decode('ascii')

    res = tools['rom_info_dump'](data=rom_data, filename='game.lnx')['result']
    assert isinstance(res, dict)
    assert res['path'] == 'game.lnx'

    res_explicit = tools['rom_info_dump'](data=rom_data, filename='game.lnx', format='atari-lynx-lnx')['result']
    assert res_explicit['path'] == 'game.lnx'

    with pytest.raises(ToolError, match='is not a recognized ROM format ID'):
        tools['rom_info_dump'](data=rom_data, filename='game.lnx', format='bogus_format')

    with pytest.raises(ToolError, match='Could not determine format'):
        tools['rom_info_dump'](data=base64.b64encode(b'garbage').decode('ascii'), filename='game.bin')


class _FakeRegistry(dict[str, object]):
    '''Mapping standing in for a format registry, passing excluded format IDs through unchanged.'''
    __slots__ = ()

    def normalize_excluded(self: Self, ids: Iterable[str]) -> tuple[str, ...]:
        return tuple(ids)


def test_rom_reuse(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Loaded ROMs MUST be reused for the same data, filename, and options, and only for those.'''
    tools = create_tools(Config(version=0))
    rom_data = base64.b64encode(_lynx_rom_bytes()).decode('ascii')
    loads: list[object] = []
    real = tools_module.FORMAT_REGISTRY['atari-lynx-lnx']

    def counting(path: Path, *, autopatch: bool, skip_container_formats: tuple[str, ...]) -> ROM:
        loads.append(path)
        return real(path, autopatch=autopatch, skip_container_formats=skip_container_formats)

    monkeypatch.setattr(tools_module, 'FORMAT_REGISTRY', _FakeRegistry({'atari-lynx-lnx': counting}))
    for _ in range(2):
        tools['rom_info_dump'](data=rom_data, filename='game.lnx', format='atari-lynx-lnx')
    assert len(loads) == 1
    tools['rom_info_dump'](data=rom_data, filename='game.lnx', format='atari-lynx-lnx', exclude_container_formats=['zip'])
    tools['rom_info_dump'](data=rom_data, filename='other.lnx', format='atari-lynx-lnx')
    assert len(loads) == 3


def test_patch_format_list() -> None:
    '''patch_format_list MUST return supported patch formats.'''
    tools = create_tools(Config(version=0))
    res = tools['patch_format_list'](aliases=False)['result']
    assert 'ips' in res

    res_aliases = tools['patch_format_list'](aliases=True)['result']
    assert 'ips' in res_aliases


def test_patch_format_info() -> None:
    '''patch_format_info MUST return patch format metadata or raise ToolError.'''
    tools = create_tools(Config(version=0))
    info = tools['patch_format_info'](format_id='ips')['result']
    assert info['id'] == 'ips'

    with pytest.raises(ToolError, match='is not a recognized patch format ID'):
        tools['patch_format_info'](format_id='bogus_patch_format')


def test_patch_format_detect() -> None:
    '''patch_format_detect MUST detect patch formats and honor exclusion filters.'''
    tools = create_tools(Config(version=0))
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
    tools = create_tools(Config(version=0))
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


def test_patch_info_limits() -> None:
    '''patch_info MUST enforce the configured `limits.patch` resource limits.'''
    config = Config.model_validate({'version': 0, 'limits': {'patch': {'max-patch-size': 1}}})
    tools = create_tools(config)
    patch_data = base64.b64encode(_ips_patch_bytes()).decode('ascii')

    with pytest.raises(ToolError, match='exceeds configured resource budget'):
        tools['patch_info'](data=patch_data, filename='patch.ips')

    with pytest.raises(ToolError, match='exceeds configured resource budget'):
        tools['patch_info'](data=patch_data, filename='patch.ips', format='ips')


def test_container_format_list() -> None:
    '''container_format_list MUST return supported container formats.'''
    tools = create_tools(Config(version=0))
    res = tools['container_format_list'](aliases=False)['result']
    assert 'zip' in res

    res_aliases = tools['container_format_list'](aliases=True)['result']
    assert 'zip' in res_aliases


def test_container_format_info() -> None:
    '''container_format_info MUST return container format metadata or raise ToolError.'''
    tools = create_tools(Config(version=0))
    info = tools['container_format_info'](format_id='zip')['result']
    assert info['id'] == 'zip'

    with pytest.raises(ToolError, match='is not a recognized container format ID'):
        tools['container_format_info'](format_id='bogus_container_format')


def test_container_format_detect() -> None:
    '''container_format_detect MUST detect container formats and honor exclusion filters.'''
    tools = create_tools(Config(version=0))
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
    tools = create_tools(Config(version=0))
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

    tools = create_tools(Config(version=0))
    dummy_b64 = base64.b64encode(b'dummy data').decode('ascii')

    # rom_format_detect OSError
    monkeypatch.setattr(type(R_REG), 'detect_format', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('disk read error')))
    with pytest.raises(ToolError, match='Failed to open file'):
        tools['rom_format_detect'](data=dummy_b64, filename='game.rom')

    # rom_info_dump explicit format errors
    fmt_mock = R_REG['atari-lynx-lnx']
    monkeypatch.setattr(fmt_mock, '__init__', lambda *args, **kwargs: (_ for _ in ()).throw(FRITException('parse error')))
    with pytest.raises(ToolError, match='Parsing game.lnx as atari-lynx-lnx ROM failed'):
        tools['rom_info_dump'](data=dummy_b64, filename='game.lnx', format='atari-lynx-lnx')

    monkeypatch.setattr(fmt_mock, '__init__', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('read error')))
    with pytest.raises(ToolError, match='Failed to open file'):
        tools['rom_info_dump'](data=dummy_b64, filename='game.lnx', format='atari-lynx-lnx')

    # rom_info_dump autodetection errors
    monkeypatch.setattr(type(R_REG), 'detect_format', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('io error')))
    with pytest.raises(ToolError, match='Failed to open file'):
        tools['rom_info_dump'](data=dummy_b64, filename='game.rom')

    monkeypatch.setattr(type(R_REG), 'detect_format', lambda *args, **kwargs: [(fmt_mock, FormatMatch.FULL_MATCH)])
    monkeypatch.setattr(fmt_mock, '__init__', lambda *args, **kwargs: (_ for _ in ()).throw(FRITException('parse err')))
    with pytest.raises(ToolError, match='Parsing game.rom as atari-lynx-lnx ROM failed'):
        tools['rom_info_dump'](data=dummy_b64, filename='game.rom')

    monkeypatch.setattr(fmt_mock, '__init__', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('io err')))
    with pytest.raises(ToolError, match='Failed to open file'):
        tools['rom_info_dump'](data=dummy_b64, filename='game.rom')

    monkeypatch.setattr(type(R_REG), 'detect_format', lambda *args, **kwargs: [
        (fmt_mock, FormatMatch.FULL_MATCH),
        (fmt_mock, FormatMatch.FULL_MATCH),
    ])
    with pytest.raises(ToolError, match='Multiple ROM formats detected'):
        tools['rom_info_dump'](data=dummy_b64, filename='game.rom')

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
    '''`create_tools` MUST set the thread limit from `concurrency.readers`, and use its default when unset.'''
    try:
        create_tools(Config.model_validate({'version': 0, 'concurrency': {'readers': 2}}))
        assert get_max_threads() == 2

        create_tools(Config.model_validate({'version': 0}))
        assert get_max_threads() == ConcurrencyConfig().reader_threads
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
    tools = create_tools(Config(version=0))
    res_no_aliases = tools['dat_format_list'](aliases=False)['result']
    res_aliases = tools['dat_format_list'](aliases=True)['result']
    assert 'logiqx-xml' in res_no_aliases
    assert len(res_aliases) >= len(res_no_aliases)


def test_dat_format_info() -> None:
    '''dat_format_info MUST return format metadata or raise ToolError for unknown IDs.'''
    tools = create_tools(Config(version=0))
    info = tools['dat_format_info'](format_id='logiqx-xml')['result']
    assert info['id'] == 'logiqx-xml'

    with pytest.raises(ToolError, match='is not a recognized DAT format ID'):
        tools['dat_format_info'](format_id='not_a_real_dat_format')


def test_dat_format_detect(monkeypatch: pytest.MonkeyPatch) -> None:
    '''dat_format_detect MUST detect DAT formats and handle options and errors.'''
    from frit.core.registry import FormatMatch
    from frit.dat.registry import DATABASE_REGISTRY

    tools = create_tools(Config(version=0))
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
    from frit.core.registry import FormatMatch
    from frit.dat.registry import DATABASE_REGISTRY

    tools = create_tools(Config(version=0))
    _, dat_bytes = _sample_rom_and_dat_bytes()
    dat_b64 = base64.b64encode(dat_bytes).decode('ascii')
    bad_b64 = base64.b64encode(b'not a dat').decode('ascii')

    auto_info = tools['dat_info'](data=dat_b64, filename='test.dat')['result']
    assert auto_info['name'] == 'Test System'
    assert auto_info['path'] == 'test.dat'

    explicit_info = tools['dat_info'](data=dat_b64, filename='test.dat', format='logiqx-xml')['result']
    assert explicit_info['name'] == 'Test System'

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
    from frit.dat.collection import DatabaseCollection, ScanError

    rom_bytes, dat_bytes = _sample_rom_and_dat_bytes()
    rom_b64 = base64.b64encode(rom_bytes).decode('ascii')
    other_rom = bytearray(rom_bytes)
    other_rom[-1] ^= 0xFF
    other_rom_b64 = base64.b64encode(bytes(other_rom)).decode('ascii')
    dat_b64 = base64.b64encode(dat_bytes).decode('ascii')

    tools_no_dats = create_tools(Config(version=0))

    # Custom DAT match
    res = tools_no_dats['dat_match'](
        data=rom_b64,
        filename='sample.lnx',
        dat_data=dat_b64,
        dat_filename='custom.dat',
        dat_formats=['logiqx-xml'],
        minimum='exact',
    )['result']
    assert res['matched'] is True
    assert len(res['matches']) == 1
    assert res['matches'][0]['entry'] == 'Sample Game'
    assert res['errors'] == []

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
            minimum='bogus',
        )

    # Missing config.dats
    with pytest.raises(ToolError, match='No DAT file specified and no default `dats` path configured'):
        tools_no_dats['dat_match'](data=rom_b64, filename='sample.lnx')

    # Nonexistent config.dats
    missing_dats = tmp_path / 'missing_dats'
    tools_missing = create_tools(Config.model_validate({'version': 0, 'dats': str(missing_dats)}))
    with pytest.raises(ToolError, match='does not exist'):
        tools_missing['dat_match'](data=rom_b64, filename='sample.lnx')

    # Valid config.dats directory
    dats_dir = tmp_path / 'dats'
    dats_dir.mkdir()
    (dats_dir / 'test.dat').write_bytes(dat_bytes)
    tools_with_dats = create_tools(Config.model_validate({'version': 0, 'dats': str(dats_dir)}))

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
    fake_collection = DatabaseCollection(
        (),
        errors=(ScanError(path=Path('/tmp/secret/custom.dat'), error=ValueError('bad entry')),),
    )
    monkeypatch.setattr(DatabaseCollection, 'scan', classmethod(lambda cls, *args, **kwargs: fake_collection))
    err_res = tools_no_dats['dat_match'](
        data=rom_b64,
        filename='sample.lnx',
        dat_data=dat_b64,
        dat_filename='custom.dat',
    )['result']
    assert err_res['errors'][0]['path'] == 'custom.dat'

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
    from frit.dat.diskcache import DiskCache

    rom_bytes, dat_bytes = _sample_rom_and_dat_bytes()
    rom_b64 = base64.b64encode(rom_bytes).decode('ascii')
    dat_b64 = base64.b64encode(dat_bytes).decode('ascii')
    dats_dir = tmp_path / 'dats'
    dats_dir.mkdir()
    (dats_dir / 'test.dat').write_bytes(dat_bytes)
    cache_dir = tmp_path / 'cache'
    config = Config.model_validate({'version': 0, 'dats': str(dats_dir), 'cache': {'path': str(cache_dir), 'dat': {'mem-entries': 2}}})
    tools = create_tools(config)

    submitted = tools['dat_match'](data=rom_b64, filename='sample.lnx', dat_data=dat_b64, dat_filename='custom.dat')['result']
    assert submitted['matched'] is True
    assert DiskCache(cache_dir / 'dats').stat().entries == 0

    first = tools['dat_match'](data=rom_b64, filename='sample.lnx')['result']
    second = tools['dat_match'](data=rom_b64, filename='sample.lnx')['result']
    assert first == second
    assert first['matched'] is True
    assert DiskCache(cache_dir / 'dats').stat().entries == 1
    assert not (cache_home / 'dats').exists()


def test_dat_match_runs_concurrently(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Concurrent dat_match calls MUST NOT wait for each other, as the threads they use are shared through reserve_threads().'''
    from threading import Barrier, BrokenBarrierError, Thread

    from frit.dat.collection import DatabaseCollection

    rom_bytes, dat_bytes = _sample_rom_and_dat_bytes()
    rom_b64 = base64.b64encode(rom_bytes).decode('ascii')
    dat_b64 = base64.b64encode(dat_bytes).decode('ascii')
    tools = create_tools(Config(version=0))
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
    configured = create_tools(Config.model_validate({'version': 0, 'exclude-formats': {'rom': ['ATARI-LYNX-LNX', 'bogus']}}))

    assert 'atari-lynx-lnx' not in configured['rom_format_detect'](data=rom_data, filename='game.lnx')['result']
    assert 'atari-lynx-lnx' in configured['rom_format_detect'](data=rom_data, filename='game.lnx', exclude_rom_formats=[])['result']

    tools = create_tools(Config(version=0))
    res = tools['rom_format_detect'](data=rom_data, filename='game.lnx', exclude_rom_formats=['Atari-Lynx-LNX', 'other'])['result']

    assert 'atari-lynx-lnx' not in res
    assert [r.getMessage() for r in caplog.records if r.levelname == 'WARNING'] == [
        'Ignoring unknown excluded rom format IDs: bogus',
        'Ignoring unknown excluded rom format IDs: other',
    ]


def test_submission_cache_size_zero() -> None:
    '''Tool calls MUST work when mcp.submission-cache-size is 0, cleaning up the submission only after use.'''
    rom_data = base64.b64encode(_lynx_rom_bytes()).decode('ascii')
    tools = create_tools(Config.model_validate({'version': 0, 'mcp': {'submission-cache-size': 0}}))

    detected = tools['rom_format_detect'](data=rom_data, filename='game.lnx')['result']
    assert 'atari-lynx-lnx' in detected

    dumped = tools['rom_info_dump'](data=rom_data, filename='game.lnx')['result']
    assert dumped['format'] == 'Atari Lynx Cartridge Dump with LNX Header'
