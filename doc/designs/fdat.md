# FDAT 1.0: a JSON DAT format for FRIT

- **Author:** Austin S. Hemmelgarn
- **Status:** Proposed
- **Date:** 2026-12-16

--------------------------------------------------------------------------------

## Overview

FDAT is a new DAT (ROM database) file format. An FDAT file is one standard JSON object. It holds:

- a version marker;
- a header that describes the DAT;
- an array of entries, where each entry lists its files (items) with their sizes and hashes.

The fields match FRIT's own data model (`DatabaseMetadata`, `DatabaseEntry`, `EntryItem`). Because of that, a pure-Python reader builds FRIT's
objects from `json.loads` output with a few type checks and no translation layer.

FRIT is the main user. The format has its own specification, so other tools can read and write it without depending on FRIT's code. FDAT also
explicitly supports hashes that existing DAT formats do not: SHA-512, SHA-3, BLAKE2, BLAKE3 and XXH3.

This work adds:

- the FDAT 1.0 specification;
- an FDAT reader and writer as a FRIT DAT format plugin;
- a BLAKE2b-256 digest in FRIT core;
- a benchmark script that checks FDAT's size and parse time against Logiqx XML.

## The Problem

FRIT reads several DAT formats. None of them is a good format to store and exchange DATs in:

- **Logiqx XML and MAME listxml** need an XML parser that is hardened against hostile input. FRIT uses `defusedxml`, and in pure Python that is
  the slowest part of loading a DAT. XML is also awkward to edit by hand. Logiqx has attributes for only CRC32, MD5, SHA-1 and, in some
  dialects, SHA-256.
- **ClrMamePro DATs** use a custom text syntax with no published specification. Readers do not agree on how to read it, and small hand edits
  easily break it.
- **SMDB files** are tab-separated hash lists, close to `cksum` output. They cannot hold comments or any data beyond the file list.
- **None of these formats** can store newer hashes that are both collision-resistant and fast to compute, such as BLAKE3 and XXH3.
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

This design starts again from `main`. It uses what that attempt showed about where parse time goes.

**Proposed solution:**

- Make the JSON structure match FRIT's data model, so the reader does only cheap type checks and builds FRIT objects directly.
- Have writers emit hash values in a fixed form, so the reader can check them with one regex each and needs no normalization step.
- Keep the scope to the format, the plugin, one new digest and the benchmark.

**Feasibility** was measured before this draft (see the acceptance numbers in Goal 6). On the full corpus, a reader with every planned check
parses FDAT in 0.39 to 0.51 times the time defusedxml takes for the same data as Logiqx, averaged per set.

## Goals

1. **A published specification.** `doc/specs/fdat/v1.0.md` defines FDAT 1.0 completely, so that someone can write a conforming reader or writer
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

3. **Checked, fast reading.** The reader checks every value it stores, without a validation library:
   - types and required names;
   - sizes, which must be integers from 0 to 2^53 − 1;
   - `kind` and `status` values;
   - hash values, which must be hex of the right length for their algorithm, in any letter case.

   It reports each failure with the location in the file (for example `entries[12].items[3]`). It ignores keys it does not know, so files from
   newer minor versions still load.

4. **Loss reporting on conversion.**
   - Converting a DAT to FDAT through FRIT's existing `WritableDatabase.write` reports, through `WriteReport`, every piece of data FDAT cannot
     hold. Examples are `identifiers`, `support`, hashes outside the registry, and `extra` keys that fit no namespace.
   - Logiqx → FDAT → Logiqx and ClrMamePro → FDAT → ClrMamePro keep every field that FDAT can hold, including the keys the spec registers
     in the `logiqx`, `clrmamepro` and `frit` namespaces.
   - MAME listxml and SMDB DATs, which FRIT can read but not write, give the same entries, items and registered `extra` keys when read
     directly and when read back from the FDAT file FRIT wrote from them.

5. **BLAKE2b-256 in FRIT core.** FRIT computes BLAKE2b with a 256-bit digest under the hash name `blake2b_256`, alongside its existing hashes.
   BLAKE2b-256 is in wider general use than the 512-bit BLAKE2b that FRIT already computes, and the initial FDAT hash set is meant to cover
   both. Nothing in FRIT produces it today.

6. **Measured acceptance criteria.**
   - **How it is checked:** `tools/bench_fdat.py` checks these criteria, and the results are recorded in the pull request that adds the plugin.
   - **Corpus:** the full No-Intro, Redump, TOSEC and Lost Level Archive collections, compared set by set. A committed manifest records each
     file's name, sha256 and snapshot date. The DAT files themselves are not committed.
   - **Fair comparison:**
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
   - **Status:** if any criterion fails, the spec stays a draft and FDAT 1.0 is not released.

   Measured on 2026-12-16 with prototype code; every set passes:

   | Set | DATs | Size, terse: mean / p99 | Size, indented: mean / p99 | Parse, terse: mean / p99 | Parse, indented: mean / p99 |
   |---|---|---|---|---|---|
   | No-Intro | 231 | 0.864 / 1.096 | 1.140 / 1.519 | 0.468 / 0.910 | 0.481 / 0.895 |
   | Redump | 73 | 0.956 / 1.065 | 1.232 / 1.394 | 0.500 / 1.022 | 0.509 / 1.005 |
   | TOSEC | 2,174 | 0.803 / 1.045 | 1.041 / 1.428 | 0.402 / 0.676 | 0.409 / 0.704 |
   | Lost Level Archive | 45 | 0.817 / 1.080 | 1.055 / 1.419 | 0.393 / 0.662 | 0.404 / 0.654 |

