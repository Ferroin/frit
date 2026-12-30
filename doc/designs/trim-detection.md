# Trimmed ROM Detection and Restoration

- **Author:** Austin S. Hemmelgarn
- **Status:** Draft
- **Date:** 2026-12-30

--------------------------------------------------------------------------------

## Overview

A cartridge dump often ends in padding: a run of `0x00` or `0xFF` bytes that fills the unused part of the chip. Many
tools remove this padding to save space, which is called trimming. A trimmed ROM still works, but its size and hashes no
longer match any DAT, so FRIT cannot identify it by its data ([issue #34](https://github.com/Ferroin/frit/issues/34)).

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

- **Full dump:** a dump with all of its padding, as DATs list it.
- **Trim, trimmed ROM:** to remove padding from the end of a dump, and the file that results.
- **Untrim, untrimmed:** to add the removed padding again, and data that has all of its padding.
- **Padding byte:** the value that the padding consists of, `0x00` or `0xFF`.
- **Candidate:** a possible full dump of a file, given by a size and a padding byte. Most candidates are wrong.
- **Known sizes:** the cartridge sizes that a format lists for full dumps.
- **Declared size:** the size of the full dump that the header of a ROM states, as for DS and 3DS.
- **Match by data:** a match by size and hashes, as opposed to one by file name, serial number or another identifier.
- **Footer:** the 12 bytes that Rom Weaver can add at the end of a trimmed file. They hold the padding byte, the number
  of bytes removed, and a checksum of the footer itself. An older version has 14 bytes.
- **CCI and ZCCI:** a 3DS cartridge dump, and the same dump in a compressed file.

## The Problem

A user whose collection contains trimmed ROMs has games that FRIT does not recognize as such:

- `dat match` and `dat report` show them as unmatched, or matched only by name or serial number.
- `manage` does not copy them when it selects games with DATs.
- `dat fixdat` lists them as missing, although the user has all of the data that matters.

The user can only find another dump, or untrim each file with another tool. For that, they must know that the file is
trimmed, and what its original size and padding byte were. For GBA, nothing in the file records the size.

Trimming cannot be recognized from the file alone, unless it has a footer. A small file is no evidence. In the
collection used for testing, 11 of 45 3DS images are shorter than their header says, but none is a trimmed cartridge
dump: they are downloadable titles that were converted to cartridge images. Only a DAT can confirm a restored dump.

## Goals

1. **Recognize trimmed ROMs.** A trimmed GBA, DS, DSi or 3DS cartridge dump matches the DAT entry of its full dump in
   every command that matches by data, if only padding from the end was removed, the full dump has a known size or the
   declared size, and the DAT records its size and a hash stronger than CRC32.
2. **No false matches.** Trimmed ROMs are reported only if the restored data has the size and every selected hash that
   the DAT records. A ROM that already matches an entry of a DAT by data gets no further matches in that DAT from
   untrimming.
3. **A distinct result.** The match is of the existing kind `DERIVED`, and states that padding was restored. The output
   shows the stored size, the full size and the padding byte. Matching by file name does not change.
4. **Little extra time.** If the DATs record CRC32s, looking for trims reads a file at most once, to calculate its
   CRC32. The ROM cache keeps the result, so later runs do not read it again.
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
10. **Tested with real tools.** Synthetic ROMs that were trimmed by Rom Weaver, RetroMultiTools, ndstrim and GodMode9,
    as far as each supports the system and can be run, match the full ROMs they were made from.

## Non-Goals

- Reporting a file as trimmed because it is smaller than its header says, or because of its name.
- Restoring data other than padding. This excludes DS trims that lost the 136-byte signature after the game data, and
  DSi-enhanced games that lost their DSi data.
- Full dumps whose size is neither a known size nor declared by the ROM, such as some GBA homebrew, unless the file has
  a footer.
- Encrypted dumps, and dumps with the header of a copier.
- Looking for trims in patched ROMs. A ROM with a footer can be patched, as any other ROM: patches apply to the stored
  file.
- 3DS formats without cartridge padding (CIA, CXI, 3DSX), 3DS bundles, and DSi downloadable titles.
- NDSTokyoTrim, whose source and download are not available.
- Trimming ROMs in `manage`. `--no-untrim` keeps files that are already trimmed, and does not trim others.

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
  - A game that is only present untrimmed is written untrimmed. FRIT does not trim it.
  - With `--convert`, the trimmed data is converted. A trimmed CCI becomes a ZCCI that holds the trimmed image, and a
    footer stays inside it.
  - The same command run again finds the files in place, and does not report them as different.

### CUJ 3: Find out what a file is

- **Given:** a trimmed DS ROM without a footer, and a DAT that lists its full dump.
- **When:** the user runs `frit dat match` on it.
- **Then:** the output names the game, and shows that the match needed padding, with both sizes and the padding byte.

### CUJ 4: A file with a footer and no DAT

- **Given:** a homebrew GBA ROM that Rom Weaver trimmed with a footer. No DAT lists it.
- **When:** the user runs `frit rom info` on it, and then converts it to the untrimmed format.
- **Then:**
  - `rom info` names the Rom Weaver format, the full size and the padding byte.
  - The conversion writes the full ROM.
  - If `manage` writes this ROM, it writes the full ROM too, and reports that it was restored from its footer and not
    verified by a DAT.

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
   |      none: format without trimming rules, patched ROM, or size not possible
   v
 3. Leave out sizes that the DAT does not record
   |
   v
 4. Calculate the CRC32 of each candidate, and look it up ---- not in the DAT ----> no match
   |
   v
 5. Build the full data of the candidate, hash it, compare size and all selected hashes
   |
   v
 DERIVED match, with the derivation PADDING_RESTORED
```

Steps 2 to 5 are called the *padding search* below.

### Components

| Component | Status | Role |
| --- | --- | --- |
| `frit.core.rom.trim` | New | Trimming rules, candidates, the stream that adds padding, and the CRC32 calculation |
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
  this size is tried, whether or not it is a known size. It MUST NOT be smaller than the smallest known size, or larger
  than twice the largest one. A ROM that declares any other size has no candidates. If the format has no such function,
  every known size is tried.
- **Part:** the part of the ROM that lacks the padding, such as `data` for the uncompressed image in a ZCCI.
- **Part format:** the ID of the format that this part has once it is untrimmed. This is the format itself for all but
  ZCCI, whose untrimmed part is a CCI.

FRIT makes the candidates from these rules. They are all larger than the data that is present. A method of the ROM
returns them, so a format can override it if its candidates do not follow from fixed rules, as the footer formats do.

| Format | Known sizes (powers of two) | Declared size | Limits of the declared size | Padding bytes |
| --- | --- | --- | --- | --- |
| GBA | 64 KiB to 64 MiB | None | | `00`, `FF` |
| DS | 1 MiB to 512 MiB | Device capacity | 1 MiB to 1 GiB | `00`, `FF` |
| DSi | 32 MiB to 512 MiB | Device capacity | 32 MiB to 1 GiB | `00`, `FF` |
| CCI, ZCCI | 128 MiB to 4 GiB | Media size | 128 MiB to 8 GiB | `00`, `FF` |

The upper limit leaves room for one size above those that are known, such as 8 GiB for 3DS, and still rejects the sizes
that a damaged header can declare, which can be far larger. FRIT does not accept DS and DSi files above 512 MiB, so it
could write a 1 GiB dump but not recognize it afterwards. No DAT examined lists such a dump.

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
file. This has to wait for a major version, as every ROM format has to support the argument. The names of these parts
are documented as an internal detail, so that they can be removed then.

### The padding search

`DatabaseCollection` runs the search as its last step, through a new method of `ROMDatabase`. The existing step for
identifiers that are only looked for if others are not found works in the same way.

1. **When it runs.** A ROM is searched for in each DAT that has no match by data for it. Matches by name, serial number
   or another identifier do not prevent it. A match by data that a filter of the user leaves out does prevent it, as the
   file is known to be another dump. It does not run if patches are applied, unless the ROM has a footer.
2. **Sizes.** Candidates whose size the DAT does not record are left out. If none remain, the file is not read.
3. **CRC32.** The CRC32 of a candidate follows from that of the data that is present, the padding byte, and the number
   of bytes added. `zlib.crc32_combine()` calculates this without reading or building the data. Measured with the local
   DATs, it takes 2 to 7 microseconds for each candidate.
4. **Proof.** Only if a file with this size and CRC32 is recorded, the full data is built and hashed. It matches if the
   DAT records its size, every selected hash that the DAT records is equal, and one of them is not in `WEAK_HASHES`
   (CRC32 and XXH3). In a test with the local DATs, 586,000 candidates gave one false match by CRC32, so CRC32 alone is
   not enough.
5. **DATs without CRC32s.** The CRC32 step needs a CRC32 for every file with a size and a hash. The index of a DAT gets
   a flag that says so. Without the flag, or if the user has not selected CRC32, every candidate whose size is recorded
   is hashed in full. For one GBA ROM, this is at most 256 MiB, or about 0.8 seconds with the default hashes. For 3DS,
   it is up to 8 GiB for a full dump of 4 GiB, the largest in the DATs examined, or about 25 seconds.
6. **Result.** A match has the derivation `PADDING_RESTORED`, and also `DECOMPRESSED` for a ZCCI and `PATCHED` for a
   patched ROM with a footer.

The flag is an additional value in the index of cached DATs, which older versions of FRIT ignore. DATs that are already
in the cache do not have it, and are hashed in full until they are parsed again.

Databases that a plugin defines on top of `ROMDatabase` get the search without changes. It is part of matching against a
collection, which all commands do. Calling `match_subject()` of a single database does not include it.

Identifiers, such as RetroAchievements hashes, are not calculated for candidates. The one for DS and DSi does not depend
on the padding, so trimmed DS ROMs already match by it.

### The Rom Weaver formats

| New format ID | Untrimmed format | Aliases |
| --- | --- | --- |
| `nintendo-gameboy-advance-rom-weaver-trimmed` | GBA | `nintendo-gameboy-advance-rwt`, `agb-rwt`, `gameboy-advance-rwt`, `gba-rwt` |
| `nintendo-ds-decrypted-rom-weaver-trimmed` | DS | `nintendo-ds-decrypted-rwt`, `nds-rwt`, `nds-decrypted-rwt`, `nintendo-ds-rwt` |
| `nintendo-dsi-decrypted-rom-weaver-trimmed` | DSi | `nintendo-dsi-decrypted-rwt`, `ndsi-rwt`, `ndsi-decrypted-rwt`, `nintendo-dsi-rwt` |
| `nintendo-3ds-cci-rom-weaver-trimmed` | CCI | `nintendo-3ds-cci-rwt` |
| `nintendo-3ds-zcci-rom-weaver-trimmed` | ZCCI | `nintendo-3ds-zcci-rwt` |

**Detection.** A file has one of these formats if it meets the rules of the untrimmed format and ends with a valid
footer. For ZCCI, the footer is at the end of the uncompressed data. The untrimmed formats no longer match such files,
so each file has one format, and no priorities change. A footer is valid if its first bytes, its length and its CRC32
are as specified. The older version with 14 bytes is checked first, as Rom Weaver does.

**Data.** The `data` part is the full dump, built from the footer. The hashes that `rom info` shows are those of the
stored file, as for the untrimmed formats. For ZCCI, these are the hashes of the uncompressed data, including the
footer.

**Matching.** A footer gives exactly one candidate, which is used in the same padding search with the same proof.
Neither the known sizes nor the limits of the declared size apply to it, only the limit below. If it does not match, the
candidates of the untrimmed format are tried with the data before the footer.

**Limits.** The size that a footer states MUST NOT be larger than the largest file size of the untrimmed format, or for
3DS, than FRIT's limit for expanded data, which is 16 GiB by default. Otherwise, the footer counts as invalid.

**Patches.** They are applied to the stored file before the format sees it, as for all formats. The footer is then read
from the patched data. A patch made for the full dump therefore does not fit a trimmed file. CCI and ZCCI do not support
patches.

**Conversion from a Rom Weaver format** writes the full dump. The untrimmed formats accept the matching Rom Weaver
format as a source. CCI and ZCCI accept both 3DS ones.

**Conversion to a Rom Weaver format** trims a ROM and adds a 12-byte footer:

| Format | Where the data is cut |
| --- | --- |
| GBA | Before the last run of `00` or `FF` bytes at the end of the file, but not within the first 1024 bytes |
| DS, DSi | At the used size in the header, and after the 136-byte signature if there is one |
| CCI, ZCCI | After the last partition |

If the bytes that would be removed are not all the same, the conversion fails with an error that gives the position of
the first one that differs. Rom Weaver does not check this for DS. If there is nothing to remove, the footer states that
0 bytes were removed, which Rom Weaver also reads. The two 3DS formats can also be converted into each other. This keeps
the trimmed data and the footer as they are.

### Changes to `manage`

**Option.** `--untrim/--no-untrim`, with `--untrim` as the default. It only changes what is written, and never which
ROMs match. `PADDING_RESTORED` is added to the derivations that `manage` accepts.

**Choice of copies.** If several files supply an item, those that need padding come last with `--untrim`, and first with
`--no-untrim`. All other preferences apply after this one. Several trimmed copies are therefore ordered by location and
path, as other copies are.

**What is written:**

| Source | `--untrim` | `--no-untrim` |
| --- | --- | --- |
| GBA, DS, DSi or CCI, with or without a footer | The full dump | The stored file |
| ZCCI, with or without a footer | A full ZCCI | The stored file |
| CCI, with conversion from CCI to ZCCI | A full ZCCI | A ZCCI that holds the trimmed image |
| ZCCI, with conversion from ZCCI to CCI | A full CCI | The trimmed CCI |
| Any with a footer, with a conversion that names its Rom Weaver format as the source | The target format | The target format |
| Footer, but no match in a DAT, when ROMs are selected without DATs | As above, reported as not verified | As above |

- A conversion given for an untrimmed format also applies to its Rom Weaver format. With `--no-untrim`, the target is
  then the Rom Weaver format of the target, so the footer is kept. If there is none, the file is kept as it is and
  counted as not converted.
- A trimmed ROM without a footer is only recognized through a DAT. When ROMs are selected without DATs, it is written as
  it is.
- The file gets the name that the DAT gives it, also if it is written trimmed.

**Full data for conversions.** The full dump of a trimmed file is normally copied from its named part. If it has to be
compressed or converted, FRIT first writes it to a temporary file in the target folder, loads that in its part format,
and runs the existing converter on it. The temporary file is deleted afterwards. This needs as much extra space as the
full dump, which is up to 4 GiB for the 3DS games in the DATs examined, and that amount again for each further game that
is written at the same time. The check for free space includes it.

**Checking what is written.**

- *Full dumps* are planned with the size and hashes in the DAT, as today. The size is checked when they are written.
- *Trimmed files* are planned with their stored size and without the hashes in the DAT. If an existing file has to be
  compared, the hashes of the source are used. Running the same command again therefore finds the files in place.

**Changing the option later** follows the existing rules of `--overwrite`. By default, an existing file is never
replaced, so a trimmed file stays trimmed. With `--overwrite mismatch`, it is replaced by the full dump, and the other
way around.

**Archives.** An existing archive is only copied as a whole if its files are already in the form that is written.

**Summary.** It gets the number of files that were untrimmed, how many of these were restored from a footer without a
match in a DAT, and the number of files that were kept trimmed.

### Changes to other commands

- **`rom info`** shows the full size, the padding byte, the number of bytes removed and the version of the footer for
  the Rom Weaver formats. It says nothing about trimming for other files.
- **`dat match` and `dat report`** show the stored size, the full size and the padding byte for a match with restored
  padding. The report has three additional columns for them at the end, `stored_size`, `full_size` and `padding_byte`,
  which are empty for other rows.
- **`dat fixdat`** needs no new rules, as every match by data counts as present. Its summary states how many files are
  present only as trimmed ROMs.
- **`dat generate`** records the stored data of a ROM with a footer, not the full dump. A DAT must only list data that
  is known to exist, and the checksum in the footer does not cover the data. The Rom Weaver formats therefore have no
  canonical data.

### Compatibility

- **Plugin API:** the `trimming` parameter, `PADDING_RESTORED` and the new modules are additions, so the version
  becomes 1.6. Plugins that compare derivations have to expect a new one.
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
3. **Rom Weaver formats.** Detection, matching, and conversion to the untrimmed formats.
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
- **Reason for Rejection**: Rejected by author: candidates are limited to known cartridge sizes, or to the size that the
  ROM declares.

#### Try a declared size only if it is a known size

- **Pros**: One rule for all formats, and no separate limits.
- **Cons**: A ROM that declares an unusual size could never be found, although the size is not a guess.
- **Reason for Rejection**: Rejected by author: a declared size is tried as it is, from the smallest known size up to
  twice the largest one.

#### Use the file name as evidence

- **Pros**: The issue suggests it. It would work for DATs without usable hashes.
- **Cons**: A wrong file with the right name would be reported as a trimmed game.
- **Reason for Rejection**: Rejected by author: a match by file name means nothing more than it does today.

#### Report files that are smaller than their header declares as trimmed

- **Pros**: Works for DS and 3DS without a DAT.
- **Cons**: 11 of the 45 3DS images examined are smaller than declared, but are downloadable titles that were converted.
- **Reason for Rejection**: It would give false results, which are worse than missed trims.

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
- **Reason for Rejection**: False matches are worse than missed ones, and `manage` would write wrong data.

#### Hash every candidate in full

- **Pros**: Needs no CRC32 calculation, and no new flag in the index of a DAT.
- **Cons**: Takes about 25 seconds for a 3DS game of 4 GiB, instead of microseconds.
- **Reason for Rejection**: It finds nothing more. It is only used if a DAT lacks CRC32s, or the user has not selected
  them.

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

- **Pros**: Needs no new formats. The search finds most of these files if the footer is left out.
- **Cons**: A ROM that no DAT lists could not be restored, and there would be no conversion. The user would not see that
  the file was trimmed by Rom Weaver.
- **Reason for Rejection**: Rejected by author: a valid footer identifies the file without a DAT, so these files are
  formats of their own.

#### Treat the footer as a removed header

- **Pros**: `HEADER_REMOVED` already covers footers, so no new derivation is needed.
- **Cons**: `manage` refuses data that lacks a header. Restored padding means the opposite: data was added.
- **Reason for Rejection**: The two cases need different handling in `manage`, and different output.

#### Leave out conversion to the Rom Weaver formats

- **Pros**: Less work. Rom Weaver can already write these files.
- **Cons**: Users would need a second tool to trim ROMs so that they can be restored.
- **Reason for Rejection**: Rejected by author: conversion is wanted in both directions. It is the last stage, so it
  does not delay the others.

#### Apply patches to the full dump

- **Pros**: Patches made for the full dump would work on trimmed ROMs.
- **Cons**: The format would have to be known before patches are applied, which is not the case for any other format.
- **Reason for Rejection**: Rejected by author: patches apply to the stored file, as they do for all ROMs.

### Writing with `manage`

#### Keep files trimmed by default

- **Pros**: Files are copied unchanged, and the output is smaller.
- **Cons**: The output does not match the DATs in other tools.
- **Reason for Rejection**: Rejected by author: the output has to match the DATs by default.

#### Always prefer the untrimmed copy

- **Pros**: The output matches the DATs wherever the source allows it.
- **Cons**: With `--no-untrim`, files would be written untrimmed although a trimmed copy exists.
- **Reason for Rejection**: Rejected by author: the preference follows the option.

#### Untrim whenever `--convert` applies

- **Pros**: Every converted file matches its DAT.
- **Cons**: Overrides `--no-untrim`. A ZCCI converted to CCI would grow to its full size.
- **Reason for Rejection**: Rejected by author: with `--no-untrim`, the trimmed data is converted.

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

- **Untrusted sizes:** headers and footers can declare up to about 1 TiB. No part is built, and nothing is read or
  written, before the size has passed the limits above. The padding is generated as it is read, and never held in memory
  as a whole.
- **Safe writing:** temporary full dumps follow the existing rules for temporary files. They have the prefix `.frit-`,
  and are deleted after errors and when a run is cancelled.
- **Performance:** a scan of files that are not trimmed must not take longer than before, except for reading files once
  whose CRC32 is not known yet. This is measured before stage 1 is finished.
- **Rollback:** going back to an older version of FRIT is possible. It ignores the new flag in DAT caches, and refreshes
  the affected entries of the ROM cache.

## Risks & Mitigations

| Risk | Mitigation |
| --- | --- |
| A real tool trims in another way than its source code suggests | Tests with files that the tools made, in PR 2, before `manage` uses the matches |
| Wrong padding is written | The match needs a strong hash. Named parts state the size and byte, and the written size is checked |
| `manage --no-untrim` picks a trimmed copy over a full dump, which other tools then reject | This is what the option asks for. The help text says so |
| The target has no room for the temporary full dump | The check for free space includes it, and the error names the size |
| DATs that were cached before the change are matched slowly | They are only slow until they are parsed again. The release notes describe how to have them parsed again |
| Rom Weaver changes its footer | Its magic would change too, so FRIT would not recognize the file and would not restore wrong data |

## Additional Resources

- [Issue #34](https://github.com/Ferroin/frit/issues/34)
- Rom Weaver, at commit `a5c6038`: source code and the description of its footer
- RetroMultiTools (`e1cd0ab`), ndstrim-rs (`3ae524e`), ndstrim (`e896951`), GodMode9 (`ca5c911`) and GodMode9i
  (`4a14711`), read for the places at which they cut
- [3DBrew: NCSD](https://www.3dbrew.org/wiki/NCSD), for the media size of 3DS cartridges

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
  Padding(size, byte)          size of the full data, and the padding byte
    .part                      name of the part, such as untrimmed-8388608-ff
    Padding.from_part(name)    the reverse, or None for any other name

  TrimRules(sizes, padding_bytes, declared_size, part, part_format)
    .candidates(rom)           the possible Paddings, from the smallest size to the largest

  PaddedStream(data, padding)  read-only, seekable stream of the data followed by the padding
  padded_crc32(crc32, size, padding) -> CRC32 of the padded data
  ```

  - `TrimRules` raises `ValueError` if `sizes` is empty, a size is not positive, or a padding byte is not a byte.
  - `candidates()` applies the limits of the declared size, and leaves out sizes that are not larger than the data. For
    each size, there is one candidate for each padding byte.
  - `padded_crc32()` keeps the CRC32 of a run of padding for each length and byte in a small LRU cache.
  - The format of the names is documented as internal.

- **Why:** formats, matching and writing need the same rules, and only one place may read or build the names.

#### 2. `core/rom/base.py` (Modify)

- **Type / Scope:** base class of ROM formats.
- **Proposed Changes:**
  - Add `trimming: TrimRules | None = None` to the class parameters and to `_ROMMeta`, and describe it in the docstring.
  - Add `ViewDerivation.PADDING_RESTORED`. Remove "or footer" from the description of `HEADER_REMOVED`.
  - Add `ROM.padding_candidates()`, which returns the candidates of the rules, or nothing without rules or if patches
    are applied. Formats can override it.
  - Add `ROM.untrimmed_view(padding)`. It returns a DERIVED `ROMView` with the named part, the derivations of the view
    that lacks the padding, and `PADDING_RESTORED`. It raises `ValueError` for a padding that is not one of the
    candidates.
  - `__getitem__()` builds the part for a name that `Padding.from_part()` accepts, and raises `KeyError` if it is not a
    candidate. Iterating, `len()` and `in` do not include these parts.
- **Why:** plugins get the feature by stating rules, and the writer finds the part by its name.

#### 3. `core/rom/hash.py` (Modify)

- **Type / Scope:** hashes of views.
- **Proposed Changes:** `match_digests()` also accepts views from `untrimmed_view()`, and the view of the part that
  lacks the padding. Their names are unique, so the check for shared identifiers does not apply to them. The identifiers
  of existing views do not change.
- **Why:** the CRC32 of the stored data and the hashes of a confirmed candidate are kept in the ROM cache.

#### 4. `core/formats/nintendo/gba.py`, `ds.py`, `n3ds.py` (Modify)

- **Type / Scope:** rules of the existing formats.
- **Proposed Changes:** state the rules from the table in "Rules in the format" for GBA, DS, DSi, CCI and ZCCI. The
  declared size of DS and DSi is the parsed device capacity, and that of 3DS the media size. `_validate_ncsd()` returns
  the media size as well, so that it is calculated in one place. SuperCard, digital, CXI, CIA, 3DSX and bundle formats
  get no rules.
- **Why:** these are the formats in scope.

#### 5. `core/plugin.py`, `doc/PLUGIN_DEVELOPMENT.md`, `doc/DEVELOPERS.md`, `doc/designs/plugin-api.md`, `doc/designs/rom.md` (Modify)

- **Type / Scope:** plugin API and its documentation.
- **Proposed Changes:** `PLUGIN_API_VERSION` becomes `(1, 6)`. The guide for plugins gets a section about trimming rules
  with an example, and lists the new derivation. `plugin-api.md` notes the planned change for version 2, and its
  outdated version numbers are corrected. `rom.md` and `DEVELOPERS.md` name the new module and methods.
- **Why:** plugins can use the rules from this PR on.

#### 6. Tests (Create or Modify)

- `tests/core/rom/test_trim.py` (Create): names in both directions, limits and order of candidates, reading and seeking
  in the stream across the end of the data, and the CRC32 compared with that of real data for all sizes near a power of
  two.
- `tests/core/formats/nintendo/test_gba.py`, `test_ds.py`, `test_n3ds.py` (Modify): candidates of each format, a
  declared size that is not a known size, one below and one above the limits, full dumps without candidates, and the
  named parts.
- `tests/core/rom/test_hash.py` (Modify): cached hashes of candidates with equal sizes and different bytes.
- `tests/core/test_builtin_formats.py`, `tests/data/builtin-formats.json` (Modify): the rules, if the recorded metadata
  includes them.

### PR 2: Padding search and reporting (stage 1)

#### 1. `core/dat/match.py` (Modify)

- **Type / Scope:** prepared ROMs.
- **Proposed Changes:**
  - `MatchSubject.candidates` returns the candidates of the ROM, and `MatchSubject.candidate_crc32(padding)` the CRC32
    of one. The CRC32 of the stored data is only calculated when the first one is asked for.
  - `MatchSubject.with_candidates(paddings)` returns a subject for the same ROM whose views also include these
    candidates. What either of them calculates is shared.
  - `SubjectView.padding` holds the `Padding` or None. `SubjectView.info` includes `stored_size`, `full_size` and
    `padding_byte` if there is one.
  - `item_matches_view()` additionally requires, for a view with a padding, that the item records a size and that one of
    the matching hashes is not in `WEAK_HASHES`.
- **Why:** the rule for proof is in the function that all databases already use.

#### 2. `core/dat/base.py` (Modify)

- **Type / Scope:** matching against one database.
- **Proposed Changes:**
  - `_MatchIndex.crc32_complete` states whether every file with a size and one of the `MATCH_HASHES` also records a
    CRC32. Disks do not count. `_DatabaseIndex.build()` determines it.
  - `ROMDatabase._match_untrimmed(subjects, minimum)` returns None for a subject without a hit, and otherwise all of its
    matches, as `_match_fallback()` does. It leaves out candidates whose size is not recorded, then those whose CRC32 is
    not, if CRC32 is selected and `crc32_complete` is true. For the rest, it calls `match_subject()` with
    `with_candidates()`.
  - Nothing is returned if none of the matches is by a candidate.
- **Why:** databases of plugins inherit the search.

#### 3. `core/dat/collection.py` (Modify)

- **Type / Scope:** matching against several databases.
- **Proposed Changes:** `__match()` gets a last step. For each database, it calls `_match_untrimmed()` with the subjects
  that have candidates and no match by data in this database, including matches that the filter rejects later. It is
  skipped if `minimum` is stronger than `DERIVED`. The docstrings describe the step.
- **Why:** all commands match through a collection.

#### 4. `core/dat/formats/frit_cache.py` (Modify)

- **Type / Scope:** cached DATs.
- **Proposed Changes:** write `crc32_complete` to the `meta` table of the index. A missing value counts as false. The
  format of the cache keeps its version. `_match_untrimmed()` is overridden to open the index once for a batch, and to
  look up the sizes and CRC32s of all candidates together. The description of the format in the module docstring is
  updated.
- **Why:** the first check in `match_subject()` ends early for sizes that are not recorded, and must not hide
  candidates.

#### 5. `core/dat/assembly.py`, `common/selection.py` (Modify)

- **Type / Scope:** records of matches.
- **Proposed Changes:** `match_records()` stores the named part, which needs no new field. `EntryCoverage` gets
  `untrimmed`, the positions of items that only trimmed ROMs supply. The docstrings name the new derivation.
  `ACCEPTED_DERIVATIONS` does not change yet.
- **Why:** `fixdat` can count these files, and `manage` stays as it is until PR 3.

#### 6. Output of the commands and tools (Modify)

- **Files:** `common/fixdat.py`, `cli/dat/report.py`, `cli/dat/match.py`, `cli/dat/fixdat.py`, `mcp/tools/report.py`,
  `mcp/tools/lookup.py`, `mcp/tools/fixdat.py`.
- **Type / Scope:** output.
- **Proposed Changes:** `dat report` gets the columns `stored_size`, `full_size` and `padding_byte` after the existing
  ones. The summary of `fixdat` gets the number of files that are only present as trimmed ROMs. `dat match` and the MCP
  tools show the new fields of the view, and their help and in-band documentation describe them.
- **Why:** users can see why a file matched that does not have the hashes in the DAT.

#### 7. Documentation (Modify)

- `doc/designs/dat.md`, `doc/designs/fixdat.md`, `doc/designs/dat-generate.md`: the search, and what it means for each
  command.
- `doc/user/cli/README.md`, `doc/user/cli/dat-fixdat.md`, `doc/user/mcp/README.md`: the new output, and that trims
  without a footer are only found through a DAT.
- `doc/DEVELOPERS.md`: the search step, and `SubjectView.padding`.
- `doc/formats/rom/nintendo.md`, `doc/formats/README.md`: that trimmed dumps of these formats are matched.

#### 8. Tests (Create or Modify)

- `tests/data/trim/` (Create), with an annotation in `REUSE.toml`: files that the real tools made from synthetic ROMs,
  compressed, with a manifest of the tool, its version, and the size and SHA-256 of the full ROM. The ROMs contain no
  data from real games.
  - Rom Weaver, with and without its footer: GBA, DS, DSi and 3DS.
  - RetroMultiTools: GBA and DS. ndstrim: DS and DSi.
  - GodMode9 and GodMode9i, if they can be run. Otherwise, files cut as in their source code, marked as such in the
    manifest.
- `tests/core/dat/test_trim.py` (Create): each of these files against a DAT of the full ROMs, both padding bytes, the
  third size for GBA, and a file cut inside a run of padding.
- `tests/core/dat/test_match.py`, `test_collection.py`, `formats/test_frit_cache.py`, `test_assembly.py` (Modify): each
  rule of "The padding search". This includes no search after a match by data, a search after a match by name, separate
  results for two DATs, a match that the filter rejects, a CRC32 that matches alone, DATs without sizes, without CRC32s
  and with only CRC32s, old caches, patched ROMs, and the same results from cached and uncached DATs.
- `tests/core/dat/test_plugin.py` (Modify): a format from a plugin with its own rules, and a database from a plugin that
  only defines entries.
- `tests/frontend/_common/test_fixdat.py`, `tests/frontend/cli/dat/test_report.py`, `test_match.py`, `test_fixdat.py`,
  `tests/frontend/mcp/tools/test_report.py`, `test_fixdat.py`, `tests/data/reports/cli-dat.json`, `mcp-dat.json`
  (Modify): the new output.

### PR 3: `manage` (stage 2)

#### 1. `common/selection.py` (Modify)

- **Type / Scope:** choice of sources.
- **Proposed Changes:**
  - Add `PADDING_RESTORED` to `ACCEPTED_DERIVATIONS`, and the argument `untrim: bool = True` to `select_with_dats()` and
    `select_by_detection()`.
  - `_preference()` gets a first key: whether the source needs padding, reversed if `untrim` is false. The same key
    decides between the forms of a game, so it also applies between an image that is copied whole and separate files.
  - With `untrim`, a source keeps its named part, with the size and hashes in the DAT. A ZCCI becomes a conversion to
    its own format from this part.
  - Without it, the source is the stored file, with its stored size, no hashes, and the hashes that matched kept as
    information.
  - A conversion from one format to another applies as in the table of "Changes to `manage`".
  - `SelectedFile` gets `trimming`, with the values `untrimmed`, `unverified` and `kept`, or None.
- **Why:** everything after the selection then works with sizes and sources that are right for what is written.

#### 2. `common/plan.py`, `common/write.py` (Modify)

- **Type / Scope:** planning and writing.
- **Proposed Changes:**
  - `PlannedOutput` and `PlannedConversion` carry `trimming`. `PlannedConversion` also carries the size of the full
    dump.
  - `_convert()` handles a source with a named part: write the part to a temporary file beside the output, check its
    size, load it in the part format, convert it, and delete it. If the target format is the part format, the part is
    copied directly.
  - `check_space()` also covers conversions from a named part, with the size of the full dump.
  - `_cached_hashes()` finds named parts through `ROM.untrimmed_view()`.
  - `ManageSummary` gets `files_untrimmed`, `files_unverified` and `files_kept_trimmed`, also in `data`.
- **Why:** converters stay unchanged, and trimmed files are not compared with hashes of the full dump.

#### 3. `common/manage.py`, `cli/manage.py`, `mcp/tools/manage.py` (Modify)

- **Type / Scope:** option and tool argument.
- **Proposed Changes:** `ManageOptions.untrim`, `--untrim/--no-untrim` and `untrim: bool = True`, and the new counts in
  the summary. The help text says that `--no-untrim` prefers trimmed copies and that its output does not match DATs in
  other tools. There is no configuration key.
- **Why:** both frontends offer the same choice.

#### 4. Documentation (Modify)

- `doc/designs/manage.md`: remove "Detecting trimmed ROMs" from the non-goals, and add the derivation, the preference
  and the summary.
- `doc/user/cli/manage.md`, `doc/user/cli/README.md`, `doc/user/mcp/README.md`: the option, the table of what is
  written, extra disk space, and `--overwrite mismatch` for changing the option later.

#### 5. Tests (Modify)

- `tests/frontend/_common/test_selection.py`: each cell of the table of what is written, both orders of preference for a
  loose file and an archive, several trimmed copies, and a game of several files.
- `tests/frontend/_common/test_plan.py`, `test_write.py`: sizes, temporary files after success, errors and cancelling,
  free space, and equal and different existing files for each value of `--overwrite`.
- `tests/frontend/_common/test_manage.py`, `tests/frontend/cli/test_manage.py`,
  `tests/frontend/mcp/tools/test_manage.py`: the CUJs. A second run finds every file in place, and the output of a run
  with `--untrim` matches the DAT without a padding search.

### PR 4: Rom Weaver formats (stage 3)

#### 1. `core/rom/cartridge/__init__.py`, `core/rom/cartridge/rom_weaver.py` (Create)

- **Type / Scope:** public helper package for cartridge formats.
- **Proposed Changes:** `Footer(padding_byte, removed, length)`, `read_footer(data)`, which returns None if neither
  layout is valid, and `Footer.to_bytes()` for the layout with 12 bytes. The module names the source of the
  specification.
- **Why:** five formats use it, and plugins can use it for their own.

#### 2. `core/formats/nintendo/gba.py`, `ds.py`, `n3ds.py` (Modify)

- **Type / Scope:** five new formats.
- **Proposed Changes:**
  - Add the formats with the IDs and aliases in the table of "The Rom Weaver formats", to `FORMATS` as well. They have
    the file extensions, platform, hashes and support for patches of the untrimmed format. The largest file size is that
    of the untrimmed format plus 14 bytes.
  - Their `data` part is the full dump. `padding_candidates()` returns that of the footer, followed by those of the
    untrimmed format for the data before the footer. It also does so for patched ROMs.
  - `match_views` has only the stored data, and `canonical_data` is None. `info` has `full_size`, `padding_byte`,
    `bytes_removed` and `footer_version`.
  - The five untrimmed formats report `BAD_STRUCTURE` for a file with a valid footer.
  - Add the new formats to the converters of the untrimmed formats, with one function that copies the `data` part. CCI
    and ZCCI accept both 3DS ones.
- **Why:** each file has exactly one format, and FRIT can restore it without a DAT.

#### 3. `core/formats/__init__.py`, `core/formats/_plugin/ds.py`, `core/formats/_plugin/cache.py` (Modify)

- **Type / Scope:** plugins of these formats.
- **Proposed Changes:** `rom_info_cache_action()` returns `REFRESH_ALL` for the five untrimmed formats when the release
  before this change is crossed in either direction.
- **Why:** cached results would otherwise keep the old format.

#### 4. `common/selection.py`, `common/generate.py` (Modify)

- **Type / Scope:** ROMs with a footer in `manage` and `dat generate`.
- **Proposed Changes:** without DATs, a ROM with a footer is untrimmed with `untrim`, and counted as `unverified`. A
  conversion for an untrimmed format applies to its Rom Weaver format. `generate.py` needs no change if a test confirms
  that it records the stored file.
- **Why:** these files are recognized without a DAT.

#### 5. Tests and documentation (Create or Modify)

- `tests/core/rom/cartridge/test_rom_weaver.py` (Create): both layouts, wrong checksums, short files, and removed
  lengths of 0 and the maximum.
- `tests/core/formats/nintendo/test_gba.py`, `test_ds.py`, `test_n3ds.py` (Modify): files from Rom Weaver in
  `tests/data/trim/`, detection with exactly one result, conversion back to the original ROM, sizes above the limit, and
  a patch that leaves the footer intact, damages it, or adds data after it. The required tests for the RetroAchievements
  hash and libretro CRC of each new format compare with rcheevos and RetroArch.
- `tests/data/builtin-formats.json`, `tests/core/test_builtin_formats.py`, `tests/core/formats/test___init__.py`,
  `tests/frontend/_common/test_selection.py`, `test_generate.py`, `tests/frontend/cli/rom/test_convert.py` (Modify): the
  new formats.
- `doc/formats/rom/nintendo.md`, `doc/formats/README.md`, `doc/formats/filesystem.md`, `doc/user/PLUGINS.md` (Modify):
  the new formats, the filesystems they expose, and the formats that they can be converted to and from.

### PR 5: Conversion to the Rom Weaver formats (stage 4)

#### 1. `core/rom/trim.py`, `core/formats/nintendo/gba.py`, `ds.py`, `n3ds.py` (Modify)

- **Type / Scope:** converters.
- **Proposed Changes:**
  - `trimmed_end(data, minimum)` finds the start of the last run of one padding byte, reading backwards in blocks. GBA
    uses it.
  - DS and DSi cut at the used size in the header, 0x80, or for DSi and DSi-enhanced ROMs at 0x210, plus 0x88 bytes if
    they begin with the signature `ac`. 3DS cuts after the last partition.
  - One function checks that all bytes after the cut are equal, and writes the data and the footer to the new file. It
    raises an error with the position and both values if they are not. Without bytes to remove, the footer has the
    length 0 and the byte `0xFF`.
  - CCI and ZCCI with a footer convert into each other. The uncompressed data does not change.
- **Why:** a trim must always be reversible.

#### 2. `common/selection.py` (Modify)

- **Type / Scope:** conversions with `--no-untrim`.
- **Proposed Changes:** a file with a footer is converted to the Rom Weaver format of the target. If there is none, it
  is kept and counted as not converted. Until this PR, all of them are kept.
- **Why:** the footer survives a conversion.

#### 3. Tests and documentation (Modify)

- `tests/core/rom/test_trim.py`, `tests/core/formats/nintendo/test_gba.py`, `test_ds.py`, `test_n3ds.py`: converting
  there and back gives the original for each format, for nothing to remove, a ROM that is all padding after its header,
  a DS signature, and bytes that are not equal. The files are the same as those of Rom Weaver for the same ROM, except
  if nothing is removed.
- `tests/frontend/_common/test_selection.py`, `tests/frontend/cli/rom/test_convert.py`: conversions between the 3DS
  formats.
- `doc/formats/rom/nintendo.md`, `doc/formats/README.md`, `doc/user/cli/manage.md`: the additional conversions.

### Verification Plan

- **Required checks:** all of those in the root `AGENTS.md`, for each commit.
- **Coverage:** 100% is the goal for each new module. The commit message and the final report explain any module below
  90%.
- **Windows:** the test suite of each pull request is run on the Windows test system.
- **By hand, with the local collection, before PR 2 is merged:**
  - Match all full GBA, DS and 3DS dumps. None may get a match with restored padding, and the time of the first and of a
    second run is compared with `main`.
  - Match the 11 converted 3DS titles. None may be reported as trimmed, unless a DAT lists exactly the padded file.
  - Trim copies of some dumps with each tool, outside the repository, and match them.
- **By hand, before PR 3 is merged:** run `manage` with both options on a folder with trimmed and full dumps of each
  platform. Load the output of `--untrim` in igir or RomVault, which must accept all of it.
- **By hand, before PR 4 is merged:** restore files from the browser version of Rom Weaver, including one in a ZCCI, and
  compare them with the originals.
- **By hand, before PR 5 is merged:** let Rom Weaver restore files that FRIT trimmed, including one with a footer that
  removes nothing.

--------------------------------------------------------------------------------

*Drafted with EGM.*
