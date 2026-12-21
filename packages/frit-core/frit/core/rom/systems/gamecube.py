# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Identification of Nintendo GameCube discs shared by the formats of several manufacturers.'''

from typing import TYPE_CHECKING

lazy from ..optical.base import libretro_disc_suffix

if TYPE_CHECKING:
    from typing import Final


# Regions RetroArch's detect_gc_game() (tasks/task_database_cue.c) maps the fourth character of the game code to.
_LIBRETRO_REGIONS: Final = frozendict({
    'E': 'USA',
    'J': 'JPN',
    'P': 'EUR',
    'X': 'EUR',
    'Y': 'FAH',
    'D': 'NOE',
    'S': 'ESP',
    'F': 'FRA',
    'I': 'ITA',
    'H': 'HOL',
})


def libretro_serial(game_code: str, source: str) -> str | None:
    '''The serial number RetroArch's detect_gc_game() (tasks/task_database_cue.c) derives for a GameCube disc.

       This is `DL-DOL-`, the game code, the multi-disc suffix described for
       frit.core.rom.optical.base.libretro_disc_suffix() derived from `source`, a hyphen, and a region derived from the
       fourth character of the game code as in `_LIBRETRO_REGIONS`. None is returned when RetroArch detects no
       serial number: when the game code starts with a NUL byte or space, or its fourth character is not one of
       those regions. A game code with a NUL byte elsewhere also gives None, as RetroArch then reads an
       uninitialized byte as the region.'''
    if not game_code or game_code[0] == ' ' or '\0' in game_code or game_code[3] not in _LIBRETRO_REGIONS:
        return None

    return f'DL-DOL-{game_code}{libretro_disc_suffix(source)}-{_LIBRETRO_REGIONS[game_code[3]]}'
