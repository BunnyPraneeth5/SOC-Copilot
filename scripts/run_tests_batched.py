"""Run the whole test suite in batches, each in a fresh Python process.

Same tests and options as ``pytest tests/``. Batching keeps leftover Qt
widgets from piling up across ~1,250 tests: in one process every theme
switch restyles thousands of them and a run takes 15-50 minutes instead of
about 3 (see "Slow single-process test runs" in the roadmap's known gaps).

Usage (repo root, offscreen Qt is set for you):
    venv/Scripts/python.exe scripts/run_tests_batched.py [batches]

Exits 1 when any test fails or a batch crashes, and prints the failures.
"""
import os
import re
import subprocess
import sys
import time
from pathlib import Path

BATCHES = int(sys.argv[1]) if len(sys.argv) > 1 else 6


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    unit = sorted(str(p.relative_to(root)) for p in (root / "tests" / "unit").glob("test_*.py"))
    others = sorted(str(p.relative_to(root)) for p in (root / "tests").glob("test_*.py"))
    others.append(str(Path("tests") / "integration"))

    size = -(-len(unit) // BATCHES)
    groups = [unit[i:i + size] for i in range(0, len(unit), size)] + [others]

    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    totals = {"passed": 0, "failed": 0, "skipped": 0, "error": 0}
    problems = []
    start = time.monotonic()
    for n, files in enumerate(groups, 1):
        t0 = time.monotonic()
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", *files, "-q", "-o", "addopts=",
             "-p", "no:cacheprovider", "-rf"],
            cwd=root, env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace",
        )
        out = proc.stdout + proc.stderr
        summary = [line for line in out.splitlines() if re.search(r"\d+ (passed|failed)", line)]
        line = summary[-1].strip("= ") if summary else f"no summary (exit {proc.returncode})"
        for key in totals:
            match = re.search(rf"(\d+) {key}", line)
            if match:
                totals[key] += int(match.group(1))
        problems += [l for l in out.splitlines() if l.startswith(("FAILED", "ERROR"))]
        if not summary or proc.returncode not in (0, 1):
            problems.append(f"batch {n}: exit {proc.returncode}\n" + out[-2000:])
        print(f"batch {n}/{len(groups)} ({len(files)} files, "
              f"{time.monotonic() - t0:.0f}s): {line}", flush=True)

    print(f"\nTOTAL: {totals['passed']} passed, {totals['skipped']} skipped, "
          f"{totals['failed']} failed, {totals['error']} errors "
          f"in {time.monotonic() - start:.0f}s")
    for problem in problems:
        print(problem)
    return 1 if problems or totals["failed"] or totals["error"] else 0


if __name__ == "__main__":
    sys.exit(main())
