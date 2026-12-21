# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''NeoSD header and payload tests based on independent format consumers.

   MiSTer's NeoFile structure specifies the 4096-byte header, six region sizes,
   four integer metadata fields, 33-byte title and 17-byte manufacturer:
   https://github.com/MiSTer-devel/Main_MiSTer/blob/master/support/neogeo/neogeo_loader.cpp

   String encoding and sequential payload layout are documented by neoconv:
   https://github.com/d4NY0H/neoconv#neo-container-format

   RetroAchievements hashes at most 64 MiB after the header:
   https://github.com/RetroAchievements/rcheevos/blob/master/src/rhash/hash_rom.c
   https://github.com/RetroAchievements/rcheevos/blob/master/src/rhash/rc_hash_internal.h

   Synthetic fixtures avoid copyrighted cartridge data and assets with unclear licensing.
   Minimum payload size and rejection of unsupported versions are implementation policies.
'''

from typing import TYPE_CHECKING
lazy import hashlib
lazy import struct

lazy from io import BytesIO

import pytest

from frit.core.types.format import FormatMatch
lazy from frit.core.formats.snk import NeoGeoAESNeoSD, NeoSDHeader
lazy from frit.core.formats.snk.neosd import NeoSDRAHash
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from tests.helpers import private_rom_plugin

if TYPE_CHECKING:
    from pathlib import Path


def _image(*, sizes: tuple[int, ...] = (1, 2, 3, 4, 5, 6)) -> bytes:
    '''Build a minimal synthetic header and distinct sequential ROM regions.'''
    header = bytearray(0x1000)
    header[:4] = b'NEO\x01'
    struct.pack_into('<10I', header, 0x04, *sizes, 2026, 9, 0x1234, 0x5678)
    header[0x2c:0x4d] = b'FRIT TEST'.ljust(33, b'\0')
    header[0x4d:0x5e] = b'FRIT'.ljust(17, b'\0')
    return bytes(header) + b''.join(bytes([n]) * size for n, size in enumerate(sizes))


def test_header() -> None:
    '''Read each field at its documented offset, preserving reserved data.'''
    data = bytearray(_image())
    data[0x5e:0x1000] = b'\xff' * (0x1000 - 0x5e)
    header = NeoSDHeader(BytesIO(data))
    assert header.offset == 0
    assert len(header.raw) == 0x1000
    assert header['Magic'].value == b'NEO'
    assert header['Version'].value == 1
    assert header['Magic'].valid is True
    assert header['Version'].valid is True
    for name, value in zip(('P', 'S', 'M', 'V1', 'V2', 'C'), (1, 2, 3, 4, 5, 6), strict=True):
        assert header[f'{name} ROM Size'].value == value
    assert header['Year'].value == 2026
    assert header['Genre'].value == 9
    assert header['Screenshot'].value == 0x1234
    assert header['NGH Number'].value == 0x5678
    assert header['Game Title'].value == 'FRIT TEST'
    assert header['Manufacturer'].value == 'FRIT'
    assert header['ROM Size'].value == 21
    assert header['ROM Size'].valid is True
    assert header.fields['Reserved'] == b'\xff' * (0x1000 - 0x5e)


@pytest.mark.parametrize('extension, expected', (
    ('.neo', FormatMatch.FULL_MATCH),
    ('.NEO', FormatMatch.FULL_MATCH),
    ('.bin', FormatMatch.STRUCTURE_MATCH),
))
@pytest.mark.parametrize('sizes', ((1, 2, 3, 4, 5, 6), (1, 0, 0, 0, 0, 0), (1, 2, 3, 9, 0, 6)))
def test_detection(extension: str, expected: FormatMatch, sizes: tuple[int, ...], tmp_path: Path) -> None:
    '''Detect by the complete header, including images with zero-length regions.'''
    path = tmp_path / f'test{extension}'
    data = _image(sizes=sizes)
    path.write_bytes(data)
    assert NeoGeoAESNeoSD.file_match(path) == expected
    assert NeoGeoAESNeoSD in tuple(fmt for fmt, _match in FORMAT_REGISTRY.detect_format(path))
    rom = NeoGeoAESNeoSD(path)
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(data[0x1000:], usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{str(rom.hashes["crc32"]).upper()}|crc'


@pytest.mark.parametrize('magic', (b'neo\x01', b'NEO\0', b'NEO\x02', b'BAD\x01'))
def test_invalid_signature(magic: bytes, tmp_path: Path) -> None:
    '''Reject incorrect magic and unsupported format versions.'''
    path = tmp_path / 'test.neo'
    path.write_bytes(magic + _image()[4:])
    assert NeoGeoAESNeoSD.file_match(path) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('delta', (-1, 1))
def test_payload_size(delta: int, tmp_path: Path) -> None:
    '''Report both truncated and trailing payload bytes as a size mismatch.'''
    data = _image()
    path = tmp_path / 'test.neo'
    path.write_bytes(data[:-1] if delta < 0 else data + b'\0')
    assert NeoGeoAESNeoSD.file_match(path) == FormatMatch.SIZE_MISMATCH
    assert NeoGeoAESNeoSD(path).headers[NeoSDHeader.META.name]['ROM Size'].valid is False


@pytest.mark.parametrize('size', (0, 3, 0x5e, 0xfff, 0x1000))
def test_short_file(size: int, tmp_path: Path) -> None:
    '''Reject incomplete headers and images without a payload.'''
    path = tmp_path / 'test.neo'
    path.write_bytes(_image()[:size])
    assert NeoGeoAESNeoSD.file_match(path) < FormatMatch.STRUCTURE_MATCH


@pytest.mark.parametrize('offset, length, field', ((0x2c, 33, 'Game Title'), (0x4d, 17, 'Manufacturer')))
@pytest.mark.parametrize('text, expected', ((b'CAF\xe9', 'CAFé'), (b'', ''), (b'A\0ignored', 'A'), (b'X' * 33, 'X' * 33)))
def test_text(offset: int, length: int, field: str, text: bytes, expected: str) -> None:
    '''Decode Latin-1 and accept full-width strings and zero padding.'''
    data = bytearray(_image())
    data[offset:offset + length] = text[:length].ljust(length, b'\0')
    assert NeoSDHeader(BytesIO(data))[field].value == expected[:length]


@pytest.mark.parametrize('alias', (
    'snk-neo-geo-aes-neosd', 'neo-geo-aes-neosd', 'neosd', 'snk-neo-geo-mvs-neosd', 'neo-geo-mvs-neosd',
))
def test_registration(alias: str) -> None:
    '''AES and MVS identifiers MUST select the same format.'''
    assert FORMAT_REGISTRY[alias] is NeoGeoAESNeoSD


@pytest.mark.parametrize('chunk_size', (1, 0xfff, 0x1000, 0x1001, 0x2000))
def test_hash_chunks(chunk_size: int) -> None:
    '''Hash results MUST be independent of update boundaries.'''
    data = _image()
    hasher = NeoSDRAHash()
    for start in range(0, len(data), chunk_size):
        hasher.update(data[start:start + chunk_size])
    assert hasher.value == hashlib.md5(data[0x1000:], usedforsecurity=False).hexdigest()
    assert hasher.value == hasher.value


def test_hash_limit() -> None:
    '''Hash exactly the first 64 MiB of payload, ignoring all subsequent bytes.'''
    hasher = NeoSDRAHash()
    hasher.update(_image()[:0x1000])
    expected = hashlib.md5(usedforsecurity=False)
    block = b'\xa5' * (1024 * 1024)
    for _ in range(64):
        hasher.update(block)
        expected.update(block)
    hasher.update(b'ignored')
    hasher.update(b'also ignored')
    assert hasher.value == expected.hexdigest()


def test_catalog_concurrent_reload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''catalog_layouts() MUST return a usable catalog or raise InvalidFormat while the snk_neosd plugin is reloaded concurrently.'''
    from threading import Barrier, Event, Thread

    from frit.core.formats._plugin.neosd import catalog_layouts
    from frit.core.rom.systems.neogeo import builtin_catalog
    from frit.core.types.format import InvalidFormat

    missing = {'layout_dat': str(tmp_path / 'missing.dat')}
    stop = Event()
    barrier = Barrier(3)
    errors: list[BaseException] = []

    with private_rom_plugin(monkeypatch, 'snk_neosd') as manager:
        def writer() -> None:
            barrier.wait()
            try:
                for _ in range(100):
                    manager.reload_plugin('frit.core.formats', 'snk_neosd', missing)
                    manager.reload_plugin('frit.core.formats', 'snk_neosd', {})
            except BaseException as exc:
                errors.append(exc)
            finally:
                stop.set()

        def reader() -> None:
            barrier.wait()
            try:
                # The active plugin manager is not inherited by new threads.
                with manager.activate():
                    while not stop.is_set():
                        try:
                            assert catalog_layouts() == builtin_catalog()
                        except InvalidFormat:
                            pass
            except BaseException as exc:
                errors.append(exc)

        threads = [Thread(target=writer), Thread(target=reader), Thread(target=reader)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    assert errors == []


def test_layout_dat_parsed_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Each instance of the snk_neosd plugin MUST parse its layout DAT once, and a reload MUST parse it again.'''
    from frit.core.formats._plugin.neosd import catalog_layouts
    from frit.core.rom.systems import neogeo as _neogeo

    parsed: list[Path] = []
    layouts = (_neogeo.Layout(name='demo', chips=()),)

    def dat_catalog(path: Path) -> tuple[_neogeo.Layout, ...]:
        parsed.append(path)
        return layouts

    monkeypatch.setattr(_neogeo, 'dat_catalog', dat_catalog)
    config = {'layout_dat': str(tmp_path / 'layouts.dat')}

    with private_rom_plugin(monkeypatch, 'snk_neosd', config) as manager:
        assert catalog_layouts() is layouts
        assert catalog_layouts() is layouts
        assert parsed == [tmp_path / 'layouts.dat']
        manager.reload_plugin('frit.core.formats', 'snk_neosd', config)
        assert catalog_layouts() is layouts
        assert len(parsed) == 2
        manager.reload_plugin('frit.core.formats', 'snk_neosd', {'layout_dat': ''})
        assert catalog_layouts() == _neogeo.builtin_catalog()
        assert len(parsed) == 2


def test_layout_dat_concurrent_parse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Threads that parse the layout DAT of one snk_neosd plugin instance at once MUST all get the layouts stored first.'''
    from contextvars import copy_context
    from threading import Barrier, Thread

    from frit.core.formats._plugin.neosd import catalog_layouts
    from frit.core.rom.systems import neogeo as _neogeo

    barrier = Barrier(2)
    results: list[tuple[_neogeo.Layout, ...]] = []

    def dat_catalog(path: Path) -> tuple[_neogeo.Layout, ...]:
        # Each thread parses its own copy, and both finish parsing before either stores it.
        layouts = (_neogeo.Layout(name='demo', chips=()),)
        barrier.wait()
        return layouts

    monkeypatch.setattr(_neogeo, 'dat_catalog', dat_catalog)

    with private_rom_plugin(monkeypatch, 'snk_neosd', {'layout_dat': str(tmp_path / 'layouts.dat')}):
        threads = [Thread(target=copy_context().run, args=(lambda: results.append(catalog_layouts()),)) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        stored = catalog_layouts()

    assert len(results) == 2
    assert all(result is stored for result in results)
