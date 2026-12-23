# FDAT 1.0: a JSON DAT format for FRIT

- **Author:** Austin S. Hemmelgarn
- **Status:** Accepted
- **Date:** 2026-12-16

--------------------------------------------------------------------------------

## Overview

FDAT is a new DAT (ROM database) file format. An FDAT file is one standard JSON object. It holds:

- a version marker;
- a header that describes the DAT;
- an array of entries, where each entry lists its files (items) with their sizes and hashes.

The fields match FRIT's own data model (`DatabaseMetadata`, `DatabaseEntry`, `EntryItem`). Because of that, a pure-Python reader builds FRIT's
objects directly from `json.loads` output, with the checks described in Part B.

FRIT is the main user. The format has its own specification, so other tools can read and write it without depending on FRIT's code. FDAT also
supports hashes that existing DAT formats do not: SHA-512, SHA-3, BLAKE2, BLAKE3 and XXH3.

This work adds:

- the FDAT 1.0 specification;
- an FDAT reader and writer as a FRIT DAT format plugin;
- a BLAKE2b-256 digest in FRIT core;
- a benchmark script that checks FDAT's size and parse time against Logiqx XML.

## Glossary

- **FRIT:** Ferroin's ROM Indexing Tool, a cross-platform Python library, command-line tool and MCP server for identifying and inspecting ROM
  files and working with DATs. Its DAT support lives in `frit.core.dat`, with one plugin module per DAT format.
- **DAT:** a database of ROM sets, published by groups such as No-Intro, Redump, TOSEC, Lost Level Archive and Final Burn Neo. Each
  **entry** is one game or set, and each **item** is one file in it, with its size and hashes.
- **`DatabaseMetadata`, `DatabaseEntry`, `EntryItem`:** FRIT's in-memory objects for a DAT's header, its entries and their items.
- **`extra`:** a read-only mapping on each of those objects that holds format-specific data with no dedicated field, keyed by name.
- **`FileDatabase`:** the base class for DAT formats read from a file. It loads the header and the entries separately, and caches loaded
  entries.
- **LRU cache:** the shared cache that limits how many databases keep their loaded entries in memory at once.
- **Disk cache:** FRIT's on-disk cache of parsed DATs. Each format has a revision number in it; bumping the revision discards that format's
  cached copies, which is needed when a reader's output changes.
- **`WritableDatabase`:** the mixin for DAT formats FRIT can write. Its `write` method leaves out unwritable entries, then calls the
  format's own writer.
- **`WriteReport`, `LossRecorder`, `LossKind`:** how a write reports data the target format could not hold. Each loss is recorded on a
  `LossRecorder` with a `LossKind` (`DROPPED_FIELD`, `MOVED_FIELD`, `CHANGED_VALUE` or `OMITTED_ENTRY`), and the caller gets them back in
  the `WriteReport`.
- **`FILE_HASHES`:** the fixed set of hashes FRIT matches files on: sha256, sha1, md5 and crc32.
- **`rom_info_cache_action()` / `KEEP`:** how a plugin tells FRIT whether cached ROM reports stay valid after the plugin's version changes.
  `KEEP` means they stay valid.
- **ROM report compatibility revision:** the version marker on FRIT's cached ROM reports. Changing it makes FRIT rebuild them.
- **`InvalidFormat`:** the exception FRIT raises when a file does not match, or is not valid in, the format it is read as.
- **`ItemKind`, `DumpStatus`:** FRIT's enumerations for an item's kind (`rom`, `disk`, `sample`; default `rom`) and its dump status (`good`,
  `baddump`, `nodump`, `verified`; default `good`).
- **`CreateFlag`:** FRIT's description of one option a writable format accepts, with its type, default and documentation. FDAT's `indent`
  flag is one.
- **`scalar_text`, `fallback_text`:** shared helpers the DAT writers use to turn an `extra` value into text: `scalar_text` for single values
  such as strings, numbers and booleans, and `fallback_text` for anything else, such as binary data.
- **`output_extension`:** the shared function that picks the extension FRIT names written DAT files with. It takes the shortest of the
  format's listed extensions, breaking ties alphabetically.
- **`HASH_SELECTORS`, `DEFAULT_HASHES`:** in FRIT's hash library, the names a user can select hashes by, and the hashes FRIT
  computes when the user selects none. `all` is a separate selection (`ALL_SELECTION`) covering every hash.
- **RetroAchievements snapshot (`frit-ra-json`):** a FRIT DAT format: a saved snapshot of the RetroAchievements games for one console,
  loaded from its `index.json` file. It and the FRIT DAT cache format are the other JSON-based formats FRIT detects, and both list `.json`, so FDAT
  detection must match neither.
- **No-Intro style date stamp:** the date form used in No-Intro DAT headers, `YYYYMMDD-HHMMSS`, for example `20260621-151053`.
- **FRIT's existing name handling:** the checks FRIT already applies before it uses an entry or item name, for example as a path.

## The Problem

FRIT reads several DAT formats. Each has limits as a format to store and exchange DATs in:

- **Logiqx XML and MAME listxml** need an XML parser that is hardened against hostile input. FRIT uses `defusedxml` when the native parser is not
  available. XML needs escaping and matching closing tags, which makes hand edits error-prone. Logiqx has attributes
  for only CRC32, MD5, SHA-1 and, in some dialects, SHA-256.
- **ClrMamePro DATs** use a custom text syntax with no published specification. With no specification, there is nothing to settle differences
  between readers' interpretations, so a hand edit that one reader accepts may fail in another.
- **SMDB files** are tab-separated hash lists, close to `cksum` output. They cannot hold comments or any data beyond the file list.
- **None of these formats** can store newer hashes such as BLAKE3 (cryptographic) and XXH3 (fast, non-cryptographic).
  None of them has a version number that tells a reader whether it can safely read a file.

**An earlier attempt** at FDAT used JSONL records with sequence numbers and short key names. It checked every field in Python. Its scope also grew
to cover changes to matching, parse modes, the CLI, the MCP server and configuration. It missed its own speed goal: parsing took 1.17 to 1.51
times as long as Logiqx. Profiling showed where the time went:

| Part of parsing | Share of time |
|---|---|
| per-field checks | about 29% |
| building FRIT objects | about 25% |
| `json.loads` | about 23% |
| record framing | about 12% |

This design starts again from the current FRIT code.

## Goals

1. **A published specification.** `doc/specs/fdat/v1.0.md` defines FDAT 1.0, so that someone can write a conforming reader or writer
   from the spec alone. It is kept separate from this design, and it contains no performance targets. It covers:
   - the document structure: `$fdat`, `header`, `entries`, and the `items` of each entry;
   - a table for each field: type, whether it is required, its default and its constraints;
   - the hash registry: 15 names, each with its algorithm, digest length and hex encoding;
   - the `meta` namespace rules: the reserved namespaces and their keys, and the private `x-*` namespaces;
   - versioning: what a minor version may add, and what readers do with newer minor and unknown major versions;
   - conformance rules for readers and writers, including the writer rule that `header` comes straight after `$fdat`;
   - file rules: UTF-8, an optional byte-order mark, and the `.fdat` extension;
   - security considerations: large integers, nesting depth and duplicate keys.

2. **Read and write support in FRIT.**
   - A new plugin, `frit.core.dat.formats.fdat`, reads FDAT into FRIT's `DatabaseMetadata`, `DatabaseEntry` and `EntryItem`, and writes those
     objects as FDAT.
   - The writer has two forms: terse, with no whitespace outside strings, and indented, using `json.dumps(indent=1)`.
   - Format detection works by content. A file is detected by `{` followed by `"$fdat"` at the start, after an optional byte-order mark and
     whitespace.

3. **Checked reading within the Goal 6 parse-time limits.** The reader checks the type of every value it stores, without a validation
   library, and also checks:
   - required names;
   - sizes, which must be integers from 0 to 2^53 − 1;
   - `kind` and `status` values;
   - hash values, which must be hex of the right length for their algorithm, including leading zeros, in any letter case.

   The header `date`, the contents of `x-*` namespaces and the `parent` reference are stored without further checks, on purpose.

   It reports each failure with the location in the file (for example `entries[12].items[3]`). It ignores keys it does not know, so files from
   newer minor versions still load.

4. **Loss reporting on conversion.**
   - Converting a DAT to FDAT through FRIT's existing `WritableDatabase.write` reports, through `WriteReport`, every piece of data FDAT cannot
     hold. Examples are `identifiers`, `support`, hashes outside the registry, and `extra` keys that fit no namespace.
   - Logiqx → FDAT → Logiqx and ClrMamePro → FDAT → ClrMamePro keep every field that FDAT can hold, including the keys the spec registers
     in the `logiqx`, `clrmamepro` and `frit` namespaces.
   - In every round trip, "the same entries" excludes entries that FRIT's shared `WritableDatabase.write` leaves out because no item has a
     size or hash (reported as `OMITTED_ENTRY`, B5), and compares only the fields FDAT holds (B3). Leaving out such entries is existing
     FRIT behaviour for every writable format, such as MAME machines with no ROMs, and is not specific to FDAT.
   - MAME listxml and SMDB DATs, which FRIT can read but not write, give the same entries, items and registered `extra` keys when read
     directly and when read back from the FDAT file FRIT wrote from them.

5. **BLAKE2b-256 in FRIT core.** FRIT computes BLAKE2b with a 256-bit digest under the hash name `blake2b_256`, alongside its existing hashes.
   It is added because, in the author's assessment, BLAKE2b-256 is in wider general use than the 512-bit BLAKE2b that FRIT already
   computes, and the initial FDAT hash set is meant to cover both. Nothing in FRIT produces it today.

