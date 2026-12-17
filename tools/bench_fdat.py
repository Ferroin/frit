# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Measure FDAT against Logiqx XML on a corpus of DAT files, checking the FDAT acceptance criteria.

   From the repository root, run:
   uv run --no-group pex-bootstrap tools/bench_fdat.py --non-gating fbneo \
       nointro=/path/to/no-intro redump=/path/to/redump tosec=/path/to/tosec \
       lost_level_archive=/path/to/lla fbneo=/path/to/fbneo

   Each set is a directory of DAT files in any format FRIT reads. Each DAT
   is loaded once and converted to FDAT, which drops what FDAT cannot hold;
   Logiqx XML and both FDAT forms are then written from the same objects.
   DATs with fewer than `--min-entries` entries are excluded. Each file is
   checked to read back to the same entries, and the loads of each form
   are timed, with one warm-up run followed by `--runs` timed runs, using
   FRIT's pure Python Logiqx reader with the native DAT parser blocked.

   For each set, the mean, 95th and 99th percentiles, and maximum of the
   per-file FDAT / Logiqx ratios of size, parse time, and peak memory are
   printed, with the size and parse time checked against the limits of the
   FDAT design. The exit status is 1 if a limit fails for a set not named
   with `--non-gating`, or if a file reads back differently. `--json`
   writes the full results, and `--manifest` a manifest of the files
   measured, neither of which records local paths. Acceptance results are
   measured with the default `--workers`, `--runs`, and `--min-entries`.'''

from typing import TYPE_CHECKING
lazy import argparse
lazy import gc
lazy import hashlib
lazy import json
lazy import platform
lazy import statistics
lazy import sys
lazy import time
lazy import tracemalloc

lazy from concurrent.futures import ProcessPoolExecutor
lazy from dataclasses import replace
lazy from datetime import UTC, datetime
lazy from io import BytesIO
lazy from pathlib import Path
lazy from tempfile import TemporaryDirectory
lazy from typing import cast

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from typing import Final

    from frit.core.dat.base import FileDatabase
    from frit.core.dat.types import DatabaseEntry, EntryItem

#: The limits of the FDAT design, as (measure, statistic, limit, strict) tuples; a strict limit must not be reached.
LIMITS: Final = (
    ('size_terse', 'mean', 1.00, True),
    ('size_terse', 'p99', 1.20, False),
    ('size_indent', 'mean', 1.50, False),
    ('size_indent', 'p99', 2.00, False),
    ('parse_terse', 'mean', 1.15, False),
    ('parse_terse', 'p99', 1.30, False),
    ('parse_indent', 'mean', 1.15, False),
    ('parse_indent', 'p99', 1.30, False),
)
MEASURES: Final = ('size_terse', 'size_indent', 'parse_terse', 'parse_indent', 'memory_terse', 'memory_indent')


def _block_native() -> None:
    '''Block FRIT's native DAT parser, so that Logiqx XML is read by the pure Python reader the design compares against.'''
    sys.modules['frit.native.dat'] = None  # type: ignore[assignment]


def _timed(load: Callable[[], object], runs: int) -> float:
    '''Return the mean time of `runs` calls of `load`, after one warm-up call.'''
    load()
    times = []

    for _ in range(runs):
        gc.collect()
        start = time.perf_counter()
        load()
        times.append(time.perf_counter() - start)

    return statistics.mean(times)


def _peak(load: Callable[[], object]) -> int:
    '''Return the peak memory allocated by one call of `load`.'''
    gc.collect()
    tracemalloc.start()

    try:
        load()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def _key(entry: DatabaseEntry) -> tuple[object, ...]:
    '''Return the data of an entry that FDAT holds outside `extra`, with the description FDAT reads for it.'''
    return (
        entry.name, entry.name if entry.description is None else entry.description, entry.parent, entry.category, entry.serials,
        tuple((item.name, item.size, item.kind, item.dump_status, item.serial, item.hashes) for item in entry.items),
    )


def _written_item(item: EntryItem) -> EntryItem:
    '''Return a file as FDAT holds it: with only valid registry hashes, written in lower case with leading zeros, and a valid size.'''
    from frit.core.dat.formats.fdat import HASH_REGISTRY, _written_hash

    hashes = {name: _written_hash(name, value)[0] for name, value in item.hashes.items() if name in HASH_REGISTRY}
    size = item.size if item.size is not None and 0 <= item.size <= 2 ** 53 - 1 else None
    return replace(item, size=size, hashes=frozendict({name: value for name, value in hashes.items() if value is not None}))


