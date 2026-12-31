# Trimmed ROM Detection and Restoration

- **Author:** Austin S. Hemmelgarn
- **Status:** Accepted
- **Date:** 2026-12-30

--------------------------------------------------------------------------------

## Overview

A cartridge dump often ends in padding: a run of `0x00` or `0xFF` bytes that fills the unused part of the chip. Many
tools remove this padding to save space, which is called trimming. A trimmed ROM usually still works, but its size and
hashes no longer match those in DATs, the lists of known good dumps that FRIT identifies ROMs with. FRIT therefore
cannot identify it by its data ([issue #34](https://github.com/Ferroin/frit/issues/34)).

With this design, FRIT puts the padding back in memory and compares the result with the DATs. If the hashes match, FRIT
knows which dump the file came from, and can write that dump again. This covers Game Boy Advance (GBA), DS, DSi and 3DS
cartridge dumps.

The design has three parts:

- **Matching.** Each ROM format can state how its trimmed ROMs are restored. Every command that matches ROMs against
  DATs uses these rules, and formats from plugins can define their own.
- **Rom Weaver formats.** Rom Weaver, a ROM tool, can add a footer to a trimmed file that records how to restore it.
  Five new formats recognize these files, give access to the full data, and convert to and from the untrimmed formats.
- **Writing.** `frit manage` writes the full dump by default. `--no-untrim` keeps the trimmed file as it is.

This design extends [dat.md](dat.md), which describes matching, [rom.md](rom.md), which describes ROM formats,
[manage.md](manage.md) and [plugin-api.md](plugin-api.md).

## Glossary

[dat.md](dat.md) defines *view* and the kinds of match, such as `DERIVED`. [manage.md](manage.md) defines *item*,
*entry* or *game*, *container* and *loose file*. This document also uses:

- **Full dump, full data:** a dump with all of its padding, as DATs list it, and its contents.
- **Trim, trimmed ROM:** to remove padding from the end of a dump, and the file that results.
- **Untrim, untrimmed:** to add the removed padding again, and data that has all of its padding.
- **Padding byte:** the value that the padding consists of, normally `0x00` or `0xFF`.
- **Candidate:** a possible full dump of a file, given by a size and a padding byte. Most candidates are wrong.
- **Known sizes:** the cartridge sizes that a format lists for full dumps.
- **Declared size:** the size of the full dump that the header of a ROM states, as for DS, DSi and 3DS.
- **Selected hashes:** the hashes that the user has chosen for matching. By default, these include CRC32 and SHA-1.
- **Strong hash:** a selected hash other than CRC32 and XXH3, which are those in `WEAK_HASHES`.
- **Match by data:** a match by size and hashes, as opposed to one by file name, serial number or another identifier.
- **Footer:** the 12 bytes that Rom Weaver can add at the end of a trimmed file. They hold the padding byte, the number
  of bytes removed, and a checksum of the footer itself. An older version has 14 bytes.
- **CCI and ZCCI:** a 3DS cartridge dump, and the same dump in a compressed file.
- **DSi-enhanced:** a DS game with additional data for the DSi, which older tools cut off.
- **Fixdat:** a DAT of the files that are missing from a collection.

## The Problem

A user whose collection contains trimmed ROMs has games that FRIT does not recognize as such:

- `dat match` and `dat report` show them as unmatched, or matched only by name, serial number or another identifier.
- `manage` does not copy them when it selects games with DATs.
- `dat fixdat` lists them as missing, although the user has all of the data except the padding.

The user can only find another dump, or untrim each file with another tool. For that, they must know that the file is
trimmed, and what its original size and padding byte were. For GBA, nothing in a file without a footer records the size.

Trimming cannot be recognized from the file alone, unless it has a footer. A small file is no evidence. In the
collection used for testing, 11 of 45 3DS images are shorter than their header says, but none is a trimmed cartridge
dump: they are downloadable titles that were converted to cartridge images. Only a DAT can confirm a restored dump.

## Goals

1. **Recognize trimmed ROMs.** A trimmed GBA, DS, DSi or 3DS cartridge dump matches the DAT entry of its full dump in
   every command that matches by data, under the conditions in "The padding search". This includes DATs without CRC32s.
2. **Matches need proof.** The restored data has to match by its size and a strong hash. A ROM that already matches an
   entry of a DAT by data gets no further matches in that DAT from untrimming.
3. **A distinct result.** The match is of the existing kind `DERIVED`, and states that padding was restored. The output
   shows the stored size, the full size and the padding byte. Matching by file name does not change.
4. **Little extra time.** If a DAT records CRC32s, a file that matches nothing is read at most once more, to calculate
   its CRC32.
5. **Rules in the format.** Each format states whether its ROMs can be untrimmed, and by which rules. A plugin can do
   this for its own format without changes to FRIT.
6. **Rom Weaver formats.** A GBA, DS, DSi, CCI or ZCCI file with a valid footer is identified as trimmed without a DAT,
   and provides its full data. It can be converted to the untrimmed format, and the untrimmed format to it.
7. **Full dumps from `manage`.** By default, `manage` writes the full dump of a trimmed ROM, so the output matches the
   DAT. With `--no-untrim`, it writes the file unchanged, including a footer. The MCP tool has the same setting.
8. **The setting decides between copies.** If a trimmed and an untrimmed file both supply an item, `manage` uses the
   untrimmed one by default, and the trimmed one with `--no-untrim`. This comes before all other preferences, such as
   loose files over files in containers.
9. **Trimmed games are present.** `dat fixdat` does not list a file as missing if a trimmed ROM matches it.
10. **Tested with real tools.** Synthetic ROMs that were trimmed by Rom Weaver (all systems), RetroMultiTools (GBA and
    DS) and ndstrim-rs (DS and DSi) match the full ROMs they were made from. GodMode9 (all systems) and GodMode9i (DS
    and DSi) are tested too if they can be run. The cases in "Known limits" are excepted.

## Non-Goals

- Reporting a file as trimmed because it is smaller than its header says, or because of its name.
- Restoring data other than padding made of one repeated byte. This excludes DS trims that lost the 136-byte signature
  after the game data, DSi and DSi-enhanced games that lost their DSi data, and trims that removed both `00` and `FF`
  bytes. See "Known limits".
- Full dumps whose size is neither a known size nor declared by the ROM, such as some GBA homebrew, unless the file has
  a footer.
- Encrypted dumps, and dumps with the header of a copier.
- Looking for trims in patched ROMs, with or without a footer. The Rom Weaver formats still support patches, which apply
  to the stored file, as for any other ROM.
- 3DS formats without cartridge padding (CIA, CXI, 3DSX), 3DS bundles, and DSi downloadable titles.
- Files that were trimmed twice, by another tool and then by Rom Weaver, whose footer only records the second time.
- NDSTokyoTrim, whose source and download are not available.
- Trimming ROMs in `manage` without being asked to. `--no-untrim` keeps files that are already trimmed, and does not
  trim others. Only `--convert` with a Rom Weaver format as the target does.

## Open Questions

None at present.

## Critical User Journeys (CUJs)

### CUJ 1: Organize a collection with trimmed ROMs

- **Given:** a No-Intro DAT for the GBA, and a directory in which some of the ROMs are trimmed.
- **When:** the user runs `frit manage SOURCE TARGET`.
- **Then:**
  - Each trimmed ROM whose full dump is in the DAT is written with its padding, under the name in the DAT.
  - The files written match the DAT without untrimming.
  - A game that is present both trimmed and untrimmed is written from the untrimmed file.
  - The summary states how many ROMs were untrimmed. The source files do not change.

### CUJ 2: Keep ROMs trimmed

- **Given:** the same collection, and a flash cartridge with little space.
- **When:** the user runs `frit manage --no-untrim SOURCE TARGET`.
- **Then:**
  - Trimmed ROMs are written unchanged, under the names in the DAT. A footer is kept.
  - A game that is present both trimmed and untrimmed is written from the trimmed file, even if the untrimmed one is a
    loose file and the trimmed one is in a container.
  - A game that is only present untrimmed is written untrimmed. To trim it as well, the user adds `--convert
    gba=gba-rwt`.
  - With `--convert`, the trimmed data is converted. A trimmed CCI becomes a ZCCI that holds the trimmed image, and a
    footer stays inside it.
  - The same command run again finds the files in place, and does not report them as different.

### CUJ 3: Find out what a file is

- **Given:** a trimmed DS ROM without a footer, and a DAT that lists its full dump.
- **When:** the user runs `frit dat match` on it.
- **Then:** the output names the game, and shows that the match needed padding, with both sizes and the padding byte.

### CUJ 4: A file with a footer and no DAT

- **Given:** a homebrew GBA ROM that Rom Weaver trimmed with a footer. No DAT lists it.
- **When:** the user runs `frit rom info` on it, and then converts it to the untrimmed format. Another user runs `frit
  manage --dat none SOURCE TARGET` on a folder with it.
- **Then:**
  - `rom info` names the Rom Weaver format, the full size and the padding byte.
  - The conversion writes the full ROM.
  - `manage` writes the full ROM too, and reports that it was restored from its footer and not verified by a DAT.

### CUJ 5: List missing games

- **Given:** a collection in which one game exists only as a trimmed ROM.
- **When:** the user runs `frit dat fixdat`.
- **Then:** the game is not in the fixdat.

### CUJ 6: A ROM that is not trimmed

- **Given:** a small homebrew ROM, or a 3DS title that was converted to a cartridge image. No DAT lists it.
- **When:** the user runs any command that matches it against DATs.
- **Then:** it stays unmatched, as today. Nothing states that it is trimmed.

### CUJ 7: A format from a plugin

- **Given:** a plugin with a format for another cartridge system, which states its known sizes and padding bytes.
- **When:** the user runs `frit dat match` or `frit manage` on a trimmed ROM of that system.
- **Then:** the ROM is matched and written as in the journeys above.

## Technical Plan (Architecture)

### Overview of matching

```text
 ROM, loaded as today
   |
   v
 1. Compare its data and identifiers with every DAT ---- match by data in a DAT ----> done for that DAT
   |
   |  for each DAT without a match by data
   v
 2. Ask the format of the ROM for candidates (size, padding byte)
   |      none: format without trimming rules, patches applied, or size not possible
   v
 3. Leave out sizes that the DAT does not record
   |
   v
 4. Calculate the CRC32 of each candidate, and look it up
   |      not in the DAT: no match, unless the DAT has a file of this size without a CRC32
   v
 5. Build the full data of the candidate, hash it, compare size and all selected hashes
   |
   v
 6. DERIVED match, with the derivation PADDING_RESTORED
```

Steps 2 to 5 are called the *padding search* below.

### Components

| Component | Status | Role |
| --- | --- | --- |
| `frit.core.rom.trim` | New | Trimming rules, candidates, the part that adds padding, and the CRC32 calculation |
| `frit.core.rom.cartridge.rom_weaver` | New | Reading and writing the footer. The new package is where `packages/frit-core/AGENTS.md` places helpers for cartridge formats |
| `frit.core.rom.base` | Changed | `trimming` parameter for formats, named parts for candidates, new derivation |
| `frit.core.rom.hash` | Changed | Keeps the hashes of these parts |
| `frit.core.dat` (`match`, `base`, `collection`, `frit_cache`) | Changed | The padding search |
| `frit.core.formats.nintendo` (`gba`, `ds`, `n3ds`) | Changed | Rules for the existing formats, and the five new formats |
| `frit.frontend._common` (`selection`, `plan`, `write`) | Changed | Choice of copies, and writing trimmed or full data |
| `frit manage`, MCP `manage` | Changed | `--untrim/--no-untrim`, and `untrim` |
| `frit rom info`, `dat match`, `dat report`, `dat fixdat`, and their MCP tools | Changed | Show that padding was restored |

### Rules in the format

A ROM format states its rules with a new, optional class parameter, `trimming`. Without it, the format is never
searched. Like the other parameters, it is not inherited. It holds:

- **Known sizes:** the sizes that a full dump can have.
- **Padding bytes:** `0x00` and `0xFF` unless stated otherwise.
- **Declared size:** an optional function that reads the size of the full dump from the ROM. If it is given, exactly
  this size is tried, whether or not it is a known size. It MUST NOT be smaller than the smallest known size, larger
  than twice the largest one, or larger than the largest file that the format accepts. A ROM that declares any other
  size has no candidates. If the format has no such function, every known size is tried.
- **Part:** the part of the ROM that lacks the padding. This is `raw`, the stored file, unless stated otherwise.
- **Part format:** the ID of the format that this part has once it is untrimmed. This is the format itself unless stated
  otherwise.
- **Derivations:** what else was done to the data, such as `DECOMPRESSED` for ZCCI.

FRIT makes the candidates from these rules. They are all larger than the data that is present. A method of the ROM
returns them, so a format can override it if its candidates do not follow from fixed rules, as the footer formats do.

| Format | Known sizes (powers of two) | Declared size | Limits of the declared size | Part | Part format |
| --- | --- | --- | --- | --- | --- |
| GBA | 64 KiB to 64 MiB | None | None | `raw` | GBA |
| DS | 1 MiB to 512 MiB | Device capacity | 1 MiB to 512 MiB | `raw` | DS |
| DSi | 32 MiB to 512 MiB | Device capacity | 32 MiB to 512 MiB | `raw` | DSi |
| CCI | 128 MiB to 4 GiB | Media size | 128 MiB to 8 GiB | `raw` | CCI |
| ZCCI | 128 MiB to 4 GiB | Media size | 128 MiB to 8 GiB | `data` | CCI |

All of them use both padding bytes. The upper limit leaves room for one size above those that are known, as for 3DS, and
still rejects the sizes that a damaged header can declare. DS and DSi files above 512 MiB are not accepted by FRIT.

Known sizes are not tried in addition to a declared one. In the local collection, 131 DS and DSi files and 34 3DS images
have exactly the size that they declare, and none is larger.

The rules only describe data removed from the end of the ROM and replaced with one repeated byte. A platform whose tools
remove data elsewhere cannot use them.

### Naming the full data

A candidate is a part of the ROM with a name such as `untrimmed-8388608-ff`, which holds the size in bytes and the
padding byte in hexadecimal. A ROM builds such a part when it is asked for by name, if the values are possible for it.
The parts are not listed when the parts of a ROM are iterated over.

This works with the existing code, which already refers to data by the name of a part:

- The hash cache tells candidates apart by their names. Entries that are already in the cache stay valid.
- `manage` records the name when a ROM matches, and asks for the same part when it loads the ROM again to write it.

Names are built and read in one place, `frit.core.rom.trim`. Other code uses its functions and never takes a name apart
itself.

**Planned change:** version 2 of the plugin API is planned to replace this with an argument for loading a ROM with its
padding, as patches are applied today. The whole ROM then behaves as the full dump, so conversions need no temporary
file. This has to wait for a major version, as every ROM format has to support the argument. Everything but the known
sizes, padding bytes and declared size is therefore documented as provisional until then.

### The padding search

`DatabaseCollection` runs the search as its last step, through a new method of `ROMDatabase`. Like the existing step for
identifiers that are only looked for if others are not found, it runs after all DATs were compared, but it is decided
for each DAT separately.

1. **When it runs.** A ROM is searched for in each DAT that has no match by data for it. Matches by name, serial number
   or another identifier do not prevent it. A match by data prevents it even if the filters of the user exclude that
   match, or if it is weaker than the kind of match asked for, as the file is known to be other data. The search does
   not run if patches are applied, or in a DAT that records none of the selected strong hashes.
2. **Sizes.** Candidates whose size the DAT does not record are left out. If none remain, the file is not read.
3. **CRC32.** The CRC32 of a candidate follows from that of the data that lacks the padding, the padding byte, and the
   number of bytes added. `zlib.crc32_combine()` calculates this without reading or building the full data. Measured
   with the local DATs, it takes 2 to 7 microseconds for each candidate. The CRC32 is used here even if the user has not
   selected it, but only to leave out candidates, and never as proof.
4. **Files without a CRC32.** A candidate whose CRC32 is not found is only kept if the DAT has a file of the same size
   without a CRC32. It is then hashed in full. See "DATs without CRC32s" below.
5. **Proof.** The full data of a remaining candidate is built and hashed, which reads the file again. It matches if the
   DAT records its size, every selected hash that the DAT records is equal, and one of them is a strong hash. In a test
   with the local DATs, 586,000 candidates gave one false match by CRC32, so CRC32 alone is not enough.
6. **Result.** The match has the derivation `PADDING_RESTORED`, and also `DECOMPRESSED` for a ZCCI. It is added to the
   earlier results for the DAT, and replaces a match of the same entry by name or identifier.

If the data of a ROM cannot be read during the search, this is logged, and the ROM keeps the matches found before.
Errors from reading a DAT are raised as today.

**DATs without CRC32s.** FRIT finds out which sizes a DAT records for files that have another hash, but no CRC32. MAME
disks do not count. The index of a cached DAT already lists the hashes of each file, so this needs no change to the
cache, and works with DATs that are already in it. It is done once for each DAT and run, and only if a CRC32 was not
found.

Of the 5,841 cached DATs on the development system, 20 have no CRC32s at all, and 5 lack them for some files. The query
took up to 1.3 seconds for the largest index (83 MiB), and up to 0.5 seconds for all others.

Hashing candidates in full is slow: for one GBA ROM, up to 256 MiB, or about 0.8 seconds with the default hashes. For
3DS, it is up to 8 GiB for a full dump of 4 GiB, the largest in the DATs examined, or about 25 seconds. The results are
kept in the ROM cache, as other hashes are. With only CRC32 or XXH3 selected, or recorded by the DAT, no trimmed ROM can
match. The user documentation says so.

Databases that a plugin defines on top of `ROMDatabase` get the search without changes. It is part of matching against a
collection, which all commands do. Calling `match_subject()` of a single database does not include it.

Identifiers, such as RetroAchievements hashes, are not calculated for candidates. The one for DS and DSi does not depend
on the padding, so trimmed DS ROMs already match by it.

### Known limits

Files that some tools trimmed do not match. In the first two cases below, the tool removed more than one repeated byte.
The file does not record what was lost, so no rule can restore it. In the third, FRIT does not recognize the file. All of
them are reported like any other file that no DAT lists, and `fixdat` lists the game as missing.

| Tool | Files affected | Reason |
| --- | --- | --- |
| ndstrim (the original in C, not ndstrim-rs) | All DSi and DSi-enhanced games | It only reads the used size of the DS part, and cuts off the DSi data after it |
| RetroMultiTools | Dumps with both `00` and `FF` bytes after the last other byte, if the size that it cuts to lies before the end of the `00` bytes | It treats both as padding, and cuts to a power of two |
| RetroMultiTools | 3DS images whose last partition ends in `00` or `FF` bytes, if it cuts into that partition | FRIT does not accept an image whose partitions are incomplete, so it has no candidates |

These cases were found by running the tools on synthetic ROMs. In the local collection, ndstrim would damage all 7
DSi-enhanced games. RetroMultiTools removes only padding from the 3 of 347 full GBA, DS and 3DS dumps that it trims at
all. A DS or DSi file that was cut into its used data is still detected, and matches if only one repeated byte was
removed.

### The Rom Weaver formats

| New format ID | Untrimmed format |
| --- | --- |
| `nintendo-gameboy-advance-rom-weaver-trimmed` | GBA |
| `nintendo-ds-decrypted-rom-weaver-trimmed` | DS |
| `nintendo-dsi-decrypted-rom-weaver-trimmed` | DSi |
| `nintendo-3ds-cci-rom-weaver-trimmed` | CCI |
| `nintendo-3ds-zcci-rom-weaver-trimmed` | ZCCI |

The aliases are the ID and each alias of the untrimmed format with `-rwt` added, such as `gba-rwt` and
`nintendo-3ds-cci-rwt`.

**Detection.** A file has one of these formats if it meets the rules of the untrimmed format and ends with a valid
footer. For ZCCI, the footer is at the end of the uncompressed data. The untrimmed formats no longer match such files,
so each file has one format, and no priorities change. A footer is valid if its first bytes, its length and its CRC32
are as in the [description of the footer][footer], and its size is within the limits below. The older version with 14
bytes is checked first, as Rom Weaver does.

The end of a file has to be read to find a footer. For a file in a compressed archive, this decompresses all of it,
which is new for runs that do not calculate hashes, such as `manage --dat none`. The time is measured in stage 3. If it
is too long, files of a known size are not checked for a footer.

**Data.** Each ROM has these parts:

| Part | GBA, DS, DSi | CCI | ZCCI |
| --- | --- | --- | --- |
| `raw` | The stored file | The stored file | The stored, compressed file |
| `patched` | The stored file with patches applied | None | None |
| `uncompressed` | None | Same as `raw` | The uncompressed data, with the footer |
| `trimmed` | `patched` without the footer | `raw` without the footer | `uncompressed` without the footer |
| `data` | The full dump | The full dump | The full dump |
| **Hashes that `rom info` shows** | Of `patched` | Of `uncompressed` | Of `uncompressed` |
| **Views for normal matching** | As for the untrimmed format | `raw` | `raw`, and `uncompressed` as `DECOMPRESSED` |
| **Trimming rules: part, part format** | `trimmed`, untrimmed format | `trimmed`, CCI | `trimmed`, CCI |

The full dump is not a view, so only the padding search can match it.

**Matching.** A footer gives exactly one candidate, which is used in the same padding search with the same proof. Its
CRC32 is calculated from the `trimmed` part. No other candidates are tried: the known sizes and the limits of the
declared size do not apply, only the limit below.

**Limits.** The full size is the size of the data before the footer plus the number of bytes removed. It MUST NOT be
larger than 64 MiB for GBA, 512 MiB for DS and DSi, and 8 GiB for 3DS, or than FRIT's limit for expanded data if that is
lower. Otherwise, the footer counts as invalid. The untrimmed format and its Rom Weaver format use the same function for
this, so a file always has exactly one of the two. A valid footer can state any padding byte.

**Patches.** They are applied to the stored file before the format sees it, as for all formats. The footer is then read
from the patched data. A patch made for the full dump therefore does not fit a trimmed file. CCI and ZCCI do not support
patches.

**Conversion from a Rom Weaver format** writes the full dump. The untrimmed formats accept the matching Rom Weaver
format as a source. CCI and ZCCI accept both 3DS ones.

**Conversion to a Rom Weaver format** trims a ROM and adds a 12-byte footer:

| Format | Where the data is cut |
| --- | --- |
| GBA | Before the last run of `00` or `FF` bytes at the end of the file, but not within the first 1024 bytes |
| DS | After the used size that the header states, and after the 136-byte signature if there is one |
| DSi, and DS files that are DSi-enhanced | As for DS, but with the used size that includes the DSi data |
| CCI, ZCCI | After the last partition |

The conversion fails with an error, and writes nothing, in these cases:

- The bytes that would be removed are not all the same. The error gives the position of the first one that differs. Rom
  Weaver does not check this for DS.
- There is nothing to remove. The file has no padding, or was already trimmed without a footer, so that its original
  size is not known. Rom Weaver does not write a footer in this case either.
- The used size is not possible, such as one beyond the end of the file.

The two 3DS formats can also be converted into each other. This keeps the trimmed data and the footer as they are.

### Changes to `manage`

**Option.** `--untrim/--no-untrim`, with `--untrim` as the default. It only changes what is written, and never which
ROMs match. `PADDING_RESTORED` is added to the derivations that `manage` accepts.

**Choice of copies.** The records of a match state whether they need padding. For each game, before any other choice:

1. If a file of the game has both sources that need padding and others, `--untrim` leaves out the former, and
   `--no-untrim` the latter.
2. If a game can be written in several ways, such as from separate files or as a copy of a whole ROM, only the ways that
   use nothing but the preferred kind of source are considered. If there are none, all of them are.

Everything that follows only sees what is left: copying an existing archive, conversions, and preferring loose files.
With `--no-untrim`, an archive that could have been copied may therefore be created again. Several trimmed copies are
ordered by location and path, as other copies are. Sources that were left out are reported as duplicates.

**What is written:**

| Source | `--untrim` | `--no-untrim` |
| --- | --- | --- |
| GBA, DS, DSi or CCI, with or without a footer | The full dump | The stored file |
| ZCCI, with or without a footer | A ZCCI of the full dump | The stored file |
| CCI without a footer, conversion from CCI to ZCCI | A ZCCI of the full dump | A ZCCI of the trimmed image |
| ZCCI without a footer, conversion from ZCCI to CCI | A CCI of the full dump | The trimmed CCI |
| CCI or ZCCI with a footer, conversion from its untrimmed format to the other | The full dump in the target format | The trimmed image and its footer in the target format |
| Any with a footer, conversion from its Rom Weaver format to an untrimmed one | The full dump in the target format | The full dump in the target format |
| Any without a footer, conversion to a Rom Weaver format | The trimmed ROM with a footer | The trimmed ROM with a footer |
| Any with a footer, conversion to a Rom Weaver format | The trimmed ROM with its footer, in the target format | The trimmed ROM with its footer, in the target format |

- A conversion given for an untrimmed format also applies to its Rom Weaver format. With `--no-untrim`, the target is
  then the Rom Weaver format of the target, so the footer is kept. If there is none, the file is kept as it is and
  counted as not converted.
- A Rom Weaver format as the target, such as in `--convert gba=gba-rwt`, takes precedence over `--untrim`. It is only
  used if the user names it. The rules are:
  - A trimmed ROM without a footer, which a DAT has matched, is converted from its full dump, so that the footer states
    the original size.
  - A file that already has the target format is copied unchanged.
  - A ROM that cannot be trimmed, as it has nothing to remove or the bytes to remove are not all the same, is written in
    its own format and counted as not converted. The reason is logged. `rom convert` reports an error instead.
  - The output only matches DATs through FRIT, as with `--no-untrim`.
- When ROMs are selected without DATs, the table applies to files with a footer, whose full dumps are reported as not
  verified, and to conversions. A trimmed ROM without a footer is only recognized through a DAT, so it is treated like
  any other file.
- If patches are applied, "the stored file" means the patched data, as today, and the full dump is made from it.
- The file gets the name that the DAT gives it, also if it is written trimmed.
- A trimmed ROM that is written as a full dump in its own format keeps its auxiliary files, as in a copy.

**Full data for conversions.** The full dump of a trimmed file is normally copied from its named part. If it has to be
compressed or converted, FRIT first writes it to a temporary file in the target folder, checks its size, loads it in its
part format, and runs the existing converter on it. The temporary file is closed and deleted afterwards. A file with a
footer needs none, as its `data` part is what the converters read.

This works with every converter, including those from plugins. It needs as much extra space as the full dump, which is
up to 4 GiB for the 3DS games in the DATs examined. Only one such file exists at a time, beside the output being
written. The free space is not checked for conversions today, and this does not change: if it runs out, the write fails
with the existing error for a full disk.

**Checking what is written.**

- *Full dumps* that are copied are planned with the size and hashes in the DAT, as today. The size is checked when they
  are written. Those that are converted are planned like other conversions.
- *Trimmed files* are planned as copies of the whole stored file, with its size and without the hashes in the DAT. If an
  existing file has to be compared, the hashes of the source are used. Running the same command again therefore finds
  the files in place.

**Changing the option later** follows the existing rules of `--overwrite`. By default, an existing file is never
replaced, so a trimmed file stays trimmed. With `--overwrite mismatch`, it is replaced by the full dump. With
`--no-untrim`, a full dump is replaced by the trimmed file.

**Archives.** An existing archive is only copied as a whole if its files are already in the form that is written.

**Summary.** It gets the number of files that were untrimmed, how many of these are not verified, as they were restored
from a footer without a match in a DAT, and the number of files that were kept trimmed.

### Changes to other commands

- **`rom info`** shows the full size, the padding byte, the number of bytes removed and the size of the footer for the
  Rom Weaver formats. It says nothing about trimming for other files.
- **`dat match` and `dat report`** show the stored size, the full size and the padding byte for a match with restored
  padding. The report has three additional columns for them at the end, `stored_size`, `full_size` and `padding_byte`,
  which are empty for other rows.
- **`dat fixdat`** needs no new rules, as every match by data counts as present. Its summary states how many files are
  present only as trimmed ROMs.
- **`dat generate`** records the stored data of a ROM with a footer, not the full dump. A DAT must only list data that
  is known to exist, and the checksum in the footer does not cover the data. For a ZCCI, this is the uncompressed data
  with the footer, as for other compressed 3DS files.

### Compatibility

- **DAT cache:** nothing changes, and DATs do not have to be parsed again.
- **Plugin API:** the `trimming` parameter, `PADDING_RESTORED` and the new modules are additions, so the version becomes
  1.6. Plugins that compare derivations have to expect a new one.
- **ROM cache:** files with a footer change their format. The plugins for GBA, DS and 3DS therefore ask for their cached
  results to be refreshed when FRIT is updated.
- **Behavior:** `manage` and `fixdat` treat trimmed ROMs as present without any option. The release notes have to say
  so.

### Release stages

Stages 1 and 2 go into the same release. Otherwise, `fixdat` would count trimmed ROMs as present that `manage` cannot
write.

1. **Matching.** Rules, named parts and the padding search, for GBA, DS, DSi, CCI and ZCCI, and reporting. `manage` does
   not accept the new derivation yet.
2. **`manage`.** The option, the choice of copies, and writing.
3. **Rom Weaver formats.** Detection, matching, and conversion to the untrimmed formats. Until then, files with a footer
   match nothing, as the footer counts as data.
4. **Trimming.** Conversion to the Rom Weaver formats, and between the two for 3DS.

Tests with trims made by the real tools are part of stage 1. If they show that a tool trims in another way than its
source code suggests, the rules are changed before stage 2.

## Alternatives Considered

Where a reason says "rejected by author", the author made the decision. The other alternatives were rejected on
evidence, or because of how the existing code works.

### Finding the full dump

#### Try only the two smallest sizes that fit

- **Pros**: This is what the issue suggests. It needs the fewest candidates.
- **Cons**: One of the 184 GBA dumps examined needs the third size. DS and 3DS ROMs declare their size, so there is
  nothing to guess.
- **Reason for Rejection**: It misses trims that can be found, and more candidates cost only microseconds each.

#### Try every power of two that the format allows

- **Pros**: Needs no list of sizes. It also finds dumps of sizes that no known cartridge has.
- **Cons**: Tries sizes that no cartridge has. The largest file size of a format is not always known.
- **Reason for Rejection**: Rejected by author: a size that no cartridge has is not in a DAT either, so trying it only
  costs time.

#### Try a declared size only if it is a known size

- **Pros**: One rule for all formats, and no separate limits.
- **Cons**: A ROM that declares an unusual size could never be found, although the size is not a guess.
- **Reason for Rejection**: Rejected by author: the list of known sizes can be incomplete, and the ROM itself is better
  evidence. Limits are enough to reject damaged headers.

#### Use the file name as evidence

- **Pros**: The issue suggests it. It would work for DATs without usable hashes.
- **Cons**: A wrong file with the right name would be reported as a trimmed game.
- **Reason for Rejection**: Rejected by author: a name does not prove what the data is. This departs from the issue.

#### Report files that are smaller than their header declares as trimmed

- **Pros**: Works for DS and 3DS without a DAT.
- **Cons**: 11 of the 45 3DS images examined are smaller than declared, but are downloadable titles that were converted.
- **Reason for Rejection**: It would give false results, which goal 2 rules out.

#### Compare candidates together with the other data of a ROM

- **Pros**: Needs no additional step, as formats could list candidates with their other data.
- **Cons**: A complete dump could also match a larger dump of the same data, and `manage` would write both. Every ROM
  would be hashed once for each candidate. `dat generate` would see candidates as real data.
- **Reason for Rejection**: Rejected by author: candidates are checked only if the ROM has no match without padding.

#### Stop the search for all DATs after a match in one of them

- **Pros**: Fewer searches.
- **Cons**: If one DAT lists the trimmed file itself, `fixdat` would report the game as missing from a DAT that lists
  the full dump.
- **Reason for Rejection**: Rejected by author: each DAT is searched separately.

### Confirming a match

#### Accept a match by CRC32

- **Pros**: The full data never has to be built, and DATs that record only CRC32s would work.
- **Cons**: 586,000 candidates gave one match between two unrelated games.
- **Reason for Rejection**: Goal 2 rules out false matches, and `manage` would write wrong data.

#### Hash every candidate in full

- **Pros**: Needs no CRC32 calculation.
- **Cons**: Hashes up to 8 GiB for a 3DS game of 4 GiB, which takes about 25 seconds. With CRC32, the stored file is
  read once, and only a candidate that is found is hashed in full.
- **Reason for Rejection**: It finds nothing more. It is only used for files that a DAT records without a CRC32.

#### Require a CRC32 in the DAT

- **Pros**: No candidate is ever hashed in full without a hit, and FRIT does not have to look for files without a CRC32.
- **Cons**: 25 of the 5,841 cached DATs examined lack CRC32s for some or all files.
- **Reason for Rejection**: Rejected by author: trimmed ROMs have to match DATs without CRC32s as well.

#### Store in the index of a DAT whether all files have a CRC32

- **Pros**: Known without a query.
- **Cons**: DATs that are already cached lack this value until they are parsed again, and would be matched slowly.
- **Reason for Rejection**: The index already has what is needed to find out.

### Rules and references

#### One central list of trimming rules

- **Pros**: All rules are in one place, and the interface for formats does not change.
- **Cons**: Plugins could not add their own formats to it.
- **Reason for Rejection**: Rejected by author: the rules belong to the format, so that plugins can use them.

#### Let formats return the full data themselves

- **Pros**: Could describe any kind of trimming, not only padding at the end.
- **Cons**: The CRC32 of the full data could not be calculated from that of the file, so each candidate would have to be
  hashed in full. Each format would need its own checks against excessive sizes.
- **Reason for Rejection**: No tool examined trims data in another way for the platforms covered.

#### A padding value on the data types used for matching

- **Pros**: The size and padding byte are typed values, which are easy to report.
- **Cons**: Changes several shared types, some of which plugins use. Code that copies a reference without the value
  would silently use the trimmed data.
- **Reason for Rejection**: Rejected by author in favor of named parts, which the cache and the writer already support.

#### Load the ROM with its padding

- **Pros**: The ROM behaves as the full dump everywhere, so existing converters work without a temporary file.
- **Cons**: Every loader has to support the argument. A format from a plugin that ignores it would load the trimmed
  data.
- **Reason for Rejection**: Postponed by author: planned for version 2 of the plugin API, which can require the support.

#### Let converters read a named part

- **Pros**: No extra disk space, and the data is written only once.
- **Cons**: Changes the interface of converters. Those that do not support it, such as those of existing plugins, could
  not convert trimmed ROMs.
- **Reason for Rejection**: Rejected by author in favor of a temporary full dump, which works with every converter.

### Files with a footer

#### Use the footer only as a hint in the search

- **Pros**: Needs no new formats.
- **Cons**: A ROM that no DAT lists could not be restored, and there would be no conversion. The user would not see that
  the file was trimmed by Rom Weaver.
- **Reason for Rejection**: Rejected by author: a valid footer identifies the file without a DAT, so these files are
  formats of their own.

#### Show the footer in the existing formats

- **Pros**: Needs no new IDs and aliases. The existing formats could give the candidate and show the footer.
- **Cons**: `rom convert` finds converters by the format of the source, so a file could not be converted to its own
  format to untrim it, and `manage` could not tell the two apart in `--convert`.
- **Reason for Rejection**: It does not meet goal 6 without changes to conversion.

#### Try other sizes if the footer does not lead to a match

- **Pros**: Would find files that another tool had already trimmed before Rom Weaver did.
- **Cons**: More candidates, and a rule for their order.
- **Reason for Rejection**: Rejected by author: the footer states the size, so nothing is left to guess.

#### Search for the full dump of a patched ROM with a footer

- **Pros**: Would find a patched game whose full dump is in a DAT.
- **Cons**: Needs a patch made for the trimmed file, and exceptions in the search.
- **Reason for Rejection**: Rejected by author: trims are not looked for in patched ROMs.

#### Treat the footer as a removed header

- **Pros**: `HEADER_REMOVED` already covers footers, so no new derivation is needed.
- **Cons**: `manage` refuses data that lacks a header. Restored padding means the opposite: data was added.
- **Reason for Rejection**: The two cases need different handling in `manage`, and different output.

#### Leave out conversion to the Rom Weaver formats

- **Pros**: Leaves out stage 4. Rom Weaver can already write these files.
- **Cons**: Users would need a second tool to trim ROMs so that they can be restored.
- **Reason for Rejection**: Rejected by author: FRIT should be able to do both. It is the last stage, so it does not
  delay the others.

#### Apply patches to the full dump

- **Pros**: Patches made for the full dump would work on trimmed ROMs.
- **Cons**: The format would have to be known before patches are applied, which is not the case for any other format.
- **Reason for Rejection**: Rejected by author: patches apply to the stored file, as they do for all ROMs.

### Writing with `manage`

#### Keep files trimmed by default

- **Pros**: Files are copied unchanged, and the output is smaller.
- **Cons**: The output does not match the DATs in tools that do not detect trimmed ROMs.
- **Reason for Rejection**: Rejected by author: the output has to match the DATs by default.

#### Always prefer the untrimmed copy

- **Pros**: The output matches the DATs wherever the source allows it.
- **Cons**: With `--no-untrim`, files would be written untrimmed although a trimmed copy exists.
- **Reason for Rejection**: Rejected by author: the preference follows the option.

#### Untrim whenever `--convert` applies

- **Pros**: Every converted file matches its DAT.
- **Cons**: Overrides `--no-untrim`. A ZCCI converted to CCI would grow to its full size.
- **Reason for Rejection**: Rejected by author: with `--no-untrim`, the trimmed data is converted.

#### Reject Rom Weaver formats as targets in `manage`

- **Pros**: `manage` never trims a ROM, so its output always matches the DATs with `--untrim`.
- **Cons**: Users would have to convert each file with `rom convert` to trim a collection.
- **Reason for Rejection**: Rejected by author: a user who names such a target has asked for trimmed files.

#### Do not convert trimmed files with `--no-untrim`

- **Pros**: Trimmed files are never changed, and little new code is needed.
- **Cons**: The output holds two formats after a command that asked for one.
- **Reason for Rejection**: Rejected by author, for the same reason as above.

#### Copy a file with a footer unchanged if no DAT confirms it

- **Pros**: FRIT would not write data that nothing has verified.
- **Cons**: `--untrim` would leave some files trimmed that FRIT knows how to restore.
- **Reason for Rejection**: Rejected by author: the full dump is written, and reported as not verified.

--------------------------------------------------------------------------------

## Non-Functional Requirements

- **Untrusted sizes:** a footer can declare up to about 1 TiB, and a header far more. No part is built, and nothing is
  read or written, before the size has passed the limits in "Rules in the format" and "The Rom Weaver formats". The
  padding is generated as it is read, and never held in memory as a whole.
- **Safe writing:** temporary full dumps follow the existing rules for temporary files. They have the prefix `.frit-`,
  and are deleted after errors and when a run is cancelled.
- **Performance:** a scan of files that are not trimmed must not take longer than before, except as stated in goal 4, in
  "DATs without CRC32s" and for footers in archives. This is measured before stages 1 and 3 are finished.
- **Rollback:** going back to an older version of FRIT is possible. DAT caches do not change, and the affected entries
  of the ROM cache are refreshed.

## Risks & Mitigations

| Risk | Mitigation |
| --- | --- |
| A real tool trims in another way than its source code suggests | Tests with files that the tools made, in stage 1, before `manage` uses the matches |
| Wrong padding is written for a ROM matched by a DAT | The match needs a strong hash. Named parts state the size and byte, and the written size is checked |
| Wrong data is restored from a footer without a DAT. Its checksum does not cover the ROM, and Rom Weaver does not check the bytes it removes for DS | The result is reported as not verified, the source file does not change, and `--no-untrim` keeps it |
| `manage --no-untrim` picks a trimmed copy over a full dump, which tools that do not detect trimmed ROMs then reject | This is what the option asks for. The help text says so |
| The target has no room for the temporary full dump | The write fails with the existing error for a full disk, and the temporary file is deleted. The user documentation states the space needed |
| DATs without CRC32s are matched slowly | Only candidates of a size that such a file has are hashed, and the ROM cache keeps the hashes |
| Looking for footers slows down runs on compressed archives | Measured in stage 3. Files of a known size can be left out |
| A tool removed data that cannot be restored, so a game that the user has is listed as missing | The user documentation names the tools and cases in "Known limits" |
| Rom Weaver changes its footer | Its magic would change too, so FRIT would not recognize the file and would not restore wrong data |

## Additional Resources

- [Issue #34](https://github.com/Ferroin/frit/issues/34)
- [Rom Weaver](https://github.com/rom-weaver/rom-weaver/tree/a5c60388da452c7d22cd2f7de22b3adca41c442f), and its
  [description of the footer][footer]
- [RetroMultiTools](https://github.com/SvenGDK/RetroMultiTools/tree/e1cd0ab83774ad143759db73aa9dcb2acbcb1072),
  [ndstrim-rs](https://github.com/Nemris/ndstrim-rs/tree/3ae524e28b48165da0d0b0d6a50f914b9e1a1d3e),
  [ndstrim](https://github.com/stefansundin/ndstrim/tree/e8969516c4741c41ae158ed835c7ef390e196c8b),
  [GodMode9](https://github.com/d0k3/GodMode9/tree/ca5c9112856d946075f054826cbdeca911082fc4) and
  [GodMode9i](https://github.com/DS-Homebrew/GodMode9i/tree/4a1471110b7172f7ebee4e096d69e8d66110bb77), read for the
  places at which they cut
- [3DBrew: NCSD](https://www.3dbrew.org/wiki/NCSD), for the media size of 3DS cartridges

[footer]: https://github.com/rom-weaver/rom-weaver/blob/a5c60388da452c7d22cd2f7de22b3adca41c442f/docs/development/trim-revert-footer.md

## Future Improvements

- **Load a ROM with its padding:** planned for version 2 of the plugin API, as described in "Naming the full data". It
  replaces named parts and temporary full dumps.
- **Rules for more platforms:** other cartridge formats can state trimming rules without changes to the search.
- **Identifiers of the full dump:** the RetroAchievements hash and the libretro ID of a GBA ROM depend on its padding.
  Calculating them for a confirmed match would let trimmed ROMs match databases that record only these.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

PR 1 and PR 2 are stage 1 of "Release stages", and PR 3 to PR 5 are stages 2 to 4. Tests and documentation are part of
the commit that changes the behavior they cover. These short names are used in paths:

- `core/` is `packages/frit-core/frit/core/`.
- `common/` is `packages/frit-frontend-common/frit/frontend/_common/`.
- `cli/` is `packages/frit-frontend-cli/frit/frontend/cli/`.
- `mcp/` is `packages/frit-frontend-mcp/frit/frontend/mcp/`.

### PR 1: Rules and full data (stage 1)

#### 1. `core/rom/trim.py` (Create)

- **Type / Scope:** public module for formats and matching.

- **Proposed Changes:**

  ```text
  Padding(size: int, byte: int)         size of the full data, and the padding byte
    .part -> str                        name of the part, such as untrimmed-8388608-ff
    Padding.from_part(name) -> Padding | None

  TrimRules(
    sizes: Collection[int],             known sizes
    padding_bytes: bytes = 00 ff,
    declared_size: Callable[[ROM], int | None] | None = None,
    part: str = 'raw',
    part_format: str | None = None,     None: the format that states the rules
    derivations: frozenset[ViewDerivation] = empty,
  )
    .candidates(rom, max_size: int | None) -> tuple[Padding, ...]

  PaddedPart(data: ROMPart, padding)    ROMPart with the data followed by the padding
  padded_crc32(crc32: int, size: int, padding) -> int
  ```

  - `TrimRules` raises `ValueError` if `sizes` is empty, a size is not positive, or `padding_bytes` is empty.
  - `candidates()` gives sizes from the smallest to the largest, and each padding byte for a size. It leaves out sizes
    that are not larger than `part`. With `declared_size`, it gives only that size, if it is from the smallest known
    size to twice the largest, and not above `max_size`.
  - `PaddedPart` reads from the data under its stream lock and supports weak references, as `ConcatenatedROMPart` does.
    That class is not used, as it is part of the code for optical discs and would need a second stream that generates
    the padding.
  - `padded_crc32()` calculates the CRC32 of the padding by doubling its length, without a cache.
  - Everything but `sizes`, `padding_bytes` and `declared_size` is documented as provisional.

- **Why:** formats, matching and writing need the same rules, and only one place may read or build the names.

#### 2. `core/rom/base.py` (Modify)

- **Type / Scope:** base class of ROM formats.
- **Proposed Changes:**
  - Add `trimming: TrimRules | None = None` to the class parameters and to `_ROMMeta`, and describe it in the docstring.
  - Add `ViewDerivation.PADDING_RESTORED`. Remove "or footer" from the description of `HEADER_REMOVED`.
  - Add `ROM.padding_candidates()`, which returns the candidates of the rules, with the largest file size of the format
    as `max_size` if it has one. It returns nothing without rules, or if patches are applied. Formats can override it.
  - Add `ROM.untrimmed_view(padding)`. It returns a DERIVED `ROMView` with the named part, and `PADDING_RESTORED` with
    the derivations of the rules. It raises `ValueError` for a padding that is not one of the candidates.
  - `__getitem__()` builds the part for a name that `Padding.from_part()` accepts, and keeps it. It raises `KeyError` if
    it is not a candidate. Iterating, `len()` and `in` do not include these parts.
- **Why:** plugins get the feature by stating rules, and the writer finds the part by its name.

#### 3. `core/rom/hash.py` (Modify)

- **Type / Scope:** hashes of views.
- **Proposed Changes:** `match_digests()` also accepts views from `untrimmed_view()`, and the part of the trimming
  rules. Their names are unique, so the check for views with the same identifier in the hash cache does not apply to
  them. The identifiers of existing views do not change.
- **Why:** the CRC32 of the stored data and the hashes of a confirmed candidate are kept in the ROM cache.

#### 4. `core/formats/nintendo/gba.py`, `ds.py`, `n3ds.py` (Modify)

- **Type / Scope:** rules of the existing formats.
- **Proposed Changes:** state the rules from the table in "Rules in the format" for GBA, DS, DSi, CCI and ZCCI. The
  declared size of DS and DSi is the parsed device capacity. That of 3DS comes from a new function for the media size in
  a header, which `_validate_ncsd()` uses as well. What `_validate_ncsd()` returns does not change, as the code for
  bundles depends on it. SuperCard, digital, CXI, CIA, 3DSX and bundle formats get no rules.
- **Why:** these are the formats in scope.

#### 5. Plugin API and documentation (Modify)

- **Files:** `core/plugin.py`, `doc/PLUGIN_DEVELOPMENT.md`, `doc/DEVELOPERS.md`, `doc/designs/plugin-api.md`,
  `doc/designs/rom.md`.
- **Type / Scope:** plugin API and its documentation.
- **Proposed Changes:** `PLUGIN_API_VERSION` becomes `(1, 6)`. The guide for plugins gets a section about trimming rules
  with an example, and lists the new derivation. `plugin-api.md` notes the planned change for version 2, and its
  outdated version numbers are corrected. `rom.md` and `DEVELOPERS.md` name the new module and methods.
- **Why:** plugins can use the rules from this PR on.

#### 6. Tests (Create or Modify)

- `tests/core/rom/test_trim.py` (Create): names in both directions, limits and order of candidates, and reading and
  seeking across the end of the data. The CRC32 is compared with that of real data for data that is one byte smaller
  than a known size, half of it, and empty.
- `tests/core/formats/nintendo/test_gba.py`, `test_ds.py`, `test_n3ds.py` (Modify): candidates of each format, a
  declared size that is not a known size, one below and one above the limits, the largest value a header can hold, full
  dumps without candidates, the named parts, and bundles as before.
- `tests/core/rom/test_hash.py` (Modify): cached hashes of candidates with equal sizes and different bytes.

### PR 2: Padding search and reporting (stage 1)

#### 1. `core/dat/match.py` (Modify)

- **Type / Scope:** prepared ROMs.
- **Proposed Changes:**
  - `MatchSubject.candidates` returns the candidates of the ROM, and `MatchSubject.candidate_crc32(padding)` the CRC32
    of one. The CRC32 of the part that lacks the padding is only calculated when the first one is asked for, whether or
    not CRC32 is selected. The docstring says that this is a filter, and that databases still only match by the selected
    hashes.
  - `MatchSubject.with_candidates(paddings)` returns a subject for the same ROM that has only the views of these
    candidates, and no identifiers. What either of them calculates is shared.
  - If the ROM cannot be read while a CRC32 or a hash of a candidate is calculated, the subject logs the error once and
    has no candidates from then on. The subject that `readable()` returns has none if the part that lacks the padding
    cannot be read.
  - `SubjectView.padding` holds the `Padding` or None. `SubjectView.info` includes `stored_size`, `full_size` and
    `padding_byte` if there is one.
  - `item_matches_view()` additionally requires, for a view with a padding, that the item records a size and that one of
    the matching hashes is not in `WEAK_HASHES`.
- **Why:** the rule for proof is in the function that all databases already use.

#### 2. `core/dat/base.py` (Modify)

- **Type / Scope:** matching against one database.
- **Proposed Changes:**
  - `_MatchIndex.sizes_without_crc32` holds the sizes of files that have one of the `MATCH_HASHES` but no CRC32. Disks
    do not count. `_DatabaseIndex` collects them in `build()`.
  - `ROMDatabase._match_untrimmed(subjects)` returns the matches by data of the candidates of each subject. It does the
    following, and ends as soon as nothing is left:
    1. Return nothing if `recorded_hashes` has none of the selected strong hashes, without using the index. Databases
       that only record identifiers, such as those of RetroAchievements, are not read this way.
    2. Leave out subjects of which any view matches a file by data. This uses the index, so it does not depend on the
       filters or the kind of match asked for.
    3. Leave out candidates whose size is not recorded.
    4. Keep those whose CRC32 is recorded, or whose size is in `sizes_without_crc32`.
    5. Call `match_subject()` with `with_candidates()` and the minimum `PARTIAL`.
- **Why:** databases of plugins inherit the search.

#### 3. `core/dat/collection.py` (Modify)

- **Type / Scope:** matching against several databases.
- **Proposed Changes:** `__match()` gets a last step, which calls `_match_untrimmed()` of each database for the subjects
  that have candidates and no match by data in its earlier result. The matches found are added to that result. They
  replace a weaker match of the same entry, and the order from strongest to weakest is kept. Matches below `minimum` are
  dropped. The step is skipped if `minimum` is stronger than `DERIVED`. The docstrings describe it.
- **Why:** all commands match through a collection.

#### 4. `core/dat/formats/frit_cache.py` (Modify)

- **Type / Scope:** cached DATs.
- **Proposed Changes:**
  - `sizes_without_crc32` queries the `hashes` table for files with one of the `MATCH_HASHES` and no CRC32, and reads
    the entries found to get their sizes and leave out disks. The result is kept with the database object. It is only
    used for a candidate whose CRC32 is not recorded.
  - `_match_untrimmed()` is overridden to open the index once for a batch, and to look up the sizes of all candidates
    together. The CRC32s are looked up for each ROM, as one is only calculated if a candidate has a recorded size.
  - The format of the cache does not change.
- **Why:** the inherited method would build an index in memory from every entry of the DAT.

#### 5. `core/dat/assembly.py`, `common/selection.py` (Modify)

- **Type / Scope:** records of matches.
- **Proposed Changes:** `match_records()` stores the named part and `PADDING_RESTORED`, which needs no new field.
  `EntryCoverage` gets `trimmed_only`, the positions of items that only trimmed ROMs supply. The docstrings name the new
  derivation. `ACCEPTED_DERIVATIONS` does not change yet.
- **Why:** `fixdat` can count these files. `manage` writes the same files as before until PR 3, but reports trimmed ROMs
  as skipped with the reason `unsupported` instead of `unmatched`. Both PRs are in one release, so users do not see
  this.

#### 6. Output of the commands and tools (Modify)

- **Files:** `common/fixdat.py`, `cli/dat/report.py`, `cli/dat/match.py`, `cli/dat/fixdat.py`, `mcp/tools/report.py`,
  `mcp/tools/lookup.py`, `mcp/tools/fixdat.py`.
- **Type / Scope:** output.
- **Proposed Changes:** the output described in "Changes to other commands". The help and in-band documentation describe
  the new fields.
- **Why:** users can see why a file matched that does not have the hashes in the DAT.

#### 7. Documentation (Modify)

- `doc/designs/dat.md`, `doc/designs/fixdat.md`, `doc/designs/dat-generate.md`: the search, and what it means for each
  command.
- `doc/user/cli/README.md`, `doc/user/cli/dat-fixdat.md`, `doc/user/mcp/README.md`: the new output, that trims without a
  footer are only found through a DAT, that a strong hash is needed, and the known limits.
- `doc/DEVELOPERS.md`: the search step, and `SubjectView.padding`.
- `doc/formats/rom/nintendo.md`, `doc/formats/README.md`: that trimmed dumps of these formats are matched.

#### 8. Tests (Create or Modify)

- `tests/data/trim/` (Create), with an annotation in `REUSE.toml`: files that the real tools made from synthetic ROMs,
  compressed, with a manifest of the tool, its version, and the size and SHA-256 of the full ROM. The ROMs contain no
  data from real games.
  - Rom Weaver, with and without its footer: GBA, DS, DSi and 3DS.
  - RetroMultiTools: GBA and DS. ndstrim-rs: DS and DSi.
  - The cases in "Known limits": a DSi-enhanced ROM trimmed by ndstrim, and a GBA and a 3DS ROM trimmed by
    RetroMultiTools.
  - GodMode9 (GBA, DS, DSi and 3DS) and GodMode9i (DS and DSi). They only run on consoles, so the functions that
    decide where to cut are compiled for a PC, which the manifest states.
- `tests/trim_roms.py` (Create): builds the synthetic ROMs, so that the tests do not have to trust recorded hashes.
- `tests/core/dat/test_trim_tools.py` (Create): each of these files against a DAT of the full ROMs, including a GBA ROM
  whose full dump has the third known size that fits. The files for "Known limits" do not match. Files with a footer do
  not match yet, which the test states as the behavior until PR 4.
- `tests/core/dat/test_trim.py` (Create): both padding bytes, and a file cut inside a run of padding.
- `tests/core/dat/test_match.py`, `test_base.py`, `test_collection.py`, `formats/test_frit_cache.py`, `test_assembly.py`
  (Modify): each rule of "The padding search", with the same results from cached and uncached DATs.
  - No search after a match by data, also if the filter rejects it, or if it is weaker than `minimum`.
  - A search after a match by name, whose entry is not reported twice, and separate results for two DATs.
  - A CRC32 that matches alone, and CRC32 not selected.
  - DATs without sizes, without any CRC32s, without them for some files, with only CRC32s, and with disks.
  - Caches made before this change.
  - Patched ROMs, and a ROM that cannot be read, with and without an earlier match by identifier.
  - A RetroAchievements database, of which no chunk is read.
- `tests/core/dat/test_plugin.py` (Modify): a format from a plugin with its own rules, and a database from a plugin that
  only defines entries.
- `tests/frontend/_common/test_fixdat.py`, `tests/frontend/cli/dat/test_report.py`, `test_match.py`, `test_fixdat.py`,
  `tests/frontend/mcp/tools/test_report.py`, `test_fixdat.py`, `tests/data/reports/cli-dat.json`, `mcp-dat.json`
  (Modify), and `tests/frontend/mcp/tools/test_lookup.py` (Create): the new output.

### PR 3: `manage` (stage 2)

#### 1. `common/selection.py` (Modify)

- **Type / Scope:** choice of sources.
- **Proposed Changes:**
  - Add `PADDING_RESTORED` to `ACCEPTED_DERIVATIONS`, and the argument `untrim: bool = True` to `select_with_dats()`.

  - A new function applies the two rules of "Choice of copies" to an `AssembledGame` before `forms()` is called:
    1. For each position in `items` that has records with and without `PADDING_RESTORED`, drop the kind that is not
       preferred.
    2. `forms()` leaves out forms with a source that is not preferred, if there is a form without one. This applies to
       `images` as well, where a ROM needs padding if any of its records does.

    `select()`, `__conversions()`, `__item()` and `preferred` then only see what is left. `_preference()` does not
    change. The reasons for skipped files are still found with the original game.

  - With `untrim`, the source is the named part, with the size and hashes in the DAT. A ZCCI, whose record counts as an
    image, becomes a conversion to its own format from this part.

  - Without it, the source is the whole stored file. `_match()` also asks for the files of a ROM if a record has
    `PADDING_RESTORED`, so `FoundROM.files` has the stored source and size. The file has no `digests`, and `matched`
    keeps the names of the hashes that matched.

  - A conversion from one format to another applies as in the table of "Changes to `manage`".

  - Auxiliary files are bound if the format does not change, also if the output is made by a conversion.

  - `SelectedFile` gets `trim_result`, with the values `untrimmed` and `kept`, or None.
- **Why:** everything after the selection then works with sizes and sources that are right for what is written.

#### 2. `common/plan.py`, `common/write.py` (Modify)

- **Type / Scope:** planning and writing.
- **Proposed Changes:**
  - `PlannedOutput` and `PlannedConversion` carry `trim_result`. The size of the full
    dump of a `PlannedConversion` is part of the name of its part, and is checked when it is written.
  - `_convert()` handles a source with a named part, for single files and members of archives alike. If the target
    format is the part format, the part is copied directly. Otherwise:
    1. Write the part to a file in a new temporary folder beside the one for the output, so that `staged_outputs()` does
       not see it. Check its size. Copying stops if the run is cancelled.
    2. Load it in the part format, and convert it. As today, this cannot be cancelled.
    3. Close the ROM, and delete the folder, also after errors.
  - `_cached_hashes()` finds named parts through `ROM.untrimmed_view()`.
  - `ManageSummary` gets `files_untrimmed` and `files_kept_trimmed`, also in `data`. Each counts the files of the plan
    that were written or already in place, one for each member of an archive and for each copy. Auxiliary files do not
    count.
- **Why:** converters stay unchanged, and trimmed files are not compared with hashes of the full dump.

#### 3. `common/manage.py`, `cli/manage.py`, `mcp/tools/manage.py` (Modify)

- **Type / Scope:** option and tool argument.
- **Proposed Changes:** `ManageOptions.untrim`, `--untrim/--no-untrim` and `untrim: bool = True`, and the new counts in
  the summary. The help text says that `--no-untrim` prefers trimmed copies, and that files kept trimmed do not match
  DATs in tools that do not detect trimmed ROMs. There is no configuration key.
- **Why:** both frontends offer the same choice.

#### 4. Documentation (Modify)

- `doc/designs/manage.md`: remove "Detecting trimmed ROMs" from the non-goals, and add the derivation, the preference
  and the summary.
- `doc/user/cli/manage.md`, `doc/user/cli/README.md`, `doc/user/mcp/README.md`: the option, the table of what is written
  without the rows and cases for footers, extra disk space, and `--overwrite mismatch` for changing the option later.

#### 5. Tests (Modify)

- `tests/frontend/_common/test_selection.py`, with both values of the option:
  - Each cell of the table of what is written, for files without a footer.
  - A trimmed and an untrimmed copy, where the one that is not preferred is a loose file, in an archive that could be
    copied (`--container`), or could be converted (`--convert`).
  - Several trimmed copies, a game of several files of which some are trimmed, and a trimmed ZCCI beside a full CCI.
  - Auxiliary files of an untrimmed ZCCI.
- `tests/frontend/_common/test_plan.py`, `test_write.py`: sizes, no temporary files after success, errors, a full disk
  and cancelling, members of archives, and equal and different existing files for each value of `--overwrite`.
- `tests/frontend/_common/test_manage.py`, `tests/frontend/cli/test_manage.py`,
  `tests/frontend/mcp/tools/test_manage.py`: CUJ 1, 2 and 7 without footers. A second run finds every file in place, and
  the output of a run with `--untrim` matches the DAT without a padding search.

### PR 4: Rom Weaver formats (stage 3)

#### 1. `core/rom/cartridge/__init__.py`, `core/rom/cartridge/rom_weaver.py` (Create)

- **Type / Scope:** public helper package for cartridge formats.
- **Proposed Changes:** `Footer(padding_byte, removed, footer_size)`, where `removed` is the number of bytes removed and
  `footer_size` is 12 or 14. `read_footer(data, max_size)` returns None if neither layout is valid, or if the full size
  is above `max_size`. `Footer.to_bytes()` writes the layout with 12 bytes. The module links the description of the
  footer. The package gets a label in `.github/labels.yml` and `.github/labeler.yml`.
- **Why:** five formats use it, and plugins can use it for their own.

#### 2. `core/formats/nintendo/gba.py`, `ds.py`, `n3ds.py` (Modify)

- **Type / Scope:** five new formats.
- **Proposed Changes:**
  - Add the formats with the IDs and aliases in "The Rom Weaver formats", to `FORMATS` as well. They have the file
    extensions, preferred extension, platform, hashes and support for patches of the untrimmed format. For GBA, DS and
    DSi, the largest file size is that of the untrimmed format plus 14 bytes. The 3DS formats have none, as today.
  - Each module has one function that reads a footer with the limit for its format. The five untrimmed formats report
    `BAD_STRUCTURE` for a file in which it finds one, and the new formats for a file in which it does not.
  - GBA gets the preferred extension `.gba`, as FRIT can now write it.
  - The parts, views and trimming rules are those of the table in "The Rom Weaver formats". The 3DS formats override
    `_hash_data` and `_whole_hash_data` to return `uncompressed`. Checks of the ROM against the size of the chip use the
    `trimmed` part.
  - `padding_candidates()` returns only the candidate of the footer, or nothing if patches are applied.
  - `canonical_data` of the ZCCI one is `uncompressed`. The others have the same as their untrimmed format.
  - `info` has `full_size`, `padding_byte`, `bytes_removed` and `footer_size`.
  - The untrimmed formats accept the new ones as sources: GBA, DS and DSi with `convert_strip_header()`, whose docstring
    is widened, CCI with `_from_z3ds()`, and ZCCI with `_to_z3ds()`, which compresses. All of them read `data`. CCI and
    ZCCI accept both 3DS ones.
- **Why:** each file has exactly one format, and FRIT can restore it without a DAT.

#### 3. `core/formats/__init__.py`, `core/formats/_plugin/ds.py` (Modify)

- **Type / Scope:** plugins of these formats.
- **Proposed Changes:** results for the five untrimmed formats in the ROM cache are refreshed for every update or
  downgrade between release 0.3.0 or older and a newer one. If another release is made first, its number is used.
  - GBA, CCI and ZCCI are added to `_LIBRETRO_ID_CHANGES`, whose name and comment are changed to fit. The entry for CXI
    stays.
  - `DSPlugin` gets `rom_info_cache_action()`, which uses `crossed_release()`.
- **Why:** cached results would otherwise keep the old format.

#### 4. `common/selection.py`, `common/manage.py`, `common/write.py` (Modify)

- **Type / Scope:** ROMs with a footer in `manage`.
- **Proposed Changes:**
  - `select_by_detection()` gets `untrim`. With it, a ROM with a footer is written from its `data` part, and
    `trim_result` is `unverified`. `ManageSummary` gets `files_unverified`. These files also count in `files_untrimmed`.
  - A conversion for an untrimmed format applies to its Rom Weaver format. With `--no-untrim`, a file with a footer is
    kept as it is and counted as not converted, until PR 5 adds the conversion between the 3DS ones.
  - A source with a `data` part that is the full dump is converted without a temporary file.
  - Rom Weaver formats are not accepted as targets of `--convert` until PR 5, as they have no converters yet. The
    existing check in `_conversions()` rejects them.
- **Why:** these files are recognized without a DAT.

#### 5. Tests and documentation (Create or Modify)

- `tests/core/rom/cartridge/test_rom_weaver.py` (Create): both layouts, wrong checksums, short files, a padding byte
  other than `00` and `FF`, and 0 and the maximum for `removed`.
- `tests/core/dat/test_trim_tools.py` (Modify): files with a footer now match, by the candidate of the footer only.
- `tests/core/formats/nintendo/test_rom_weaver.py` (Create), for all five formats:
  - Files from Rom Weaver in `tests/data/trim/`: exactly one format is detected, and each part and hash is as in the
    table.
  - Conversion back to the original ROM. The result of a conversion to ZCCI is detected as a ZCCI.
  - Sizes at and above the limit, and with the limit for expanded data disabled.
  - A patch that leaves the footer intact, damages it, or adds data after it.
  - The required tests for the RetroAchievements hash (GBA, DS and DSi) and libretro CRC of each new format compare with
    rcheevos and RetroArch.
- `tests/frontend/_common/test_generate.py` (Modify): `dat generate` lists the stored data with its footer, so
  `common/generate.py` does not change.
- `tests/frontend/_common/test_selection.py`, `test_manage.py` (Modify): the rows and cases for footers in the table of
  what is written, except for Rom Weaver formats as targets, and CUJ 4.
- `tests/data/builtin-formats.json`, `tests/core/test_builtin_formats.py`, `tests/core/formats/test___init__.py`,
  `tests/frontend/cli/rom/test_convert.py`, `tests/frontend/cli/rom/test_info.py` (Modify): the new formats, the cache
  refresh, and the fields in `rom info`.
- `doc/formats/rom/nintendo.md`, `doc/formats/README.md`, `doc/formats/filesystem.md`, `doc/user/PLUGINS.md`,
  `doc/user/cli/manage.md`, `doc/designs/rom.md`, `doc/designs/manage.md` (Modify): the new formats, the filesystems
  they expose, the formats that they can be converted to and from, and files with a footer in `manage`.

### PR 5: Conversion to the Rom Weaver formats (stage 4)

#### 1. `core/rom/cartridge/rom_weaver.py`, `core/formats/nintendo/gba.py`, `ds.py`, `n3ds.py` (Modify)

- **Type / Scope:** converters.

- **Proposed Changes:**

  | Target | Sources | Where the data is cut |
  | --- | --- | --- |
  | GBA | GBA | Start of the last run of `00` or `FF`, but not before 1024 bytes |
  | DS | DS | Used size in the header field at 0x80. For DSi-enhanced ROMs, that in the field at 0x210 |
  | DSi | DSi | Used size in the header field at 0x210 |
  | CCI | CCI, ZCCI | End of the last partition |
  | CCI | ZCCI Rom Weaver | None: `uncompressed` is copied |
  | ZCCI | CCI, ZCCI | End of the last partition |
  | ZCCI | CCI Rom Weaver | None: `uncompressed` is compressed |

  - The targets are the Rom Weaver formats of those named. The sources without "Rom Weaver" are untrimmed formats.
  - For DS and DSi, if the two bytes at the used size are `ac`, a signature of 0x88 bytes follows, and the cut is after
    it. The used sizes are taken from the parsed header fields.
  - `gba.py` gets the function that finds the start of the last run, reading backwards in blocks.
  - `rom_weaver.py` gets `trimmed_with_footer(data, cut)`. It checks that all bytes after the cut are equal, and returns
    the data up to the cut and the footer as one stream. This is copied, or compressed with `_to_z3ds()`, which gets an
    argument for the part to read.
  - The errors listed in "Conversion to a Rom Weaver format" are raised as `InvalidFormat`, as in the existing 3DS
    converters, before the output file is created. `rom_weaver.py` has a function that only makes these checks, for
    `manage`.

- **Why:** a trim must always be reversible.

#### 2. `common/selection.py`, `common/manage.py`, `cli/manage.py`, `mcp/tools/manage.py` (Modify)

- **Type / Scope:** conversions to the Rom Weaver formats.
- **Proposed Changes:**
  - With `--no-untrim`, a file with a footer is converted to the Rom Weaver format of the target, which only exists
    between CCI and ZCCI. In all other cases, it is still kept and counted as not converted.
  - `_conversions()` accepts Rom Weaver formats as targets without a change, as they now have converters. A pair for an
    untrimmed format also applies to its Rom Weaver format. If that is the target itself, the file is copied.
  - For such a target, a source that needs padding is converted from its named part, whatever `untrim` is.
  - While a ROM without a footer is scanned, `FoundROM` gets the names of its parts with a full dump that cannot be
    trimmed, and the reasons are logged. This uses the checks of the converters. It is only done if a pair with such a
    target applies to the ROM, as it reads the end of the file. Selection then leaves out the conversion.
  - The help texts say that these targets trim ROMs, and that the output does not match DATs in
    tools that do not detect trimmed ROMs.
- **Why:** the footer survives a conversion, and users can trim a collection in one step.

#### 3. Tests and documentation (Modify)

- `tests/core/rom/cartridge/test_rom_weaver.py`, `tests/core/formats/nintendo/test_gba.py`, `test_ds.py`,
  `test_n3ds.py`:
  - Converting there and back gives the original for each format, also for a ROM that is all padding after its header,
    and one with a DS signature. The trimmed files are the same as those of Rom Weaver for the same ROM.
  - Bytes that are not equal, nothing to remove, and a used size of 0 or beyond the end of the file raise the error and
    leave no output file.
- `tests/frontend/_common/test_selection.py`, `test_manage.py`, `tests/frontend/cli/rom/test_convert.py`: conversions
  between the 3DS formats, and the footer in the output of `--no-untrim --convert`. For a Rom Weaver format as the
  target, with both values of the option: a full dump, a trimmed ROM with and without a footer, a ROM without padding,
  one with unequal bytes, and a second run that finds every file in place.
- `doc/formats/rom/nintendo.md`, `doc/formats/README.md`, `doc/user/cli/manage.md`, `doc/user/mcp/README.md`,
  `doc/designs/manage.md`: the additional conversions, and trimming a collection with `--convert`.

### Verification Plan

- **Required checks:** all of those in the root `AGENTS.md`, for each commit.
- **Coverage:** as the root `AGENTS.md` requires, for new and changed modules.
- **Windows:** the test suite of each pull request is run on the Windows test system.
- **Release notes:** the release has to state that `manage` and `fixdat` treat trimmed ROMs as present, and that
  `manage` restores them by default. This is added to the description of PR 3, from which the notes are written.
- **By hand, with the local collection, before PR 2 is merged:**
  - Match all full GBA, DS and 3DS dumps. None may get a match with restored padding. A second run must not take longer
    than on `main`, and the first one only by the time to read files whose CRC32 is not known.
  - Match one GBA and one 3DS ROM that no DAT lists against a DAT without CRC32s, and note the time.
  - Match the 11 converted 3DS titles. None may be reported as trimmed, unless a DAT lists exactly the padded file.
  - Trim a copy of at least one dump of each system with each tool that supports it, outside the repository and without
    a footer. Each has to match its full dump, except for the cases in "Known limits".
- **By hand, before PR 3 is merged:** run `manage` with both options on a folder with trimmed and full dumps of each
  platform. Load the output of `--untrim` in igir with `--trim-scan-files never`, or in
  RomVault, two other ROM managers, which must accept all of it.
- **By hand, before PR 4 is merged:**
  - Restore files that Rom Weaver trimmed, including one in a ZCCI, and compare them with the originals. This was only
    done with its command line version. Files from its browser version are untested, by decision of the author.
  - Compare the time of `manage --dat none` with `main` for a folder of ROMs in ZIP files. If it takes more than twice
    as long, files of a known size are not checked for a footer.
- **By hand, before PR 5 is merged:** let Rom Weaver restore files that FRIT trimmed.

--------------------------------------------------------------------------------

*Drafted with EGM.*
