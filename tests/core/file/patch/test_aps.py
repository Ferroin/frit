# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for detecting APS patches.

Layouts follow https://github.com/btimofeev/UniPatcher/wiki/APS-(N64) and
https://github.com/btimofeev/UniPatcher/wiki/APS-(GBA), with the four-byte N64 destination size of the xPSapply.txt
erratum quoted there, which RomPatcher.js also uses.
'''

from types import SimpleNamespace
from typing import TYPE_CHECKING, Final, cast
lazy from pathlib import Path

import pytest

from frit.core.file.patch.aps import APSGBAFormat, APSN64Format
lazy from frit.core.file.patch import REGISTRY, UnreadablePatch, load_patch
lazy from frit.core.types.format import FormatMatch
lazy from tests.helpers import LockCheckedStream

if TYPE_CHECKING:
    from frit.core.file import FileObjectInfo

#: The record examples from the APS (N64) specification: three bytes at 0x15f9d0, and 0x10 repetitions of 0xff there.
N64_RECORDS: Final = bytes.fromhex('d0f9150003010203') + bytes.fromhex('d0f9150000ff10')
GBA_RECORD: Final = (0x10000).to_bytes(4, 'little') + bytes(4) + bytes(0x10000)


def n64_patch(patch_type: int = 0, *, encoding: int = 0, image_format: int = 1, records: bytes = N64_RECORDS) -> bytes:
    '''Build an APS (N64) patch with a destination size of 0x400000.'''
    header = b'APS10' + bytes((patch_type, encoding)) + b'Description'.ljust(50, b' ')

    if patch_type == 1:
        header += bytes((image_format,)) + b'NXE' + bytes(range(8)) + bytes(5)

    return header + (0x400000).to_bytes(4, 'little') + records


def gba_patch(records: int = 1) -> bytes:
    '''Build an APS (GBA) patch for a 0x20000 byte source and target.'''
    return b'APS1' + (0x20000).to_bytes(4, 'little') * 2 + GBA_RECORD * records


def write(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


@pytest.mark.parametrize('data', (
    n64_patch(),
    n64_patch(1),
    n64_patch(1, image_format=0),
    n64_patch(records=b''),
    n64_patch(1, records=b''),
))
def test_n64_valid(data: bytes, tmp_path: Path) -> None:
    '''Valid APS (N64) patches MUST match by structure, and fully with the .aps extension.'''
    assert APSN64Format.file_match(write(tmp_path, 'patch.aps', data)) == FormatMatch.FULL_MATCH
    assert APSN64Format.file_match(write(tmp_path, 'patch.bin', data)) == FormatMatch.STRUCTURE_MATCH
    assert APSN64Format.file_match(tmp_path / 'patch.aps', ignore_extensions=True) == FormatMatch.STRUCTURE_MATCH


@pytest.mark.parametrize('data', (
    n64_patch()[:0x3c],
    n64_patch(1, records=b'')[:-1],
    b'APS11' + n64_patch()[5:],
    n64_patch(2),
    n64_patch(encoding=1),
    n64_patch(1, image_format=2),
    n64_patch()[:-1],
    n64_patch() + b'\0',
    n64_patch() + bytes(5),
))
def test_n64_invalid(data: bytes, tmp_path: Path) -> None:
    '''Files that do not have the APS (N64) structure MUST NOT match, even with the .aps extension.'''
    assert APSN64Format.file_match(write(tmp_path, 'patch.aps', data)) == FormatMatch.BAD_STRUCTURE
    assert APSN64Format.file_match(write(tmp_path, 'patch.bin', data)) == FormatMatch.NO_MATCH


@pytest.mark.parametrize('records', (0, 1, 2))
def test_gba_valid(records: int, tmp_path: Path) -> None:
    '''Valid APS (GBA) patches MUST match by structure, and fully with the .aps extension.'''
    data = gba_patch(records)
    assert APSGBAFormat.file_match(write(tmp_path, 'patch.aps', data)) == FormatMatch.FULL_MATCH
    assert APSGBAFormat.file_match(write(tmp_path, 'patch.bin', data)) == FormatMatch.STRUCTURE_MATCH


@pytest.mark.parametrize('data', (
    b'APS1' + bytes(7),
    b'APS2' + gba_patch()[4:],
    gba_patch()[:-1],
    gba_patch() + b'\0',
    n64_patch(),
))
def test_gba_invalid(data: bytes, tmp_path: Path) -> None:
    '''Files that do not have the APS (GBA) structure MUST NOT match, even with the .aps extension.'''
    assert APSGBAFormat.file_match(write(tmp_path, 'patch.aps', data)) == FormatMatch.BAD_STRUCTURE
    assert APSGBAFormat.file_match(write(tmp_path, 'patch.bin', data)) == FormatMatch.NO_MATCH


@pytest.mark.parametrize('cls, data', ((APSN64Format, n64_patch(1)), (APSGBAFormat, gba_patch())))
def test_file_object_info(cls: type[APSN64Format | APSGBAFormat], data: bytes) -> None:
    '''Detection MUST read shared streams only while holding their stream_lock(), and restore their position.'''
    stream = LockCheckedStream(data)
    stream.seek(3, 2)
    info = cast('FileObjectInfo', SimpleNamespace(file=stream, path=Path('patch.aps')))
    assert cls.file_match(info) == FormatMatch.FULL_MATCH
    assert stream.tell() == len(data) + 3


@pytest.mark.parametrize('data, expected', ((n64_patch(), 'aps-n64'), (gba_patch(), 'aps-gba')))
def test_detect(data: bytes, expected: str, tmp_path: Path) -> None:
    '''Each APS variant MUST be detected as its own format, and MUST NOT be loadable.'''
    path = write(tmp_path, 'patch.aps', data)
    detected = REGISTRY.detect_format(path)
    assert [(x.META.id, y) for x, y in detected] == [(expected, FormatMatch.FULL_MATCH)]
    assert not detected[0][0].META.read

    with pytest.raises(UnreadablePatch):
        load_patch(path, detected[0][0])