def measure(job: tuple[str, str, str, int, int]) -> dict[str, object]:
    '''Measure one DAT file, given its set, path, name within the set, run count, and minimum number of entries.'''
    _block_native()

    from frit.core.dat.formats.fdat import FDATFile
    from frit.core.dat.formats.logiqx import LogiqxDAT
    from frit.core.dat.registry import DATABASE_REGISTRY

    name, path, file_name, runs, min_entries = job
    result: dict[str, object] = {'set': name, 'file': file_name}

    try:
        fmt = DATABASE_REGISTRY.best_format(Path(path))

        if fmt is None:
            return result | {'status': 'unreadable', 'detail': 'No DAT format matched'}

        source = fmt(Path(path))

        with TemporaryDirectory() as directory:
            files = {}

            for form, indent in (('terse', False), ('indent', True)):
                target = BytesIO()
                FDATFile.write(source, target, {'indent': indent})
                files[form] = target.getvalue()

            stripped_path = Path(directory) / 'stripped.fdat'
            stripped_path.write_bytes(files['terse'])
            stripped = FDATFile(stripped_path)
            entries = tuple(stripped)

            if len(entries) < min_entries:
                return result | {'status': 'excluded', 'entries': len(entries)}

            # Logiqx XML and both FDAT forms are written from the same objects, those FDAT holds.
            outputs = {}

            for form, fmt_out, flags in (('logiqx', LogiqxDAT, {}), ('terse', FDATFile, {'indent': False}), ('indent', FDATFile, {})):
                target = BytesIO()
                report = fmt_out.write(stripped, target, flags)
                outputs[form] = target.getvalue()

                if form != 'logiqx' and report.losses:
                    return result | {'status': 'mismatch', 'detail': f'{form} lost data when written again'}

            writable = [entry for entry in source if FDATFile._writable_entry(entry)]
            expected = [_key(replace(entry, items=tuple(_written_item(item) for item in entry.items))) for entry in writable]
            readers: dict[str, FileDatabase] = {}

            for form, fmt_out in (('logiqx', LogiqxDAT), ('terse', FDATFile), ('indent', FDATFile)):
                form_path = Path(directory) / form
                form_path.write_bytes(outputs[form])
                readers[form] = fmt_out(form_path)

            for form in ('terse', 'indent'):
                if [_key(entry) for entry in readers[form]._load_entries(BytesIO(outputs[form]))] != expected:
                    return result | {'status': 'mismatch', 'detail': f'The {form} form read back differently'}

            def loader(form: str) -> Callable[[], object]:
                reader, data = readers[form], outputs[form]
                return lambda: (reader._load_metadata(BytesIO(data)), reader._load_entries(BytesIO(data)))

            times = {form: _timed(loader(form), runs) for form in outputs}
            peaks = {form: _peak(loader(form)) for form in outputs}
    except Exception as e:  # noqa: BLE001 - every failure is reported for its file
        return result | {'status': 'unreadable', 'detail': f'{type(e).__name__}: {e}'[:200]}

    return result | {
        'status': 'ok',
        'entries': len(entries),
        'bytes': {form: len(data) for form, data in outputs.items()},
        'seconds': times,
        'peak_bytes': peaks,
        'size_terse': len(outputs['terse']) / len(outputs['logiqx']),
        'size_indent': len(outputs['indent']) / len(outputs['logiqx']),
        'parse_terse': times['terse'] / times['logiqx'],
        'parse_indent': times['indent'] / times['logiqx'],
        'memory_terse': peaks['terse'] / peaks['logiqx'],
        'memory_indent': peaks['indent'] / peaks['logiqx'],
    }


def _stats(values: Sequence[float]) -> dict[str, float]:
    if len(values) == 1:
        return dict.fromkeys(('mean', 'p95', 'p99', 'max'), values[0])

    quantiles = statistics.quantiles(values, n=100, method='inclusive')
    return {'mean': statistics.mean(values), 'p95': quantiles[94], 'p99': quantiles[98], 'max': max(values)}