6. **Measured acceptance criteria.**
   - **How it is checked:** `tools/bench_fdat.py` checks these criteria, and the results are recorded in the pull request that adds the plugin.
   - **Corpus:** the full No-Intro, Redump, TOSEC and Lost Level Archive collections, compared set by set. A committed manifest records each
     file's set, file name, size, sha256 and modification date. The DAT files themselves are not committed.
   - **Non-gating set:** the Final Burn Neo DATs are also measured and reported, but do not gate acceptance. Their many small ROMs per entry
     make FDAT's fixed cost per item a large share of the file size, so both forms may fail the size limits. Both did in the acceptance run.
   - **Comparison method:**
     - Each DAT is loaded once and stripped of the data FDAT cannot hold.
     - The FDAT file and the Logiqx file (written by FRIT's Logiqx writer) are both generated from the same stripped objects.
     - DATs with fewer than 10 entries after stripping are excluded.
   - **Statistics:** every ratio is FDAT ÷ Logiqx, calculated per file. The mean and the 99th percentile are taken over the files in each set.
   - **Size limits:**
     - terse form: mean under 1.00 and 99th percentile no more than 1.20;
     - indented form: mean no more than 1.50 and 99th percentile no more than 2.00.
   - **Parse-time limits:**
     - The comparison is against FRIT's Logiqx reader on the defusedxml path, with `frit.native.dat` blocked from importing.
     - Each file is timed with one warm-up run, then 5 timed runs averaged.
     - For both forms, the mean must be no more than 1.15 and the 99th percentile no more than 1.30.
   - **Status:** if any criterion fails for a gating set, the spec stays a draft and FDAT 1.0 is not released.

   FDAT 1.0 was released on 2026-12-16 after the acceptance run below.

   **Acceptance results.** `tools/bench_fdat.py` was run on 2026-12-16 with its defaults (one worker, 5 timed runs, a 10-entry minimum) and
   `--non-gating fbneo`, on the corpus in `tools/fdat-corpus.json`, with CPython 3.15.3 on Linux x86-64. Every criterion passes for every
   gating set:

   | Set | DATs | Size, terse: mean / p99 | Size, indented: mean / p99 | Parse, terse: mean / p99 | Parse, indented: mean / p99 |
   |---|---|---|---|---|---|
   | No-Intro | 231 | 0.888 / 1.095 | 1.185 / 1.519 | 0.445 / 0.700 | 0.453 / 0.713 |
   | Redump | 72 | 0.969 / 1.066 | 1.268 / 1.399 | 0.459 / 0.823 | 0.467 / 0.833 |
   | TOSEC | 2,174 | 0.805 / 1.045 | 1.044 / 1.428 | 0.389 / 0.572 | 0.398 / 0.581 |
   | Lost Level Archive | 45 | 0.819 / 1.080 | 1.058 / 1.419 | 0.393 / 0.639 | 0.402 / 0.650 |
   | FBNeo (non-gating) | 21 | 1.068 / 1.304 | 1.631 / 2.238 | 0.515 / 1.044 | 0.523 / 1.055 |

   - FBNeo fails both size limits in both forms, which is accepted because it is non-gating. Its parse times are within the limits.
   - Peak memory while loading, reported but not gating, has a mean FDAT ÷ Logiqx ratio of 0.55 to 1.04 for the gating sets (1.43 for FBNeo),
     and a 99th percentile of up to 1.71. The two FDAT forms use nearly the same memory, since building FRIT's objects dominates it.
   - Two source DATs could not be measured, because FRIT's Logiqx parser rejects them: No-Intro *Nintendo - Wii U (Digital) (CDN)*, for an
     empty `size` attribute, and Redump *Sega - Mega CD & Sega CD*, as malformed XML. Neither failure involves FDAT.

## Non-Goals

- **A native (Rust) FDAT parser.** Extending `frit.native.dat` to read FDAT is a later goal.
- **Changes to matching.** FDAT stores the extra hashes, but FRIT keeps matching on its current fixed set of hashes (`FILE_HASHES`).
  Matching on the extra hashes is a separate change, described in [the design of `frit manage`](manage.md#a3-hash-selection).
- **Changes to the CLI, the MCP server or the configuration file**, beyond what registering a new DAT format plugin already gives them.
- **Parse modes, JSONL, or any other storage form** besides the single JSON object.
- **New runtime dependencies** such as Pydantic, orjson or msgspec.
- **FDAT fields for FRIT's `support` and `identifiers`.** The writer drops them and reports the loss (Alternative I).
- **Parsing or normalizing dates on read.** The header `date` stays a string. The spec gives the allowed forms as a writer rule.
- **Final Burn Neo DATs as a gating set.** They are measured and reported, but they do not decide acceptance (Goal 6, Alternative M).
- **Fixing other formats' parsers.** FRIT's Logiqx parser rejects one No-Intro DAT for an empty `size` attribute. That is a separate issue.

## Open Questions

- ~~**Keys of the reserved `meta` namespaces.**~~ Resolved. The 1.0 spec lists the keys for `frit`, `logiqx`, `clrmamepro`, `mame`,
  `libretro`, `bizhawk`, `openmsx` and `ares` (spec section 6), from a survey of the `extra` keys each existing FRIT parser sets.
- ~~**The Redump *Audio CD* outlier.**~~ Resolved. In the prototype run, with 8 files timed in parallel, this DAT parsed at 1.27 (terse)
  and 1.28 (indented) times the Logiqx time. In the acceptance run, timed one file at a time, it parsed at 0.84 and 0.85, within the
  limits, so the outlier came from the parallel timing rather than the reader.

## Critical User Journeys (CUJs)

### CUJ 1: Convert an existing DAT to FDAT

- **Given:** A Logiqx, ClrMamePro, MAME listxml or SMDB DAT that FRIT can read.
- **When:** The user converts it to FDAT through FRIT's existing DAT conversion, choosing the terse or indented form.
- **Then:**
  - FRIT writes one FDAT file, with `header` straight after `$fdat`.
  - The `WriteReport` lists every value that FDAT cannot hold.
  - For Logiqx and ClrMamePro, converting the FDAT file back to the original format gives the same entries, items, sizes, hashes and
    registered `extra` keys. For MAME listxml and SMDB, which FRIT cannot write, reading the FDAT file gives the same data as reading the
    original. Both exclude entries left out with `OMITTED_ENTRY` (an existing FRIT behaviour for every writable format) and fields FDAT
    does not hold.

### CUJ 2: Load FDAT for matching

- **Given:** An FDAT file in a directory that FRIT scans for DATs.
- **When:** FRIT scans the directory, lists the DAT, and then matches ROMs against it.
- **Then:**
  - FRIT detects the file as FDAT from its first bytes.
  - Listing reads only up to the end of the header (B2).
  - Matching loads the entries into the same FRIT objects any other format would produce.
  - The disk cache stores and reloads them as for other formats.

### CUJ 3: Edit FDAT by hand

- **Given:** An indented FDAT file opened in a text editor.
- **When:** The user changes an item's hash, writing it in upper case, and adds an `x-notes` namespace to an entry's `meta`.
- **Then:**
  - FRIT reads the file and stores the hash in lower case.
  - It keeps the `x-notes` data as `extra['meta:x-notes']`, and writes it back unchanged (as an equal JSON value; B3).
  - A typo in a hash value, such as a missing digit, is reported as an error that names its location (`entries[N].items[M]`).

### CUJ 4: Read a file from a newer minor version

- **Given:** A file marked `"$fdat": "1.3"` that uses a new top-level key, a new hash name and a new `status` value.
- **When:** A 1.0 reader loads it.
- **Then:**
  - The file loads.
  - The new key is ignored.
  - The unknown hash is dropped, with one warning.
  - The unknown `status` becomes `good`, with one warning.
  - A file marked `"2.0"` is rejected.

## Technical Plan (Architecture)

**Proposed solution:**

- Make the JSON structure match FRIT's data model, so the reader does only cheap type checks and builds FRIT objects directly.
- Have writers emit hash values in a fixed form, so the reader can check them with one regex each and needs no normalization step.
- Keep the scope to the format, the plugin, one new digest and the benchmark.

**Feasibility:** on the four gating sets, the final reader, with every check, parses FDAT in 0.39 to 0.47 times the defusedxml Logiqx
time (set means, from the acceptance run in Goal 6).

The work has three parts:

- **Part A:** the FDAT 1.0 format, which the spec defines in full. This section gives a summary.
- **Part B:** FRIT's FDAT plugin.
- **Part C:** the BLAKE2b-256 digest in FRIT core and the benchmark tool.

```text
                     read                                    write
 FDAT file ──► probe (first 4 KiB) ──► FDATFile ◄── WritableDatabase.write ◄── any FRIT database
                                          │                     │
              header read: prefix regex + header scan           ├─ build JSON object (core fields, hashes, meta)
              (fallback: parse whole file)                      ├─ record losses in LossRecorder
              entry load: json.loads ──► checked build          └─ json.dumps (terse | indent=1), UTF-8, LF
                                          │
                       DatabaseMetadata / DatabaseEntry / EntryItem ──► disk cache, matching, conversion
```

### Part A: The FDAT 1.0 format (summary of the spec)

#### A1. Document

- A file is one JSON object (RFC 8259), encoded in UTF-8. A byte-order mark is allowed.
- The object has three keys:
  - `$fdat` (required): the version, as a string of the form `"major.minor"`, for example `"1.0"`. Major and minor are non-negative
    decimal integers without leading zeros, compared as numbers (so `1.10` is newer than `1.9`).
  - `header` (optional): an object.
  - `entries` (optional): an array of entry objects. If it is missing, the DAT has no entries.
- **Order:** writers MUST write `$fdat` first and `header` second. Readers do not check key order. A file whose first key is not `$fdat` is always
  rejected, because FRIT checks the start of the file on every load, including when the user chooses the `fdat` format explicitly.
- **No layout requirement:** any valid JSON whitespace is allowed.
- **Extension:** writers MUST use `.fdat` for every file. Readers may also consider `.json` files during detection (B1).

#### A2. Fields

`string` below means a JSON string. A missing optional field and a field set to `null` mean the same thing.

| Object | Field | Type | Required | Default when missing | FRIT field |
|---|---|---|---|---|---|
| header | `name`, `description`, `version`, `date`, `author`, `homepage`, `url`, `comment`, `category` | string | no | not given | same names in `DatabaseMetadata` |
| header | `meta` | object | no | empty | see A4 |
| entry | `name` | string | yes | — | `name` |
| entry | `description` | string | no | the entry's `name` | `description` |
| entry | `parent` | string: another entry's name | no | not given | `parent` |
| entry | `category` | string | no | not given | `category` |
| entry | `serials` | array of strings | no | empty | `serials` |
| entry | `comment` | string | no | not given | `extra['comment']` |
| entry | `meta` | object | no | empty | see A4 |
| entry | `items` | array of item objects | no | empty | `items` |
| item | `name` | string | yes | — | `name` |
| item | `kind` | `rom`, `disk` or `sample` | no | `rom` | `kind` |
| item | `size` | integer, 0 to 2^53 − 1 | no | not given | `size` |
| item | `status` | `good`, `baddump`, `nodump` or `verified` | no | `good` | `dump_status` |
| item | `serial` | string | no | not given | `serial` |
| item | `hashes` | object of hash name → hex string | no | empty | `hashes` |
| item | `comment` | string | no | not given | `extra['comment']` |
| item | `meta` | object | no | empty | see A4 |

- The header `date` should be an ISO 8601 calendar date. It may be followed by a space and a time to the minute or second, with no fraction of
  a second. It may instead be a No-Intro style date stamp, such as `20260621-151053`. This is a writer rule. Readers keep the string as written.
- `homepage` is a free-form name for the DAT's source. `url` is a URL for it.
- `parent` names another entry in the same file. Readers do not check that the named entry exists.
- A `nodump` item may have no hashes.
- Writers SHOULD leave out a field that equals its default.

#### A3. Hash registry

In registry order:

| Name | Algorithm | Hex digits |
|---|---|---|
| `crc32` | CRC-32 (ISO 3309) | 8 |
| `md5` | MD5 | 32 |
| `sha1` | SHA-1 | 40 |
| `sha256` | SHA-256 | 64 |
| `sha512` | SHA-512 | 128 |
| `sha3_224` | SHA3-224 | 56 |
| `sha3_256` | SHA3-256 | 64 |
| `sha3_384` | SHA3-384 | 96 |
| `sha3_512` | SHA3-512 | 128 |
| `blake2b` | BLAKE2b-512 | 128 |
| `blake2b_256` | BLAKE2b with a 32-byte digest | 64 |
| `blake2s` | BLAKE2s-256 | 64 |
| `blake3` | BLAKE3, 32-byte output | 64 |
| `xxh3_64` | XXH3 64-bit, big-endian | 16 |
| `xxh3_128` | XXH3 128-bit, big-endian | 32 |

- Values are hex digits of exactly the listed length. Leading zeros MUST be included: writers MUST write them, and readers MUST reject a
  value that is shorter than the listed length. Readers accept any letter case. Writers SHOULD write lower case.
- Readers MUST support `crc32`, `md5` and `sha1`. They MUST drop a name they do not know and SHOULD warn.
- A minor version may add names to the registry.
- Unknown hash names are dropped rather than rejected because hashes are optional data: dropping one loses only that value and leaves the
  item usable, while a wrong `kind` or `status` would misdescribe the item.
- `sha224` and `sha384`, which FRIT can compute, are left out of the registry because, in the author's assessment, they are unlikely to be used in
  DATs.

#### A4. `meta`

- `meta` is an object whose keys are namespace names. Each namespace's value is an object.
- **Reserved namespaces:** `frit`, `logiqx`, `clrmamepro`, `mame`, `libretro`, `bizhawk`, `openmsx` and `ares`. The spec lists the keys of
  each one, and the value type of each key, for the header, entries and items. The `frit` namespace holds keys that more than one format
  uses, and may hold some keys that only one format uses. These lists are written as part of the 1.0 spec, before release (see Open
  Questions).
- **Private namespaces:** names starting with `x-`. Readers keep them unchanged.
- **Other names:** a minor version may register new namespaces. Readers ignore namespace names they do not know.
- **Unknown keys inside a reserved namespace:** readers ignore them, the same as unknown keys anywhere else.
- **Value types:** a table row may give any JSON type, including arrays and objects.
- **Table targets:** namespace tables must not map a key to `comment` or to any `extra` key starting with `meta:`. Each pair of level and
  `extra` key appears in at most one row of all the tables, so reading and writing are deterministic.
- **How the tables are settled:** they are fixed tables in the spec, written while the spec is written. Keys that several formats write go
  in the `frit` namespace, and some keys that only one format writes may go there too. Keys in `frit` may be renamed to be clearer.

**Example:** the Logiqx, ClrMamePro and MAME listxml readers all keep an entry's release year in `extra` under `year`, so it belongs in the
`frit` namespace. Its row in the spec's table would read:

| Namespace | Level | FDAT key | Value type | FRIT `extra` key |
|---|---|---|---|---|
| `frit` | entry | `year` | string | `year` |

An entry with `extra['year'] = '1994'` is written as `"meta": {"frit": {"year": "1994"}}`, and read back to the same `extra` value. The
Logiqx and ClrMamePro writers then write it as their own `year` field.

#### A5. Versions and unknown values

- A reader that supports major version N reads every file `N.x`. It rejects any other major version.
- A minor version may add fields, hash names, namespaces, and `kind` or `status` values.
- **Scope of minor-version compatibility:** when a reader reads a file from a newer minor version, it keeps the data its own version defines.
  Data that only the newer version defines may be dropped or replaced with defaults.
- **Unknown keys:** readers ignore them.
- **Unknown `kind` or `status` values:**
  - In a file whose minor version is newer than the reader's, the reader uses the default (`rom` or `good`) and SHOULD warn.
  - In a file whose minor version is the same as or older than the reader's, the value is an error.
  - A new `kind` or `status` value that an older reader could not safely read as the default (`rom` or `good`) requires a new major
    version.
  - Using `good` for an unknown `status` matches FRIT's own default (`DumpStatus` defaults to `good`) and the common DAT convention that a
    file with no status is a good dump.

#### A6. Security considerations

- **Large integers:** integers may be of any size in JSON. Readers MUST reject a `size` outside 0 to 2^53 − 1.
- **Non-finite numbers:** `NaN` and `Infinity` are not valid JSON and MUST be rejected.
- **Numbers too large for a double:** a number with a fraction or exponent too large for an IEEE 754 double, such as `1e400`, MAY be
  rejected and MUST NOT be read as an infinity; writers SHOULD NOT write one. FRIT rejects it (B2).
- **Header size:** readers MAY limit how many bytes they read to find the end of the header. FRIT's limit is 16 MiB (B2). A file whose header
  is larger may not be portable between readers.
- **Nesting depth:** any value can be nested, including under keys a reader ignores, because the JSON parser reads the whole document.
  Readers MAY set a depth limit, and FRIT's reader turns a parser recursion failure into a format error. How deep the JSON parser
  can go depends on the stack space it has, which differs between platforms, so FRIT also limits the values it keeps from `meta` to 64
  levels (B3): whether such a value is kept is then the same everywhere. Deep nesting under ignored keys is either parsed and dropped or
  rejected, depending on the stack, and never changes the loaded data.
- **Duplicate keys:** writers MUST NOT write duplicate keys. A file with duplicate keys does not conform. Readers SHOULD reject it or keep
  the last value, and results from such files are not portable between readers. FRIT keeps the last value (B2).
- **Untrusted text:** names are untrusted text. FDAT does not define path rules for them. FRIT's existing name handling applies.

### Part B: FRIT's FDAT plugin

#### B1. Format class and detection

- **Format:** a new built-in DAT format plugin, `FDATFile`, named "FRIT FDAT" with the format ID `fdat`. It can be read and written.
- **Extensions:** the plugin lists `.fdat` and `.json`. `.json` is listed only so those files are considered during detection, which goes by content.
  A `.json` file that is not FDAT gets FRIT's weakest "extension only" match from the plugin. The RetroAchievements snapshot and FRIT DAT cache
  formats already list `.json` and give the same match today. Adding FDAT therefore does not change which format such files load as, and
  content detection never selects FDAT for them.
- **Output extension:** writers use `.fdat` (A1). FRIT's `output_extension` picks `.fdat` from the listed extensions; this is an
  implementation detail of FRIT and does not change the rule for writers. A test checks that FRIT writes FDAT files with `.fdat`.
- **Write option:** one `CreateFlag`, `indent`, on by default. When on, the writer emits the indented form; when off, the terse form.
- **Detection:** a file is FDAT when, after an optional byte-order mark and whitespace, it starts with `{` and the key `$fdat`. The check looks at
  the first 4 KiB of the file, so a file with more leading whitespace than that is not detected. This does not overlap with the RetroAchievements
  snapshot or FRIT DAT cache formats, which both start with a `format` key.

#### B2. Reading

- **Header only:** when the file starts with `$fdat` followed by `header`, as writers must produce it, the reader reads the file in chunks
  and stops as soon as the header object is complete. It never reads more than 16 MiB; a header that does not end within the cap is a
  format error. Otherwise it parses the whole file and takes `header` from it. Either way, it checks the version (B4).
- **Decoding:** both the header path and the full load decode UTF-8 with an optional byte-order mark and strict error handling, so the two
  paths accept and reject the same bytes.
- **Entries:** the reader parses the whole file as JSON, then builds FRIT's entries with the checks in B3.
- **Errors:** invalid JSON, `NaN` or `Infinity`, numbers with a fraction or exponent too large for a float (such as `1e400`, which
  Python would otherwise read as infinity), integers too long for Python's integer conversion limit, and nesting too deep for the
  parser are all reported as a format error. Any other `Exception` (not `BaseException`, so interrupts still propagate) while building entries also
  becomes a format error with its location.
- **The full load is authoritative:** the header read at listing time is a preview. A file whose header lists but whose full parse fails
  is reported as invalid when it is loaded. A duplicate `header` key takes the last value, as Python's `json` module does, so the loaded
  metadata can differ from the listed one only for a file that breaks the writer rules.
- **No extra cache:** FRIT already caches loaded entries, and reading the header from the start of the file avoids a second full parse.

#### B3. Checked build

- **Approach:** hand-written checks while building FRIT's objects (Goal 6, Alternative J).
- **Error reporting:** every failure is a format error that names its location, for example `entries[12].items[3]: bad size`.
- **Checks:**
  - the top level, `header`, each entry and each item are objects; `entries` and `items` are arrays when present;
  - entry and item `name` are strings, and the other text fields are strings or `null` when present;
  - `size` is a JSON integer (not a boolean, and not a number such as `1.0`) from 0 to 2^53 − 1;
  - `kind` and `status` are known values, or follow A5;
  - `serials` is an array of strings;
  - `null` counts as missing for `entries`, `items`, `hashes`, `meta`, `serials`, a namespace value and a single hash value;
  - `hashes` and `meta` are objects, and each namespace value inside `meta` is an object;
  - each registered key of a reserved namespace has the value type its table gives;
  - each value kept from `meta` (an `x-*` namespace object, or a value of an `any`-typed registered key) has at most 64 levels of nested
    arrays and objects, counting the namespace object itself;
  - each hash value is a string of exactly the registry's length for its name, including leading zeros, and contains only hex digits in any
    case. It is stored lower-cased. Unknown hash names are dropped and warned about (B4).
- **Defaults:** a missing entry `description` is set to the entry's `name`. An entry with no description therefore reads back with its name
  as the description after an FDAT round trip. This is not reported as a loss: in the 2026-12-16 corpus, no entry in any No-Intro, Redump,
  TOSEC, Lost Level Archive or Final Burn Neo DAT that FRIT could read had a name but no description. That is about 1.48 million entries in
  5,280 files, counting every readable file before the 10-entry exclusion, which is why the count differs from the Goal 6 table.
  The `kind` and `status` defaults (`rom` and `good`) mirror FRIT's internal defaults for `EntryItem.kind` and `EntryItem.dump_status`.
  No other field gets a default.
- **`comment` and `meta`:**
  - entry and item `comment` go into `extra` under `comment`; the header `comment` goes into the metadata's `comment` field;
  - each registered key of a reserved namespace goes into its mapped `extra` key, using the spec's tables;
  - each `x-*` namespace goes into `extra` under `meta:x-<name>`. JSON objects become read-only mappings and arrays become tuples, so the
    value can be held in `extra`; the writer turns them back into objects and arrays. "Unchanged" means an equal JSON value, not identical
    bytes;
  - everything else in `meta` is ignored.

#### B4. Versions and warnings

- **Version check:** `$fdat` must be a `major.minor` string. Major version 1 is accepted, and any other major version is a format error.
  The minor version decides how unknown `kind` and `status` values are treated (A5).
- **Warnings:** the reader logs one warning per distinct unknown hash name, `kind` value or `status` value per load of a file, naming the file, using
  the module logger (`logging.getLogger(__name__)`). The number of warnings is bounded by the number of distinct unknown values, not by the file
  size. Loads served from the disk cache or the LRU cache do not parse the file and log no warnings, by design. No warning class is defined; a shared
  warning convention for `frit.core.dat` is a separate task (see Alternative Q).

#### B5. Writing

- **Output:** one JSON object, with `$fdat`, `header` and `entries` in that order, and a fixed key order inside entries and items.
- **What is left out:** values equal to their default (`kind: rom`, `status: good`, a description equal to the name), absent values, and
  empty arrays and objects, including an empty `header` and an empty `entries` array, so a database with neither is written as `$fdat`
  alone. An empty `x-*` namespace object is kept, so the namespace reads back as an equal JSON value (B3).
- **Deterministic output:** hashes in registry order, serials sorted, entries in database order.
- **Encoding:** UTF-8 without a byte-order mark, non-ASCII text written unescaped, LF line endings and a trailing newline. A lone
  surrogate, which a reader accepts from a `\u` escape but UTF-8 cannot hold, is written as a `\u` escape, so it reads back unchanged.
- **Header size:** a header that, with the `$fdat` prefix, would take more than `HEADER_CAP` bytes is not written: the write fails with
  `DATConversionError` before anything is written, since FRIT could not read the file back (B2). The indented form
  indents by one space per level; the terse form has no whitespace outside strings.
- **Values FDAT cannot hold as they are:** the writer never writes output its own reader rejects. A value of the wrong shape or type for
  FDAT is converted to text with `scalar_text` / `fallback_text` and reported as `CHANGED_VALUE`, or dropped and reported as
  `DROPPED_FIELD` if it cannot be converted. This covers wrong-typed registered `extra` values, non-string comments and mapping keys,
  non-finite floats, sizes outside 0 to 2^53 − 1 (dropped), `meta:x-*` values that are not mappings (dropped), and values JSON cannot hold
  such as sets, bytes and enums. A value for `meta` nested more than 64 levels deep (B3) is dropped with a `DROPPED_FIELD` loss.
  A test writes a database with every such case and reads the result back.
- **Hash values:** the writer lower-cases hash values and pads a hex value shorter than the registry length with leading zeros, since leading
  zeros MUST be written (A3); either change is reported as `CHANGED_VALUE`. A value that is still not hex digits of the registry length for
  its name is dropped with a `DROPPED_FIELD` loss.
- **Comments:** a `comment` that is a tuple of strings, such as repeated Logiqx `<comment>` elements, is joined with newlines, with a
  `CHANGED_VALUE` loss. A header-level `extra['comment']`, such as a Logiqx header comment with attributes, goes to the header `comment`
  field by the same rules when that field is empty, and is dropped with a `DROPPED_FIELD` loss otherwise.
- **Losses:** reported through FRIT's existing loss reporting, as the Logiqx writer does:
  - `identifiers`, `support`, hashes outside the registry, and `extra` keys that are not `comment`, not in a namespace table and not
    `meta:x-*`: dropped, with a `DROPPED_FIELD` loss;
  - entries with no item that has a size or a registry hash: left out with an `OMITTED_ENTRY` loss by the shared `WritableDatabase.write`.
    This includes entries whose items are all `nodump` with no size and no hash.
    The shared writer gains an overridable hook for this check. Its default keeps the current behaviour for every other format, which
    keeps only entries with a size or one of the four `FILE_HASHES`. FDAT overrides it to accept any registry hash, so an FDAT file whose
    items have only, for example, `blake3` hashes keeps those entries. FDAT's hook uses the same validity rules as the writer: a size counts
    only if it is in range, and a hash only if it is valid after lower-casing and padding.

#### B6. Caching and threads

- **Disk cache:** FDAT is a new format ID, and adding a format and a hash does not change any existing reader's output, so no existing
  cache needs a revision bump. The cache serializer already stores null, booleans, integers, floats, strings, arrays and string-keyed
  mappings (mappings with keys starting with `$` are stored as key-value pairs), so nested `x-*` data is cached and reloaded as an equal value.
- **Threads:** reading and writing share no mutable state, so they are designed to be safe with the GIL and on free-threaded builds. A test has
  several threads parse the same file at once and checks that they get equal results.

### Part C: Core digest and benchmark

#### C1. `blake2b_256`

- FRIT core gains a BLAKE2b digest with a 32-byte output, named `blake2b_256`, using Python's standard `hashlib`.
- It is listed straight after `blake2b`, so it appears wherever FRIT lists its hashes and in the `all` selection.
- `blake2b_256` is not a `hashlib` algorithm name, so it gets its own entry in FRIT's digest table, built with a `digest_size` of 32
  (Detailed Implementation Plan, item 3). The `Hashes` docstring is updated to include it. FRIT's list of standard `hashlib` algorithms
  and its comment do not change, since that list holds only `hashlib` algorithm names.
- It needs no optional dependency and is not in `DEFAULT_HASHES`, so default ROM reports do not change.
- **Cached ROM reports:** a cached report stores the concrete hash names it was made with, not `all`. When `all` gains `blake2b_256`, the
  cache (in FRIT's frontend ROM info code) sees one missing name and computes only that hash. No ROM report compatibility revision bump or cache
  action is needed.

#### C2. Benchmark tool

- **Script:** a standalone benchmark script in `tools/`, using only the standard library and FRIT. It takes the corpus sets as arguments.
- **Per file:**
  - load the DAT once with FRIT and strip what FDAT cannot hold;
  - exclude it if it has fewer than 10 entries;
  - write Logiqx and both FDAT forms from the same objects in memory;
  - check that FDAT reads back to the same entries, after applying B3's rule that a missing description reads back as the name, and excluding
    entries left out with `OMITTED_ENTRY`;
  - time the pure-Python Logiqx load (with FRIT's native DAT parser blocked) and the FDAT load of each form, with one warm-up run then 5
    timed runs;
  - record the sizes;
  - record the peak memory of each load with `tracemalloc`, reported as an FDAT ÷ Logiqx ratio but not gating.
- **Output:** for each set, the mean, 95th and 99th percentiles and maximum of the per-file ratios, with pass or fail against Goal 6, plus
  the full results with the Python version and platform. It never records local paths.
- **Non-gating sets:** sets named as non-gating (FBNeo) are measured and reported with the others, marked as non-gating, and their results
  do not affect pass or fail.
- **Gating:** only the Goal 6 criteria for the gating sets, measured with the defaults (one worker, 5 runs, 10-entry minimum), decide
  acceptance. The other options (parallel workers, a different run count or minimum, the full-results file, and the option that generates
  the corpus manifest) are conveniences for investigation and do not gate anything.
- **Manifest:** a manifest of the corpus used for the recorded results (set, file name, size, sha256, modification date) is committed next to the
  script, and is required with the recorded results. It lists only the files that were measured: files FRIT could not read and files with
  fewer than the minimum number of entries are left out, so it holds fewer files than the readable corpus counted in B3.

## Alternatives Considered

### Alternative A: JSONL records with sequence numbers (the first FDAT attempt)

- **Description:** Each line is one record: a header, one record per entry and one per item, plus a trailer. Records are linked by sequence
  numbers and use short key names (`s`, `h`), and every field is checked in Python.
- **Pros:**
  - The file can be read in a stream, so the parser does not hold the whole file in memory.
  - A damaged line can be skipped.
  - The output diffs cleanly line by line.
- **Cons:**
  - Framing, sequence checks and per-field checks cost about 41% of parse time.
  - Short keys are harder to read.
  - The scope grew to cover matching, parse modes, the CLI, the MCP server and configuration.
- **Reason for Rejection:** Rejected by author. It took 1.17 to 1.51 times the defusedxml Logiqx time, which missed its speed goal. This design
  starts again from the current FRIT code.

### Alternative B: Separate `roms`, `discs` and `samples` arrays per entry (the original proposal)

- **Description:** Each entry holds three arrays, one per kind of file.
- **Pros:** The kind of each file is shown by where it sits, so items need no `kind` field.
- **Cons:**
  - FRIT's `DatabaseEntry` has one `items` tuple with an `ItemKind` on each item, so the reader would have to merge three arrays.
  - The order of items across kinds would be lost.
- **Reason for Rejection:** Rejected by author in favour of one `items` array whose items carry a `kind` that defaults to `rom`. This matches
  `EntryItem`.

### Alternative C: Hash keys placed directly on the item, with CRC32 named `crc` (the original proposal)

- **Description:** Each hash is a key of the item itself, as in Logiqx, instead of sitting in a `hashes` object.
- **Pros:**
  - Saves the `"hashes": {}` wrapper on every item, which matters most for DATs with many small items, such as FBNeo.
  - `crc` matches other DAT formats.
- **Cons:**
  - Hash names share a namespace with item fields, so every new hash needs a rule against clashing with a field name.
  - The reader has to sort hash keys from field keys on every item.
  - `crc` differs from FRIT's own name, `crc32`.
- **Reason for Rejection:** Rejected by author in favour of a `hashes` object keyed by FRIT's internal hash names.

### Alternative D: Checking that `$fdat` comes first while parsing

- **Description:** The reader checks key order while parsing and rejects a file where `$fdat` is not the first key.
- **Pros:** Enforces the writer rule.
- **Cons:** Python's `json` module does not report key order without the slower `object_pairs_hook`.
- **Reason for Rejection:** Rejected by author. Detection already rejects such a file on every load, so a second check would add parse cost
  and catch nothing.

### Alternative E: Any position for `header`, with the parsed file cached

- **Description:** `header` may appear anywhere in the object, and the parsed file is kept between the header and entry loads.
- **Pros:** No order rule beyond `$fdat`.
- **Cons:**
  - Listing a DAT would parse the whole file.
  - Avoiding a second parse would need a cache shared between the header and entry loads. It would have to be thread-safe, survive FRIT
    dropping entries from its LRU cache, and hold the whole parsed file in memory between the two loads.
- **Reason for Rejection:** Rejected by author in favour of a writer rule (`header` second), a prefix read, and a full-parse fallback.

### Alternative F: Rejecting unknown keys, or keeping them in `extra`

- **Description:** Instead of ignoring unknown keys, the reader either rejects the file or stores the keys in `extra`.
- **Pros:**
  - Rejecting them catches typos.
  - Keeping them loses nothing on a round trip.
- **Cons:**
  - Rejecting them means any new field needs a major version.
  - Keeping them means comparing every object's keys with the known set, which slows the reader, and it duplicates what `x-*` namespaces
    already do.
- **Reason for Rejection:** Rejected by author. Readers ignore unknown keys, so minor versions stay readable by older readers.

### Alternative G: Defaults for category and for the header name and description (the original proposal)

- **Description:** A missing entry category means `Game`, and a missing header name or description takes the other's value.
- **Pros:** Shorter files, since `Game` and repeated names are left out.
- **Cons:**
  - Every other FRIT reader stores None for these fields, so converting Logiqx → FDAT → Logiqx would add `<category>Game</category>` and
    made-up descriptions.
  - Header name and description that default to each other give no value when both are missing.
- **Reason for Rejection:** Rejected by author. A missing value means "not given". The default for entry `description` (the entry's name) is
  kept, as Alternative H explains.

### Alternative H: No default for the entry description

- **Description:** A missing entry description means "not given", and the writer always writes the description.
- **Pros:** One fewer special rule.
- **Cons:** No-Intro and Redump set the description equal to the name on almost every entry. Writing it every time raised the IBM PC Redump
  DAT from 1.071 to 1.158 times the Logiqx size (3,922,369 more bytes, about 8 percentage points), against the 10% mean target then in
  force.
- **Reason for Rejection:** Rejected by author. The default is kept for its size saving.

### Alternative I: FDAT fields for `support` and `identifiers`

- **Description:** FDAT gains fields for FRIT's `support` and `identifiers` values.
- **Pros:** Conversion keeps more of FRIT's data, including the No-Intro `id`.
- **Cons:** Two more fields in the spec and the reader.
- **Reason for Rejection:** Rejected by author. The writer drops both and reports the loss.
  - `support` is only set by FRIT's RetroAchievements handling. None of the regular DAT file readers set it, and the Logiqx and ClrMamePro
    writers already drop it, so a DAT file format has no use for it.
  - `identifiers` is deferred until something needs it in FDAT. A later minor version can add it as a new field.

### Alternative J: Pydantic models for validation

- **Description:** The reader validates the parsed JSON with Pydantic models before building FRIT's objects.
- **Pros:** Declarative models, with generated error messages.
- **Cons:**
  - It took 1.01 to 1.31 times the Logiqx time on the IBM PC Redump DAT, against 0.78 for hand-written checks.
  - It adds a runtime dependency.
- **Reason for Rejection:** Rejected by author after the feasibility benchmark.

### Alternative K: Keeping unknown hash names

- **Description:** The reader keeps hash names outside the registry, unchecked, instead of dropping them.
- **Pros:** A newer minor version's hashes would survive a round trip through a 1.0 reader.
- **Cons:** Unchecked values would get into `hashes`, and a typo in a hash name would remain undetected.
- **Reason for Rejection:** Rejected by author. Unknown hash names are dropped with a warning. `sha512` and FRIT's `sha3_*` hashes were added to
  the registry instead.

### Alternative L: One size target for the indented form, and its layouts

- **Description:** The original proposal set one size target for the indented form: at most 10% larger on average and 50% larger at the 99th
  percentile. Layouts tried against it were:
  - plain `json.dumps(indent=2)`;
  - `hashes` on one line;
  - each whole item on one line.
- **Pros:** One number, with the readable form as the one compared.
- **Cons:**
  - **One item per line**, the layout closest to the target, missed the mean limit for Redump (1.101) and FBNeo (1.292), and it needs a custom
    writer.
  - **Plain `indent=2`** reached 1.21 to 1.78 on average.
  - **`hashes` on one line** reached 1.122 on the IBM PC DAT even with tab indentation.
- **Reason for Rejection:** Rejected by author after the corpus runs. There are now separate targets for the terse and indented forms, and the
  indented form is plain `json.dumps(indent=1)`.

### Alternative M: Final Burn Neo as a gating set in the comparison corpus

- **Description:** FBNeo DATs count towards the Goal 6 pass or fail result.
- **Pros:** Acceptance would cover DATs with many small ROMs per entry.
- **Cons:** FDAT's fixed cost per item is at its worst there. FBNeo reached 1.29 times on average with one item per line, a different layout
  from the final indented form, so the indented form may fail the size limits.
- **Reason for Rejection:** Rejected by author. FBNeo stays in the corpus as a non-gating set:
  its results are reported, and size failures there are accepted.

### Alternative N: Tighter parse-time targets (the original proposal)

- **Description:** At most 5% slower on average and 20% slower at the 99th percentile.
- **Pros:** A stricter guarantee that FDAT loads close to Logiqx speed.
- **Cons:** The limits were set before the reader design was known, when the earlier attempt's reader took 1.17 to 1.51 times the Logiqx
  time.
- **Reason for Rejection:** Rejected by author. They were relaxed to 15% and 30% when the structure was revised, before any prototype was
  measured. The 2026-12-16 prototype also falls inside the original limits, but the looser limits are kept as headroom for the final
  reader and for slower machines.

### Alternative O: JSON5, TOML, YAML, XML or a binary encoding (the original proposal)

- **Description:** Store FDAT in another text syntax or in a binary encoding instead of standard JSON.
- **Pros:** JSON5, TOML and YAML allow comments, and JSON5 allows trailing commas; a binary encoding would be smaller and faster to read.
- **Cons:**
  - Python's standard library has no parser for JSON5 or YAML and no writer for TOML, so they would add dependencies, and support in other
    languages varies.
  - XML is larger and needs a parser hardened against hostile input, which is the cost FDAT is meant to remove.
  - Binary formats cannot be edited or diffed by hand.
- **Reason for Rejection:** Rejected by author in favour of standard JSON.

### Alternative P: Choosing the `meta` namespace by a write flag, or by recording where data came from

- **Description:** The writer decides which namespace an `extra` key goes in from a flag naming the source format, or from a record of which reader
  produced the data.
- **Pros:**
  - **A write flag naming the source format** keeps every unknown attribute on a round trip through that one format.
  - **Recording where data came from** needs no input from the caller.
- **Cons:**
  - **The flag** goes wrong when the caller names the wrong format, or when a database mixes data from several formats.
  - **Recording where data came from** changes every existing DAT reader's output, which forces a disk cache revision bump for each one. It
    also gives nothing for databases that were not read from a file.
- **Reason for Rejection:** Rejected by author in favour of fixed key tables in the spec. Keys that several formats share go in the `frit`
  namespace.

### Alternative Q: A warning class (`FDATWarning`) raised through `warnings.warn`

- **Description:** Unknown values raise a dedicated warning class through Python's `warnings` module instead of being logged.
- **Pros:** Callers can filter warnings, or turn them into errors, with the standard `warnings` tools.
- **Cons:** It would set a convention for all of `frit.core.dat` from inside one format plugin.
- **Reason for Rejection:** Rejected by author. The FDAT reader logs warnings through its module logger. A shared warning convention for
  `frit.core.dat` is a separate task.

### Alternative R: Carrying unmapped `extra` keys in a catch-all (`meta.frit.extra`)

- **Description:** `extra` keys that no namespace table lists are written into a catch-all object instead of being dropped.
- **Pros:** Every `extra` key survives an FDAT round trip, including keys the namespace tables do not list.
- **Cons:** The catch-all would hold keys with no defined meaning or value type, which other tools could not interpret. It would also
  become a second, undocumented way to carry data that the namespace tables are meant to define.
- **Reason for Rejection:** Rejected by author. Unmapped `extra` keys are dropped with a `DROPPED_FIELD` loss.

### Alternative S: A different fallback for unknown `status` values

- **Description:** Read an unknown `status` value in a newer minor version as `baddump`, or define a fallback for each new value, instead of
  `good`.
- **Pros:** A new value whose meaning is closer to a bad dump would not be read as a good one by an older reader.
- **Cons:** It adds rules for values that are not expected to exist.
- **Reason for Rejection:** Rejected by author. The accepted `status` values are not expected to change in a backwards-incompatible way.
  A new value that an older reader could not safely read as `good` would be a backwards-incompatible change, and would be made as a new
  major version of the format, not a minor version.

--------------------------------------------------------------------------------

## Risks & Mitigations

| Risk | Impact | Mitigation or acceptance |
|---|---|---|
| Hostile input (huge integers, `NaN`, deep nesting, wrong types) | Crashes or wrong data | Every case is a format error (A6, B2, B3). |
| Loading temporarily holds the raw text, the parsed JSON tree and the FRIT objects at once, unlike the streaming Logiqx reader | Higher peak memory than Logiqx for very large DATs | Accepted; the benchmark measures the peak (C2), and FRIT keeps the loaded entries in memory afterwards, subject to the LRU cache. |
| A hostile compressed file is very large once decompressed | Listing it could exhaust memory | For files in writer order, the header read stops after 16 MiB (B2). A file that breaks the order is fully parsed when listed, the same exposure as a full load of any format. |
| FBNeo-style DATs may exceed the indented size limits | FDAT is larger than Logiqx for DATs with many small ROMs | Accepted: FBNeo is measured but non-gating (Goal 6, Alternative M). |
| An unknown `status` in a newer minor version is read as `good` | A new non-good status could hide a bad dump | Accepted, governed by the version policy: a status that cannot be read as `good` needs a new major version (A5, Alternative S). |
| FDAT is expected to parse slower than FRIT's native Logiqx parser (not measured) | Users with the native parser installed see slower loads for FDAT than for Logiqx | Accepted until a native FDAT parser exists (Future Improvements); Goal 6 compares against pure-Python parsing. |
| Unmapped `extra` keys and unknown hash names are dropped | Data loss on conversion or with newer files | Dropped keys are reported as losses, and unknown hashes are warned about (B4, B5, Alternatives K and R). |

### Accepted Trade-offs

- **The thread test (B6) is limited.** Parsing the same file from several threads checks that reading shares no mutable state, but it cannot
  prove that races are absent.

## Non-Functional Requirements

- **Security:**
  - The reader treats every FDAT file as untrusted input.
  - Python's `json` parser has no entity expansion, so it does not need a hardened parser the way XML does.
  - Large integers, `NaN`/`Infinity`, deep nesting (`RecursionError`) and wrong types all raise `InvalidFormat` (A6, B2, B3).
  - Names are not used as paths by the plugin.
- **Performance:**
  - Goal 6 sets the limits.
  - Peak memory while loading is higher than for Logiqx; see Risks & Mitigations.
- **Compatibility:**
  - No disk cache revision bump is needed (B6).
  - The DAT plugin keeps `rom_info_cache_action()` at `KEEP`.
  - `blake2b_256` only appears in ROM reports when a user selects it, or selects `all`. Cached reports gain it on demand (C1).
- **Threads:** see B6.

## Future Improvements

- **A native FDAT parser** in `frit.native.dat`. Implemented after this design as `frit.native.dat.parse_fdat`, which
  `frit.core.dat.formats.fdat` uses to read entries when it is installed.
- **Matching on the extra hashes**, as part of the later ROM manager work.
- **A lint or strict mode** that warns about unknown keys and unregistered namespaces.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

Work happens on the `fdat` branch in the `fdat` worktree, created from local `main`. Each numbered commit below is one logical change, with a
Conventional Commit message. New files use the repository's REUSE headers:

- `GPL-3.0-or-later` for code and tests;
- `CC-BY-SA-4.0` for documentation;
- `CC0-1.0` for test fixtures and the corpus manifest.

### Commit 1: `docs(agents): add design and specification documents`

#### 1. `AGENTS.md` (Modify)

- **Type / Scope**: Repository rules.

- **Proposed Changes**: Add two topics to the list of where documents go, under `## Documentation`:
  - `doc/designs/`: design documents, one per feature;
  - `doc/specs/<format>/v<major>.<minor>.md`: normative specifications of file formats that FRIT defines.

  Add both to the `doc/` row of the repository structure table if needed.

- **Why**: Root `AGENTS.md` says documents MUST be split between the listed files by topic, and neither folder was listed.

- **Status**: Done, committed in the same commit as this design.

#### 2. `doc/designs/fdat.md` (Create)

- **Type / Scope**: Design document (this document, finalized).
- **Proposed Changes**: The approved design.
- **Why**: Records the design next to the code it describes.

### Commit 2: `feat(rom): add BLAKE2b-256 digest`

#### 3. `packages/frit-core/frit/core/rom/hash.py` (Modify)

- **Type / Scope**: Core hash library.
- **Proposed Changes**:
  - `HashlibHash.__init__(self, name: str, *, digest_size: int | None = None)` uses `hashlib.new(name)` when `digest_size` is not given.
    When it is, `name` must be `blake2b` or `blake2s`, whose constructors (`hashlib.blake2b`, `hashlib.blake2s`) are called with that
    `digest_size`; any other name raises `ValueError`, since no other `hashlib` algorithm takes a digest size.
  - `_DIGESTS` builds `blake2b` in a comprehension over `_HASHLIB_ALGORITHMS`, so split that comprehension at
    `_HASHLIB_ALGORITHMS.index('blake2b') + 1` and put `'blake2b_256': lambda: HashlibHash('blake2b', digest_size=32)` between the two
    parts. It is then in canonical order, straight after `blake2b`, in `HASH_SELECTORS`, `available_hashes()` and `all`.
  - `_HASHLIB_ALGORITHMS` and its comment do not change, since `blake2b_256` is not a `hashlib` algorithm name.
  - Update the `Hashes` class docstring: the standard digests are CRC32, the algorithms of `hashlib.algorithms_guaranteed`, BLAKE2b-256
    and the hashes in `OPTIONAL_HASHES`.
  - It is not added to `DEFAULT_HASHES`.
- **Why**: Goal 5. The ROM report compatibility revision does not change, because no existing hash or default changes.

#### 4. `packages/frit-frontend-mcp/frit/frontend/mcp/tools/rom.py` (Modify)

- **Type / Scope**: MCP in-band documentation.
- **Proposed Changes**: Add `blake2b_256` to the hash names listed in the `hashes` argument description of the `rom_info` tool.
- **Why**: Root `AGENTS.md` requires the MCP documentation to change with changes to tool arguments.

#### 5. `doc/user/CONFIG.md` and `doc/user/cli/README.md` (Modify)

- **Type / Scope**: User documentation.
- **Proposed Changes**: Add `blake2b_256` after `blake2b` in the list of selectable hash names in `CONFIG.md` (the hash selection option) and in
  `cli/README.md` (the hash option of the ROM commands).
- **Why**: Those lists name every selectable hash.

#### 6. `tests/core/rom/test_hash.py` (Modify)

- **Type / Scope**: Unit tests.
- **Proposed Changes**:
  - Check BLAKE2b-256 for the empty input and for `abc` against fixed expected values written into the test. No authoritative source
    publishes BLAKE2b-256 test values (RFC 7693 gives only BLAKE2b-512 and BLAKE2s-256), so the expected values are computed once with
    `hashlib.blake2b(digest_size=32)` and recorded. The test therefore checks that FRIT passes the 32-byte digest size through and gives the
    same result as `hashlib`, not `hashlib` itself.
  - Check that it appears in `available_hashes()` and in `all`, and not among the defaults.
  - Update the existing standard-digest tests, which would otherwise fail: add `'blake2b_256'` to `STANDARD` straight after `'blake2b'`;
    change the first assertion of `test_hash_selectors_cover_hashlib` to `{'crc32', *hashlib.algorithms_guaranteed, 'blake2b_256',
    *OPTIONAL}`; and add a `case 'blake2b_256'` to `_standard_digest` that returns `hashlib.blake2b(data, digest_size=32).hexdigest()`.
  - Update the `#:` comment on `STANDARD` to list BLAKE2b-256 among the standard digests.
  - Add `*, digest_size: int | None = None` to `Recording.__init__` in the `hashlib_names` fixture and pass it through, so the fixture
    accepts the same arguments as `HashlibHash`.
  - No other test hard-codes the full list of hash names: the configuration and CLI feature tests build theirs from `HASH_SELECTORS`
    or list only subsets, so they need no change.
- **Why**: Covers the new digest and the `digest_size` keyword.

### Commit 3: `docs(specs): add FDAT 1.0 specification`

#### 7. `doc/specs/fdat/v1.0.md` (Create)

- **Type / Scope**: Normative specification. Status: Draft.
- **Proposed Changes**:
  - Part A in full: requirement language; the document; the field tables; the hash registry, with the algorithm, digest length and a test
    value for each hash; `meta`; versions; reader and writer conformance; file rules; security considerations.
  - The reserved namespace key tables. Build them from a survey of the `extra` keys set by the Logiqx, ClrMamePro and MAME listxml parsers
    and their writers' known-key lists (`_ENTRY_ATTRIBUTE_ORDER`, `_ENTRY_ELEMENTS_BEFORE`, `_ENTRY_ELEMENTS_AFTER`, `_HEADER_ORDER`,
    `_CLRMAMEPRO_ATTRIBUTES`, and the ClrMamePro and MAME equivalents).
  - Keys used by more than one format go in `frit`, possibly renamed. Each table row gives the key, the value type, the level (header, entry
    or item) and the FRIT `extra` key it maps to. The author reviews the tables before the plugin commit.
  - Informative examples: a minimal file, and a file that uses every field.
- **Why**: Goal 1. The namespace tables must exist before the plugin can map `extra` keys (Open Questions).

### Commit 4: `feat(dat): add FDAT format`

#### 8. `packages/frit-core/frit/core/dat/formats/fdat.py` (Create)

- **Type / Scope**: DAT format plugin module.

- **Proposed Changes**: Implements B1–B6. Public names:
  - `FDATFile(FileDatabase, WritableDatabase, ...)` with `name='FRIT FDAT'`, `id='fdat'`, `priority=PRIORITY_DEFAULT`,
    `file_extensions=frozenset({'.fdat', '.json'})` and `write_flags=frozendict({'indent': CreateFlag(type=bool, default=True, doc=...)})`, and
    `__slots__ = ()`
  - `FORMATS: Final = (FDATFile,)`, as `dat/formats/AGENTS.md` requires
  - `FDAT_VERSION: Final = (1, 0)`
  - `HASH_REGISTRY: Final[frozendict[str, int]]`: each name and its hex length, in registry order.
  - `HEADER_CAP: Final = 16 * 1024 * 1024` and `HEADER_CHUNK: Final = 64 * 1024`, used by the header read.

  Module-level tables:
  - one compiled `fullmatch` regex per registry name, `[0-9a-fA-F]{N}` with N from `HASH_REGISTRY`;
  - the `kind` and `status` lookups;
  - the namespace tables from the spec: `(namespace, level, key)` to `extra` key, and the reverse.

  Functions:
  - `_probe`, `_load_metadata`, `_load_entries` and `_write`;
  - private helpers `_header`, `_entry`, `_item`, `_hashes`, `_meta_in`, `_meta_out`, and `_LoadState`, which collects the names and
    values to warn about for one load.

  Behaviour details:
  - `_probe` matches `\A(\xef\xbb\xbf)?\s*\{\s*"\$fdat"\s*:` against the first `PROBE_SIZE` (4,096) bytes.
  - `_load_metadata` matches `\A(\xef\xbb\xbf)?\s*\{\s*"\$fdat"\s*:\s*"[^"\\]*"\s*,\s*"header"\s*:` on the start of the file. On a
    match, it reads `HEADER_CHUNK` chunks through an incremental `utf-8-sig` decoder (strict errors), and scans the decoded text once,
    incrementally, for the end of the header object, tracking string and escape state and nesting depth. It then calls
    `json.JSONDecoder.raw_decode` once on the header text, so the cost stays linear in the bytes read. Past
    `HEADER_CAP` (16 MiB) it raises `InvalidFormat`. Without a match it calls `json.loads` on the whole file, decoded with `utf-8-sig`.
  - The checked build (the hand-written checks of B3 while building FRIT's objects) catches `Exception`, not `BaseException`.
  - `_writable_entry` overrides the new `WritableDatabase` hook (item 8b) to keep entries with an in-range size or a valid
    `HASH_REGISTRY` hash, using the same rules as `_write`.
  - A `null` hash value is skipped as absent.
  - `_write` passes `allow_nan=False` after converting non-finite floats and non-string keys.
  - `_load_entries` calls `json.loads` with a `parse_constant` that raises, and turns `ValueError` (including `JSONDecodeError`) and
    `RecursionError` into `InvalidFormat`.
  - The checked build uses `type(x) is T` checks, prebuilt `ItemKind` and `DumpStatus` lookup dictionaries, and direct `DatabaseEntry` /
    `EntryItem` construction. `serials` is stored as a `frozenset`. Objects with no `meta` or `comment` share one empty `frozendict`.
  - The version must match `(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)` in full: two non-negative decimal integers without leading zeros (A1).
  - Warnings go through `_LOGGER: Final = logging.getLogger(__name__)`.
  - `_write` uses `json.dumps(..., ensure_ascii=False)` with `indent=1` or `separators=(',', ':')`. Losses use `LossRecorder` and
    `LossKind` (`DROPPED_FIELD`, `CHANGED_VALUE`; `OMITTED_ENTRY` comes from the shared `WritableDatabase.write`), with `scalar_text` /
    `fallback_text` for non-JSON values. Sets become arrays sorted by each element's JSON text. A non-string key whose text
    equals another key in the same mapping has its value dropped with `DROPPED_FIELD`, so no key is written twice.
  - Output extension: see B1.

  The module docstring describes the format as FRIT reads and writes it, as other format modules do.

- **Why**: Goals 2 to 4.

#### 8b. `packages/frit-core/frit/core/dat/write.py` (Modify)

- **Type / Scope**: Shared writer.
- **Proposed Changes**: Add a classmethod hook `WritableDatabase._writable_entry(entry) -> bool` that defaults to `writable_entry(entry)`,
  and call it from `write` instead of `writable_entry`. Other formats keep the default. The `OMITTED_ENTRY` reason text stays "No file has a
  size or a hash of its data" for every format, FDAT included. Update the module docstring's description of which entries are written, and
  the `WritableDatabase` class and `write` docstrings, to mention the hook.
- **Why**: B5 needs FDAT to keep entries whose items have only registry hashes outside `FILE_HASHES`.

#### 9. `packages/frit-core/frit/core/dat/formats/__init__.py` (Modify)

- **Type / Scope**: Plugin registration.
- **Proposed Changes**: Add `fdat` straight after `doscenter`, keeping the existing sorted order, in the `lazy from . import ...` line, the
  `FRIT_PLUGINS` module tuple and `__all__`.
- **Why**: Registers the built-in plugin.

#### 10. `tests/core/dat/formats/test_fdat.py` (Create)

- **Type / Scope**: Unit tests.
- **Proposed Changes**: Cases:
  - **Detection:** positive, including with a byte-order mark and whitespace. Negative: a `frit-ra-json` snapshot, a FRIT cache file, a JSON
    object without `$fdat`, and `$fdat` not first.
  - **Header read:**
    - the prefix path returns the header without parsing the entries; a test spies on `json.loads` to show it is not called;
    - the fallback path, with `header` after `entries`;
    - no header.
  - **Fields and defaults:**
    - every field read;
    - `description` defaults to `name`;
    - `null` is the same as a missing field;
    - no default category.
  - **Hashes:**
    - each registry name;
    - upper and mixed case, stored lower-cased;
    - wrong length, non-hex and non-string values rejected with their location;
    - an unknown name dropped with one logged warning, even when it appears many times (checked with `caplog`).
  - **Sizes:** 0 and 2^53 − 1 accepted; −1, 2^53, `true` and `1.0` rejected.
  - **Enum values:** in a `1.0` file, an unknown `kind` or `status` is rejected. In a `1.1` file it becomes the default, with a warning.
  - **Versions:** `"1.0"` and `"1.9"` read; `"2.0"`, `1.0` as a number, and `"1"` rejected.
  - **Bad input:**
    - unknown keys ignored at every level;
    - `NaN` rejected;
    - deep `meta` nesting gives `InvalidFormat`, not `RecursionError`;
    - invalid UTF-8 rejected.
  - **`meta`:**
    - reserved-namespace keys map to `extra` and back;
    - `x-*` namespaces become `extra['meta:x-…']` and back;
    - unknown namespaces and keys are ignored.
  - **Writer:**
    - terse and indented output are byte-for-byte equal to fixtures;
    - `$fdat` first and `header` second;
    - defaults left out;
    - hashes in registry order and serials sorted;
    - no byte-order mark, LF line endings;
    - `ensure_ascii=False`: a non-ASCII name is written unescaped.
  - **Losses:**
    - hash values in upper case are written lower-cased with `CHANGED_VALUE`, and values that are not valid hex of the registry length are
      dropped with `DROPPED_FIELD`; FDAT written from such a database reads back without error;
    - `identifiers`, `support`, hashes outside the registry and unmapped `extra` keys are reported as `DROPPED_FIELD`;
    - values JSON cannot represent are reported as `CHANGED_VALUE`;
    - entries with no items that have a size or hash are reported as `OMITTED_ENTRY` (by the shared `WritableDatabase.write`).
  - **Output extension:** `output_extension(FDATFile)` is `.fdat`.
  - **Round trips:**
    - FDAT → FRIT → FDAT gives identical bytes for both forms;
    - Logiqx → FDAT → Logiqx and ClrMamePro → FDAT → ClrMamePro give the same entries for inputs that use the registered keys of their
      namespaces;
    - MAME listxml → FDAT and SMDB → FDAT: the FDAT file reads back to the same entries, items and registered `extra` keys as the source
      read directly. FRIT has no writer for these two formats, so they are not converted back;
    - the inputs are small DATs built inside the tests, as the existing ClrMamePro, MAME listxml and SMDB tests do.
  - **Threads:** the same file is parsed from several threads at once, with the same results.
  - **Detection side effects:** an unrelated `.json` file and a RetroAchievements snapshot `index.json` are not loaded as FDAT.
  - **Disk cache:** an entry with nested `x-*` data goes through the disk cache and back as an equal value.
  - **Type checks:** `"hashes": []`, `"meta": {"frit": 5}`, a non-string hash value, a short hash value and `"size": 1.0` each raise
    `InvalidFormat` with their location.
  - **Header cap:** a header that does not close within the cap is `InvalidFormat` without reading the rest of the file; a compressed file
    with a small header lists without decompressing the whole file.
  - **Writer output is readable:** every B5 rule is covered: sizes above 2^53 − 1, `NaN` and `Infinity`, non-string mapping keys
    (including one that collides after conversion), sets, non-mapping `meta:x-*` values, upper-case and short hex hashes, a comment tuple,
    and a header `extra['comment']` with the header `comment` empty and set. Each is written with its loss, and the result reads back
    without error.
  - **Registry-hash entries:** an entry whose items have only `blake3` hashes is kept when written to FDAT.
  - **`null`:** `null` for `entries`, `items`, `hashes`, `meta`, `serials` or a namespace value reads as missing.
  - **Header preview:** a file with two `header` keys loads with the last one; a file with a valid header followed by invalid JSON lists,
    then fails with `InvalidFormat` when its entries are loaded.
- **Why**: Covers the reader and writer, and the decisions in Part A and Part B.

#### 10b. `tests/core/dat/test_write.py` (Modify)

- **Type / Scope**: Unit tests.
- **Proposed Changes**: A writable test format that overrides `_writable_entry` keeps an entry the default check would omit; the default
  behaviour is unchanged, and a Logiqx write still omits an entry whose items have only `blake3` hashes.
- **Why**: Covers item 8b.

#### 11. `tests/data/fdat/*.fdat` (Create)

- **Type / Scope**: Test fixtures (`CC0-1.0`).

- **Proposed Changes**: The smallest set of files the tests in item 10 need:
  - a minimal file, a full file, and a file with a byte-order mark;
  - a file with the header after the entries;
  - a file from a newer minor version;
  - expected writer output for both forms.

  Names and hashes are made up, not copied from real DATs.

  FDAT's own key order (`$fdat` first, `header` second) overrides sorting for these fixtures, under the exemption item 11b adds.

- **Why**: Fixtures for item 10.

#### 11b. `AGENTS.md` and `REUSE.toml` (Modify)

- **Type / Scope**: Repository rules and licensing.
- **Proposed Changes**:
  - `AGENTS.md`, `### JSON`: add an exception to the sorted-keys rule for `tests/data/fdat/*.fdat`, where FDAT requires `$fdat` first and
    `header` second.
  - `REUSE.toml`: add an annotation for `tests/data/fdat/**` with `SPDX-FileCopyrightText = "Copyright (c) 2026 Austin S. Hemmelgarn"` and
    `SPDX-License-Identifier = "CC0-1.0"`.
- **Why**: Without the exception the fixtures break the JSON rule, and without the annotation `reuse lint` fails.

#### 12. `tests/data/builtin-formats.json` (Modify)

- **Type / Scope**: Built-in format inventory fixture.
- **Proposed Changes**: Add `"fdat"` to `dat.formats` in sorted order; add `".fdat": ["fdat"]` to `dat.extensions`; and change `".json"` to
  `["fdat", "frit-dat-cache-v0", "frit-ra-json"]`.
- **Why**: The built-in format tests compare against this file.

#### 12b. `tests/core/test_builtin_formats.py` (Modify)

- **Type / Scope**: Unit tests.
- **Proposed Changes**: Add `'fdat'` to the `frit.core.dat.formats` module tuple in `_BUILTIN_PLUGINS`.
- **Why**: `test_builtin_plugins` checks that each built-in module provides exactly the listed plugins.

#### 13. `doc/formats/dat/fdat.md` (Create)

- **Type / Scope**: Format documentation.

- **Proposed Changes**: The same layout as `doc/formats/dat/logiqx.md`:
  - the title `` # `fdat` plugin `` and the sentence naming the `fdat` plugin in the `frit.core.dat.formats` plugin module;
  - one `##` section headed `FRIT FDAT`, so the `#frit-fdat` anchor works, with these items in order: `- **Detect Support**: Yes`,
    `- **Read Support**: Yes`, `- **Write Support**: Yes`, `- **Detection**:` (the `$fdat` first key), `- **File Extensions**: .fdat,
    .json`, `- **Format ID**: fdat`, and `- **Converts From**:` listing every readable DAT format ID, `fdat` included, in sorted order.

  The section then covers:
  - what FRIT reads and writes;
  - how fields map to FRIT;
  - the `indent` write flag;
  - warnings;
  - a link to `doc/specs/fdat/v1.0.md`.

  It follows `doc/formats/AGENTS.md`.

- **Why**: The format documentation rules require it.

#### 14. `doc/formats/README.md` (Modify)

- **Type / Scope**: Format summary table.
- **Proposed Changes**: Add a `DAT Formats` row, `[FRIT FDAT](./dat/fdat.md#frit-fdat) | ✅ | ✅ | ✅`, in sorted order between the
  `FRIT DAT cache (internal)` and `FRIT RetroAchievements snapshot (internal)` rows.
- **Why**: Required by `doc/formats/AGENTS.md`.

#### 15. `doc/user/PLUGINS.md` (Modify)

- **Type / Scope**: Plugin list.
- **Proposed Changes**: Add `fdat` to the `frit.core.dat.formats` row of the built-in plugin list.
- **Why**: Root `AGENTS.md` requires the list to follow built-in plugin changes.

#### 15b. `doc/formats/dat/logiqx.md` and `doc/formats/dat/clrmamepro.md` (Modify)

- **Type / Scope**: Format documentation.
- **Proposed Changes**: Add `fdat` in sorted order to the `- **Converts From**:` item of each.
- **Why**: `dat/formats/AGENTS.md` requires the format documentation to change when the formats a format can be converted from change.

#### 16. `doc/user/dat-conversion.md` (Modify)

- **Type / Scope**: User documentation for conversion.
- **Proposed Changes**:
  - Add FDAT (`fdat`) to the formats FRIT converts to.
  - Describe what FDAT does not keep: `identifiers`, `support`, hashes outside the registry, and `extra` keys outside the namespace tables.
  - Describe the `indent` flag.
  - Update the statements that FRIT writes only Logiqx and ClrMamePro, "in either format" and "Neither format" to include FDAT, and
    add FDAT to the sentence on formats that read back the same data when converted to their own format.
  - Add a row for FDAT (`fdat`) to the "Converting from other formats" table, in sorted order: registered namespace keys are written as
    their mapped values, and `x-*` namespace data is carried in `extra` under `meta:x-*` keys, which other writers handle like any other
    `extra` key.
- **Why**: Conversion targets and their losses are listed there.

#### 16b. Other output-format references (Modify)

- **Type / Scope**: User, MCP and developer documentation.
- **Proposed Changes**:
  - `doc/user/cli/README.md`: add FDAT to the output formats in the command table entry for DAT conversion and in the DAT conversion
    section's description of output formats, and document the `indent` flag there next to `doctype`.
  - `doc/user/mcp/README.md` and the in-band `dat_convert` description in
    `packages/frit-frontend-mcp/frit/frontend/mcp/tools/dat.py`: add FDAT to the output formats.
  - `doc/PLUGIN_DEVELOPMENT.md`: in the writable-format section, one sentence on the `_writable_entry` hook.
- **Why**: These still describe Logiqx and ClrMamePro as the only output formats, and root `AGENTS.md` requires in-band MCP documentation
  to change with the tool.

### Commit 5: `chore(tools): add FDAT benchmark script`

#### 17. `tools/bench_fdat.py` (Create)

- **Type / Scope**: Standalone benchmark script, standard library plus FRIT.

- **Proposed Changes**: As C2. It uses the plugin's real reader and writer, not the prototype's copies. Command-line options:
  - `NAME=DIR` sets;
  - `--workers`, `--runs` (default 5), `--min-entries` (default 10);
  - `--json OUT` for the full results;
  - `--manifest OUT` for the corpus manifest;
  - `--non-gating NAME` (repeatable) to report a set without letting it affect the result, used for `fbneo`.

  It exits with status 1 if any criterion in Goal 6 fails for a gating set. Acceptance runs use the default `--runs`, `--min-entries`
  and `--workers` values with `--non-gating fbneo`; other option values are for investigation only (C2).

- **Why**: Goal 6.

#### 18. `tools/fdat-corpus.json` (Create)

- **Type / Scope**: Corpus manifest (`CC0-1.0`).
- **Proposed Changes**: For each file measured for the recorded results (as C2's manifest describes, excluding unreadable files and files
  below the entry minimum): set, file name, sha256, size and modification date. No local paths.
- **Why**: Makes the recorded results traceable without committing the DAT files.

#### 18b. `REUSE.toml` (Modify)

- **Type / Scope**: Licensing.
- **Proposed Changes**: Add `tools/fdat-corpus.json` to the `tests/data/fdat/**` annotation from item 11b, which has the same holder,
  year and `CC0-1.0` licence.
- **Why**: `reuse lint` must pass.

#### 19. `tests/core/dat/test_bench_fdat.py` (Create)

- **Type / Scope**: Smoke test, following `tests/core/formats/test_neogeo.py`, which runs `tools/neogeo-catalog.py` from its path.
- **Proposed Changes**: Build two small Logiqx DATs with made-up names and hashes in `tmp_path`, each with at least `--min-entries` entries,
  run the script on them with `--runs 1`, `--json` and `--manifest`, and check that both outputs are valid JSON with the expected sets and
  files. No limits are checked.
- **Why**: Detects breakage of the script's command-line interface and JSON output. It is not a performance gate.

### Commit 6 (after the benchmark run): `docs(designs): record FDAT acceptance results`

#### 20. `doc/designs/fdat.md` (Modify)

- **Type / Scope**: Design document.
- **Proposed Changes**: Replace the prototype numbers in Goal 6 with the output of `tools/bench_fdat.py`, run with its defaults, on the snapshot in
  `tools/fdat-corpus.json`. Record the Redump *Audio CD* finding in the Open Questions entry for it and the matching Risks row.
- **Why**: Goal 6 requires recorded results. If a criterion fails, the spec stays Draft.

### Verification Plan

- **Environment**:
  - the root `.venv`, after `uv sync --no-group pex-bootstrap --all-extras`;
  - check the interpreter version before testing.
- **Required checks**, from root `AGENTS.md`, run in parallel where possible, each through `uv run --no-group pex-bootstrap --locked`:
  - `pytest`;
  - `bandit -c pyproject.toml -r .`;
  - `ruff check`;
  - `mypy`;
  - `prek run detect-secrets --all-files`;
  - `rumdl check .`;
  - `typos .`;
  - `.github/scripts/check-labels.py` if a file is renamed or removed;
  - then `reuse lint` last.
- **Other Python versions and free-threaded builds**: run pytest as root `AGENTS.md` requires.
- **Cross-platform**: the full pytest suite passes on every operating system FRIT supports, including Windows, not only on the development
  system. In particular, file reading, UTF-8 handling, byte-order marks and LF line endings in written files behave the same everywhere.
- **Test run time**: profile each new test in `test_fdat.py`, `test_write.py`, `test_hash.py` and `test_bench_fdat.py` in isolation
  over three runs, as `tests/AGENTS.md` requires, and add `@pytest.mark.timeout` to any that averages over 20 seconds.
- **Coverage**: every branch of `fdat.py` covered, including each error path in B3 and B4, and the `digest_size` path in `hash.py`.
- **Acceptance**: `tools/bench_fdat.py` on the full No-Intro, Redump, TOSEC and Lost Level Archive corpus, run with its defaults, passes every
  limit in Goal 6. FBNeo is included with `--non-gating fbneo`; its results are recorded but do not affect the result.

--------------------------------------------------------------------------------

<!-- Provenance: Indicates initial structural drafting via EGM. -->

Drafted with EGM.
