# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

def decode_batch(kind: int, payload: bytes, checksum: int = 0, *, threads: int = 1) -> tuple[bytes, int]: ...