def _manifest_entry(name: str, path: Path, file_name: str) -> dict[str, object]:
    digest = hashlib.sha256()

    with path.open('rb') as file:
        while chunk := file.read(1 << 20):
            digest.update(chunk)

    stat = path.stat()
    return {
        'set': name,
        'file': file_name,
        'size': stat.st_size,
        'sha256': digest.hexdigest(),
        'modified': datetime.fromtimestamp(stat.st_mtime, UTC).date().isoformat(),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n', 1)[0])
    parser.add_argument('sets', nargs='+', metavar='NAME=DIR', help='a set of DAT files to measure')
    parser.add_argument('--workers', type=int, default=1, help='files measured at once (default 1)')
    parser.add_argument('--runs', type=int, default=5, help='timed runs of each load, after one warm-up run (default 5)')
    parser.add_argument('--min-entries', type=int, default=10, help='the fewest entries of a measured DAT (default 10)')
    parser.add_argument('--non-gating', action='append', default=[], metavar='NAME', help='a set whose results do not decide acceptance')
    parser.add_argument('--json', type=Path, metavar='OUT', help='write the full results to OUT')
    parser.add_argument('--manifest', type=Path, metavar='OUT', help='write a manifest of the measured files to OUT')
    args = parser.parse_args(argv)
    _block_native()
    jobs = []
    names = []

    for value in args.sets:
        name, sep, directory = value.partition('=')

        if not sep or not name or not directory:
            parser.error(f'Expected NAME=DIR, got {value!r}')

        names.append(name)
        root = Path(directory)
        jobs += [
            (name, str(path), path.relative_to(root).as_posix(), args.runs, args.min_entries)
            for path in sorted(root.rglob('*')) if path.is_file()
        ]

    if args.workers > 1:
        with ProcessPoolExecutor(max_workers=args.workers) as executor:
            results = list(executor.map(measure, jobs, chunksize=1))
    else:
        results = [measure(job) for job in jobs]

    failed = False
    summary: dict[str, object] = {}
    sys.stdout.write(f'{"set":20} {"used":>5} {"excl":>5} {"bad":>4}  measure: mean / p95 / p99 / max\n')

    for name in dict.fromkeys(names):
        rows = [row for row in results if row['set'] == name]
        ok = [row for row in rows if row['status'] == 'ok']
        gating = name not in args.non_gating
        counts = {status: sum(row['status'] == status for row in rows) for status in ('ok', 'excluded', 'unreadable', 'mismatch')}
        stats = {measure_name: _stats([cast('float', row[measure_name]) for row in ok]) for measure_name in MEASURES} if ok else {}
        checks = []

        for measure_name, statistic, limit, strict in LIMITS:
            if stats:
                value = stats[measure_name][statistic]
                passed = value < limit if strict else value <= limit
                checks.append({'measure': measure_name, 'statistic': statistic, 'limit': limit, 'value': value, 'passed': passed})
                failed |= gating and not passed

        failed |= gating and counts['mismatch'] > 0
        summary[name] = {'gating': gating, 'counts': counts, 'stats': stats, 'checks': checks}
        sys.stdout.write(f'{name + ("" if gating else " (non-gating)"):20} {counts["ok"]:5} {counts["excluded"]:5} '
                         f'{counts["unreadable"] + counts["mismatch"]:4}\n')

        for measure_name, values in stats.items():
            line = ' / '.join(f'{values[key]:.3f}' for key in ('mean', 'p95', 'p99', 'max'))
            verdicts = [check for check in checks if check['measure'] == measure_name]
            verdict = ' '.join(f'{check["statistic"]}:{"pass" if check["passed"] else "FAIL"}' for check in verdicts)
            sys.stdout.write(f'{"":38}{measure_name:14} {line}  {verdict}\n')

    for row in results:
        if row['status'] in ('unreadable', 'mismatch'):
            sys.stdout.write(f'{row["status"]}: {row["set"]}/{row["file"]}: {row["detail"]}\n')

    sys.stdout.write('FAIL\n' if failed else 'PASS\n')

    if args.json is not None:
        args.json.write_text(json.dumps({
            'python': sys.version,
            'platform': platform.platform(),
            'options': {'workers': args.workers, 'runs': args.runs, 'min_entries': args.min_entries, 'non_gating': sorted(args.non_gating)},
            'summary': summary,
            'files': results,
        }, indent=1, sort_keys=True) + '\n', encoding='utf-8')

    if args.manifest is not None:
        manifest = [_manifest_entry(str(row['set']), Path(path), str(row['file']))
                    for row, (_name, path, *_rest) in zip(results, jobs, strict=True) if row['status'] == 'ok']
        manifest.sort(key=lambda entry: (entry['set'], entry['file']))
        args.manifest.write_text(json.dumps(manifest, indent=1, sort_keys=True) + '\n', encoding='utf-8')

    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
