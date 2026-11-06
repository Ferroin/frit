# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Header handling code for ROM formats

   frit differentiates between header fields, which are the segments of
   the raw header data that encode various values, and header data items,
   which are the user-facing values parsed from the header fields.'''

from __future__ import annotations