## Non-Goals

- **A native (Rust) FDAT parser.** Extending `frit.native.dat` to read FDAT is a later goal.
- **Changes to matching.** FDAT stores the extra hashes, but FRIT keeps matching on its current fixed set of hashes (`FILE_HASHES`).
  Resolving this will be a separate change as part of the work to implement full ROM manager functionality in FRIT.
- **Changes to the CLI, the MCP server or the configuration file**, beyond what registering a new DAT format plugin already gives them.
- **Parse modes, JSONL, or any other storage form** besides the single JSON object.
- **New runtime dependencies** such as Pydantic, orjson or msgspec.
- **FDAT fields for FRIT's `support` and `identifiers`.** The writer drops them and reports the loss.
- **Parsing or normalizing dates on read.** The header `date` stays a string. The spec gives the allowed forms as a writer rule.
- **Final Burn Neo DATs in the acceptance corpus.** Their many small ROMs per entry put the indented form far over the size limits in earlier
  measurements, and the author dropped them from the comparison as an example of a pathologically bad case.
- **Fixing other formats' parsers.** FRIT's Logiqx parser rejects one No-Intro DAT for an empty `size` attribute. That is a separate issue.

## Open Questions

- **Keys of the reserved `meta` namespaces.** The 1.0 spec must list the keys for `frit`, `logiqx`, `clrmamepro` and `mame` before 1.0 is
  released. The author decided:
  - The lists are fixed tables in the spec, settled while the spec is written. This needs a survey of the `extra` keys each existing FRIT
    parser sets.
  - Keys that several formats write, and possibly some that only one format writes, go in the `frit` namespace, possibly renamed to be
    clearer.
- **The Redump *Audio CD* outlier.** This one DAT parsed at 1.27 to 1.28 times the Logiqx time, against 0.50 for Redump on average. It passes
  the 99th-percentile limit, but the reason is unknown and should be found during implementation.

## Critical User Journeys (CUJs)

### CUJ 1: Convert an existing DAT to FDAT

- **Given**: A Logiqx, ClrMamePro, MAME listxml or SMDB DAT that FRIT can read.
- **When**: The user converts it to FDAT through FRIT's existing DAT conversion, choosing the terse or indented form.
- **Then**:
  - FRIT writes one FDAT file, with `header` straight after `$fdat`.
  - The `WriteReport` lists every value that FDAT cannot hold.
  - For Logiqx and ClrMamePro, converting the FDAT file back to the original format gives the same entries, items, sizes, hashes and
    registered `extra` keys. For MAME listxml and SMDB, which FRIT cannot write, reading the FDAT file gives the same data as reading the
    original.

### CUJ 2: Load FDAT for matching

- **Given**: An FDAT file in a directory that FRIT scans for DATs.
- **When**: FRIT scans the directory, lists the DAT, and then matches ROMs against it.
- **Then**:
  - FRIT detects the file as FDAT from its first bytes.
  - Listing reads only the header.
  - Matching loads the entries into the same FRIT objects any other format would produce.
  - The disk cache stores and reloads them as for other formats.

### CUJ 3: Edit FDAT by hand

- **Given**: An indented FDAT file opened in a text editor.
- **When**: The user changes an item's hash, writing it in upper case, and adds an `x-notes` namespace to an entry's `meta`.
- **Then**:
  - FRIT reads the file and stores the hash in lower case.
  - It keeps the `x-notes` data as `extra['meta:x-notes']`, and writes it back unchanged.
  - A typo in a hash value, such as a missing digit, is reported as an error that names its location (`entries[N].items[M]`).

### CUJ 4: Read a file from a newer minor version

- **Given**: A file marked `"$fdat": "1.3"` that uses a new top-level key, a new hash name and a new `status` value.
- **When**: A 1.0 reader loads it.
- **Then**:
  - The file loads.
  - The new key is ignored.
  - The unknown hash is dropped, with one warning.
  - The unknown `status` becomes `good`, with one warning.
  - A file marked `"2.0"` is rejected.

## Technical Plan (Architecture)

The work has three parts:

- **Part A:** the FDAT 1.0 format, which the spec defines in full. This section gives a summary.
- **Part B:** FRIT's FDAT plugin.
- **Part C:** the BLAKE2b-256 digest in FRIT core and the benchmark tool.

```text
                     read                                    write
 FDAT file ──► probe (first 4 KiB) ──► FDATFile ◄── WritableDatabase.write ◄── any FRIT database
                                          │                     │
              _load_metadata: prefix regex + raw_decode         ├─ build JSON object (core fields, hashes, meta)
              (fallback: parse whole file)                      ├─ record losses in LossRecorder
              _load_entries: json.loads ──► checked build       └─ json.dumps (terse | indent=1), UTF-8, LF
                                          │
                       DatabaseMetadata / DatabaseEntry / EntryItem ──► disk cache, matching, conversion
```

### Part A: The FDAT 1.0 format (summary of the spec)

#### A1. Document

- A file is one JSON object (RFC 8259), encoded in UTF-8. A byte-order mark is allowed.
- The object has three keys:
  - `$fdat` (required): the version, as a string of the form `"major.minor"`, for example `"1.0"`.
  - `header` (optional): an object.
  - `entries` (optional): an array of entry objects. If it is missing, the DAT has no entries.
- **Order:** writers MUST write `$fdat` first and `header` second. Readers do not check key order. Detection fails if `$fdat` is not first.
- **No layout requirement:** any valid JSON whitespace is allowed.
- **Extension:** writers MUST use `.fdat` for every file. Readers also accept `.json`, but only so that files with that extension are
  considered during file detection. Detection itself goes by content.

