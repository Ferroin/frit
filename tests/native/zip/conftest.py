# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Test configuration for frit.native.zip tests.

   These tests MUST be runnable with only frit.native.zip installed, so
   nothing here may depend on the shared fixtures and helpers of the rest
   of the test suite, which require frit.core. They use no files from
   outside of this directory, and no marks.'''

from __future__ import annotations
