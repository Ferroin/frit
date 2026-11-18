# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Generic optical media disc image formats.'''

from typing import TYPE_CHECKING

from . import bd, cd, dvd, sacd, umd
from .bd import BD_VIDEO, BDVideoCHD, BDVideoCHDCD, BDVideoCUE, BDVideoISO
from .cd import (AUDIO_CD, CDEG, CDEGCCD, CDEGCHD, CDEGCUE, CDEGMDS, CDG, CDGCCD, CDGCHD, CDGCUE, CDGMDS, ENHANCED_CD,
                 PHOTO_CD, SUPER_VIDEO_CD, VIDEO_CD, AudioCDCCD, AudioCDCHD, AudioCDCUE, AudioCDMDS, EnhancedCDCCD,
                 EnhancedCDCHD, EnhancedCDCUE, EnhancedCDMDS, PhotoCDCCD, PhotoCDCHD, PhotoCDCUE, PhotoCDMDS, SuperVideoCDCCD,
                 SuperVideoCDCHD, SuperVideoCDCUE, SuperVideoCDMDS, VideoCDCCD, VideoCDCHD, VideoCDCUE, VideoCDMDS)
from .dvd import DVD_VIDEO, DVDVideoCHD, DVDVideoCHDCD, DVDVideoCUE, DVDVideoISO, DVDVideoMDS
from .sacd import SACD, SACDCHD, SACDCHDCD, SACDCUE, SACDISO
from .umd import UMD_VIDEO, UMDVideoCHD, UMDVideoCHDCD, UMDVideoCUE, UMDVideoISO

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'AUDIO_CD',
    'AudioCDCHD',
    'AudioCDCUE',
    'AudioCDCCD',
    'AudioCDMDS',
    'BDVideoCHD',
    'BDVideoCHDCD',
    'BDVideoCUE',
    'BDVideoISO',
    'BD_VIDEO',
    'CDEG',
    'CDEGCHD',
    'CDEGCUE',
    'CDEGCCD',
    'CDEGMDS',
    'CDG',
    'CDGCHD',
    'CDGCUE',
    'CDGCCD',
    'CDGMDS',
    'DVDVideoCHD',
    'DVDVideoCHDCD',
    'DVDVideoCUE',
    'DVDVideoISO',
    'DVDVideoMDS',
    'DVD_VIDEO',
    'ENHANCED_CD',
    'EnhancedCDCHD',
    'EnhancedCDCUE',
    'EnhancedCDCCD',
    'EnhancedCDMDS',
    'PHOTO_CD',
    'PhotoCDCHD',
    'PhotoCDCUE',
    'PhotoCDCCD',
    'PhotoCDMDS',
    'SACD',
    'SACDCHD',
    'SACDCHDCD',
    'SACDCUE',
    'SACDISO',
    'SUPER_VIDEO_CD',
    'SuperVideoCDCHD',
    'SuperVideoCDCUE',
    'SuperVideoCDCCD',
    'SuperVideoCDMDS',
    'UMDVideoCHD',
    'UMDVideoCHDCD',
    'UMDVideoCUE',
    'UMDVideoISO',
    'UMD_VIDEO',
    'VIDEO_CD',
    'VideoCDCHD',
    'VideoCDCUE',
    'VideoCDCCD',
    'VideoCDMDS',
    'bd',
    'cd',
    'dvd',
    'sacd',
    'umd',
)
