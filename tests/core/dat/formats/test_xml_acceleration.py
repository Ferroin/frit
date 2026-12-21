# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Check XML entry parsing through the native and Python paths.'''

from typing import TYPE_CHECKING
lazy import sys

lazy from io import BytesIO
lazy from unittest.mock import patch

import pytest

lazy from frit.core.dat.formats import _logiqx, logiqx, mame_listxml
lazy from frit.core.types.format import InvalidFormat

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from frit.core.dat.base import FileDatabase

_BODY: Final = '''<machine name="Test" cloneof="base" id="7" type="original">
    <description> A <!-- comment -->&amp; <![CDATA[B]]><child/>ignored</description>
    <description lang="en">Other</description>
    <category>Test</category><year>2000</year><year estimated="yes">2001</year>
    <chip name="cpu"/><driver status="good"/>
    <rom name="test.bin" size="8" crc=" ABCD " status="VERIFIED" serial="S"/><sample/>
</machine>'''


@pytest.mark.parametrize('root', ('datafile', 'mame'))
def test_xml_entry_parity(tmp_path: Path, root: str) -> None:
    pytest.importorskip('frit.native.dat')
    database_type: type[FileDatabase]
    if root == 'mame':
        database_type = mame_listxml.MAMEListXML
        doctype = '<!DOCTYPE mame [<!ATTLIST machine state NMTOKENS " a b ">]>'
    else:
        database_type = logiqx.LogiqxDAT
        doctype = '<!DOCTYPE datafile SYSTEM "datafile.dtd">'

    path = tmp_path / 'test.xml'
    path.write_text(
        f'<?xml version="1.0"?>\n{doctype}\n<{root}>{_BODY}</{root}>',
        encoding='utf-8-sig',
    )
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setitem(sys.modules, 'frit.native.dat', None)
        pure = tuple(database_type(path))

    database = database_type(path)
    with patch.object(logiqx, '_elements', side_effect=AssertionError('Entry parsing fell back to Python')):
        accelerated = tuple(database)
    assert accelerated == pure
    assert tuple(accelerated[0].extra) == tuple(pure[0].extra)
    assert accelerated[0].name == 'Test'
    if root == 'mame':
        assert accelerated[0].extra['state'] == 'a b'


@pytest.mark.parametrize('payload', (
    b'<?xml version="1.0" encoding="ISO-8859-1"?><datafile><game name="\xe9"/></datafile>',
    b'<datafile><game name="Large"><rom size="18446744073709551616"/></game></datafile>',
    b'<datafile><game xmlns:x="urn:test" x:extra="attribute"/></datafile>',
))
def test_xml_fallback_matches_python(payload: bytes) -> None:
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setitem(sys.modules, 'frit.native.dat', None)
        expected = _logiqx._load_xml_entries(BytesIO(payload), 'datafile', logiqx._entry)
    assert _logiqx._load_xml_entries(BytesIO(payload), 'datafile', logiqx._entry) == expected


@pytest.mark.parametrize('payload', (
    b'<datafile><game><rom size="-1"/></game></datafile>',
    b'<datafile><game a="1"b="2"/></datafile>',
    b'<datafile><game/><game>',
    b'<!DOCTYPE datafile [<!ENTITY custom "text">]><datafile><game>&custom;</game></datafile>',
))
def test_xml_error_matches_python(payload: bytes) -> None:
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setitem(sys.modules, 'frit.native.dat', None)
        with pytest.raises(InvalidFormat) as expected:
            _logiqx._load_xml_entries(BytesIO(payload), 'datafile', logiqx._entry)
    with pytest.raises(InvalidFormat) as actual:
        _logiqx._load_xml_entries(BytesIO(payload), 'datafile', logiqx._entry)
    assert str(actual.value) == str(expected.value)
