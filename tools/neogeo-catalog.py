# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Generate the NeoSD chip catalog from MAME hash/neogeo.xml on stdout.

   From the repository root, regenerate the bundled catalog with:
   uv run --no-group pex-bootstrap tools/neogeo-catalog.py /path/to/mame/hash/neogeo.xml \
       > packages/frit-core/frit/core/formats/snk/neogeo-layouts.txt
   Record the upstream revision in REUSE.toml.
   Only ordinary boards with fully populated regions and supported wiring qualify.
'''

from typing import TYPE_CHECKING
lazy import sys

lazy from importlib import import_module
lazy from typing import cast

if TYPE_CHECKING:
    from types import ModuleType
    from typing import Final

    # The runtime parser is defusedxml.
    from xml.etree.ElementTree import Element  # nosec B405

REGIONS: Final = ('maincpu', 'fixed', 'audiocpu', 'ymsnd:adpcma', 'ymsnd:adpcmb', 'sprites')


def records(game: Element) -> list[str]:
    part = game.find('part')
    if part is None or part.find('feature') is not None:
        return []
    result = []
    for area in part.findall('dataarea'):
        name = area.attrib['name']
        if name not in REGIONS:
            return []
        region = REGIONS.index(name)
        stride = 2 if region == 5 else 1
        ends = [0, 1][:stride]
        loads = iter(area.findall('rom'))
        for rom in loads:
            flag = rom.get('loadflag')
            if flag != {0: 'load16_word_swap', 5: 'load16_byte'}.get(region) or not rom.get('sha1'):
                return []
            size = int(rom.attrib['size'], 0)
            offset = int(rom.attrib['offset'], 0)
            lane = offset % stride
            swap = region == 0 and offset == size and ends[lane] == 0
            if swap:
                more = next(loads, None)
                if more is None or more.get('loadflag') != 'continue' or int(more.attrib['offset'], 0) or int(more.attrib['size'], 0) != size:
                    return []
                offset = 0
                size *= 2
            if offset != ends[lane]:
                return []
            ends[lane] += size * stride
            result.append(f'{region} {offset:x} {size:x} {int(swap)} {rom.attrib["crc"]} {rom.attrib["sha1"]} {rom.attrib["name"]}')
        if stride == 2 and ends[1] != ends[0] + 1:
            return []
    return result


def main() -> None:
    parser = cast('ModuleType', import_module('defusedxml.ElementTree'))
    tree: Element = parser.parse(sys.argv[1]).getroot()
    sys.stdout.write('# Generated from MAME hash/neogeo.xml (CC0-1.0) with tools/neogeo-catalog.py.\n')
    sys.stdout.write('# @set<TAB>year<TAB>publisher<TAB>title<TAB>shared V1 prefix size(hex)\n')
    sys.stdout.write('# Chip rows: region offset(hex) size(hex) swap_halves crc32 sha1 filename\n')
    for game in sorted(tree.findall('software'), key=lambda element: element.attrib['name']):
        rows = records(game)
        if rows:
            title = game.findtext('description', '').split(' (NG')[0]
            # Blue's Journey routes delta-T through the whole sample bank, with the first MiB also presented on V1.
            shared_v1 = 0x100000 if game.attrib['name'] in ('bjourney', 'bjourneyh') else 0
            sys.stdout.write(f'@{game.attrib["name"]}\t{game.findtext("year", "")}\t{game.findtext("publisher", "")}\t{title}\t{shared_v1:x}\n')
            sys.stdout.write('\n'.join(rows) + '\n')


if __name__ == '__main__':
    main()