#### A2. Fields

`string` below means a JSON string. A missing optional field and a field set to `null` mean the same thing.

| Object | Field | Type | Required | Default when missing | FRIT field |
|---|---|---|---|---|---|
| header | `name`, `description`, `version`, `date`, `author`, `homepage`, `url`, `comment`, `category` | string | no | not given | same names in `DatabaseMetadata` |
| header | `meta` | object | no | none | see A4 |
| entry | `name` | string | yes | — | `name` |
| entry | `description` | string | no | the entry's `name` | `description` |
| entry | `parent` | string: another entry's name | no | not given | `parent` |
| entry | `category` | string | no | not given | `category` |
| entry | `serials` | array of strings | no | empty | `serials` |
| entry | `comment` | string | no | not given | `extra['comment']` |
| entry | `meta` | object | no | none | see A4 |
| entry | `items` | array of item objects | no | empty | `items` |
| item | `name` | string | yes | — | `name` |
| item | `kind` | `rom`, `disk` or `sample` | no | `rom` | `kind` |
| item | `size` | integer, 0 to 2^53 − 1 | no | not given | `size` |
| item | `status` | `good`, `baddump`, `nodump` or `verified` | no | `good` | `dump_status` |
| item | `serial` | string | no | not given | `serial` |
| item | `hashes` | object of hash name → hex string | no | empty | `hashes` |
| item | `comment` | string | no | not given | `extra['comment']` |
| item | `meta` | object | no | none | see A4 |

- The header `date` should be an ISO 8601 calendar date. It may be followed by a space and a time to the minute or second, with no fraction of
  a second. It may instead be a No-Intro style date stamp. This is a writer rule. Readers keep the string as written.
- `homepage` is a free-form name for the DAT's source. `url` is a URL for it.
- `parent` names another entry in the same file. Readers do not check that the named entry exists.
- A `nodump` item may have no hashes.
- Writers SHOULD leave out a field that equals its default.

#### A3. Hash registry

| Name | Algorithm | Hex digits | Name | Algorithm | Hex digits |
|---|---|---|---|---|---|
| `crc32` | CRC-32 (ISO 3309) | 8 | `sha3_384` | SHA3-384 | 96 |
| `md5` | MD5 | 32 | `sha3_512` | SHA3-512 | 128 |
| `sha1` | SHA-1 | 40 | `blake2s` | BLAKE2s-256 | 64 |
| `sha256` | SHA-256 | 64 | `blake2b` | BLAKE2b-512 | 128 |
| `sha512` | SHA-512 | 128 | `blake2b_256` | BLAKE2b with a 32-byte digest | 64 |
| `sha3_224` | SHA3-224 | 56 | `blake3` | BLAKE3, 32-byte output | 64 |
| `sha3_256` | SHA3-256 | 64 | `xxh3_64` | XXH3 64-bit, big-endian | 16 |
| | | | `xxh3_128` | XXH3 128-bit, big-endian | 32 |

- Values are hex digits of exactly the listed length. Readers accept any letter case. Writers SHOULD write lower case.
- Readers MUST support `crc32`, `md5` and `sha1`. They MUST drop a name they do not know and SHOULD warn.
- A minor version may add names to the registry.

#### A4. `meta`

- `meta` is an object whose keys are namespace names. Each namespace's value is an object.
- **Reserved namespaces:** `frit`, `logiqx`, `clrmamepro` and `mame`. The spec lists the keys of each one, and the value type of each key,
  for the header, entries and items. The `frit` namespace holds keys that more than one format uses. These lists are written as part of the
  1.0 spec, before release (see Open Questions).
- **Private namespaces:** names starting with `x-`. Readers keep them unchanged.
- **Other names:** a minor version may register new namespaces. Readers ignore namespace names they do not know.
- **Unknown keys inside a reserved namespace:** readers ignore them, the same as unknown keys anywhere else.

#### A5. Versions and unknown values

- A reader that supports major version N reads every file `N.x`. It rejects any other major version.
- A minor version may add fields, hash names, namespaces, and `kind` or `status` values.
- **Scope of minor-version compatibility:** a reader can read a file from a newer minor version so that it keeps the data its own revision can
  represent. It is not meant to keep data that only the newer revision defines. Such data may be dropped or replaced with defaults.
- **Unknown keys:** readers ignore them.
- **Unknown `kind` or `status` values:**
  - In a file whose minor version is newer than the reader's, the reader uses the default (`rom` or `good`) and SHOULD warn.
  - In any other file, the value is an error.
  - Using `good` for an unknown `status` works the same way existing tools already treat DATs that list no dump status: a file with no status
    is taken as a good dump.

#### A6. Security considerations (spec)

- **Large integers:** integers may be of any size in JSON. Readers MUST reject a `size` outside 0 to 2^53 − 1.
- **Non-finite numbers:** `NaN` and `Infinity` are not valid JSON and MUST be rejected.
- **Nesting depth:** this can only grow through `meta`. Readers MAY set a depth limit, and FRIT's reader turns a parser recursion failure into
  a format error.
- **Duplicate keys:** writers MUST NOT write duplicate keys. Readers MAY keep the last value, as Python's `json` module does.
- **Untrusted text:** names are untrusted text. FDAT does not define path rules for them. FRIT's existing name handling applies.

### Part B: FRIT's FDAT plugin

#### B1. Format class and detection

