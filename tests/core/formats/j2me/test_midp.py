# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''MIDlet suite metadata as defined by JSR 118 and the JAR format.

   https://docs.oracle.com/javame/config/cldc/ref-impl/midp2.0/jsr118/javax/microedition/midlet/package-summary.html
   https://docs.oracle.com/en/java/javase/25/docs/specs/jar/jar.html
'''

from typing import TYPE_CHECKING
lazy from zipfile import ZipFile

import pytest

from frit.core.formats.j2me.midp import JAD, JAR, JADHeader, JARHeader
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_SUITE: Final = b'MIDlet-Name: Sample\nMIDlet-Version: 1.0\nMIDlet-Vendor: Example\n'
_MANIFEST: Final = b'Manifest-Version: 1.0\n' + _SUITE + (
    b'MIDlet-1: Sample,, test.Example\nMicroEdition-Profile: MIDP-2.0\nMicroEdition-Configuration: CLDC-1.1\n'
)
_DESCRIPTOR: Final = _SUITE + b'MIDlet-Jar-Size: 1234\nMIDlet-Jar-URL: sub/example.jar\n'


def test_jar(tmp_path: Path) -> None:
    path = tmp_path / 'suite.JAR'
    manifest = _MANIFEST.replace(b'Sample\n', b'Test \xc3\n \xa9\n') + b'\nName: classfile\nMIDlet-Name: Ignored\n'
    with ZipFile(path, 'w') as archive:
        archive.writestr('META-INF/MANIFEST.MF', manifest.replace(b'\n', b'\r\n'))
        archive.writestr('test/Example.class', b'\xca\xfe\xba\xbe')

    assert FORMAT_REGISTRY.detect_format(path) == [(JAR, FormatMatch.FULL_MATCH)]
    rom = JAR(path)
    check_ids(rom, path.read_bytes())
    header = rom.headers[JARHeader.META.name]
    assert header['MIDlet-Name'].value == 'Test é'
    assert header['MIDlets'].value == ['Sample,, test.Example']
    assert header['MicroEdition-Configuration'].value == 'CLDC-1.1'
    assert rom['data'].read() == path.read_bytes()


@pytest.mark.parametrize(('manifest', 'has_class'), (
    (None, True),
    (b'Manifest-Version: 1.0\nMain-Class: test.Example\n', True),
    (_MANIFEST, False),
    (_MANIFEST.replace(b'Sample,, test.Example', b',, test.Example'), True),
    (_MANIFEST.replace(b'Sample,, test.Example', b'Sample, icon.png,'), True),
    (_MANIFEST + b'MIDlet-Name: duplicate\n', True),
    (_MANIFEST + b'No colon here\n', True),
    (_MANIFEST + b'\0', True),
))
def test_invalid_jar(manifest: bytes | None, has_class: bool, tmp_path: Path) -> None:
    path = tmp_path / 'invalid.jar'
    with ZipFile(path, 'w') as archive:
        archive.writestr('README', b'Example')
        if manifest is not None:
            archive.writestr('META-INF/MANIFEST.MF', manifest)
        if has_class:
            archive.writestr('test/Example.class', b'\xca\xfe\xba\xbe')
    assert JAR.file_match(path) == FormatMatch.BAD_STRUCTURE


def test_jad_without_local_jar(tmp_path: Path) -> None:
    path = tmp_path / 'suite.jad'
    path.write_bytes(b'\xef\xbb\xbf' + _DESCRIPTOR.replace(b'\n', b'\r\n'))
    assert FORMAT_REGISTRY.detect_format(path) == [(JAD, FormatMatch.FULL_MATCH)]
    rom = JAD(path)
    check_ids(rom, path.read_bytes())
    header = rom.headers[JADHeader.META.name]
    assert header['MIDlet-Vendor'].value == 'Example'
    assert header['MIDlet-Jar-URL'].value == 'sub/example.jar'
    assert header['MIDlet-Jar-Size'].value == 1234
    assert header['MIDlets'].value == []
    assert header['MicroEdition-Profile'].value is None


@pytest.mark.parametrize('data', (
    _SUITE,
    _DESCRIPTOR.replace(b'1234', b'0'),
    _DESCRIPTOR.replace(b'1234', b'one'),
    _DESCRIPTOR.replace(b'sub/example.jar', b''),
))
def test_invalid_jad(data: bytes, tmp_path: Path) -> None:
    path = tmp_path / 'invalid.jad'
    path.write_bytes(data)
    assert JAD.file_match(path) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('newline', (b'\n', b'\r\n', b'\r'))
def test_jad_probe_matches_renamed_descriptor(newline: bytes, tmp_path: Path) -> None:
    path = tmp_path / 'suite.txt'
    path.write_bytes(b'\xef\xbb\xbf' + _DESCRIPTOR.replace(b'\n', newline))
    assert JAD.file_match(path) == FormatMatch.STRUCTURE_MATCH


def test_jad_suffix_allows_late_attributes(tmp_path: Path) -> None:
    path = tmp_path / 'late.jad'
    path.write_bytes(b'Description: ' + b'x' * (16 * 1024) + b'\n' + _DESCRIPTOR)

    assert JAD.file_match(path) == FormatMatch.FULL_MATCH
    assert JAD.file_match(path, ignore_extensions=True) == FormatMatch.NO_MATCH
    assert JAD(path).headers[JADHeader.META.name]['MIDlet-Jar-Size'].value == 1234
