#!/usr/bin/env python3
"""
Runtime + compile-time benchmark with A/B comparison.

    python bench/run.py                       # current tree only
    python bench/run.py --base main           # A = git ref 'main', B = working tree
    python bench/run.py --base main -n 5 fib  # only programs matching 'fib'

For each ref, an isolated git worktree and cache dir are used, every program
in bench/programs is compiled once (timed: front end and cold cargo build),
then executed N times; the best wall time is reported.  Outputs of A and B
must match, otherwise the row is flagged.
"""

from __future__ import annotations

import argparse
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROGRAMS = ROOT / "bench" / "programs"
WORK = Path(tempfile.gettempdir()) / "ago-bench"


def sh(cmd, **kw):
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kw)


def checkout(ref: str) -> Path:
    """A clean worktree for `ref` (reused between runs)."""
    dest = WORK / f"tree-{ref.replace('/', '_')}"
    if dest.exists():
        sh(["git", "-C", str(dest), "checkout", "-q", "--detach", ref])
    else:
        WORK.mkdir(parents=True, exist_ok=True)
        sh(["git", "-C", str(ROOT), "worktree", "add", "-q", "--detach", str(dest), ref])
    return dest


class Side:
    def __init__(self, label: str, home: Path):
        self.label = label
        self.home = home
        self.cache = WORK / f"cache-{label}"
        self.bins = WORK / f"bin-{label}"
        self.bins.mkdir(parents=True, exist_ok=True)

    def env(self):
        return {**os.environ, "XDG_CACHE_HOME": str(self.cache), "AGO_HOME": str(self.home)}

    def build(self, prog: Path):
        """Returns (front_end_s, cold_build_s, binary)."""
        exe = self.bins / prog.stem
        t0 = time.perf_counter()
        sh([sys.executable, str(self.home / "main.py"), str(prog), "--check"], env=self.env())
        t1 = time.perf_counter()
        # remove cached binaries so the build is real
        shutil.rmtree(self.cache / "ago" / "bin", ignore_errors=True)
        t2 = time.perf_counter()
        sh([sys.executable, str(self.home / "main.py"), str(prog), "--emit=bin", "-o", str(exe), "-q"],
           env=self.env())
        t3 = time.perf_counter()
        return t1 - t0, t3 - t2, exe


def time_run(exe: Path, n: int):
    times, out = [], None
    for _ in range(n):
        t0 = time.perf_counter()
        r = subprocess.run([str(exe)], capture_output=True, text=True)
        times.append(time.perf_counter() - t0)
        out = (r.returncode, r.stdout)
    return min(times), statistics.median(times), out


def fmt(s):
    return f"{s * 1000:8.1f}ms" if s < 10 else f"{s:8.2f}s "


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", help="git ref for side A (default: none)")
    ap.add_argument("--head", help="git ref for side B (default: working tree)")
    ap.add_argument("-n", type=int, default=5, help="runs per program")
    ap.add_argument("filter", nargs="*")
    args = ap.parse_args()

    progs = sorted(PROGRAMS.glob("*.ago"))
    if args.filter:
        progs = [p for p in progs if any(f in p.stem for f in args.filter)]

    sides = []
    if args.base:
        sides.append(Side("A", checkout(args.base)))
    sides.append(Side("B", checkout(args.head) if args.head else ROOT))

    print(f"{'program':10} {'side':4} {'front':>10} {'build':>10} {'run(best)':>10} {'run(med)':>10}")
    for prog in progs:
        results = []
        for side in sides:
            try:
                fe, build, exe = side.build(prog)
                best, med, out = time_run(exe, args.n)
            except subprocess.CalledProcessError as e:
                print(f"{prog.stem:10} {side.label:4} FAILED: {(e.stderr or '')[-300:]}")
                results.append(None)
                continue
            results.append((best, out))
            print(f"{prog.stem:10} {side.label:4} {fmt(fe)} {fmt(build)} {fmt(best)} {fmt(med)}")
        if len(results) == 2 and all(results):
            (a, oa), (b, ob) = results
            flag = "" if oa == ob else "   !! OUTPUT DIFFERS"
            print(f"{'':10} {'B/A':4} {'':>10} {'':>10} {a / b:9.2f}x{flag}")


if __name__ == "__main__":
    main()