- **Module:** `frit.core.dat.formats.fdat` defines `FDATFile(FileDatabase, WritableDatabase)`:
  - `name='FRIT FDAT'` and `id='fdat'`;
  - `file_extensions=frozenset({'.fdat', '.json'})`. `.json` is listed only for detection, and the writer always uses `.fdat`;
  - one write flag, `indent` (bool, default `True`): `True` writes the indented form and `False` the terse form.
- **Registration:** the module is added to `frit.core.dat.formats` like the other built-in modules: the lazy import, the plugin tuple and
  `__all__`.
- **Detection:** `_probe` matches `\A(\xef\xbb\xbf)?\s*\{\s*"\$fdat"\s*:` against the first 4,096 bytes (`PROBE_SIZE`). This does not
  conflict with the RetroAchievements snapshot format (`frit-ra-json`), which matches `{"format": ...}`.

#### B2. Reading

- **`_load_metadata`:**
  - Match `\A(\xef\xbb\xbf)?\s*\{\s*"\$fdat"\s*:\s*"[^"\\]*"\s*,\s*"header"\s*:` on the start of the file. If it matches, read the
    file, decode it as UTF-8 (with an optional byte-order mark), and decode only the header object with `json.JSONDecoder.raw_decode` at the
    end of the match.
  - Otherwise, parse the whole file and take `header`.
  - Check the version as in B4.
- **`_load_entries`:** read the whole file and call `json.loads`.
  - `parse_constant` raises an error, which rejects `NaN` and `Infinity`.
  - `ValueError` (including `JSONDecodeError`) and `RecursionError` become `InvalidFormat`.
  - The checked build (B3) then runs.
- **No cache between the two loads.** `FileDatabase` already caches loaded entries. Reading the header from the start of the file avoids a
  second full parse.

#### B3. Checked build

- **Approach:** prebuilt lookup tables, `type(x) is T` checks, and direct `DatabaseEntry` / `EntryItem` construction, with no validation
  library. This is the prototype that met the acceptance criteria.
- **Error reporting:** every failure raises `InvalidFormat` with its location, for example `entries[12].items[3]: bad size`.
- **Checks:**
  - The top level, `header`, each entry and each item are objects. `entries` and `items` are arrays when present.
  - Entry and item `name` are strings. The other string fields are strings or `null` when present.
  - `size` is an `int` (not a `bool`) from 0 to 2^53 − 1.
  - `kind` and `status` are looked up in dictionaries built from `ItemKind` and `DumpStatus`. Unknown values follow A5.
  - `serials` is an array of strings, stored as a `frozenset`.
  - Each hash name is looked up in a table that holds one compiled `fullmatch` regex per registry name (`[0-9a-fA-F]{N}`). The value must
    match, and is stored lower-cased. Unknown names are dropped and recorded for a warning.
- **Defaults:**
  - A missing entry `description` is set to the entry's `name`.
  - No other field gets a default beyond FRIT's own dataclass defaults.
- **`comment` and `meta`:**
  - Entry and item `comment` go to `extra['comment']`. The header `comment` goes to `DatabaseMetadata.comment`.
  - `meta` (must be an object):
    - each registered key of a reserved namespace goes to its mapped `extra` key, using the table from the spec;
    - each `x-*` namespace object goes, unchanged, to `extra['meta:x-<name>']`;
    - everything else is ignored.
  - When there is no `meta` or `comment`, objects share one empty `frozendict` and allocate nothing.

#### B4. Versions and warnings

- **Version check:**
  - `$fdat` must be a string matching `^\d+\.\d+$`. Major version 1 is accepted, and any other major version raises `InvalidFormat`.
  - The minor version decides how unknown `kind` and `status` values are treated (A5).
- **Warnings:**
  - The reader collects unknown hash names, and unknown `kind` and `status` values, while it builds the entries.
  - It then logs one warning per distinct name or value through the module's `_LOGGER` (the package convention,
    `_LOGGER: Final = logging.getLogger(__name__)`), naming the file, so a large file cannot flood the log.
  - No warning class is defined. Cleaner warning handling for `frit.core.dat` is a separate task (see Alternative Q).

#### B5. Writing

- **Output object:** `_write` builds one JSON object.
- **Key order:** `$fdat`, `header`, `entries`, then a fixed key order inside each object:
  - entry: `name`, `description`, `parent`, `category`, `serials`, `comment`, `meta`, `items`;
  - item: `name`, `kind`, `size`, `status`, `serial`, `hashes`, `comment`, `meta`.
- **What is left out:**
  - values that equal their default (`kind: rom`, `status: good`, a description equal to the name);
  - absent values;
  - empty arrays and objects.
- **Deterministic order:** hashes in registry order, `serials` sorted, and entries in database order.
- **Output encoding:**
  - `json.dumps(..., ensure_ascii=False)`, with `indent=1` or with `separators=(',', ':')`;
  - UTF-8, LF line endings, a trailing newline, and no byte-order mark.
- **Losses** are recorded with the existing `LossRecorder` and `LossKind`, as the Logiqx writer does:
  - `identifiers`, `support` on entries and items, and hashes outside the registry: `DROPPED_FIELD`;
  - `extra` keys that are not `comment`, not in a namespace table and not `meta:x-*`: `DROPPED_FIELD`;
  - `meta:x-*` values and registered `extra` values that are not JSON-representable, such as `bytes`, sets or enums: converted the way the
    Logiqx writer does with `scalar_text` / `fallback_text`, with a `CHANGED_VALUE` loss. Sets become sorted arrays.
