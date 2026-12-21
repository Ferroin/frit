# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Decode filesystem timestamps without inventing timezones or missing date fields.

   Layouts follow Microsoft's FAT specification (directory entries), ECMA-119
   sections 8.4.26.1 and 9.1.5, ECMA-167 part 1 section 7.3, and the ProDOS Technical Reference
   appendix B, with Windows FILETIME values as described for the FILETIME structure in the Win32 API documentation.
   Invalid and unspecified timestamps are omitted rather than making
   otherwise readable files inaccessible.
'''

lazy from datetime import date, datetime, timedelta, timezone


def fat_timestamps(entry: bytes) -> dict[str, object]:
    '''Read FAT creation, last-write, and date-only last-access timestamps.'''
    result: dict[str, object] = {}
    for key, date_offset, time_offset in (('created', 0x10, 0xe), ('modified', 0x18, 0x16), ('accessed', 0x12, None)):
        raw_date = int.from_bytes(entry[date_offset:date_offset + 2], 'little')
        try:
            day = date(1980 + (raw_date >> 9), (raw_date >> 5) & 15, raw_date & 31)
            if time_offset is None:
                result[key] = day.isoformat()
                continue
            raw_time = int.from_bytes(entry[time_offset:time_offset + 2], 'little')
            value = datetime(day.year, day.month, day.day, raw_time >> 11, (raw_time >> 5) & 63, (raw_time & 31) * 2)
            if key == 'created':
                if entry[0xd] > 199:
                    continue
                value += timedelta(milliseconds=entry[0xd] * 10)
            result[key] = value.isoformat()
        except ValueError:
            continue
    return result


def iso_timestamp(data: bytes) -> dict[str, object]:
    '''Read a seven-byte ISO 9660 directory recording time, including its UTC offset.'''
    value = iso_short_timestamp(data)
    return {} if value is None else {'recorded': value}


def iso_short_timestamp(data: bytes) -> str | None:
    '''Read a seven-byte ECMA-119 section 9.1.5 timestamp, including its UTC offset.'''
    try:
        offset = int.from_bytes(data[6:7], 'little', signed=True)
        if len(data) < 7 or not -48 <= offset <= 52:
            return None
        value = datetime(1900 + data[0], data[1], data[2], data[3], data[4], data[5], tzinfo=timezone(timedelta(minutes=offset * 15)))
    except ValueError:
        return None
    return value.isoformat()


def iso_long_timestamp(data: bytes) -> str | None:
    '''Read a seventeen-byte ECMA-119 section 8.4.26.1 timestamp, including its UTC offset.

       All-zero digits denote an unspecified time.'''
    digits = data[:16]
    if len(data) < 17 or not digits.isdigit() or not digits.strip(b'0'):
        return None
    offset = int.from_bytes(data[16:17], 'little', signed=True)
    if not -48 <= offset <= 52:
        return None
    year, month, day, hour, minute, second, hundredths = (int(digits[start:start + 2]) for start in range(2, 16, 2))
    year += int(digits[:2]) * 100
    try:
        value = datetime(year, month, day, hour, minute, second, hundredths * 10000, tzinfo=timezone(timedelta(minutes=offset * 15)))
    except ValueError:
        return None
    return value.isoformat()


def udf_timestamp(data: bytes) -> str | None:
    '''Read an ECMA-167 timestamp, preserving unspecified/local timezone semantics.'''
    kind_zone = int.from_bytes(data[:2], 'little')
    zone = kind_zone & 0xfff
    if zone & 0x800:
        zone -= 0x1000
    try:
        tz = timezone(timedelta(minutes=zone)) if kind_zone >> 12 == 1 and zone != -2047 else None
        if any(part > 99 for part in data[9:12]):
            return None
        value = datetime(int.from_bytes(data[2:4], 'little'), data[4], data[5], data[6], data[7], data[8],
                         microsecond=data[9] * 10000 + data[10] * 100 + data[11], tzinfo=tz)
    except ValueError:
        return None
    return value.isoformat()


def filetime_timestamp(value: int) -> str | None:
    '''Read a Windows FILETIME, counting 100-nanosecond intervals in UTC since 1601-01-01.

       Zero denotes an unspecified time. Sub-microsecond precision is truncated.'''
    if not value:
        return None
    try:
        timestamp = datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=value // 10)
    except OverflowError:
        return None
    return timestamp.isoformat()


def prodos_timestamps(entry: bytes) -> dict[str, object]:
    '''Read ProDOS creation/modification times, with the ProDOS 2.0.3 year mapping.'''
    result: dict[str, object] = {}
    for key, offset in (('created', 0x18), ('modified', 0x21)):
        raw_date = int.from_bytes(entry[offset:offset + 2], 'little')
        year = raw_date >> 9
        try:
            value = datetime((2000 if year < 40 else 1900) + year, (raw_date >> 5) & 15, raw_date & 31,
                             entry[offset + 3] & 31, entry[offset + 2] & 63)
        except ValueError:
            continue
        result[key] = value.isoformat()
    return result


def cpm_timestamp(data: bytes) -> str | None:
    '''Read CP/M Plus local days-since-1978 and BCD hour/minute fields (Programmer's Guide 2.3.8).'''
    days = int.from_bytes(data[:2], 'little')
    if not days or any(part & 15 > 9 or part >> 4 > 9 for part in data[2:4]):
        return None
    try:
        value = datetime(1978, 1, 1) + timedelta(days=days - 1)
        return value.replace(hour=(data[2] >> 4) * 10 + (data[2] & 15), minute=(data[3] >> 4) * 10 + (data[3] & 15)).isoformat()
    except ValueError:
        return None
