"""Run every Python test module in its own process, bounded by CPU count.

A large module is cut into slices, each in its own process, so one long suite does not
run alone at the end. `--part 2/3` runs one third of the work, for CI on several machines.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
SLICE_BYTES = 4_000  # source size per slice, a rough stand-in for running time

# Every slice discovers the whole module and keeps each count-th test, so the slices
# together hold every test exactly once. A module that does not import fails in slice 0.
SLICE = """\
import sys, unittest

def cases(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from cases(item)
        else:
            yield item

start, pattern, top, index, count = sys.argv[1:]
found = list(cases(unittest.defaultTestLoader.discover(start, pattern, top or None)))
mine = unittest.TestSuite(found[int(index)::int(count)])
result = unittest.TextTestRunner(verbosity=2, warnings="default").run(mine)
sys.exit(not found or not result.wasSuccessful())
"""


def run_slice(path, index, count):
    top = "." if path.parent.name == "tests" else ""
    command = [sys.executable, "-c", SLICE, path.parent.name, path.name, top, str(index), str(count)]
    started = time.perf_counter()
    result = subprocess.run(
        command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    return result.returncode, result.stdout, time.perf_counter() - started


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 1)
    parser.add_argument("--part", default="1/1", metavar="N/TOTAL",
                        help="run only this share of the work (default: all of it)")
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    try:
        part, total = map(int, args.part.split("/"))
    except ValueError:
        parser.error("--part must look like 2/3")
    if not 1 <= part <= total:
        parser.error("--part must be between 1 and its total")
    modules = [path for folder in ("hook", "tests")
               for path in (ROOT / folder).glob("test_*.py")]
    # Start larger modules first to avoid leaving a long integration suite last.
    modules.sort(key=lambda path: (-path.stat().st_size, path.as_posix()))
    slices = []
    for path in modules:
        count = path.stat().st_size // SLICE_BYTES + 1
        slices += [(path, index, count) for index in range(count)]
    slices = slices[part - 1::total]
    if not slices:
        parser.error("no test modules found")
    started = time.perf_counter()
    failed = False
    with ThreadPoolExecutor(max_workers=min(args.jobs, os.cpu_count() or 1, len(slices))) as pool:
        pending = {pool.submit(run_slice, *item): item for item in slices}
        for future in as_completed(pending):
            path, index, count = pending[future]
            name = str(path.relative_to(ROOT)) + (f" [{index + 1}/{count}]" if count > 1 else "")
            try:
                code, output, seconds = future.result()
            except Exception as exc:
                print(f"FAIL {name}: {exc}", flush=True)
                failed = True
                continue
            print(f"{name}: {seconds:.2f}s (exit {code})\n{output}", flush=True)
            failed |= code != 0
    print(f"{len(slices)} test processes in {time.perf_counter() - started:.2f}s", flush=True)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
