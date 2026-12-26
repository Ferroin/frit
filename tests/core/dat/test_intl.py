# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the filtering of the entries of ROM databases by region and language.

   The expected results follow the documentation of the filters of igir
   (https://igir.io/roms/filtering/) and the naming conventions of
   No-Intro and the GoodTools, as igir interprets them.'''

import pytest

from frit.core.dat.intl import LANGUAGE_CODES, REGION_CODES, entry_languages, entry_regions, language_pattern, region_pattern
from frit.core.dat.types import DatabaseEntry
lazy from frit.core.dat.filter import entry_matches
lazy from frit.core.dat.intl import LANGUAGES, REGIONS
lazy from frit.core.types.info import InfoProp


def _releases(*releases: dict[str, str]) -> frozendict[str, InfoProp]:
    return frozendict({'release': tuple(frozendict[str | int, InfoProp]({k: v for k, v in release.items()}) for release in releases)})


def _entry(name: str, *releases: dict[str, str]) -> DatabaseEntry:
    return DatabaseEntry(name=name, extra=_releases(*releases) if releases else frozendict())


def test_codes() -> None:
    '''The codes MUST be those igir lists and `SCA`, and the language of every region except Scandinavia MUST be a known language.'''
    assert REGION_CODES == (
        'ARG', 'ASI', 'AUS', 'BEL', 'BRA', 'CAN', 'CHN', 'DAN', 'EUR', 'FRA', 'FYN', 'GER', 'GRE', 'HK', 'HOL', 'ITA', 'JPN', 'KOR',
        'MEX', 'NOR', 'NZ', 'POR', 'RUS', 'SCA', 'SPA', 'SWE', 'TAI', 'UK', 'UNK', 'USA', 'WORLD',
    )
    assert LANGUAGE_CODES == ('DA', 'DE', 'EL', 'EN', 'ES', 'FI', 'FR', 'IT', 'JA', 'KO', 'NL', 'NO', 'PT', 'RU', 'SV', 'ZH')
    assert {region.language for region in REGIONS if region.code != 'SCA'} <= {language.code for language in LANGUAGES}


@pytest.mark.parametrize('name, regions', (
    ('Game (USA)', {'USA'}),
    ('Game (Japan, USA) (En)', {'JPN', 'USA'}),
    ('Game (USA, Europe) (Rev 1) (SGB Enhanced)', {'USA', 'EUR'}),
    ('Game (World) (Rev 1)', {'WORLD'}),
    ('Game (Australia)', {'AUS'}),
    ('Game (New Zealand)', {'NZ'}),
    ('Game (Korea)', {'KOR'}),
    ('Game (Hong Kong)', {'HK'}),
    ('Game (Spain)', {'SPA'}),
    ('Game (Taiwan)', {'TAI'}),
    ('Game (europe)', {'EUR'}),
    # GoodTools tags, of which only the first one in the order of the table counts.
    ('Game (U) [!]', {'USA'}),
    ('Game (E)', {'EUR'}),
    ('Game (J)', {'JPN'}),
    ('Game (C)', {'CAN'}),
    ('Game (CH)', {'CHN'}),
    ('Game (F)', {'FRA'}),
    ('Game (W)', {'WORLD'}),
    ('Game (UK)', {'UK'}),
    ('Game (u)', {'USA'}),
    ('Game (J) (U)', {'JPN'}),
    ('Game (U) (J)', {'JPN'}),
    # A group of region names takes precedence over tags.
    ('Game (U) (Japan)', {'JPN'}),
    ('Game (Scandinavia)', {'SCA'}),
    ('Game (Scandinavia) (U)', {'SCA'}),
    ('Game (USA, Scandinavia)', {'USA', 'SCA'}),
    ('Game (Unknown)', {'UNK'}),
    # `UK` is a name like any other, although igir only knows it as a tag.
    ('Game (UK, Australia)', {'UK', 'AUS'}),
    ('Game (UK) (Japan)', {'UK'}),
    ('Game (UK) (J)', {'UK'}),
    ('Game (UK, United Kingdom)', {'UK'}),
    # Names that are not in the table are left out, unlike in igir.
    ('Game (USA, Poland)', {'USA'}),
    ('Game (Poland, usa, Latin America, Japan) (Rev 1)', {'USA', 'JPN'}),
    ('Game (USA, Poland) (J)', {'USA'}),
    ('Game (Poland)', set()),
    ('Game (Poland, Latin America)', set()),
    ('Game (Poland) (U)', {'USA'}),
    # A group with only known names is used first, wherever it is.
    ('Game (USA, Poland) (Japan)', {'JPN'}),
    ('Game (World) (Europe, Latin America)', {'WORLD'}),
    ('Game (USA, Poland) (Europe, Poland)', {'USA'}),
    # A name has to be complete.
    ('Game (USA Version, Poland)', set()),
    ('Game (USA,Poland)', set()),
    ('Game (Europe) (Japan)', {'EUR'}),
    ('Game', set()),
    ('Game (Rev 1)', set()),
))
@pytest.mark.parametrize('code', REGION_CODES)
def test_region_from_name(name: str, regions: set[str], code: str) -> None:
    '''Regions MUST be found from the first group of region names in the name, or else the first tag found.'''
    assert entry_matches(region_pattern([code]), _entry(name)) == (code in regions)
    assert set(entry_regions(_entry(name))) == regions


@pytest.mark.parametrize('entry, regions', (
    (_entry('Game', {'region': 'EUR'}, {'region': 'JPN'}), {'EUR', 'JPN'}),
    (_entry('Game', {'region': 'usa'}), {'USA'}),
    (_entry('Game (World) (Rev 1)', {'region': 'EUR'}, {'region': 'JPN'}), {'WORLD'}),
    (_entry('Game (J)', {'region': 'USA'}), {'JPN'}),
    (_entry('Game', {'name': 'Game'}), set()),
))
@pytest.mark.parametrize('code', REGION_CODES)
def test_region_from_releases(entry: DatabaseEntry, regions: set[str], code: str) -> None:
    '''The regions of `release` elements MUST only be used when the name has no region.'''
    assert entry_matches(region_pattern([code]), entry) == (code in regions)
    assert set(entry_regions(entry)) == regions


def test_region_several() -> None:
    '''Entries of any of the regions given MUST match, as in the example `--filter-region AUS,NZ` of igir.'''
    pattern = region_pattern(['AUS', 'nz'])
    assert entry_matches(pattern, _entry('Game (New Zealand)'))
    assert entry_matches(pattern, _entry('Game (Australia, New Zealand)'))
    assert not entry_matches(pattern, _entry('Game (USA)'))


def test_region_case_sensitive() -> None:
    '''With `case_sensitive`, the regions given MUST only match in the case of the table and the case given.'''
    assert not entry_matches(region_pattern(['USA'], case_sensitive=True), _entry('Game (usa)'))
    assert entry_matches(region_pattern(['USA'], case_sensitive=True), _entry('Game (USA)'))
    assert not entry_matches(region_pattern(['USA'], case_sensitive=True), _entry('Game (u)'))
    assert not entry_matches(region_pattern(['USA'], case_sensitive=True), _entry('Game', {'region': 'usa'}))
    assert entry_matches(region_pattern(['usa'], case_sensitive=True), _entry('Game', {'region': 'usa'}))
    assert not entry_matches(region_pattern(['USA'], case_sensitive=True), _entry('Game (usa, Poland)'))
    assert entry_matches(region_pattern(['USA'], case_sensitive=True), _entry('Game (USA, Poland)'))
    # How the region is found does not depend on case.
    assert not entry_matches(region_pattern(['USA'], case_sensitive=True), _entry('Game (japan, Poland) (U)'))
    assert not entry_matches(region_pattern(['USA'], case_sensitive=True), _entry('Game (japan) (U)'))


@pytest.mark.parametrize('name, languages', (
    ('Game (Japan) (En) (Rev 1)', {'EN'}),
    ('Game (Canada) (Fr)', {'FR'}),
    ('Game (Europe) (En,Ja,Fr,De)', {'EN', 'JA', 'FR', 'DE'}),
    ('Game (Europe) (En+Fr)', {'EN', 'FR'}),
    ('Game (Europe) (en,fr)', {'EN', 'FR'}),
    ('Game (Europe) (En-GB)', {'EN'}),
    ('Game (Europe) (Fr,En-GB)', {'FR', 'EN'}),
    ('Game (Europe) (En-GB,Fr)', {'FR'}),
    ('Game (Europe) (En-GB-Fr)', {'EN'}),
    ('Game (Japan) (Zh)', {'ZH'}),
    ('Game (Europe) (Eng-Fre)', {'EN', 'FR'}),
    ('Game (Europe) (Dut)', {'NL'}),
    # Only the first group of each kind counts, and two-letter codes take precedence.
    ('Game (Japan) (En) (Fr)', {'EN'}),
    ('Game (Europe) (Eng) (De)', {'DE'}),
    # Without known codes, the languages are those of the regions.
    ('Game (Europe)', {'EN'}),
    ('Game (Japan, USA) (En) (Rev 1)', {'EN'}),
    ('Game (Germany)', {'DE'}),
    ('Game (Japan) (Xx)', {'JA'}),
    ('Game (Japan) (USA)', {'JA'}),
    ('Game (G)', {'DE'}),
    ('Game (USA, Japan)', {'EN', 'JA'}),
    ('Game', set()),
    ('Game (Scandinavia)', set()),
    ('Game (USA, Scandinavia)', {'EN'}),
    ('Game (USA, Poland)', {'EN'}),
    ('Game (UK, Japan)', {'EN', 'JA'}),
    ('Game (Poland)', set()),
))
@pytest.mark.parametrize('code', LANGUAGE_CODES)
def test_language_from_name(name: str, languages: set[str], code: str) -> None:
    '''Languages MUST be found from the language codes in the name, or else the regions of the entry.'''
    assert entry_matches(language_pattern([code]), _entry(name)) == (code in languages)
    assert set(entry_languages(_entry(name))) == languages


@pytest.mark.parametrize('entry, languages', (
    (_entry('Game', {'language': 'Ja'}), {'JA'}),
    (_entry('Game (USA)', {'language': 'Ja'}), {'JA'}),
    (_entry('Game (USA) (Fr)', {'language': 'Ja'}), {'FR'}),
    (_entry('Game (USA)', {'language': 'Xx'}), set()),
    (_entry('Game (USA)', {'region': 'JPN'}), {'EN'}),
    (_entry('Game', {'region': 'JPN'}), {'JA'}),
))
@pytest.mark.parametrize('code', LANGUAGE_CODES)
def test_language_from_releases(entry: DatabaseEntry, languages: set[str], code: str) -> None:
    '''The languages of `release` elements MUST be used before the languages of the regions when the name has none.'''
    assert entry_matches(language_pattern([code]), entry) == (code in languages)
    assert set(entry_languages(entry)) == languages


def test_language_empty_release() -> None:
    '''An empty `language` attribute of a `release` element MUST keep the languages of the regions from being used, as in igir.'''
    entry = _entry('Game', {'region': 'EUR', 'language': ''})
    assert entry_matches(region_pattern(['EUR']), entry)
    assert not entry_matches(language_pattern(['EN']), entry)
    assert entry_languages(entry) == ()
    assert entry_matches(language_pattern(['EN']), _entry('Game', {'region': 'EUR'}))


@pytest.mark.parametrize('entry, regions, languages', (
    (_entry('Game (USA, Europe, Japan)'), ('USA', 'EUR', 'JPN'), ('EN', 'JA')),
    (_entry('Game (Japan, usa, USA) (Fr,En,fr)'), ('JPN', 'USA'), ('FR', 'EN')),
    (_entry('Game (Europe) (Ger-Eng-Pol-Ger)'), ('EUR',), ('DE', 'EN')),
    (_entry('Game', {'region': 'usa', 'language': 'fr'}, {'region': 'XYZ', 'language': 'xx'}, {'region': 'JPN'}), ('USA', 'JPN'), ('FR',)),
    (_entry('Game', {'region': 'XYZ'}, {'region': ''}), (), ()),
))
def test_entry_order(entry: DatabaseEntry, regions: tuple[str, ...], languages: tuple[str, ...]) -> None:
    '''Regions and languages MUST be returned once each, in the order in which they are found, without those that are not known.'''
    assert entry_regions(entry) == regions
    assert entry_languages(entry) == languages


@pytest.mark.parametrize('entry, regions, languages', (
    # Dotless and long letters and the Kelvin sign, which are the same as `i`, `s`, and `k` for some comparisons.
    (_entry('Game (Ch\u0131na)'), (), ()),
    (_entry('Game (USA, Ru\u017f\u017fia, \u212aorea, Ru\u00dfia)'), ('USA',), ('EN',)),
    (_entry('Game (\u212a)'), (), ()),
    (_entry('Game (Germany) (\u017fv)'), ('GER',), ('DE',)),
    (_entry('Game (Germany) (\u017fpa)'), ('GER',), ('DE',)),
    (_entry('Game', {'region': 'u\u017fa', 'language': 'e\u017f'}), (), ()),
))
def test_other_letters(entry: DatabaseEntry, regions: tuple[str, ...], languages: tuple[str, ...]) -> None:
    '''Letters other than A to Z MUST NOT match these, in the same way for the codes of an entry and the patterns.'''
    assert entry_regions(entry) == regions
    assert entry_languages(entry) == languages
    assert [code for code in REGION_CODES if entry_matches(region_pattern([code]), entry)] == sorted(regions)
    assert [code for code in LANGUAGE_CODES if entry_matches(language_pattern([code]), entry)] == sorted(languages)


def test_language_several() -> None:
    '''Entries of any of the languages given MUST match, as in the example `--filter-language En,Ja` of igir.'''
    pattern = language_pattern(['En', 'JA'])
    assert entry_matches(pattern, _entry('Game (Japan)'))
    assert entry_matches(pattern, _entry('Game (Europe) (Fr,En)'))
    assert not entry_matches(pattern, _entry('Game (France)'))


def test_language_case_sensitive() -> None:
    '''With `case_sensitive`, the languages given MUST only match in the case given.'''
    assert entry_matches(language_pattern(['En'], case_sensitive=True), _entry('Game (Europe) (En,Fr)'))
    assert not entry_matches(language_pattern(['EN'], case_sensitive=True), _entry('Game (Europe) (En,Fr)'))
    assert entry_matches(language_pattern(['EN'], case_sensitive=True), _entry('Game (Europe) (Eng)'))
    assert not entry_matches(language_pattern(['EN'], case_sensitive=True), _entry('Game (Europe) (ENG)'))
    assert not entry_matches(language_pattern(['EN'], case_sensitive=True), _entry('Game', {'language': 'en'}))
    assert entry_matches(language_pattern(['EN'], case_sensitive=True), _entry('Game (Europe)'))
    # How the language is found does not depend on case.
    assert not entry_matches(language_pattern(['JA'], case_sensitive=True), _entry('Game (Japan) (en)'))


@pytest.mark.parametrize('function, codes, message', (
    (region_pattern, ['USA', 'XYZ'], 'Unknown region code XYZ;'),
    (region_pattern, ['', 'QQ'], 'Unknown region codes , QQ;'),
    (language_pattern, ['EN', 'XX'], 'Unknown language code XX;'),
    (language_pattern, ['e\u017f'], 'Unknown language code e\u017f;'),
    (region_pattern, [], 'No region codes given'),
    (language_pattern, [], 'No language codes given'),
))
def test_unknown_codes(function: object, codes: list[str], message: str) -> None:
    '''Missing and unknown codes, including the empty code of regions without one, MUST be rejected.'''
    assert callable(function)
    with pytest.raises(ValueError, match=message):
        function(codes)