- **Entries with no size and no hash** are left out by `WritableDatabase.write` with an `OMITTED_ENTRY` loss, as for every other format.

#### B6. Caching and threads

- **Disk cache:** FDAT is a new format ID, so no cache revision bump is needed (`diskcache._FORMAT_REVISIONS`).
- **Threads:** reading has no shared mutable state. The lookup tables are module-level and read-only, and warnings are collected per load.

### Part C: Core digest and benchmark

#### C1. `blake2b_256`

- `HashlibHash.__init__` gains an optional keyword, `digest_size: int | None = None`, which is passed on to `hashlib.new`.
- `frit.core.rom.hash._DIGESTS` gets `'blake2b_256': lambda: HashlibHash('blake2b', digest_size=32)`, straight after `blake2b`.
- Because of that it appears in `HASH_SELECTORS`, in `available_hashes()` and in the `all` selection.
- It needs no optional dependency, and it is not in `DEFAULT_HASHES`, so default ROM reports do not change.

#### C2. Benchmark tool

- **Script:** `tools/bench_fdat.py` is standard library only, plus FRIT. It takes the corpus sets as `NAME=DIR` arguments.
- **Per file:**
  - load the DAT once with FRIT's own detection and strip what FDAT cannot hold;
  - exclude it if it has fewer than 10 entries;
  - write Logiqx and both FDAT forms from the same objects in memory;
  - check that FDAT reads back to the same entries;
  - time the defusedxml Logiqx load (`frit.native.dat` blocked) and the FDAT load of each form, with one warm-up run then 5 timed runs;
  - record the sizes.
- **Output:** for each set, the mean, 95th and 99th percentiles and maximum of the per-file ratios, with pass or fail against Goal 6, as a table.
  It also writes the full results as JSON, with the Python version and the platform.
- **Options:**
  - `--workers N` for parallel timing (default 1, for the least contention);
  - `--manifest FILE` to write the corpus manifest: set, file name, sha256 and modification date.
  - It never records local paths.
- **Manifest:** `tools/fdat-corpus.json` holds the manifest of the corpus used for the recorded results.

## Alternatives Considered

### Alternative A: JSONL records with sequence numbers (the first FDAT attempt)

- **Description**: Each line is one record: a header, one record per entry and one per item, plus a trailer. Records are linked by sequence
  numbers and use short key names (`s`, `h`), and every field is checked in Python.
- **Pros**:
  - The file can be read in a stream, so the parser does not hold the whole file in memory.
  - A damaged line can be skipped.
  - The output diffs cleanly line by line.
- **Cons**:
  - Framing, sequence checks and per-field checks cost about 41% of parse time.
  - Short keys are harder to read.
  - The scope grew to cover matching, parse modes, the CLI, the MCP server and configuration.
- **Reason for Rejection**: Rejected by author. It took 1.17 to 1.51 times the defusedxml Logiqx time, which missed its speed goal. This design
  starts again from `main`.

### Alternative B: Separate `roms`, `discs` and `samples` arrays per entry (the original proposal)

- **Pros**: The kind of each file is shown by where it sits, so items need no `kind` field.
- **Cons**:
  - FRIT's `DatabaseEntry` has one `items` tuple with an `ItemKind` on each item, so the reader would have to merge three arrays.
  - The order of items across kinds would be lost.
- **Reason for Rejection**: Rejected by author in favour of one `items` array whose items carry a `kind` that defaults to `rom`. This matches
  `EntryItem`.

### Alternative C: Hash keys placed directly on the item, with CRC32 named `crc` (the original proposal)

- **Pros**:
  - Saves the `"hashes": {}` wrapper on every item, which matters most for DATs with many small items, such as FBNeo.
  - `crc` matches other DAT formats.
- **Cons**:
  - Hash names share a namespace with item fields, so every new hash needs a rule against clashing with a field name.
  - The reader has to sort hash keys from field keys on every item.
  - `crc` differs from FRIT's own name, `crc32`.
- **Reason for Rejection**: Rejected by author in favour of a `hashes` object keyed by FRIT's internal hash names.

### Alternative D: Checking that `$fdat` comes first while parsing

- **Pros**: Enforces the writer rule.
- **Cons**: Python's `json` module does not report key order without the slower `object_pairs_hook`.
- **Reason for Rejection**: Rejected by author. A file where `$fdat` is not first fails detection in almost every case, so a second check adds
  cost and no protection.

### Alternative E: Any position for `header`, with the parsed file cached

- **Pros**: No order rule beyond `$fdat`.
- **Cons**:
  - Listing a DAT would parse the whole file.
  - Avoiding a second parse would need a cache shared between the header and entry loads. It would have to be thread-safe, survive FRIT
    dropping entries from its LRU cache, and hold the whole parsed file in memory between the two loads.
- **Reason for Rejection**: Rejected by author in favour of a writer rule (`header` second), a prefix read, and a full-parse fallback.

### Alternative F: Rejecting unknown keys, or keeping them in `extra`

- **Pros**:
  - Rejecting them catches typos.
  - Keeping them loses nothing on a round trip.
- **Cons**:
  - Rejecting them means any new field needs a major version.
  - Keeping them means comparing every object's keys with the known set, which slows the reader, and it duplicates what `x-*` namespaces
    already do.
- **Reason for Rejection**: Rejected by author. Readers ignore unknown keys, so minor versions stay readable by older readers.

### Alternative G: Defaults for category and for the header name and description (the original proposal)

- **Pros**: Shorter files, since `Game` and repeated names are left out.
- **Cons**:
  - Every other FRIT reader stores None for these fields, so converting Logiqx → FDAT → Logiqx would add `<category>Game</category>` and
    made-up descriptions.
  - Header name and description that default to each other give no value when both are missing.
