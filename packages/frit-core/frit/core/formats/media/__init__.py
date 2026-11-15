# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Generic optical media disc image formats.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'typing',
)

from typing import TYPE_CHECKING

from . import bd, cd, dvd, sacd, umd
from .bd import BD_VIDEO, BDVideoCHD, BDVideoCHDCD, BDVideoCUE, BDVideoISO
from .cd import (AUDIO_CD, CDEG, CDEGCHD, CDEGCUE, CDG, CDGCHD, CDGCUE, ENHANCED_CD, PHOTO_CD, SUPER_VIDEO_CD, VIDEO_CD, AudioCDCHD,
                 AudioCDCUE, EnhancedCDCHD, EnhancedCDCUE, PhotoCDCHD, PhotoCDCUE, SuperVideoCDCHD, SuperVideoCDCUE, VideoCDCHD, VideoCDCUE)
from .dvd import DVD_VIDEO, DVDVideoCHD, DVDVideoCHDCD, DVDVideoCUE, DVDVideoISO
from .sacd import SACD, SACDCHD, SACDCHDCD, SACDCUE, SACDISO
from .umd import UMD_VIDEO, UMDVideoCHD, UMDVideoCHDCD, UMDVideoCUE, UMDVideoISO

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'AUDIO_CD',
    'AudioCDCHD',
    'AudioCDCUE',
    'BDVideoCHD',
    'BDVideoCHDCD',
    'BDVideoCUE',
    'BDVideoISO',
    'BD_VIDEO',
    'CDEG',
    'CDEGCHD',
    'CDEGCUE',
    'CDG',
    'CDGCHD',
    'CDGCUE',
    'DVDVideoCHD',
    'DVDVideoCHDCD',
    'DVDVideoCUE',
    'DVDVideoISO',
    'DVD_VIDEO',
    'ENHANCED_CD',
    'EnhancedCDCHD',
    'EnhancedCDCUE',
    'PHOTO_CD',
    'PhotoCDCHD',
    'PhotoCDCUE',
    'SACD',
    'SACDCHD',
    'SACDCHDCD',
    'SACDCUE',
    'SACDISO',
    'SUPER_VIDEO_CD',
    'SuperVideoCDCHD',
    'SuperVideoCDCUE',
    'UMDVideoCHD',
    'UMDVideoCHDCD',
    'UMDVideoCUE',
    'UMDVideoISO',
    'UMD_VIDEO',
    'VIDEO_CD',
    'VideoCDCHD',
    'VideoCDCUE',
    'bd',
    'cd',
    'dvd',
    'sacd',
    'umd',
)
