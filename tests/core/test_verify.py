# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for verification of containers and ROM structures.'''

from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
lazy from contextlib import nullcontext
lazy from io import BytesIO
lazy from pathlib import Path

import pytest

lazy import frit.core.verify as verify_module

lazy from frit.core.rom.hash import ContainerHash
lazy from frit.core.rom.header.exceptions import HeaderValidationError
lazy from frit.core.verify import failed_rom_verification, failed_verification, verify_container, verify_rom

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping
    from typing import Self

    from frit.core.file.node import Container
    from frit.core.rom.base import ROM


class FakeContainer:
    '''Stand-in for frit.core.file.node.Container.'''

    __slots__ = ('error', 'name', 'path')
    META = SimpleNamespace(id='fake')

    def __init__(self: Self, name: str, *, error: Exception | None = None) -> None:
        self.name = name
        self.path = Path('/', name)
        self.error = error

    def check_structure(self: Self, _path: Path) -> bool:
        if self.error is not None:
            raise self.error
        return True


class FakeArchive(FakeContainer):
    '''Stand-in for frit.core.file.node.Archive.'''

    __slots__ = ('entries', 'hashes_error')

    def __init__(
        self: Self, name: str, *, hashes_error: Exception | None = None,
        entries: tuple[tuple[str, Callable[[], Mapping[str, ContainerHash]], Callable[[], BytesIO]], ...] = (),
    ) -> None:
        super().__init__(name)
        self.hashes_error = hashes_error
        self.entries = entries

    def _verification_hashes(self: Self) -> dict[str, ContainerHash]:
        if self.hashes_error is not None:
            raise self.hashes_error
        return {'crc32': ContainerHash(type='crc32', value='00000000', valid=True)}

    def _verification_entries(self: Self) -> tuple[tuple[str, Callable[[], Mapping[str, ContainerHash]], Callable[[], BytesIO]], ...]:
        return self.entries


class FakeCompressed(FakeContainer):
    '''Stand-in for frit.core.file.node.CompressedFile.'''

    __slots__ = ('opened', 'payload_error')

    def __init__(self: Self, name: str, *, payload_error: Exception | None = None) -> None:
        super().__init__(name)
        self.payload_error = payload_error
        self.opened = 0

    def _verification_hashes(self: Self) -> dict[str, ContainerHash]:
        return {}

    def open_sequential(self: Self) -> BytesIO:
        self.opened += 1
        if self.payload_error is not None:
            raise self.payload_error
        return BytesIO(bytes(0x18_0000))


class FakeMember:
    '''Stand-in for frit.core.file.node.ArchiveMemberBase.'''

    __slots__ = ('archive',)

    def __init__(self: Self, archive: FakeContainer) -> None:
        self.archive = archive


class FakeROM:
    '''Minimal ROM exposing the attributes used by verify_rom().'''

    __slots__ = ('_hash_chds', '_storage_hash_paths', 'headers', 'path', 'skip_container_formats', 'size')
    META = SimpleNamespace(id='rom', file_size=range(0x10, 0x20))

    def __init__(self: Self, path: Path, *storage: Path) -> None:
        self.path = path
        self._storage_hash_paths = storage
        self.skip_container_formats: frozenset[str] = frozenset()
        self._hash_chds: tuple[FakeCHD, ...] = ()
        self.headers: dict[str, FakeHeader] = {}
        self.size = 0x10

    def __getitem__(self: Self, _key: str) -> SimpleNamespace:
        return SimpleNamespace(size=self.size)


class FakeFlatROM(FakeROM):
    '''Stand-in for frit.core.rom.flat.FlatROM.'''

    __slots__ = ()


class FakeOpticalROM(FakeROM):
    '''Stand-in for frit.core.rom.optical.base.OpticalROM.'''

    __slots__ = ()


