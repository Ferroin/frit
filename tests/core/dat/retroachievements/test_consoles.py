# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.retroachievements.consoles.

   Console IDs are checked against the `RC_CONSOLE_*` values in `rc_consoles.h`
   from RetroAchievements' rcheevos library.'''


import pytest

from frit.core.formats._platform import Platform
lazy from frit.core.dat.retroachievements.consoles import CONSOLE_IDS, console_id


@pytest.mark.parametrize('platform, expected', (
    (Platform.SEGA_MEGA_DRIVE, 1),            # RC_CONSOLE_MEGA_DRIVE
    (Platform.NINTENDO_GAME_BOY_COLOR, 6),    # RC_CONSOLE_GAMEBOY_COLOR
    (Platform.NINTENDO_ENTERTAINMENT_SYSTEM, 7),  # RC_CONSOLE_NINTENDO
    (Platform.NINTENDO_FAMICOM_DISK_SYSTEM, 81),  # RC_CONSOLE_FAMICOM_DISK_SYSTEM
    (Platform.NEC_PC_ENGINE_CD, 76),          # RC_CONSOLE_PC_ENGINE_CD
    (Platform.SONY_PLAYSTATION_2, 21),        # RC_CONSOLE_PLAYSTATION_2
    (Platform.SEGA_DREAMCAST, 40),            # RC_CONSOLE_DREAMCAST
    (Platform.THREEDO, 43),                   # RC_CONSOLE_3DO
    (Platform.NINTENDO_DSI, 78),              # RC_CONSOLE_NINTENDO_DSI
    (Platform.UZEBOX, 80),                    # RC_CONSOLE_UZEBOX
    (Platform.BANDAI_WONDERSWAN_COLOR, 53),   # RC_CONSOLE_WONDERSWAN
    (Platform.ARDUBOY, 71),                   # RC_CONSOLE_ARDUBOY
    (Platform.ARDUBOY_FX, 71),                # RC_CONSOLE_ARDUBOY
))
def test_console_ids(platform: Platform, expected: int) -> None:
    '''Platforms MUST map to the rcheevos console IDs.'''
    assert CONSOLE_IDS[platform] == expected
    assert console_id(platform) == expected
    assert console_id(str(platform)) == expected


def test_unmapped() -> None:
    '''Platforms without a RetroAchievements console, and unknown platforms, MUST have no console ID.'''
    for platform in (Platform.UNKNOWN, Platform.DVD_VIDEO, Platform.PICO_8, Platform.SEGA_TERA_DRIVE):
        assert platform not in CONSOLE_IDS
        assert console_id(platform) is None

    assert console_id('Not a platform') is None


def test_mapping() -> None:
    '''Every mapping MUST be from a Platform to a known rcheevos game console ID.'''
    assert all(isinstance(platform, Platform) for platform in CONSOLE_IDS)
    assert all(isinstance(value, int) and 1 <= value <= 82 for value in CONSOLE_IDS.values())


def test_console_ids_unknown_platform_returns_empty() -> None:
    '''console_ids() MUST return an empty tuple for an unmapped platform.'''
    from frit.core.dat.retroachievements.consoles import console_ids

    assert console_ids(Platform.UNKNOWN, format_id='raw') == ()

