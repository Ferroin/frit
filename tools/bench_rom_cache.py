# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Measure frit.core.rom.cache with generated records, and check the targets of the disk cache design.

   From the repository root, run:
   uv run --no-group pex-bootstrap tools/bench_rom_cache.py --directory /path/on/the/disk/to/measure

   The script creates `--files` empty files, and caches with generated
   records for them in a temporary subdirectory of `--directory`, which is
   deleted at the end. The records are about as large as those measured
   for the design: each ROM has a selection record that depends on the
   file and on eleven patches that do not exist, and a content record with
   four hashes. Lookups include building the keys and checking all of
   these files. The time a process needs to open the cache is left out.

   These are measured with `--processes` processes, except where noted:

   - `fill`: The first scan of the files, in which all processes store.
   - `hits_unmarked` and `hits_marked`: Lookups of single ROMs in random
     order, with 1 process and with all of them. No ROM is looked up twice
     in a measurement. The first of these saves a mark for each hit.
   - `rescan`: A repeated scan of all files, in batches of 32.
   - `commits` and `commits_removing`: One process stores batches of 32
     ROMs with pauses of 10 ms while the others read. The second is for a
     cache that has reached its limit, in which all records have a mark.
   - `larger_collection`: The share of hits in four scans, in the same
     order, of a collection that takes 120% of the limit.
   - `one_off_scan`: The share of a full cache of used ROMs that is left
     after one scan of others that take 10%, 50%, and 100% of its size.
   - `other_collection`: The share of hits in four scans of a collection
     that takes 90% of the limit, starting with a cache full of others.
   - `cleanup`: How long a cleanup of all files' records takes in one
     process while the others read. All records have a mark. It is measured
     for a cache at 105% of its limit, and one whose limit was halved.
     `longest_lookup` includes waiting to save marks.

   The results are written as JSON, with times in milliseconds unless the
   name says otherwise. `targets` says which targets are met. The target
   for the repeated scan assumes the default number of files. The exit
   status is 1 if a target is missed. Other programs that use the disk or
   processor change the results.'''

from typing import TYPE_CHECKING
lazy import argparse
lazy import json
lazy import platform
lazy import random
lazy import shutil
lazy import sqlite3
lazy import statistics
lazy import subprocess  # nosec B404
lazy import sys
lazy import time

lazy from hashlib import blake2b
lazy from itertools import batched
lazy from pathlib import Path
lazy from tempfile import TemporaryDirectory

lazy from frit.core.plugin import ROMInfoCacheAction
lazy from frit.core.rom.cache import HashValue, LookupRequest, RecordEnvironment, ROMDiskCache, ROMResult, Selection
lazy from frit.core.util import path_fingerprint

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence
    from typing import Any, Final

BATCH: Final = 32
UNLIMITED: Final = 1 << 40
ALGORITHMS: Final = (('crc32', 4), ('md5', 16), ('sha1', 20), ('sha256', 32))
PATCHES: Final = ('.ips', '.bps', '.ups', '.xdelta', '.ppf', '.aps', '.rup', '.bdf', '.vcdiff', '.ips32', '.dps')
#: The limits of the design, as (path of the measurement, limit, whether it is the lowest allowed value) tuples.
TARGETS: Final = (
    (('hits_marked', '1', 'median'), 1, False),
    (('hits_marked', 'all', 'median'), 2, False),
    (('hits_marked', 'all', 'p99'), 20, False),
    (('hits_marked', 'all', 'per_second'), 4000, True),
    (('fill', 'commit', 'p99'), 250, False),
    (('commits', 'p99'), 250, False),
    (('commits_removing', 'p99'), 250, False),
    (('rescan', 'seconds'), 60, False),
)


class Bench:
    '''Generates the requests and results for the files in `directory`, and runs them on one cache.'''
    __slots__ = ('cache', 'cleanups', 'commits', 'directory', 'environment')

    def __init__(self: Bench, directory: Path, database: Path, max_size: int) -> None:
        self.directory = directory
        # As many plugins as the built-in ones, so that decoding them takes as long.
        self.environment = RecordEnvironment(
            selection_signature='0' * 64, content_signature='1' * 64,
            plugins=frozendict({f'frit.core.formats:plugin-{index}': '1.0.0' for index in range(60)}), version='1.0.0',
        )
        self.commits: list[float] = []
        # When each cleanup in this process started and ended.
        self.cleanups: list[float] = []

        def check(environment: RecordEnvironment, kind: str, format_id: str) -> ROMInfoCacheAction:
            return ROMInfoCacheAction.KEEP if environment == self.environment else ROMInfoCacheAction.REFRESH_ALL

        self.cache = ROMDiskCache(
            database, max_size=max_size, min_hash_size=0x10000, compression='auto', check_environment=check,
            on_cleanup=lambda started: self.cleanups.append(time.perf_counter()),
        )

    def source(self: Bench, index: int) -> Path:
        return self.directory / f'{index // 1000:03}' / f'Generated Game {index:06} - The Subtitle (World) (Rev {index % 7}).bin'

    @staticmethod
    def key(*values: object) -> bytes:
        return blake2b(json.dumps(values).encode(), digest_size=16).digest()

    def selection_key(self: Bench, path: Path) -> bytes:
        return self.key('selection', str(path), None, [], [], [], True, [], None, 1 << 28, 1 << 32, True, False)

    def content_key(self: Bench, path: Path, selection: Selection) -> bytes:
        return self.key('content', str(path), selection.member, selection.format_id, [], [], True, False)

    def request(self: Bench, index: int) -> LookupRequest:
        path = self.source(index)
        return LookupRequest(
            path=path, selection_key=self.selection_key(path), content_key=lambda selection: self.content_key(path, selection),
        )

    def result(self: Bench, index: int) -> ROMResult:
        path = self.source(index)
        state = (path, path_fingerprint(path))
        selection = Selection(format_id='nes', member=None, match_level=4, patches=())
        digest = blake2b(str(index).encode(), digest_size=32).hexdigest()
        return ROMResult(
            path=path, environment=self.environment, format_id='nes', selection=selection, selection_key=self.selection_key(path),
            content_key=self.content_key(path, selection), dependencies=(state,),
            selection_dependencies=(state, *((patch, path_fingerprint(patch)) for patch in map(path.with_suffix, PATCHES))),
            hashes=tuple(HashValue(view='rom', algorithm=name, value=digest[:size * 2], size=0x100000) for name, size in ALGORITHMS),
        )

    def scan(self: Bench, indexes: Iterable[int]) -> int:
        '''Look up ROMs in batches, store those that are missing, and return the number of hits.'''
        hits = 0
        missing: list[ROMResult] = []

        for batch in batched(indexes, BATCH):
            for index, found in zip(batch, self.cache.lookup_many(map(self.request, batch)), strict=True):
                if found.hashes:
                    hits += 1
                else:
                    missing.append(self.result(index))
            while len(missing) >= BATCH:
                self.commit(missing[:BATCH])
                del missing[:BATCH]

        if missing:
            self.commit(missing)
        else:
            # Only save the marks, which is not a commit that stores results.
            self.cache.flush()
        return hits

    def commit(self: Bench, results: Sequence[ROMResult]) -> None:
        '''Store results in one transaction, and note how long this takes.'''
        start = time.perf_counter()
        self.cache.store(results)
        self.cache.flush()
        self.commits.append(time.perf_counter() - start)

    def look_up(self: Bench, indexes: Iterable[int]) -> list[float]:
        '''Look up ROMs one by one, and return how long each took. All of them must be hits.'''
        times = []
        for index in indexes:
            start = time.perf_counter()
            found = self.cache.lookup(self.request(index))
            times.append(time.perf_counter() - start)
            if not found.hashes:
                raise RuntimeError(f'ROM {index} was not found')
        return times


def summary(times: Sequence[float]) -> dict[str, float]:
    '''Summarize times in seconds as milliseconds.'''
    ordered = sorted(value * 1000 for value in times)
    return {
        'count': len(ordered), 'median': round(statistics.median(ordered), 3),
        'p99': round(ordered[min(len(ordered) - 1, len(ordered) * 99 // 100)], 3), 'max': round(ordered[-1], 3),
    }


# Each task runs in its own process. It prepares the cache, yields once, and then does what is measured.


def _task_scan(bench: Bench, start: int, stop: int, step: int) -> Iterator[Any]:
    bench.cache.lookup(bench.request(start))
    yield None
    hits = bench.scan(range(start, stop, step))
    yield {'hits': hits, 'commits': bench.commits}


def _task_look_up(bench: Bench, stop: int, count: int, seed: int, part: int, parts: int) -> Iterator[Any]:
    '''Look up `count` random ROMs, which differ between the `parts` processes that use the same seed.'''
    indexes = random.Random(seed).sample(range(stop), count * parts)[part::parts]  # nosec B311
    bench.cache.lookup(bench.request(indexes[0]))
    yield None
    times = bench.look_up(indexes)
    bench.cache.flush()
    yield times


def _task_read(bench: Bench, stop: int, seed: int, finished: str) -> Iterator[Any]:
    '''Look up ROMs until the file `finished` exists, and return how long the longest lookup took. Some may have been removed.'''
    generator = random.Random(seed)  # nosec B311
    marker = Path(finished)
    bench.cache.lookup(bench.request(0))
    yield None
    longest = 0.0
    while not marker.exists():
        for _ in range(50):
            request = bench.request(generator.randrange(stop))
            start = time.perf_counter()
            bench.cache.lookup(request)
            longest = max(longest, time.perf_counter() - start)
    bench.cache.flush()
    yield longest


def _task_store(bench: Bench, start: int, stop: int, pause: float, finished: str) -> Iterator[Any]:
    bench.cache.lookup(bench.request(start))
    yield None
    for batch in batched(range(start, stop), BATCH):
        bench.commit([bench.result(index) for index in batch])
        time.sleep(pause)
    Path(finished).touch()
    yield bench.commits


def _task_clean(bench: Bench, stop: int, finished: str) -> Iterator[Any]:
    '''Store a result, which cleans up the cache first, and return how long the cleanup took and the share of ROMs that are left.'''
    bench.cache.lookup(bench.request(0))
    yield None
    bench.commit([bench.result(0)])
    Path(finished).touch()
    started, ended = bench.cleanups
    yield {'seconds': round(ended - started, 3), 'left': round(bench.cache.stat().content / stop, 3)}


def _task_scans(bench: Bench, scans: list[tuple[int, int]], check: tuple[int, int] | None) -> Iterator[Any]:
    '''Scan ranges of ROMs one after another, and return the share of hits in each, and in a last lookup of the range `check`.'''
    yield None
    shares = [bench.scan(range(start, stop)) / (stop - start) for start, stop in scans]
    if check is not None:
        found = bench.cache.lookup_many(map(bench.request, range(*check)))
        shares.append(sum(bool(result.hashes) for result in found) / len(found))
    yield [round(share, 3) for share in shares]


TASKS: Final[dict[str, Callable[..., Iterator[Any]]]] = {
    'clean': _task_clean, 'look_up': _task_look_up, 'read': _task_read, 'scan': _task_scan, 'scans': _task_scans, 'store': _task_store,
}


def _worker() -> None:
    '''Run the task described on standard input, waiting for a line before the part that is measured.'''
    job = json.loads(sys.stdin.readline())
    bench = Bench(Path(job['directory']), Path(job['database']), job['max_size'])
    task = TASKS[job['task']](bench, **job['arguments'])
    next(task)
    sys.stdout.write('ready\n')
    sys.stdout.flush()
    sys.stdin.readline()
    start = time.time()
    result = next(task)
    end = time.time()
    bench.cache.close()
    sys.stdout.write(json.dumps({'result': result, 'start': start, 'end': end}))


def run(directory: Path, jobs: Sequence[tuple[Path, int, str, dict[str, object]]]) -> tuple[list[Any], float]:
    '''Run a task for each (database, limit, name, arguments) tuple at once. Return their results, and the elapsed time in seconds.'''
    processes = [
        subprocess.Popen(  # nosec B603
            [sys.executable, str(Path(__file__).resolve()), '--worker'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )
        for _ in jobs
    ]
    try:
        for process, (database, max_size, task, arguments) in zip(processes, jobs, strict=True):
            assert process.stdin is not None
            process.stdin.write(json.dumps({
                'directory': str(directory), 'database': str(database), 'max_size': max_size, 'task': task, 'arguments': arguments,
            }) + '\n')
            process.stdin.flush()
        for process in processes:
            assert process.stdout is not None
            if process.stdout.readline() != 'ready\n':
                raise RuntimeError('A worker process failed')
        for process in processes:
            assert process.stdin is not None
            process.stdin.write('\n')
            process.stdin.flush()
        outputs = [json.loads(process.communicate()[0]) for process in processes]
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
            process.wait()
    return [output['result'] for output in outputs], max(x['end'] for x in outputs) - min(x['start'] for x in outputs)


def used_size(database: Path) -> int:
    '''Return the size of the pages in use, as the cache compares it with its limit.'''
    db = sqlite3.connect(database)
    try:
        values = [db.execute(f'PRAGMA {name}').fetchone()[0] for name in ('page_count', 'freelist_count', 'page_size')]
        return int((values[0] - values[1]) * values[2])
    finally:
        db.close()


def measure(directory: Path, files: int, processes: int, lookups: int, commits: int) -> dict[str, Any]:
    '''Run all measurements in an empty directory.'''
    bench = Bench(directory, directory / 'unused.sqlite3', 0)
    for index in range(files):
        path = bench.source(index)
        if index % 1000 == 0:
            path.parent.mkdir()
        path.touch()

    main = directory / 'main.sqlite3'
    results: dict[str, Any] = {}

    def scan_all() -> tuple[dict[str, Any], list[float]]:
        scans, seconds = run(directory, [
            (main, UNLIMITED, 'scan', {'start': index, 'stop': files, 'step': processes}) for index in range(processes)
        ])
        times = [value for scan in scans for value in scan['commits']]
        return {'seconds': round(seconds, 3), 'hits': sum(scan['hits'] for scan in scans)}, times

    stored = files
    results['fill'], times = scan_all()
    results['fill']['commit'] = summary(times)
    size = used_size(main)
    results['bytes_per_rom'] = round(size / stored, 1)

    def hits(name: str) -> None:
        results[name] = {}
        for label, count in (('1', 1), ('all', processes)):
            # Lookups save marks, so each measurement uses its own copy. No process has the original open.
            database = Path(shutil.copyfile(main, directory / f'{name}-{label}.sqlite3'))
            found, seconds = run(directory, [
                (database, UNLIMITED, 'look_up', {
                    'stop': stored, 'count': max(1, min(lookups, stored // count)), 'seed': len(name) + count, 'part': index, 'parts': count,
                })
                for index in range(count)
            ])
            times = [value for values in found for value in values]
            results[name][label] = summary(times) | {'per_second': round(len(times) / seconds)}

    hits('hits_unmarked')
    results['first_rescan'], _ = scan_all()
    results['rescan'], _ = scan_all()
    hits('hits_marked')

    capacity = max(BATCH, files // 5)
    limit = max(1, int(capacity * size / stored / 0.975))

    def commit(name: str, max_size: int, filled: int) -> None:
        database = directory / f'{name}.sqlite3'
        # The second scan makes the records used ones, and the third marks those that were stored as such.
        run(directory, [(database, max_size, 'scans', {'scans': [(0, filled)] * 3, 'check': None})])
        finished = str(directory / f'{name}.finished')
        found, _ = run(directory, [
            (database, max_size, 'store', {
                'start': filled, 'stop': min(files, filled + commits * BATCH), 'pause': 0.01, 'finished': finished,
            }),
            *((database, max_size, 'read', {'stop': filled, 'seed': index, 'finished': finished}) for index in range(processes - 1)),
        ])
        results[name] = summary(found[0])

    commit('commits', UNLIMITED, capacity)
    commit('commits_removing', limit, capacity)

    def cleanup(name: str, max_size: int) -> dict[str, Any]:
        database = Path(shutil.copyfile(main, directory / f'cleanup-{name}.sqlite3'))
        finished = str(directory / f'cleanup-{name}.finished')
        found, _ = run(directory, [
            (database, max_size, 'clean', {'stop': files, 'finished': finished}),
            *((database, UNLIMITED, 'read', {'stop': files, 'seed': index, 'finished': finished}) for index in range(processes - 1)),
        ])
        return {**found[0], 'longest_lookup': round(max(found[1:], default=0) * 1000, 3)}

    size = used_size(main)
    results['cleanup'] = {'bytes': size, 'at_105_percent': cleanup('full', size * 100 // 105), 'halved': cleanup('halved', size // 2)}

    # The shares of hits do not depend on the time, so these are measured at once.
    other = capacity * 9 // 10
    base = [(0, capacity)] * 3
    shares = (0.1, 0.5, 1.0)
    scans: list[tuple[list[tuple[int, int]], tuple[int, int] | None]] = [
        ([(0, capacity * 6 // 5)] * 4, None),
        (base + [(capacity, capacity + other)] * 4, None),
        *((base + [(capacity, capacity + max(1, int(capacity * share)))], (0, capacity)) for share in shares),
    ]
    found, _ = run(directory, [
        (directory / f'scans{index}.sqlite3', limit, 'scans', {'scans': ranges, 'check': check})
        for index, (ranges, check) in enumerate(scans)
    ])
    results['larger_collection'] = found[0]
    results['other_collection'] = found[1][3:]
    results['one_off_scan'] = {str(share): values[-1] for share, values in zip(shares, found[2:], strict=True)}
    return results


def check_targets(results: dict[str, Any]) -> dict[str, bool]:
    '''Return whether each target is met.'''
    met = {}
    for path, limit, lowest in TARGETS:
        value: Any = results
        for name in path:
            value = value[name]
        met['.'.join(path)] = value >= limit if lowest else value <= limit
    return met


def main(argv: Sequence[str] | None = None) -> int:
    '''Run the measurements, and return the exit status.'''
    parser = argparse.ArgumentParser(description='Measure the ROM cache with generated records.')
    parser.add_argument('--directory', type=Path, help='where to create the files and caches (default: the directory for temporary files)')
    parser.add_argument('--files', type=int, default=50_000, help='number of ROMs in the scans')
    parser.add_argument('--processes', type=int, default=8, help='number of processes that use the cache at once')
    parser.add_argument('--lookups', type=int, default=5000, help='number of single lookups for each process')
    parser.add_argument('--commits', type=int, default=300, help='number of commits measured while other processes read')
    arguments = parser.parse_args(argv)
    if arguments.files < 100 or arguments.processes < 1 or arguments.lookups < 1 or arguments.commits < 1:
        parser.error('at least 100 files, and 1 process, lookup, and commit are required')

    with TemporaryDirectory(dir=arguments.directory, prefix='frit-bench-', ignore_cleanup_errors=True) as directory:
        results = measure(Path(directory).resolve(), arguments.files, arguments.processes, arguments.lookups, arguments.commits)

    targets = check_targets(results)
    json.dump({
        'files': arguments.files, 'processes': arguments.processes, 'python': platform.python_version(),
        'sqlite': sqlite3.sqlite_version, 'system': platform.system(), 'results': results, 'targets': targets,
    }, sys.stdout, indent=2)
    sys.stdout.write('\n')
    return 0 if all(targets.values()) else 1


if __name__ == '__main__':
    if sys.argv[1:] == ['--worker']:
        _worker()
    else:
        sys.exit(main())
