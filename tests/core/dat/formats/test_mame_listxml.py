# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fixtures follow the output of `mame -listxml`, as written by src/frontend/mame/infoxml.cpp in the MAME project.

   https://github.com/mamedev/mame/blob/master/src/frontend/mame/infoxml.cpp'''

from typing import TYPE_CHECKING

import pytest

lazy from frit.core.dat.formats.logiqx import LogiqxDAT
lazy from frit.core.dat.formats.mame_listxml import MAMEListXML
lazy from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.dat.types import DumpStatus, ItemKind
lazy from frit.core.types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

SHA1: Final = 'ab' * 20
LIST: Final = f'''<?xml version="1.0"?>
<!DOCTYPE mame [
<!ELEMENT mame (machine+)>
\t<!ATTLIST mame build CDATA #IMPLIED>
\t<!ATTLIST mame debug (yes|no) "no">
\t<!ATTLIST mame mameconfig CDATA #REQUIRED>
\t<!ELEMENT machine (description, year?, manufacturer?, rom*, disk*, chip*, driver?)>
\t\t<!ATTLIST machine name CDATA #REQUIRED>
\t\t<!ATTLIST rom name CDATA #REQUIRED>
]>

<mame build="0.999 (mame0999)" debug="no" mameconfig="10">
\t<machine name="testgame" sourcefile="test/testgame.cpp" romof="testbios">
\t\t<description>Test Game</description>
\t\t<year>1999</year>
\t\t<manufacturer>Example</manufacturer>
\t\t<biosset name="default" description="Default BIOS" default="yes"/>
\t\t<rom name="game.bin" size="4" crc="12345678" sha1="{SHA1}" region="maincpu" offset="0"/>
\t\t<rom name="missing.bin" size="8" status="nodump" region="gfx" offset="0"/>
\t\t<disk name="testdisk" sha1="{SHA1}" region="ide" index="0" writable="no"/>
\t\t<device_ref name="z80"/>
\t\t<chip type="cpu" tag="maincpu" name="Zilog Z80" clock="4000000"/>
\t\t<display tag="screen" type="raster" rotate="0" width="256" height="224" refresh="60"/>
\t\t<input players="2" coins="2"><control type="joy" player="1" buttons="2"/></input>
\t\t<dipswitch name="Lives" tag="DSW" mask="3"><dipvalue name="3" value="3" default="yes"/></dipswitch>
\t\t<driver status="good" emulation="good" savestate="supported"/>
\t</machine>
\t<machine name="testgamej" sourcefile="test/testgame.cpp" cloneof="testgame" romof="testgame">
\t\t<description>Test Game (Japan)</description>
\t\t<rom name="game.bin" merge="game.bin" size="4" crc="12345678" sha1="{SHA1}" region="maincpu" offset="0"/>
\t\t<sample name="explode"/>
\t</machine>
\t<machine name="z80" sourcefile="src/devices/cpu/z80/z80.cpp" isdevice="yes" runnable="no">
\t\t<description>Zilog Z80</description>
\t</machine>
</mame>
'''


@pytest.mark.parametrize('encoding', ('utf-8', 'utf-8-sig'))
def test_machine_list(tmp_path: Path, encoding: str) -> None:
    '''A machine list MUST be detected, and MUST keep the file data of each machine without its hardware description.'''
    path = tmp_path / 'mame.xml'
    path.write_text(LIST, encoding=encoding)
    assert MAMEListXML.file_match(path) is FormatMatch.FULL_MATCH
    assert LogiqxDAT.file_match(path) is FormatMatch.BAD_STRUCTURE
    assert DATABASE_REGISTRY.best_format(path) is MAMEListXML

    database = MAMEListXML(path)
    metadata = database.metadata
    assert (metadata.name, metadata.description, metadata.version) == ('MAME', 'MAME 0.999 (mame0999)', '0.999 (mame0999)')
    assert metadata.extra == {'debug': 'no', 'mameconfig': '10'}

    game, clone, device = database
    assert (game.name, game.description, game.parent) == ('testgame', 'Test Game', None)
    assert set(game.extra) == {'sourcefile', 'romof', 'year', 'manufacturer', 'biosset', 'device_ref', 'driver'}
    assert game.extra['driver'] == {'status': 'good', 'emulation': 'good', 'savestate': 'supported'}
    assert game.extra['device_ref'] == {'name': 'z80'}
    rom, missing, disk = game.items
    assert (rom.name, rom.size, rom.kind) == ('game.bin', 4, ItemKind.ROM)
    assert rom.hashes == {'crc32': '12345678', 'sha1': SHA1}
    assert rom.extra == {'region': 'maincpu', 'offset': '0'}
    assert missing.dump_status is DumpStatus.NODUMP
    assert (disk.kind, disk.size, disk.hashes) == (ItemKind.DISK, None, {'sha1': SHA1})

    assert (clone.parent, clone.extra) == ('testgame', {'sourcefile': 'test/testgame.cpp', 'romof': 'testgame'})
    assert [(item.name, item.kind) for item in clone.items] == [('game.bin', ItemKind.ROM), ('explode', ItemKind.SAMPLE)]
    assert clone.items[0].extra['merge'] == 'game.bin'
    assert (device.items, device.extra['isdevice']) == ((), 'yes')


def test_legacy_list(tmp_path: Path) -> None:
    '''Lists written before MAME 0.162, with `game` elements and no DTD, MUST be read, and a missing build MUST be allowed.'''
    path = tmp_path / 'mame.xml'
    path.write_text('<mame><game name="old"><description>Old</description><rom name="a" size="1" crc="00000000"/></game></mame>')
    assert MAMEListXML.file_match(path) is FormatMatch.FULL_MATCH
    database = MAMEListXML(path)
    assert (database.metadata.description, database.metadata.version) == ('MAME', None)
    assert [entry.name for entry in database] == ['old']


@pytest.mark.parametrize('content', (
    '<datafile><game name="x"/></datafile>',
    '<softwarelist name="x"/>',
    '<!DOCTYPE softwarelist><softwarelist name="x"/>',
))
def test_other_xml_not_detected(tmp_path: Path, content: str) -> None:
    '''XML documents with other root elements MUST NOT be detected.'''
    path = tmp_path / 'other.xml'
    path.write_text(content)
    assert MAMEListXML.file_match(path) is not FormatMatch.FULL_MATCH


def test_invalid_list(tmp_path: Path) -> None:
    '''Malformed XML and a DTD for another root element MUST be rejected.'''
    path = tmp_path / 'mame.xml'
    path.write_text('<mame build="1"><machine name="x">')
    with pytest.raises(InvalidFormat, match='Invalid XML'):
        tuple(MAMEListXML(path))

    path.write_text('<!DOCTYPE mame><datafile/>')
    with pytest.raises(InvalidFormat, match='Root element'):
        MAMEListXML(path).metadata
