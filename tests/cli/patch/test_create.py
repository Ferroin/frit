# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for patch creation and conversion output safety.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click.testing', 'frit.cli.patch.create', 'frit.core.file.patch.ips', 'frit.core.file.patch.ups', 'io', 'pytest', 'typing',
)

from io import BytesIO
from typing import TYPE_CHECKING, Final, cast

import pytest

from click.testing import CliRunner

import frit.cli.patch.create as create_module

from frit.core.file.patch.ips import IPSPatch
from frit.core.file.patch.ups import UPSPatch

if TYPE_CHECKING:
    from pathlib import Path

    from frit.core.types.file import RWBinaryFile


@pytest.mark.parametrize('mode', ('create', 'convert'))
@pytest.mark.parametrize('existing', (False, True))
def test_patch_output(
    mode: str, existing: bool, source_file: Path, ips_file: Path, tmp_path: Path,
) -> None:
    '''Creation and conversion MUST preserve existing outputs and publish valid new ones.'''
    output = source_file if existing else tmp_path / 'output.ips'
    target = tmp_path / 'target'
    target.write_bytes(b'abXYef')
    command = create_module.create if mode == 'create' else create_module.convert
    second = target if mode == 'create' else ips_file
    result = CliRunner().invoke(command, ('ips', str(source_file), str(second), str(output)))
    assert source_file.read_bytes() == b'abcdef'
    assert not tuple(tmp_path.glob('.frit-*'))
    if existing:
        assert result.exit_code != 0
        assert 'already exists' in result.output
    else:
        assert result.exit_code == 0, result.output
        destination = tmp_path / 'patched'
        with IPSPatch(output) as patch, destination.open('w+b') as stream:
            patch.apply(BytesIO(b'abcdef'), cast('RWBinaryFile', stream))
        assert destination.read_bytes() == b'abXYef'


def _create(tmp_path: Path, fmt: str, *flags: str) -> tuple[int, str, bytes | None]:
    source = tmp_path / 'source.bin'
    source.write_bytes(b'abcdef')
    target = tmp_path / 'target.bin'
    target.write_bytes(b'abXYef')
    output = tmp_path / f'out-{len(tuple(tmp_path.iterdir()))}'
    arguments = tuple(item for flag in flags for item in ('--flag', flag))
    result = CliRunner().invoke(create_module.create, (*arguments, fmt, str(source), str(target), str(output)))
    return result.exit_code, result.output, output.read_bytes() if output.exists() else None


@pytest.mark.parametrize('flags, magic', (((), b'PATCH'), (('ips32',), b'IPS32'), (('ips32=yes',), b'IPS32'), (('ips32=0',), b'PATCH')))
def test_create_ips32_flag(flags: tuple[str, ...], magic: bytes, tmp_path: Path) -> None:
    '''The ips32 flag MUST force IPS32 output, per https://zerosoft.zophar.net/ips.php and the IPS32 header.'''
    code, output, data = _create(tmp_path, 'ips', *flags)
    assert code == 0, output
    assert data is not None and data.startswith(magic)


@pytest.mark.parametrize('fmt, flags, adler', (
    ('vcdiff', (), False),
    ('vcdiff', ('xdelta3',), True),
    ('xdelta3', (), True),
    ('XDELTA3', (), True),
    ('xdelta3', ('xdelta3=false',), False),
))
def test_create_xdelta3_flag(fmt: str, flags: tuple[str, ...], adler: bool, tmp_path: Path) -> None:
    '''The xdelta3 flag, and the xdelta3 alias by default, MUST set the VCD_ADLER32 window indicator bit.'''
    code, output, data = _create(tmp_path, fmt, *flags)
    assert code == 0, output
    assert data is not None
    # RFC 3284 section 4.1: the header indicator follows the four magic bytes, and is zero
    # for an uncompressed patch, so the first window indicator follows it.
    assert data[0x4] == 0
    assert bool(data[0x5] & 0x4) is adler


@pytest.mark.parametrize('fmt, flag, message', (
    ('ips', 'unknown', "Unknown flag 'unknown' for ips patches (supported: ips32)"),
    ('ups', 'ips32', "Unknown flag 'ips32' for ups patches (supported: none)"),
    ('ips', 'ips32=maybe', "Invalid boolean value 'maybe' for flag 'ips32'"),
))
def test_create_invalid_flag(fmt: str, flag: str, message: str, tmp_path: Path) -> None:
    '''Invalid flags MUST be rejected as usage errors without creating output.'''
    code, output, data = _create(tmp_path, fmt, flag)
    assert code == 2
    assert message in ' '.join(output.split())
    assert data is None
    assert not tuple(tmp_path.glob('.frit-*'))


def test_create_repeated_flag(tmp_path: Path) -> None:
    '''Flags given more than once MUST be rejected.'''
    code, output, data = _create(tmp_path, 'ips', 'ips32', 'ips32=false')
    assert code == 2
    assert "Flag 'ips32' given more than once" in output
    assert data is None


def test_convert_flags(source_file: Path, tmp_path: Path) -> None:
    '''Conversion MUST pass flags to the target format.'''
    target = b'abXYef'
    ups = tmp_path / 'patch.ups'
    ups.write_bytes(UPSPatch.generate(BytesIO(b'abcdef'), BytesIO(target)))
    output = tmp_path / 'converted.ips'
    result = CliRunner().invoke(create_module.convert, ('--flag', 'ips32', 'ips', str(source_file), str(ups), str(output)))
    assert result.exit_code == 0, result.output
    assert output.read_bytes().startswith(b'IPS32')