class FakeHeader:
    '''Header with one valid field, one unvalidated field, and one raising field.'''

    __slots__ = ()
    META = SimpleNamespace(data=(
        SimpleNamespace(name='good', validator=object()),
        SimpleNamespace(name='skipped', validator=None),
        SimpleNamespace(name='broken', validator=object()),
    ))

    def __getitem__(self: Self, key: str) -> SimpleNamespace:
        if key == 'broken':
            raise KeyError
        return SimpleNamespace(valid=True, validation_status='ok')


class FakeCHD:
    '''CHD exposing recorded hashes or logical data.'''

    __slots__ = ('error', 'hashes', 'logical_bytes', 'reads')

    def __init__(self: Self, *, hashes: dict[str, ContainerHash] | None = None, error: Exception | None = None) -> None:
        self.hashes = hashes or {}
        self.error = error
        self.logical_bytes = 0x18_0000
        self.reads: list[tuple[int, int]] = []

    def recorded_hashes(self: Self) -> dict[str, ContainerHash]:
        return self.hashes

    def read_logical(self: Self, offset: int, size: int) -> bytes:
        if self.error is not None:
            raise self.error
        self.reads.append((offset, size))
        return bytes(size)


@pytest.fixture(autouse=True)
def fake_classes(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    '''Make verify recognize the stand-in classes.'''
    monkeypatch.setattr(verify_module, 'Container', FakeContainer)
    monkeypatch.setattr(verify_module, 'Archive', FakeArchive)
    monkeypatch.setattr(verify_module, 'CompressedFile', FakeCompressed)
    monkeypatch.setattr(verify_module, 'ArchiveMemberBase', FakeMember)
    monkeypatch.setattr(verify_module, 'FlatROM', FakeFlatROM)
    monkeypatch.setattr(verify_module, 'OpticalROM', FakeOpticalROM)
    yield


def test_failed_verification() -> None:
    assert failed_verification('fmt', 'bad') == {
        'format': 'fmt', 'passed': False, 'checks': [{'target': 'input', 'check': 'Structure', 'passed': False, 'detail': 'bad'}],
    }


@pytest.mark.parametrize('chained', [False, True])
def test_failed_rom_verification_header(chained: bool) -> None:
    header_error = HeaderValidationError('Header', 'Checksum', 'mismatch')
    error: Exception = header_error
    if chained:
        error = ValueError('wrapped')
        error.__cause__ = header_error
    result = failed_rom_verification('fmt', error)
    assert result['checks'] == [{'target': 'Header', 'check': 'Checksum', 'passed': False, 'detail': 'mismatch'}]
    assert not result['passed']


def test_failed_rom_verification_other() -> None:
    assert failed_rom_verification(None, ValueError('nope'))['checks'][0]['detail'] == 'nope'


def test_container_structure_error() -> None:
    result = verify_container(cast('Container', FakeContainer('c', error=ValueError('corrupt'))))
    assert result['checks'] == [{'target': 'c', 'check': 'Container structure', 'passed': False, 'detail': 'corrupt'}]


def test_compressed_payload_drained() -> None:
    container = FakeCompressed('c.gz')
    result = verify_container(cast('Container', container))
    assert result['passed']
    assert container.opened == 1
    assert result['checks'][-1]['check'] == 'Read payload and validate decoder integrity checks'


def test_compressed_payload_error_without_message() -> None:
    result = verify_container(cast('Container', FakeCompressed('c.gz', payload_error=EOFError())))
    assert result['checks'][-1] == {'target': 'c.gz', 'check': 'Read payload', 'passed': False, 'detail': 'EOFError'}
    assert not result['passed']


def test_archive_members() -> None:
    def digests() -> dict[str, ContainerHash]:
        return {'md5': ContainerHash(type='md5', value='x', valid=False)}

    archive = FakeArchive('a.zip', entries=(('m', digests, BytesIO),))
    result = verify_container(cast('Container', archive))
    assert [check['target'] for check in result['checks']] == ['a.zip', 'a.zip', 'a.zip/m', 'a.zip']
    assert not result['passed']


def test_archive_metadata_error() -> None:
    result = verify_container(cast('Container', FakeArchive('a.zip', hashes_error=ValueError('bad index'))))
    assert result['checks'][-1] == {
        'target': 'a.zip', 'check': 'Archive metadata and member listing', 'passed': False, 'detail': 'bad index',
    }


def test_progress_steps() -> None:
    steps: list[str] = []

    def step(description: str) -> nullcontext[None]:
        steps.append(description)
        return nullcontext()

    verify_container(cast('Container', FakeCompressed('c.gz')), step)
    assert steps == ['Checking c.gz structure', 'Verifying c.gz']


def test_rom_storage_not_submitted(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[Path] = []
    monkeypatch.setattr(verify_module, 'get_node', lambda path, **_kwargs: opened.append(path))
    submitted = Path('/in')
    rom = FakeROM(submitted / 'rom.bin', Path('/elsewhere/a.bin'), submitted / '..' / 'b.bin')
    result = verify_rom(cast('ROM', rom), submitted_path=submitted)
    skipped = [check for check in result['checks'] if check['check'] == 'Open ROM storage']
    assert [(check['target'], check['passed']) for check in skipped] == [('a.bin', None), ('b.bin', None)]
    assert opened == [submitted / 'rom.bin']
    assert result['passed']


def test_rom_storage_open_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def get_node(_path: Path, **_kwargs: object) -> None:
        raise OSError('missing')

    monkeypatch.setattr(verify_module, 'get_node', get_node)
    result = verify_rom(cast('ROM', FakeROM(Path('/rom.bin'))))
    assert result['checks'][0] == {'target': 'rom.bin', 'check': 'Open ROM storage', 'passed': False, 'detail': 'missing'}
    assert not result['passed']


def test_rom_storage_archive_member(monkeypatch: pytest.MonkeyPatch) -> None:
    archive = FakeArchive('a.zip')
    nodes = {Path('/a.zip/rom.bin'): FakeMember(archive), Path('/a.zip/other.bin'): FakeMember(archive)}
    monkeypatch.setattr(verify_module, 'get_node', lambda path, **_kwargs: nodes[path])
    result = verify_rom(cast('ROM', FakeROM(Path('/a.zip/rom.bin'), Path('/a.zip/other.bin'))))
    assert [check['check'] for check in result['checks']].count('Container structure') == 1


def test_flat_rom_header_field_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(verify_module, 'get_node', lambda _path, **_kwargs: None)
    rom = FakeFlatROM(Path('/rom.bin'))
    rom.headers = {'Header': FakeHeader()}
    rom.size = 0x40
    result = verify_rom(cast('ROM', rom))
    assert result['checks'][1:] == [
        {'target': 'ROM', 'check': 'File size', 'passed': False, 'detail': '64 bytes'},
        {'target': 'Header', 'check': 'good', 'passed': True, 'detail': 'ok'},
        {'target': 'Header', 'check': 'broken', 'passed': False, 'detail': 'KeyError'},
    ]


def test_optical_rom_chds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(verify_module, 'get_node', lambda _path, **_kwargs: None)
    recorded = FakeCHD(hashes={'sha1': ContainerHash(type='sha1', value='x', valid=True)})
    logical = FakeCHD()
    broken = FakeCHD(error=ValueError('hunk checksum mismatch'))
    rom = FakeOpticalROM(Path('/disc.chd'))
    rom._hash_chds = (recorded, logical, broken)
    result = verify_rom(cast('ROM', rom))
    assert result['checks'][1:] == [
        {'target': 'CHD 1', 'check': 'sha1', 'passed': True, 'detail': 'x'},
        {'target': 'CHD 2', 'check': 'Logical data and hunk checksums', 'passed': True, 'detail': ''},
        {'target': 'CHD 3', 'check': 'Logical data and checksums', 'passed': False, 'detail': 'hunk checksum mismatch'},
    ]
    assert recorded.reads == []
    assert logical.reads == [(0, 0x10_0000), (0x10_0000, 0x8_0000)]
    assert not result['passed']
