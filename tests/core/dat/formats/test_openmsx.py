# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fixtures follow the softwaredb.xml files in the openMSX project.

   https://github.com/openMSX/openMSX/blob/RELEASE_20_0/share/softwaredb.xml
   https://github.com/openMSX/openMSX/blob/master/share/softwaredb.xml'''

from typing import TYPE_CHECKING
lazy import hashlib

import pytest

lazy from frit.core.dat.formats.logiqx import LogiqxDAT
lazy from frit.core.dat.formats.openmsx import OpenMSXXML
lazy from frit.core.dat.match import MatchKind
lazy from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.dat.types import DumpStatus
lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.core.types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

SHA1: Final = 'A' * 40
CURRENT: Final = f'''<!DOCTYPE softwaredb SYSTEM "softwaredb1.dtd">
<softwaredb timestamp="1700000000">
<!-- Credits -->
<![CDATA[Generated software database.]]>
<software title="Game &amp; Demo" system="MSX" company="Example" year="1985" country="JP" genmsxid="42">
    <rom sha1="{SHA1}" type="ASCII8" status="Verified" remark="First variant"/>
    <rom sha1="{'0' * 40}" type="Mirrored" status="Bad"/>
</software>
</softwaredb>
'''


@pytest.mark.parametrize('encoding', ('utf-8', 'utf-8-sig', 'utf-16'))
def test_current_database(tmp_path: Path, encoding: str) -> None:
    '''The current openMSX database MUST be detected and preserve metadata and ROM variants.'''
    path = tmp_path / 'softwaredb.xml'
    path.write_text('<?xml version="1.0"?>\n' + CURRENT, encoding=encoding)
    assert OpenMSXXML.file_match(path) is FormatMatch.FULL_MATCH
    assert LogiqxDAT.file_match(path) is FormatMatch.BAD_STRUCTURE
    assert DATABASE_REGISTRY.best_format(path) is OpenMSXXML

    database = OpenMSXXML(path)
    assert database.metadata.extra == {'timestamp': '1700000000'}
    entry, alternate = database
    assert entry.name == alternate.name == 'Game & Demo'
    assert entry.identifiers == alternate.identifiers == {'genmsxid': '42'}
    assert entry.extra == {'system': 'MSX', 'company': 'Example', 'year': '1985', 'country': 'JP'}
    first, = entry.items
    second, = alternate.items
    assert first.name == entry.name
    assert first.hashes == {'sha1': SHA1.lower()}
    assert first.extra == {'type': 'ASCII8', 'status': 'Verified', 'remark': 'First variant'}
    assert first.dump_status is DumpStatus.VERIFIED
    assert second.dump_status is DumpStatus.BAD


def test_legacy_database(tmp_path: Path) -> None:
    '''Legacy XML MUST preserve dumps, provenance and mapper metadata.'''
    path = tmp_path / 'softwaredb.xml'
    path.write_text(f'''<softwaredb>
    <software>
        <title>Game</title><genmsxid>42</genmsxid><system>MSX</system>
        <dump><original value="true">Cart</original>
            <megarom><type>ASCII16</type><hash>{SHA1}</hash><hash algo="unknown">1234</hash><remark>Retail</remark></megarom>
        </dump>
        <dump><rom><start>0x4000</start><hash algo="crc32">DEADBEEF</hash></rom></dump>
    </software>
</softwaredb>''', encoding='utf-8')
    database = OpenMSXXML(path)
    entry, alternate = database
    assert database.name == 'softwaredb'
    assert entry.name == 'Game'
    assert entry.identifiers == alternate.identifiers == {'genmsxid': '42'}
    first, = entry.items
    second, = alternate.items
    assert first.hashes == {'sha1': SHA1.lower()}
    assert first.extra == {'media_type': 'megarom', 'type': 'ASCII16', 'original': {'value': 'true', 'text': 'Cart'}, 'remark': 'Retail'}
    assert second.hashes == {'crc32': 'deadbeef'}
    assert second.extra == {'start': '0x4000'}


def test_empty_and_unrelated_xml(tmp_path: Path) -> None:
    '''An empty software database MUST be recognized, and other XML roots MUST be ignored.'''
    path = tmp_path / 'software.xml'
    path.write_text('<softwaredb/>', encoding='utf-8')
    assert not tuple(OpenMSXXML(path))
    path.write_text('<softwaredb-other/>', encoding='utf-8')
    assert OpenMSXXML.file_match(path) is FormatMatch.BAD_STRUCTURE


def test_invalid_entries(tmp_path: Path) -> None:
    '''Unterminated XML MUST fail when the entries are loaded.'''
    path = tmp_path / 'softwaredb.xml'
    path.write_text('<softwaredb><software title="Game">', encoding='utf-8')
    database = OpenMSXXML(path)
    with pytest.raises(InvalidFormat, match='Invalid XML'):
        len(database)


def test_alternative_roms_match_independently(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''A hash match against one of a title's alternatives MUST be exact.'''
    rom_path = tmp_path / 'game.sms'
    rom_path.write_bytes(get_test_data('synthetic.sms').read_bytes())
    sha1 = hashlib.sha1(rom_path.read_bytes(), usedforsecurity=False).hexdigest()
    path = tmp_path / 'softwaredb.xml'
    path.write_text(
        f'<softwaredb><software title="Game"><rom sha1="{sha1}"/><rom sha1="{"0" * 40}"/></software></softwaredb>',
        encoding='utf-8',
    )

    assert [(match.entry.name, match.kind) for match in OpenMSXXML(path).match(SMSModern(rom_path))] == [
        ('Game', MatchKind.EXACT),
    ]