- **Reason for Rejection**: Rejected by author. A missing value means "not given". The default for entry `description` (the entry's name) is
  kept, as Alternative H explains.

### Alternative H: No default for the entry description

- **Pros**: One fewer special rule.
- **Cons**: No-Intro and Redump set the description equal to the name on almost every entry. Writing it every time raised the IBM PC Redump
  DAT from 1.071 to 1.158 times the Logiqx size, against the size target in force at the time.
- **Reason for Rejection**: Rejected by author.

### Alternative I: FDAT fields for `support` and `identifiers`

- **Pros**: Conversion keeps more of FRIT's data, including the No-Intro `id`.
- **Cons**: Two more fields in the spec and the reader.
- **Reason for Rejection**: Rejected by author. No reason was recorded during brainstorming. The writer drops both and reports the loss.

### Alternative J: Pydantic models for validation

- **Pros**: Declarative models, with error messages produced for free.
- **Cons**:
  - It took 1.01 to 1.31 times the Logiqx time on the IBM PC Redump DAT, against 0.78 for hand-written checks.
  - It adds a runtime dependency.
- **Reason for Rejection**: Rejected by author after the feasibility benchmark.

### Alternative K: Keeping unknown hash names

- **Pros**: A newer minor version's hashes would survive a round trip through a 1.0 reader.
- **Cons**: Unchecked values would get into `hashes`, and a typo in a hash name would stay in the file without anyone noticing.
- **Reason for Rejection**: Rejected by author. Unknown hash names are dropped with a warning. `sha512` and FRIT's `sha3_*` hashes were added to
  the registry instead.

### Alternative L: One size target for the formatted form, and its layouts

- **Description**: The original proposal set one size target for the formatted form: at most 10% larger on average and 50% larger at the 99th
  percentile. Layouts tried against it were:
  - plain `json.dumps(indent=2)`;
  - `hashes` on one line;
  - each whole item on one line.
- **Pros**: One number, with the readable form as the one compared.
- **Cons**:
  - **One item per line**, the closest layout, missed the mean limit for Redump (1.101) and FBNeo (1.292), and it needs a custom writer.
  - **Plain `indent=2`** reached 1.21 to 1.78 on average.
  - **`hashes` on one line** reached 1.122 on the IBM PC DAT even with tab indentation.
- **Reason for Rejection**: Rejected by author after the corpus runs. There are now separate targets for the terse and indented forms, and the
  indented form is plain `json.dumps(indent=1)`.

### Alternative M: Final Burn Neo in the comparison corpus

- **Pros**: Covers DATs with many small ROMs per entry.
- **Cons**: FDAT's fixed cost per item is at its worst there. FBNeo reached 1.29 times on average even with one item per line.
- **Reason for Rejection**: Rejected by author, as an example of a pathologically bad case.

### Alternative N: Tighter parse-time targets (the original proposal)

- **Description**: At most 5% slower on average and 20% slower at the 99th percentile.
- **Reason for Rejection**: Rejected by author. They were relaxed to 15% and 30% before the reader was redesigned. The final reader passes
  both, with a wide margin.

### Alternative O: JSON5, TOML, YAML, XML or a binary encoding (the original proposal)

- **Reason for Rejection**: Rejected by author:
  - JSON5, TOML and YAML are not portable enough;
  - XML is too verbose;
  - binary formats cannot be edited by hand.

### Alternative P: Choosing the `meta` namespace by a write flag, or by recording where data came from

- **Pros**:
  - **A write flag naming the source format** keeps every unknown attribute on a round trip through that one format.
  - **Recording where data came from** needs no input from the caller.
- **Cons**:
  - **The flag** goes wrong when the caller names the wrong format, or when a database mixes data from several formats.
  - **Recording where data came from** changes every existing DAT reader's output, which forces a disk cache revision bump for each one. It
    also gives nothing for databases that were not read from a file.
- **Reason for Rejection**: Rejected by author in favour of fixed key tables in the spec. Keys that several formats share go in the `frit`
  namespace.

### Alternative Q: A warning class (`FDATWarning`) raised through `warnings.warn`

- **Pros**: Callers can filter warnings, or turn them into errors, with the standard `warnings` tools.
- **Cons**: It would set a convention for all of `frit.core.dat` from inside one format plugin.
- **Reason for Rejection**: Rejected by author. The FDAT reader logs warnings through its module logger. Cleaner warning handling for
  `frit.core.dat` is a separate task.

### Alternative R: Carrying unmapped `extra` keys in a catch-all (`meta.frit.extra`)

- **Pros**: Every `extra` key survives an FDAT round trip, including keys the namespace tables do not list.
- **Cons**: The catch-all would hold keys with no defined meaning or value type, which other tools could not interpret. It would also
  become a second, undocumented way to carry data that the namespace tables are meant to define.
- **Reason for Rejection**: Rejected by author. Unmapped `extra` keys are dropped with a `DROPPED_FIELD` loss.

--------------------------------------------------------------------------------

## Non-Functional Requirements

- **Security:**
  - The reader treats every FDAT file as untrusted input.
  - Python's `json` parser has no entity expansion, so it does not need a hardened parser the way XML does.
  - Large integers, `NaN`/`Infinity`, deep nesting (`RecursionError`) and wrong types all raise `InvalidFormat` (A6, B2, B3).
  - Names are not used as paths by the plugin.
- **Performance:**
  - Goal 6 sets the limits.
  - Parsing holds the whole file in memory, as `bytes` plus the parsed Python objects. This is accepted: FRIT's database classes keep every
    entry in memory anyway.
- **Compatibility:**
  - Adding a format and a hash does not change any existing reader's output, so no disk cache revision bump is needed.
  - The DAT plugin keeps `rom_info_cache_action()` at `KEEP`.
  - `blake2b_256` only appears in ROM reports when a user selects it, or selects `all`.
- **Threads:** reading and writing share no mutable state, and work both with the GIL and on free-threaded builds (B6).

### Future Improvements

- **A native FDAT parser** in `frit.native.dat`.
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

- **Why**: Root `AGENTS.md` says documents MUST be split between the listed files by topic, and neither folder is listed today.

#### 2. `doc/designs/fdat.md` (Create)

- **Type / Scope**: Design document (this document, finalized).
- **Proposed Changes**: The approved design.
- **Why**: Records the design next to the code it describes.

### Commit 2: `feat(rom): add BLAKE2b-256 digest`

#### 3. `packages/frit-core/frit/core/rom/hash.py` (Modify)

- **Type / Scope**: Core hash library.
- **Proposed Changes**:
  - `HashlibHash.__init__(self, name: str, *, digest_size: int | None = None)` passes `digest_size` to `hashlib.new` when it is given.
  - Add `'blake2b_256': lambda: HashlibHash('blake2b', digest_size=32)` to `_DIGESTS`, straight after `blake2b`, so that it is in canonical
    order in `HASH_SELECTORS`, `available_hashes()` and `all`.
  - It is not added to `DEFAULT_HASHES`.
- **Why**: Goal 5. BLAKE2b-256 is in wider general use than BLAKE2b-512, and the initial FDAT hash set covers both.

#### 4. `packages/frit-frontend-mcp/frit/frontend/mcp/tools/rom.py` (Modify)

- **Type / Scope**: MCP in-band documentation.
- **Proposed Changes**: Add `blake2b_256` to the hash names listed in the tool description (line 102).
- **Why**: Root `AGENTS.md` requires the MCP documentation to change with changes to tool arguments.

#### 5. `doc/user/CONFIG.md` and `doc/user/cli/README.md` (Modify)

- **Type / Scope**: User documentation.
- **Proposed Changes**: Add `blake2b_256` to the hash name lists (`CONFIG.md:179`, `cli/README.md:403`).
- **Why**: Those lists name every selectable hash.

#### 6. `tests/core/rom/test_hash.py` (Modify)

- **Type / Scope**: Unit tests.
- **Proposed Changes**:
  - Check BLAKE2b-256 against known test values: the empty input, and `abc` from RFC 7693's BLAKE2b parameter set with `digest_size=32`,
    taken from `hashlib`'s documented behaviour.
  - Check that it appears in `available_hashes()` and in `all`, and not among the defaults.
- **Why**: Covers the new digest and the `digest_size` keyword.

Before this commit, check whether any ROM report or ROM info cache test lists every hash name, and update it if so. The ROM report compatibility
revision does not change, because no existing hash or default changes.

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

- **Proposed Changes**: As B1–B6. Public names:
  - `FDATFile(FileDatabase, WritableDatabase, ...)` with `name='FRIT FDAT'`, `id='fdat'`, `file_extensions=frozenset({'.fdat', '.json'})`
    and `write_flags={'indent': CreateFlag(type=bool, default=True, doc=...)}`
  - `FDAT_VERSION: Final = (1, 0)`
  - `HASH_REGISTRY: Final[frozendict[str, int]]`: each name and its hex length, in registry order.

  Module-level tables:
  - the hash regexes;
  - the `kind` and `status` lookups;
  - the namespace tables from the spec: `(namespace, level, key)` to `extra` key, and the reverse.

  Functions:
  - `_probe`, `_load_metadata`, `_load_entries` and `_write`;
  - private helpers `_header`, `_entry`, `_item`, `_hashes`, `_meta_in`, `_meta_out`, and `_LoadState`, which collects the names and
    values to warn about for one load.

  The module docstring describes the format as FRIT reads and writes it, as other format modules do.

- **Why**: Goals 2 to 4.

#### 9. `packages/frit-core/frit/core/dat/formats/__init__.py` (Modify)

- **Type / Scope**: Plugin registration.
- **Proposed Changes**: Add `fdat` to the `lazy from . import ...` line, the `FRIT_PLUGINS` module tuple and `__all__`.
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
    - `identifiers`, `support`, hashes outside the registry and unmapped `extra` keys are reported as `DROPPED_FIELD`;
    - values JSON cannot represent are reported as `CHANGED_VALUE`;
    - entries with no size and no hash are reported as `OMITTED_ENTRY`.
  - **Round trips:**
    - FDAT → FRIT → FDAT gives identical bytes for both forms;
    - Logiqx → FDAT → Logiqx and ClrMamePro → FDAT → ClrMamePro give the same entries for inputs that use the registered keys of their
      namespaces;
    - MAME listxml → FDAT and SMDB → FDAT: the FDAT file reads back to the same entries, items and registered `extra` keys as the source
      read directly. FRIT has no writer for these two formats, so they are not converted back;
    - the inputs are small DATs built inside the tests, as the existing ClrMamePro, MAME listxml and SMDB tests do.
  - **Threads:** the same file is parsed from several threads at once, with the same results.
- **Why**: Covers the reader and writer, and the decisions in Part A and Part B.

#### 11. `tests/data/fdat/*.fdat` (Create)

- **Type / Scope**: Test fixtures (`CC0-1.0`, with sorted keys where the repository's JSON fixture rule applies).

- **Proposed Changes**: The smallest set of files the tests in item 10 need:
  - a minimal file, a full file, and a file with a byte-order mark;
  - a file with the header after the entries;
  - a file from a newer minor version;
  - expected writer output for both forms.

  Names and hashes are made up, not copied from real DATs.

  FDAT's own key order (`$fdat` first, `header` second) overrides sorting for FDAT fixtures. Record that in `REUSE.toml` or next to the
  fixtures as the repository requires.

- **Why**: Fixtures for item 10.

#### 12. `tests/data/builtin-formats.json` (Modify)

- **Type / Scope**: Plugin inventory fixture.
- **Proposed Changes**: Add the `fdat` plugin, its format ID, name, aliases (none), extensions and write flag.
- **Why**: The test that checks built-in formats compares against this file.

#### 13. `doc/formats/dat/fdat.md` (Create)

- **Type / Scope**: Format documentation.

- **Proposed Changes**: One `##` section for the format:
  - what FRIT reads and writes;
  - how fields map to FRIT;
  - the `indent` write flag;
  - warnings;
  - a link to `doc/specs/fdat/v1.0.md`.

  It follows `doc/formats/AGENTS.md`.

- **Why**: The format documentation rules require it.

#### 14. `doc/formats/README.md` (Modify)

- **Type / Scope**: Format summary table.
- **Proposed Changes**: Add a `DAT Formats` row: `[FRIT FDAT](./dat/fdat.md#frit-fdat) | ✅ | ✅ | ✅`.
- **Why**: Required by `doc/formats/AGENTS.md`.

#### 15. `doc/user/PLUGINS.md` (Modify)

- **Type / Scope**: Plugin list.
- **Proposed Changes**: Add `fdat` to the `frit.core.dat.formats` row (line 63).
- **Why**: Root `AGENTS.md` requires the list to follow built-in plugin changes.

#### 16. `doc/user/dat-conversion.md` (Modify)

- **Type / Scope**: User documentation for conversion.
- **Proposed Changes**:
  - Add FDAT (`fdat`) to the formats FRIT converts to.
  - Describe what FDAT does not keep: `identifiers`, `support`, hashes outside the registry, and `extra` keys outside the namespace tables.
  - Describe the `indent` flag.
- **Why**: Conversion targets and their losses are listed there.

### Commit 5: `chore(tools): add FDAT benchmark script`

#### 17. `tools/bench_fdat.py` (Create)

- **Type / Scope**: Standalone benchmark script, standard library plus FRIT.

- **Proposed Changes**: As C2. It uses the plugin's real reader and writer, not the prototype's copies. Command-line options:
  - `NAME=DIR` sets;
  - `--workers`, `--runs` (default 5), `--min-entries` (default 10);
  - `--json OUT` for the full results;
  - `--manifest OUT` for the corpus manifest.

  It exits with status 1 if any criterion in Goal 6 fails.

- **Why**: Goal 6.

#### 18. `tools/fdat-corpus.json` (Create)

- **Type / Scope**: Corpus manifest (`CC0-1.0`).
- **Proposed Changes**: For each file in the corpus used for the recorded results: set, file name, sha256, size and modification date. No local
  paths.
- **Why**: Makes the recorded results traceable without committing the DAT files.

#### 19. `tests/tools/test_bench_fdat.py` (Create, only if `tests/` already covers `tools/`; otherwise skip)

- **Type / Scope**: Smoke test.
- **Proposed Changes**: Run the script on two fixture DATs, with no limits applied, and check that it writes valid JSON.
- **Why**: Keeps the script working. It is not a performance gate.

### Commit 6 (after the benchmark run): `docs(designs): record FDAT acceptance results`

#### 20. `doc/designs/fdat.md` (Modify)

- **Type / Scope**: Design document.
- **Proposed Changes**: Replace the prototype numbers in Goal 6 with the output of `tools/bench_fdat.py --workers 1` on the snapshot in
  `tools/fdat-corpus.json`. Record the Redump *Audio CD* finding.
- **Why**: Goal 6 requires recorded results. If a criterion fails, the spec stays Draft.

### Verification Plan

- **Environment**:
  - the root `.venv`, after `uv sync --no-group pex-bootstrap --all-extras`;
  - check the interpreter version before testing.
- **Required checks**, from root `AGENTS.md`, run in parallel where possible:
  - `uv run --no-group pex-bootstrap --locked pytest`;
  - `bandit -c pyproject.toml -r .`;
  - `ruff check`;
  - `mypy`;
  - `prek run detect-secrets --all-files`;
  - `rumdl check .`;
  - `typos .`;
  - `.github/scripts/check-labels.py` if a file is renamed or removed;
  - then `reuse lint` last.
- **Other Python versions and free-threaded builds**: run the pytest runs root `AGENTS.md` requires.
- **Windows**:
  - push the branch to `win-test`;
  - run pytest in `D:\ai-workspace\frit\fdat`, with `--basetemp` under `D:\ai-workspace\frit\tmp\claude\...`.
- **Coverage**: every branch of `fdat.py` covered, including each error path in B3 and B4, and the `digest_size` path in `hash.py`.
- **Acceptance**: `tools/bench_fdat.py` on the full No-Intro, Redump, TOSEC and Lost Level Archive corpus, with `--workers 1`, passes every
  limit in Goal 6.

--------------------------------------------------------------------------------

<!-- Provenance: Indicates initial structural drafting via EGM. -->

Drafted with EGM.
