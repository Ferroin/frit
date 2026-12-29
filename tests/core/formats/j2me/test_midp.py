# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''MIDlet suite metadata as defined by JSR 118 and the JAR format.

   https://docs.oracle.com/javame/config/cldc/ref-impl/midp2.0/jsr118/javax/microedition/midlet/package-summary.html
   https://docs.oracle.com/en/java/javase/25/docs/specs/jar/jar.html
'''

from typing import TYPE_CHECKING
lazy from zipfile import ZipFile

import pytest

from frit.core.formats.j2me.midp import JAD, JADJAR, JAR, JADHeader, JARHeader
from frit.core.rom.exceptions import ROMTooSmall
from frit.core.rom.header.exceptions import BadHeader
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.file.node import join_archive_member
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.format import InvalidFormat
lazy from frit.core.util import rename_path

if TYPE_CHECKING:
    from collections.abc import Callable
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


def _write_jar(path: Path, manifest: bytes = _MANIFEST) -> Path:
    with ZipFile(path, 'w') as archive:
        archive.writestr('META-INF/MANIFEST.MF', manifest)
        archive.writestr('test/Example.class', b'\xca\xfe\xba\xbe')
    return path


def _write_jad(path: Path, url: str, *, size: int = 1234) -> Path:
    path.write_bytes(_SUITE + f'MIDlet-Jar-Size: {size}\nMIDlet-Jar-URL: {url}\n'.encode())
    return path


def test_jad_with_jar(get_test_data: Callable[[str], Path]) -> None:
    '''A real descriptor next to its JAR file MUST be detected as a pair, which RetroArch identifies by the descriptor.'''
    path, jar = get_test_data('CellGarden.jad'), get_test_data('CellGarden.jar')
    assert FORMAT_REGISTRY.detect_format(path) == [(JADJAR, FormatMatch.FULL_MATCH)]
    assert FORMAT_REGISTRY.detect_format(jar) == [(JAR, FormatMatch.FULL_MATCH)]

    rom = JADJAR(path)
    check_ids(rom, path.read_bytes())
    assert {name: part.read() for name, part in rom.items()} == {x.name: x.read_bytes() for x in (path, jar)}
    assert rom.primary_path == path
    assert rom.secondary_paths == (jar,)
    assert rom.renamable_files == {}
    assert {view.name: view.path for view in rom.match_views} == {path.name: path, jar.name: jar}
    assert set(rom.hashes.components) == {path.name, jar.name}
    assert rom.mismatches == ()
    assert rom.attributes['MIDlet-Name'] == 'Cell Garden'
    assert rom.attributes['MIDlet-Jar-Size'] == '17983'
    assert rom.attributes['Manifest-Version'] == '1.0'

    info = rom.info
    assert info['attributes'] == rom.attributes
    assert info['mismatches'] == ()
    assert info['headers'] == {name: header.info for name, header in rom.headers.items()}
    assert set(rom.headers) == {JADHeader.META.name, JARHeader.META.name}


@pytest.mark.parametrize(('url', 'jar'), (
    ('other.jar', 'other.jar'),
    ('./other.JAR', 'other.JAR'),
    ('My%20Suite%20%C3%A9.jar', 'My Suite \xe9.jar'),
))
def test_pair_by_url(url: str, jar: str, tmp_path: Path) -> None:
    '''A relative URL is resolved against the location of the descriptor, and takes precedence over a JAR file with the same name.'''
    target = _write_jar(tmp_path / jar)
    _write_jar(tmp_path / 'suite.jar')
    path = _write_jad(tmp_path / 'suite.jad', url)

    assert FORMAT_REGISTRY.detect_format(path) == [(JADJAR, FormatMatch.FULL_MATCH)]
    rom = JADJAR(path)
    assert rom.secondary_paths == (target,)
    # Only the name of the JAR file is recorded in another file.
    assert rom.renamable_files == {path: '.jad'}


@pytest.mark.parametrize('url', (
    'http://example.com/suite.jar',
    'http://example.com/get?file=other.jar',
    'sub/other.jar',
    '../other.jar',
    '%2E%2E%2Fother.jar',
    'C:other.jar',
    'other.zip',
    'missing.jar',
    'invalid.jar',
))
def test_pair_by_name(url: str, tmp_path: Path) -> None:
    '''A JAR file with the name of the descriptor MUST be used if the URL does not lead to a suite next to the descriptor.'''
    directory = tmp_path / 'games'
    (directory / 'sub').mkdir(parents=True)
    for other in (tmp_path / 'other.jar', directory / 'other.jar', directory / 'other.zip', directory / 'sub' / 'other.jar'):
        _write_jar(other)
    (directory / 'invalid.jar').write_bytes(b'not a ZIP archive, but long enough')
    jar = _write_jar(directory / 'suite.jar')
    path = _write_jad(directory / 'suite.jad', url)

    assert FORMAT_REGISTRY.detect_format(path) == [(JADJAR, FormatMatch.FULL_MATCH)]
    rom = JADJAR(path)
    assert rom.secondary_paths == (jar,)
    assert rom.renamable_files == {path: '.jad', jar: '.jar'}

    for file, ending in rom.renamable_files.items():
        rename_path(file, directory / f'renamed{ending}')
    assert JADJAR(directory / 'renamed.jad').secondary_paths == (directory / 'renamed.jar',)


def test_pair_by_url_with_other_case(tmp_path: Path) -> None:
    '''Names that differ only in case MUST count as shared, as some emulators ignore the case when pairing files.'''
    jar = _write_jar(tmp_path / 'suite.jar')
    rom = JADJAR(_write_jad(tmp_path / 'SUITE.JAD', 'suite.jar'))
    assert rom.secondary_paths == (jar,)
    assert rom.renamable_files == {}


def test_pair_with_uppercase_names(tmp_path: Path) -> None:
    _write_jar(tmp_path / 'SUITE.JAR')
    path = _write_jad(tmp_path / 'SUITE.JAD', 'http://example.com/suite')
    assert FORMAT_REGISTRY.detect_format(path) == [(JADJAR, FormatMatch.FULL_MATCH)]
    assert JADJAR(path).secondary_paths[0].samefile(tmp_path / 'SUITE.JAR')


def test_mismatched_pair(tmp_path: Path) -> None:
    '''A pair MUST load even if the files disagree, with the attributes of the descriptor taking precedence.'''
    _write_jar(tmp_path / 'suite.jar', _MANIFEST.replace(b'Version: 1.0\nMIDlet-Vendor: Example', b'Version: 1.1\nMIDlet-Vendor: Other'))
    rom = JADJAR(_write_jad(tmp_path / 'suite.jad', 'suite.jar'))
    assert rom.mismatches == ('MIDlet-Version', 'MIDlet-Vendor', 'MIDlet-Jar-Size')
    assert rom.attributes['MIDlet-Version'] == '1.0'
    assert rom.attributes['MIDlet-1'] == 'Sample,, test.Example'


@pytest.mark.parametrize('jar', (None, b'not a ZIP archive, but long enough'))
def test_jad_without_usable_jar(jar: bytes | None, tmp_path: Path) -> None:
    '''A descriptor MUST be reported on its own if there is no suite next to it.'''
    if jar is not None:
        (tmp_path / 'suite.jar').write_bytes(jar)
    path = _write_jad(tmp_path / 'suite.jad', 'suite.jar')
    assert JADJAR.file_match(path) == FormatMatch.BAD_STRUCTURE
    assert FORMAT_REGISTRY.detect_format(path) == [(JAD, FormatMatch.FULL_MATCH)]
    with pytest.raises(InvalidFormat, match='no matching JAR file'):
        JADJAR(path)


@pytest.mark.parametrize(('data', 'error'), ((_SUITE, BadHeader), (b'', ROMTooSmall)))
def test_invalid_descriptor_with_jar(data: bytes, error: type[Exception], tmp_path: Path) -> None:
    _write_jar(tmp_path / 'suite.jar')
    path = tmp_path / 'suite.jad'
    path.write_bytes(data)
    assert JADJAR.file_match(path) == FormatMatch.BAD_STRUCTURE
    with pytest.raises(error):
        JADJAR(path)


def test_pair_without_jad_extension(tmp_path: Path) -> None:
    _write_jar(tmp_path / 'suite.jar')

    renamed = _write_jad(tmp_path / 'suite.txt', 'suite.jar')
    assert JADJAR.file_match(renamed) == FormatMatch.NO_MATCH
    assert FORMAT_REGISTRY.detect_format(renamed) == [(JAD, FormatMatch.STRUCTURE_MATCH)]


def test_pair_in_archive(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    path = tmp_path / 'pair.zip'
    with ZipFile(path, 'w') as archive:
        for name in ('CellGarden.jad', 'CellGarden.jar'):
            archive.write(get_test_data(name), f'game/{name}')

    member = join_archive_member(path, 'game/CellGarden.jad')
    assert FORMAT_REGISTRY.detect_format(member) == [(JADJAR, FormatMatch.FULL_MATCH)]
    assert FORMAT_REGISTRY.detect_format(path) == [(JADJAR, FormatMatch.FULL_MATCH)]

    rom = JADJAR(path)
    assert rom.path == member
    assert rom.secondary_paths == (join_archive_member(path, 'game/CellGarden.jar'),)
    check_ids(rom, get_test_data('CellGarden.jad').read_bytes())


@pytest.mark.parametrize('names', (
    ('CellGarden.jar',),
    ('CellGarden.jar', 'first/CellGarden.jad', 'second/CellGarden.jad'),
))
def test_jar_in_archive(names: tuple[str, ...], get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''An archive MUST be reported as the JAR file it holds if there is no single descriptor to pair it with.'''
    path = tmp_path / 'suite.zip'
    with ZipFile(path, 'w') as archive:
        for name in names:
            archive.write(get_test_data(name.rpartition('/')[2]), name)
    assert FORMAT_REGISTRY.detect_format(path) == [(JAR, FormatMatch.FULL_MATCH)]


def test_adding_jar_changes_detection(tmp_path: Path) -> None:
    '''A JAR file added after a descriptor was checked MUST be noticed.'''
    path = _write_jad(tmp_path / 'suite.jad', 'suite.jar')
    assert FORMAT_REGISTRY.detect_format(path) == [(JAD, FormatMatch.FULL_MATCH)]
    _write_jar(tmp_path / 'suite.jar')
    assert FORMAT_REGISTRY.detect_format(path) == [(JADJAR, FormatMatch.FULL_MATCH)]
